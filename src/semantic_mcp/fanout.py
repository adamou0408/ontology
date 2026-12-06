"""函式池的串接展開（fan-out，architecture 3.7、H-003）。

給第一個函式一組輸入值，沿語意型別自動展開到所有下游函式，每個函式回傳一個 DataFrame。

- 串接只看語意型別：上游 Output.type == 下游 Param.type 就接上（同型別多個輸出欄位都接）
- 上游輸出 DISTINCT、去掉 None 後整組傳下去；每個函式在一次展開只執行一次
- 不允許循環：依「先能執行的先執行」排出順序，往回指的邊（循環）丟掉
- 層數：起點是第 0 層，max_depth 是最多往下幾步（預設 5）
- 任一函式輸出超過 max_rows 就截斷、停止往下；參數超過 batch 個值自動分批查詢再合併
- 上限（R-09）：MCP 工具（server.Tools.fanout）把 max_depth 夾在 ≤ 5、max_rows ≤ 100000（notes 說明）、多參數函式最多分 200 批（批數相乘）
- 只連 status=approved 的 Source（R-04）
- 只執行 status=approved 的函式；其他狀態出現在 plan 但不執行
- 每個函式依自己的 Source 連線（可跨資料庫），經 sources.run 唯讀執行
- 只展開 package 看得到的語意包（store.visible(package)）裡的函式；看不到的語意包的函式不出現在展開圖（T-015 I-5）
- 輸入值總數上限 SEMANTIC_FANOUT_MAX_INPUTS（預設 200000），超過直接拒絕；時限從進入 fanout 就開始算（含前處理，T-015 I-10）
"""
from __future__ import annotations

import datetime as _dt
import itertools
import math
import os
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from decimal import Decimal

import pandas as pd
import sqlglot
from sqlglot import exp

from . import analysis
from .sources import _PARAM, dialect_of, parse_dialect, run, safe_error, url_for


@dataclass(frozen=True)
class Edge:
    """一條串接：src 的輸出欄位 column（語意型別 type）接到 dst 的參數 param。"""
    src: str            # 上游函式全名
    column: str
    type: str           # 語意型別全名
    dst: str            # 下游函式全名
    param: str
    depth: int          # dst 在第幾層（起點第 0 層，取最短距離）
    executable: bool    # dst 是否為 approved（draft 等只出現在 plan，不執行）

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class FanoutResult:
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)   # 函式全名 → 結果
    steps: list[dict] = field(default_factory=list)                 # 依執行順序，每個函式一筆
    edges: list[Edge] = field(default_factory=list)                 # 這次用到的展開圖
    notes: list[str] = field(default_factory=list)                  # 循環被切掉、超過層數等說明

    def to_json(self, max_rows_per_frame: int = 200) -> dict:
        """給 MCP 回傳用：值都轉成 JSON 可表示的型別；每個 DataFrame 最多帶 max_rows_per_frame 列。"""
        frames = {}
        for fn, df in self.frames.items():
            head = df.head(max_rows_per_frame)
            frames[fn] = {
                "columns": [str(c) for c in df.columns],
                "rows": [[_jsonable(v) for v in row] for row in head.itertuples(index=False, name=None)],
                "row_count": len(df),
                "rows_omitted": max(0, len(df) - len(head)),
            }
        return {
            "steps": [{k: _jsonable(v) for k, v in s.items()} for s in self.steps],
            "edges": [e.to_dict() for e in self.edges],
            "notes": list(self.notes),
            "frames": frames,
        }


def _jsonable(v):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None   # NaN／Infinity → null（D-022）
    if isinstance(v, Decimal):
        if not v.is_finite():
            return None
        return int(v) if v == v.to_integral_value() else float(v)
    if v is pd.NaT or v is pd.NA:
        return None
    if isinstance(v, (_dt.date, _dt.datetime, _dt.time)):
        return v.isoformat()
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_jsonable(x) for x in v]
    if hasattr(v, "item"):  # numpy 純量
        return _jsonable(v.item())
    return str(v)


# ---------------------------------------------------------------- 展開圖


def _scope(store, package: str | None) -> set[str] | None:
    """看得到的語意包；package 沒給代表全部（函式庫直接呼叫、測試用）。"""
    return set(store.visible(package)) if package else None


def _fn(store, ref: str, package: str | None = None) -> str:
    """函式 id 或全名 → 全名（package 有給時只找看得到的語意包）。"""
    scope = _scope(store, package)
    if ref in store.objects and (scope is None or store.package_of(ref) in scope):
        full = ref
    else:
        hits = [f"{p}.{ref}" for p in store.packages
                if f"{p}.{ref}" in store.objects and (scope is None or p in scope)]
        if len(hits) > 1:
            raise ValueError(f"「{ref}」在多個語意包都有：{'、'.join(hits)}，請用全名")
        if not hits:
            raise KeyError(f"沒有這個函式：{ref}")
        full = hits[0]
    if store.objects[full].kind != "function":
        raise ValueError(f"{full} 不是函式（是 {store.objects[full].kind}）")
    return full


def _type(store, fn_full: str, ref: str | None) -> str | None:
    return store.resolve(ref, store.package_of(fn_full)) if ref else None


def _all_edges(store, package: str | None = None) -> dict[str, list[tuple]]:
    """函式之間依語意型別可接上的邊：src → [(src, column, type, dst, param)]。不含接回自己。
    package 有給時只含看得到的語意包裡的函式（T-015 I-5：不能經由串接執行別的語意包的函式、連它的 Source）。"""
    scope = _scope(store, package)
    fns = {k: v for k, v in store.of_kind("function").items() if scope is None or store.package_of(k) in scope}
    takes: dict[str, list[tuple[str, str]]] = {}
    for full, f in fns.items():
        for p in f.params:
            t = _type(store, full, p.type)
            if t:
                takes.setdefault(t, []).append((full, p.name))
    out: dict[str, list[tuple]] = {full: [] for full in fns}
    for full, f in fns.items():
        for o in f.outputs:
            t = _type(store, full, o.type)
            for dst, param in takes.get(t, []) if t else []:
                if dst != full:
                    out[full].append((full, o.column, t, dst, param))
    return out


def _plan(store, fn_id: str, target: str | None, max_depth: int, package: str | None = None):
    """回傳 (起點, 執行順序, 各函式層數, 保留的邊, 說明)。"""
    root = _fn(store, fn_id, package)
    adj = _all_edges(store, package)
    depth = {root: 0}
    q = deque([root])
    beyond: set[str] = set()
    while q:
        u = q.popleft()
        for _, _, _, v, _ in adj[u]:
            if v in depth:
                continue
            if depth[u] + 1 > max_depth:
                beyond.add(v)
                continue
            depth[v] = depth[u] + 1
            q.append(v)
    notes = []
    beyond -= set(depth)
    nodes = set(depth)
    t = _fn(store, target, package) if target else None
    if t and t not in nodes:
        raise ValueError(f"從 {root} 在 {max_depth} 層內接不到 {t}")
    if beyond and not t:
        notes.append(f"超過 {max_depth} 層，未展開：{'、'.join(sorted(beyond))}")

    # 執行順序：上游都排好了才排。卡住時一定有一個循環（強連通元件）的外部上游都排好了：
    # 在這個元件裡挑層數最淺的先排，只有元件內指向它的邊會被切掉；循環外的鑽石不受影響
    inc = {v: {u for u in nodes for _, _, _, w, _ in adj[u] if w == v} for v in nodes}
    inc[root] = set()
    comp = _scc(nodes, {u: [w for _, _, _, w, _ in adj[u] if w in nodes] for u in nodes})
    order: list[str] = []
    placed: set[str] = set()
    while len(order) < len(nodes):
        rest = nodes - placed
        ready = [v for v in rest if inc[v] <= placed]
        if not ready:
            ready = [v for v in rest if all(u in placed or comp[u] == comp[v] for u in inc[v])]
        pick = min(ready, key=lambda v: (depth[v], v))
        order.append(pick)
        placed.add(pick)
    pos = {v: i for i, v in enumerate(order)}
    edges, cut = [], []
    for u in order:
        for src, col, typ, dst, param in adj[u]:
            if dst not in nodes:
                continue
            if pos[src] < pos[dst]:
                edges.append(Edge(src, col, typ, dst, param, depth[dst], store.objects[dst].status == "approved"))
            else:
                cut.append((src, dst, f"{src}.{col} → {dst}.{param}"))

    if t:
        # 只留通往 target 的函式：沿保留的邊往回找 target 的所有上游（含多參數函式需要的其他上游）
        keep, todo = {t}, [t]
        while todo:
            v = todo.pop()
            for e in edges:
                if e.dst == v and e.src not in keep:
                    keep.add(e.src)
                    todo.append(e.src)
        order = [v for v in order if v in keep]
        edges = [e for e in edges if e.src in keep and e.dst in keep]
        cut = [c for c in cut if c[0] in keep and c[1] in keep]
    if cut:
        notes.append("會形成循環，沒有接上：" + "；".join(c[2] for c in cut))
    return root, order, depth, edges, notes


def _scc(nodes: set[str], succ: dict[str, list[str]]) -> dict[str, int]:
    """強連通元件編號（Tarjan，迭代版）。"""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    comp: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    n = 0
    for start in sorted(nodes):
        if start in index:
            continue
        work = [(start, iter(succ.get(start, [])))]
        index[start] = low[start] = n
        n += 1
        stack.append(start)
        on.add(start)
        while work:
            v, it = work[-1]
            for w in it:
                if w not in index:
                    index[w] = low[w] = n
                    n += 1
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(succ.get(w, []))))
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    cid = len(set(comp.values()))
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        comp[w] = cid
                        if w == v:
                            break
    return comp


def plan(store, fn_id: str, target: str | None = None, max_depth: int = 5, package: str | None = None) -> list[Edge]:
    """展開圖，不查資料。依執行順序列出每一條串接；executable=False 的下游不會執行。"""
    return _plan(store, fn_id, target, max_depth, package)[3]


# ---------------------------------------------------------------- 執行


def _distinct(values) -> list:
    seen, out = set(), []
    for v in values:
        if v is None or (isinstance(v, float) and v != v):
            continue
        key = (type(v).__name__, v) if not isinstance(v, (list, dict)) else repr(v)
        if key not in seen:
            seen.add(key)
            out.append(v)
    return out


class _Refused(Exception):
    """不能安全執行（例如不能分批又太多值），不查詢。"""


def _distinct_sql(sql: str, dialect: str) -> bool:
    """最外層是 SELECT DISTINCT 或 UNION（非 ALL）：分批後要再去重，才和一次查詢結果相同。"""
    try:
        root = analysis.parse_one(_PARAM.sub("NULL", sql), read=parse_dialect(dialect))
    except sqlglot.errors.ParseError:
        return False
    if isinstance(root, exp.Select):
        return bool(root.args.get("distinct"))
    return isinstance(root, exp.Union) and bool(root.args.get("distinct"))


MAX_UNBATCHED = 50_000   # 不能分批的函式，一次最多帶這麼多個值（D-022）
MAX_BATCHES = 200        # 多參數函式最多分幾批查詢（批數是各參數批數相乘，R-09；單一參數的批數與輸入量成正比，不另設限）
MAX_DEPTH = 5            # 串接最多幾層（規格：≤5，R-09）
MAX_ROWS = 200_000       # MCP 工具每個函式最多幾列的預設上限（SEMANTIC_FANOUT_MAX_ROWS；規模測試後定 200k）
DEADLINE_S = 45          # MCP 工具整次展開的時限預設（SEMANTIC_FANOUT_DEADLINE_S）
MAX_INPUTS = 200_000     # 起點輸入值的總個數上限（SEMANTIC_FANOUT_MAX_INPUTS，T-015 I-10）


def _env_num(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, default))
        return v if v > 0 else default
    except ValueError:
        return default


def max_rows_cap() -> int:
    return int(_env_num("SEMANTIC_FANOUT_MAX_ROWS", MAX_ROWS))


def deadline_s() -> float:
    return _env_num("SEMANTIC_FANOUT_DEADLINE_S", DEADLINE_S)


def max_inputs() -> int:
    return int(_env_num("SEMANTIC_FANOUT_MAX_INPUTS", MAX_INPUTS))


def _batch_unsafe(sql: str, dialect: str) -> str:
    """分批再合併 ≠ 一次查詢的情況（D-022）；回傳原因，空字串代表可以分批。"""
    counts: dict[str, int] = {}
    for name in _PARAM.findall(sql):
        counts[name] = counts.get(name, 0) + 1
    twice = sorted(k for k, c in counts.items() if c > 1)
    if twice:
        return f"參數 {'、'.join(twice)} 在 SQL 裡出現不只一次"
    probe = _PARAM.sub(lambda m: f"(__fanout_{m.group(1)})", sql)
    try:
        root = analysis.parse_one(probe, read=parse_dialect(dialect))
    except sqlglot.errors.ParseError:
        return "SQL 無法解析，無法判斷能否分批"
    selects = [root] if isinstance(root, exp.Select) else list(root.find_all(exp.Select)) \
        if isinstance(root, exp.Union) else []
    for sel in selects:
        if isinstance(root, exp.Union) and sel.find_ancestor(exp.Select, exp.Subquery) is not None:
            continue  # 只看 UNION 各段最外層的 SELECT
        if sel.args.get("group") or sel.args.get("having"):
            return "最外層有 GROUP BY／HAVING"
        for e in sel.expressions:
            for agg in e.find_all(exp.AggFunc):
                if agg.find_ancestor(exp.Select) is sel and not agg.find_ancestor(exp.Window):
                    return "最外層有彙總函式"
        if sel.args.get("limit") or sel.args.get("offset"):
            return "最外層有 LIMIT／OFFSET"
    if isinstance(root, exp.Union) and (root.args.get("limit") or root.args.get("offset")):
        return "最外層有 LIMIT／OFFSET"
    for col in root.find_all(exp.Column):
        if col.name.startswith("__fanout_"):
            if col.find_ancestor(exp.Or):
                return f"參數 {col.name[len('__fanout_'):]} 的條件在 OR 底下"
            if col.find_ancestor(exp.Not):
                return f"參數 {col.name[len('__fanout_'):]} 的條件在 NOT 底下"
    return ""


def _chunks(values: list, size: int) -> list[list]:
    if not values:
        return [[None]]  # 空集合：IN (NULL) 永遠不成立，但仍拿得到欄位名稱（空的 IN () 在 PostgreSQL 會型別錯誤）
    return [values[i:i + size] for i in range(0, len(values), size)]


def fanout(store, fn_id: str, inputs: dict[str, list], target: str | None = None,
           max_depth: int = 5, max_rows: int = 100_000, batch: int = 5_000,
           deadline_s: float | None = None, package: str | None = None) -> FanoutResult:
    """從 fn_id 開始、以 inputs 為參數，沿語意型別展開並執行所有下游函式。
    deadline_s：整次展開的時限（秒，從進入這個函式開始算，含前處理）；超過就停在目前這一批，已拿到的結果照常回傳
    （status=timeout），之後的函式標 skipped，notes 提示縮小輸入範圍。
    package：只展開這個語意包看得到的函式（MCP 工具一定要給）。"""
    t_start = time.perf_counter()
    if batch < 1:
        raise ValueError("batch 至少要 1")
    if not isinstance(inputs, dict):
        raise ValueError("inputs 要是 {參數名: [值, …]}")
    cap = max_inputs()
    n_in = sum(len(v) if isinstance(v, (list, tuple, set)) else 1 for v in inputs.values())
    if n_in > cap:
        raise ValueError(f"輸入值共 {n_in} 個，超過上限 {cap}（SEMANTIC_FANOUT_MAX_INPUTS）；請縮小輸入範圍")
    root, order, depth, edges, notes = _plan(store, fn_id, target, max_depth, package)
    rf = store.objects[root]
    names = {p.name for p in rf.params}
    unknown = set(inputs) - names
    if unknown:
        raise ValueError(f"{root} 沒有參數 {'、'.join(sorted(unknown))}；可用的有 {'、'.join(p.name for p in rf.params)}")
    missing = [p.name for p in rf.params if p.name not in inputs]
    if missing:
        raise ValueError(f"{root} 缺少參數 {'、'.join(missing)}")

    res = FanoutResult(edges=edges, notes=notes)
    timed_out = False
    produced: dict[str, tuple[list[str], list[tuple]]] = {}   # 有執行且可往下傳的函式 → (欄位, 列)
    status: dict[str, str] = {}
    base = store.root.parent
    for fn in order:
        if deadline_s and not timed_out and time.perf_counter() - t_start > deadline_s:
            timed_out = True      # 前處理（組參數、去重）也算在時限裡
        f = store.objects[fn]
        step = {"fn": fn, "depth": depth[fn], "status": "", "inputs": {}, "rows": None, "source": None,
                "queried_at": None, "seconds": None, "batches": 0, "truncated": False, "stopped": False, "reason": ""}
        res.steps.append(step)
        src_full = _type(store, fn, f.source)
        step["source"] = src_full

        # 1. 組參數
        params: dict[str, list] = {}
        why: list[str] = []
        lacking: list[str] = []
        partial = False   # 有上游失敗、停止、被跳過或本身是 partial → 輸入不完整（D-022）
        if fn == root:
            for p in f.params:
                v = inputs[p.name]
                params[p.name] = _distinct([v] if isinstance(v, (str, int, float)) else list(v))
        else:
            for p in f.params:
                feeds = [e for e in edges if e.dst == fn and e.param == p.name]
                vals, got = [], False
                for e in feeds:
                    if status.get(e.src) == "部分上游缺值":
                        partial = True
                        why.append(f"{p.name} 的上游 {e.src} 本身只拿到部分上游的值")
                    if e.src not in produced:
                        partial = True
                        why.append(f"{p.name} 的上游 {e.src} {status.get(e.src, '未執行')}")
                        continue
                    cols, rows = produced[e.src]
                    if e.column not in cols:
                        why.append(f"{p.name} 的上游 {e.src} 沒有輸出欄位 {e.column}")
                        continue
                    i = cols.index(e.column)
                    vals.extend(r[i] for r in rows)
                    got = True
                if not feeds:
                    why.append(f"{p.name} 沒有任何上游提供（型別 {_type(store, fn, p.type)}）")
                if got:
                    params[p.name] = _distinct(vals)
                else:
                    lacking.append(p.name)
        step["inputs"] = {k: len(v) for k, v in params.items()}

        # 2. 能不能執行
        if timed_out:
            step["status"] = "skipped"
            status[fn] = "超過時限未執行"
            step["reason"] = f"整次展開超過時限 {deadline_s:g} 秒，沒有執行"
            continue
        if f.status != "approved":
            step["status"] = status[fn] = f.status          # draft／deprecated
            step["reason"] = f"狀態是 {f.status}，只列在展開圖、不執行"
            continue
        if lacking:
            step["status"] = "skipped"
            status[fn] = "被跳過"
            step["reason"] = f"參數 {'、'.join(lacking)} 沒有上游值，不執行：" + "；".join(why)
            continue
        if why:
            step["reason"] = "部分上游沒有值，只用有值的上游：" + "；".join(why)

        # 3. 分批執行、合併
        try:
            if src_full not in store.objects or store.objects[src_full].status != "approved":
                raise _Refused(f"Source {src_full} 還沒核可，不執行（只連已核可的 Source，T-010 R-04）")
            url = url_for(store.objects[src_full], base)
            dialect = store.objects[src_full].dialect or dialect_of(url)
            keys = list(params)
            size = batch
            if any(len(v) > batch for v in params.values()):
                unsafe = _batch_unsafe(f.sql, dialect)
                if unsafe:
                    total = sum(len(v) for v in params.values())
                    if total > MAX_UNBATCHED:
                        raise _Refused(f"這個函式不能分批（{unsafe}），一次帶 {total} 個值超過上限 "
                                       f"{MAX_UNBATCHED}；請縮小輸入範圍或改寫函式")
                    size = max(len(v) for v in params.values())
                    step["reason"] = (step["reason"] + "；" if step["reason"] else "") + f"不分批、一次查完：{unsafe}"
            dedup = _distinct_sql(f.sql, dialect)
            n_combos = math.prod(len(_chunks(params[k], size)) for k in keys) if keys else 1
            if len(keys) > 1 and n_combos > MAX_BATCHES:
                raise _Refused(f"分批後要查 {n_combos} 次，超過上限 {MAX_BATCHES}（多參數函式的批次是相乘的）；請縮小輸入範圍")
            combos = list(itertools.product(*[_chunks(params[k], size) for k in keys])) if keys else [()]
            cols: list[str] = []
            rows: list[tuple] = []
            step["queried_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
            t0 = time.perf_counter()
            for combo in combos:
                # 會去重的函式每批都要取到 max_rows+1 列，去重後才知道是否超過上限
                lim = max_rows + 1 if dedup else max_rows + 1 - len(rows)
                c, r = run(url, f.sql, dict(zip(keys, combo)), limit=lim)
                cols = cols or c
                rows.extend(r)
                if dedup and len(combos) > 1:
                    rows = list(dict.fromkeys(rows))
                step["batches"] += 1
                if len(rows) > max_rows:
                    break
                if deadline_s and time.perf_counter() - t_start > deadline_s and combo is not combos[-1]:
                    timed_out = True
                    break
            step["seconds"] = round(time.perf_counter() - t0, 3)
        except _Refused as e:
            step["status"] = "refused"
            status[fn] = "拒絕執行"
            step["reason"] = (step["reason"] + "；" if step["reason"] else "") + str(e)
            continue
        except Exception as e:  # noqa: BLE001  一個函式失敗不影響其他分支
            step["status"] = "error"
            status[fn] = "執行失敗"
            step["reason"] = (step["reason"] + "；" if step["reason"] else "") + safe_error(e)
            continue
        if deadline_s and not timed_out and time.perf_counter() - t_start > deadline_s:
            timed_out = True      # 這個函式查完了，但之後的不再執行
        if timed_out and step["batches"] < len(combos):
            step["status"] = "timeout"
            step["truncated"] = step["stopped"] = True
            status[fn] = "超過時限，只有部分結果"
            step["reason"] = (step["reason"] + "；" if step["reason"] else "") + \
                f"超過時限 {deadline_s:g} 秒，只查了 {step['batches']}/{len(combos)} 批，不再往下展開"
        elif len(rows) > max_rows:
            rows = rows[:max_rows]
            step["truncated"] = step["stopped"] = True
            step["status"] = "stopped"
            status[fn] = f"超過 {max_rows} 列已停止"
            step["reason"] = (step["reason"] + "；" if step["reason"] else "") + \
                f"輸出超過 max_rows={max_rows} 列，只保留前 {max_rows} 列，不再往下展開"
        else:
            step["status"] = "partial" if partial else "ok"
            if partial:
                status[fn] = "部分上游缺值"
            produced[fn] = (cols, rows)
        step["rows"] = len(rows)
        df = pd.DataFrame.from_records(rows, columns=cols)
        df.attrs.update({"function": fn, "source": src_full, "queried_at": step["queried_at"],
                         "truncated": step["truncated"]})
        res.frames[fn] = df
    if timed_out:
        res.notes.append(f"超過時限 {deadline_s:g} 秒，回傳的是部分結果；請縮小輸入範圍（例如只查一個地區或一段日期）再試")
    return res

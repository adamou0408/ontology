"""核可時效能健檢（T-067）：看執行計畫，找出「大表整張掃描」與「巢狀迴圈內層整張掃描」，給建議索引。

只讀計畫：PostgreSQL 用 EXPLAIN（不加 ANALYZE）、SQLite 用 EXPLAIN QUERY PLAN，都在 sources.explain_plan（方言 SQL 只在 sources.py）。
不建索引、不建任何物件；警告只是提示，不擋核可。

判斷：
1. 計畫裡整張掃描的表，估計列數 ≥ SEMANTIC_PERF_MIN_ROWS（預設 100,000）；或在巢狀迴圈內層／關聯子查詢裡整張掃描，
   估計列數 ≥ SEMANTIC_PERF_LOOP_MIN_ROWS（預設 1,000；外層每一列重跑一次）
2. 這張表在 SQL 裡有可以用索引的欄：WHERE／JOIN ON 裡和參數（:as_of、:list）或別張表的欄比較的欄（等號在前、範圍在後），
   以及指標輸出、compute 會拿來篩選的欄（客戶、日期等，不含度量欄）
3. 既有索引的第一欄已經是建議裡的等號欄（或只有範圍欄時的那一欄）就不再建議
兩者都成立才警告。欄位包在函式或運算裡（to_date(x)、a || '-' || b）時一般索引用不上，另外附註。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

from . import analysis
from .sources import _PARAM, explain_plan, parse_dialect, table_stats

MIN_ROWS = 100_000
LOOP_MIN_ROWS = 1_000


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


def min_rows() -> int:
    return _env_int("SEMANTIC_PERF_MIN_ROWS", MIN_ROWS)


def loop_min_rows() -> int:
    return _env_int("SEMANTIC_PERF_LOOP_MIN_ROWS", LOOP_MIN_ROWS)


@dataclass
class Candidate:
    table: str                  # 小寫實體表名
    columns: tuple[str, ...]
    lead: int                   # 前幾欄是等號欄（0＝只有範圍欄）
    reason: str


@dataclass
class Shape:
    """SQL 的結構：每張表可用索引的候選欄、需要運算式索引的附註、別名對應的表。"""
    candidates: dict[str, list[Candidate]] = field(default_factory=dict)
    notes: dict[str, list[str]] = field(default_factory=dict)
    aliases: dict[str, set[str]] = field(default_factory=dict)


_EQ = (exp.EQ,)
_RANGE = (exp.GT, exp.GTE, exp.LT, exp.LTE)


def _add(shape: Shape, cand: Candidate) -> None:
    lst = shape.candidates.setdefault(cand.table, [])
    if all(c.columns != cand.columns for c in lst):
        lst.append(cand)


def _note(shape: Shape, table: str, msg: str) -> None:
    lst = shape.notes.setdefault(table, [])
    if msg not in lst:
        lst.append(msg)


def sql_shape(sql: str, dialect: str | None, outputs=None) -> Shape:
    """從 SQL 語法樹找候選欄（不連線）。解析失敗回空的 Shape。
    outputs：判斷最外層輸出欄是不是 compute 會拿來篩選的欄（時間欄、鍵欄）的函式；None＝不看輸出欄。"""
    from sqlglot.optimizer.scope import traverse_scope
    shape = Shape()
    read = parse_dialect(dialect)
    try:
        tree = analysis.parse_one(sql, read=read)          # 先在工作行程試解析（T-071）
    except Exception:  # noqa: BLE001
        try:
            tree = analysis.parse_one(_PARAM.sub("NULL", sql), read=read)
        except Exception:  # noqa: BLE001
            return shape
    for t in tree.find_all(exp.Table):
        if t.name:
            shape.aliases.setdefault((t.alias_or_name or t.name).lower(), set()).add(t.name.lower())
            shape.aliases.setdefault(t.name.lower(), set()).add(t.name.lower())
    try:
        scopes = traverse_scope(tree)
    except Exception:  # noqa: BLE001
        return shape

    def resolve(col: exp.Column, scope) -> tuple[str | None, bool]:
        """欄屬於哪張實體表；第二個值：是不是這個 scope 自己的表（否＝外層、關聯子查詢的外層欄）。"""
        q = col.table.lower() if col.table else ""
        s, local = scope, True
        while s is not None:
            if q:
                src = next((v for k, v in s.sources.items() if k.lower() == q), None)
                if src is not None:
                    return (src.name.lower() if isinstance(src, exp.Table) else None), local
            else:
                tables = [v for v in s.sources.values() if isinstance(v, exp.Table)]
                if len(s.sources) == 1 and len(tables) == 1:
                    return tables[0].name.lower(), local
                if s.sources:
                    return None, local
            s, local = s.parent, False
        return None, False

    def side(node: exp.Expression, scope):
        if isinstance(node, exp.Paren):
            node = node.unnest()
        if isinstance(node, exp.Placeholder) or isinstance(node, exp.Null):
            return ("param", None, None)
        if isinstance(node, exp.Column):
            tbl, local = resolve(node, scope)
            return ("col" if local else "outer", tbl, node.name)
        if isinstance(node, (exp.Literal, exp.Boolean)):
            return ("lit", None, None)
        cols = [c for c in node.find_all(exp.Column)]
        if cols:
            tbls = {resolve(c, scope) for c in cols}
            if len(tbls) == 1:
                (tbl, local), = tbls
                if local and tbl:
                    bare = node.copy().transform(
                        lambda n: exp.column(n.name, quoted=n.this.quoted) if isinstance(n, exp.Column) else n)
                    return ("expr", tbl, bare.sql(dialect=read))
            return ("mixed", None, None)
        if node.find(exp.Placeholder):
            return ("param", None, None)
        return ("lit", None, None)

    for scope in scopes:
        sel = scope.expression
        if not isinstance(sel, exp.Select):
            continue
        clauses = []
        if sel.args.get("where") is not None:
            clauses.append(("WHERE", sel.args["where"].this))
        for j in sel.args.get("joins") or []:
            if j.args.get("on") is not None:
                clauses.append(("JOIN ON", j.args["on"]))
        for label, cond in clauses:
            eq: dict[str, list[str]] = {}
            rng: dict[str, list[str]] = {}
            for node in cond.walk(prune=lambda n: isinstance(n, (exp.Subquery, exp.Select, exp.Exists))):
                if isinstance(node, (exp.Subquery, exp.Select)):
                    continue
                pairs = []
                if isinstance(node, _EQ + _RANGE):
                    pairs = [(node.this, node.expression), (node.expression, node.this)]
                elif isinstance(node, exp.In) and not node.args.get("query"):
                    pairs = [(node.this, node.args.get("field") or exp.Tuple(expressions=node.expressions))]
                elif isinstance(node, exp.Between):
                    pairs = [(node.this, node.args.get("low"))]
                for a, b in pairs:
                    if a is None or b is None:
                        continue
                    ka, ta, na = side(a, scope)
                    kb, tb, _ = side(b, scope)
                    if kb in ("lit",) or (kb == "col" and tb == ta):
                        continue    # 和常數比（狀態旗標等，選擇性低）或同表兩欄比：不建議
                    if kb not in ("param", "col", "outer"):
                        continue
                    if ka == "col" and ta:
                        (eq if isinstance(node, _EQ + (exp.In,)) else rng).setdefault(ta, [])
                        lst = (eq if isinstance(node, _EQ + (exp.In,)) else rng)[ta]
                        if na not in lst:
                            lst.append(na)
                    elif ka == "expr" and ta:
                        _note(shape, ta, f"{label} 的 {na} 是運算式，一般索引用不上（需運算式索引或改寫成直接比對欄位）")
            for t in {*eq, *rng}:
                e = [c for c in eq.get(t, [])][:3]
                r = [c for c in rng.get(t, []) if c not in e][:1]
                cols = tuple(e + r)
                if cols:
                    kind = "和參數或別張表比對" if label == "WHERE" else "JOIN 鍵"
                    _add(shape, Candidate(t, cols, len(e), f"{label} {kind}"))
    if outputs:
        root = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
        root_scope = scopes[-1] if scopes else None
        if isinstance(root, exp.Select) and root_scope is not None and root_scope.expression is root:
            for p in root.expressions:
                name = p.alias_or_name
                inner = p.this if isinstance(p, exp.Alias) else p
                if not isinstance(inner, exp.Column) or not outputs(name):
                    continue
                tbl, local = resolve(inner, root_scope)
                if tbl and local:
                    _add(shape, Candidate(tbl, (inner.name,), 1, f"輸出欄 {name}（compute 依它篩選）"))
    return shape


def _covered(cand: Candidate, indexes: list[tuple[str, ...]]) -> bool:
    lead = {c.lower() for c in cand.columns[:max(cand.lead, 1)]}
    return any(ix and ix[0].lower() in lead for ix in indexes)


def analyze(url: str, sql: str, params: dict | None = None, *, dialect: str | None = None, outputs=None,
            cache: dict | None = None,
            min_rows_: int | None = None, loop_min_rows_: int | None = None) -> list[dict] | None:
    """一段 SQL 的效能發現：[{"table", "rows", "scan", "suggest": [{"columns", "reason"}], "notes"}]。
    不支援的方言回 None。cache：同一輪重複用的表統計（{(url, 表): stats}）。"""
    scans = explain_plan(url, sql, params)
    if scans is None:
        return None
    big = min_rows() if min_rows_ is None else min_rows_
    loop = loop_min_rows() if loop_min_rows_ is None else loop_min_rows_
    shape = sql_shape(sql, dialect, outputs=outputs)
    cache = {} if cache is None else cache
    flagged: dict[str, dict] = {}
    for s in scans:
        if not s["full"]:
            continue
        names = {s["relation"].lower()} if s["relation"] else shape.aliases.get(s["name"].lower(), {s["name"].lower()})
        for t in names:
            key = (url, t)
            if key not in cache:
                cache[key] = table_stats(url, [t]).get(t)
            st = cache[key]
            if not st or st["rows"] is None:
                continue
            hit = (s["inner"] and st["rows"] >= loop) or st["rows"] >= big
            if not hit:
                continue
            f = flagged.setdefault(t, {"table": st["name"], "rows": st["rows"], "scan": set(), "stats": st})
            f["scan"].add("巢狀迴圈內層／關聯子查詢整張掃描" if s["inner"] else "整張掃描")
    out = []
    for t, f in flagged.items():
        sugg = [c for c in shape.candidates.get(t, []) if not _covered(c, f["stats"]["indexes"])]
        if not sugg and not shape.notes.get(t):
            continue
        out.append({"table": f["table"], "rows": f["rows"], "scan": "、".join(sorted(f["scan"])),
                    "suggest": [{"columns": list(c.columns), "reason": c.reason} for c in sugg],
                    "notes": shape.notes.get(t, [])})
    return out


def describe(f: dict) -> str:
    """一筆發現的一行說明。"""
    idx = "；".join(f"{f['table']} ({', '.join(s['columns'])})（{s['reason']}）" for s in f["suggest"])
    idx = f"；建議索引 {idx}" if idx else ""
    note = f"；{'；'.join(f['notes'])}" if f.get("notes") else ""
    return f"{f['scan']} {f['table']}（估計 {f['rows']:,} 列）{idx}{note}"

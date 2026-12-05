"""受控計算 compute（T-011；D-033）：AI 只選指標、期間、分組維度、篩選、排名，SQL 由伺服器組。

AI 不傳任何 SQL 片段。伺服器只用核可過的東西組查詢：
- 指標的 `sql`（明細，每筆貢獻一列）包成 `WITH m1 AS (<指標 sql>)`，外層彙總；
- 維度：指標輸出欄位 → 語意型別 → 以該型別為唯一鍵的表（錨點表）→ 沿核可的 n-1／1-1 關聯走到的表的核可欄位；
- 時間：指標的時間欄（輸出欄 `doc_date`，或與 time_field 同名的輸出欄）依 time_field 的格式過濾與切粒度；
- 篩選值一律參數綁定；代碼欄位可以用代碼或代碼名稱（同義詞）篩選。

指標 `sql` 的輸出欄位慣例（docs/semantic-guide.md 也有寫）：
| 欄位 | 意思 |
| `doc_date`（或 time_field 的 id） | 歸屬期間用的日期，格式依 time_field |
| value_column（預設 `value`） | 要彙總的值；aggregate=ratio 時是分子，分母欄名 `denominator` |
| `weight` | aggregate=avg 時有這欄就做加權平均 SUM(value×weight)÷SUM(weight) |
| 名稱等於某個語意型別 id 的欄（例如 `customer_id`） | 鍵欄：可沿它接到以該型別為唯一鍵的表，再沿關聯取維度 |
| 其他欄 | 可以直接當維度分組或篩選 |

方言差異（時間粒度、期間邊界、NULL 相等）在 sources.py。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

import sqlglot

from .meta import norm_term
from .sources import (GRAINS, dialect_of, null_safe_eq, parse_dialect, quote, run, time_bound, time_bucket_sql,
                      url_for)

TIME_COLUMN = "doc_date"
WEIGHT_COLUMN = "weight"
DENOMINATOR_COLUMN = "denominator"
MAX_HOPS = 3            # 從錨點表最多沿幾條關聯
MAX_ROWS = 10_000
OPS = ("=", "!=", "in", "not_in", ">", ">=", "<", "<=")
ADDITIVE = ("sum", "count", "count_distinct")
PERIOD_FORMS = ("YYYY", "YYYYQn", "YYYYHn", "YYYYMM", "YYYY-MM", "YYYYMMDD", "YYYY-MM-DD",
                "{'from': …, 'to': …}（兩端都含）", "'起..迄'")


class ComputeError(ValueError):
    """輸入不合法或指標不符慣例；extra 會併進錯誤回應（例如可用維度）。"""

    def __init__(self, message: str, **extra):
        super().__init__(message)
        self.extra = extra


# ------------------------------------------------------------ 期間

@dataclass(frozen=True)
class Period:
    start: date
    end: date          # 不含（半開區間）
    label: str

    def to_json(self) -> dict:
        return {"from": self.start.isoformat(), "to": (self.end - timedelta(days=1)).isoformat(), "label": self.label}


def _next_month(y: int, m: int) -> date:
    return date(y + (m == 12), m % 12 + 1, 1)


def _point(s) -> tuple[date, date]:
    """一個期間點 → [開始, 結束)。"""
    t = str(s).strip().upper().replace("/", "-")
    try:
        if m := re.fullmatch(r"(\d{4})", t):
            y = int(m[1])
            return date(y, 1, 1), date(y + 1, 1, 1)
        if m := re.fullmatch(r"(\d{4})-?Q([1-4])", t):
            y, q = int(m[1]), int(m[2])
            return date(y, 3 * q - 2, 1), _next_month(y, 3 * q)
        if m := re.fullmatch(r"(\d{4})-?H([12])", t):
            y, h = int(m[1]), int(m[2])
            return date(y, 6 * h - 5, 1), _next_month(y, 6 * h)
        if m := re.fullmatch(r"(\d{4})-?(\d{2})", t):
            y, mo = int(m[1]), int(m[2])
            return date(y, mo, 1), _next_month(y, mo)
        if m := re.fullmatch(r"(\d{4})-?(\d{2})-?(\d{2})", t):
            d = date(int(m[1]), int(m[2]), int(m[3]))
            return d, d + timedelta(days=1)
    except ValueError as e:
        raise ComputeError(f"期間 {s!r} 不是合法日期：{e}", period_forms=list(PERIOD_FORMS)) from e
    raise ComputeError(f"看不懂期間 {s!r}；可用的寫法：{'、'.join(PERIOD_FORMS)}", period_forms=list(PERIOD_FORMS))


def parse_period(p) -> Period | None:
    if p is None or p == "" or p == {}:
        return None
    if isinstance(p, dict):
        if not {"from", "to"} & set(p) or set(p) - {"from", "to"}:
            raise ComputeError("期間物件只接受 from、to 兩個鍵", period_forms=list(PERIOD_FORMS))
        lo, hi = p.get("from"), p.get("to")
    elif isinstance(p, (list, tuple)) and len(p) == 2:
        lo, hi = p
    elif isinstance(p, str) and ".." in p:
        lo, hi = (x.strip() or None for x in p.split("..", 1))
    else:
        s, e = _point(p)
        return Period(s, e, str(p))
    start = _point(lo)[0] if lo else date(1, 1, 1)
    end = _point(hi)[1] if hi else date(9999, 12, 31)
    if end <= start:
        raise ComputeError(f"期間的迄 {hi} 早於起 {lo}")
    return Period(start, end, f"{lo or ''}..{hi or ''}")


def buckets(p: Period, grain: str) -> list[str]:
    """期間內每個時間桶位（與 sources.time_bucket_sql 的桶位寫法相同）。"""
    out: list[str] = []
    d = p.start
    while d < p.end and len(out) < 5000:
        if grain == "day":
            out.append(d.strftime("%Y%m%d"))
            d += timedelta(days=1)
            continue
        key = {"month": f"{d.year:04d}{d.month:02d}", "quarter": f"{d.year:04d}Q{(d.month + 2) // 3}",
               "year": f"{d.year:04d}"}[grain]
        if not out or out[-1] != key:
            out.append(key)
        d = _next_month(d.year, d.month)
    return out


# ------------------------------------------------------------ 維度

Hop = tuple  # (表全名, ((來源欄, 目標欄), ...))


@dataclass
class Dim:
    id: str
    kind: str                         # time / field / column
    column: str = ""                  # time：無；field：最後一張表的實體欄（無 hop 時是 m 的輸出欄）；column：輸出欄
    field: str | None = None          # 欄位全名
    hops: tuple = ()
    grain: str = ""
    path: str = ""
    codeset: str | None = None

    def to_json(self) -> dict:
        d = {"id": self.id, "kind": self.kind, "path": self.path}
        if self.field:
            d["field"] = self.field
        if self.codeset:
            d["codeset"] = self.codeset
        return d


@dataclass
class MetricInfo:
    full: str
    obj: object
    source: str
    url: str
    dialect: str
    columns: list[str]
    time_col: str | None
    time_fmt: str
    time_base: str
    problems: list[str] = field(default_factory=list)


class Computer:
    def __init__(self, store, package: str):
        self.store = store
        self.package = package
        self._dims: dict[str, dict[str, Dim]] = {}

    # ---------------------------------------------------------- 共用

    def _visible(self, full: str) -> bool:
        return self.store.package_of(full) in self.store.visible(self.package)

    def _res(self, ref: str | None, from_full: str | None = None) -> str | None:
        if not ref:
            return None
        pkg = self.store.package_of(from_full) if from_full else self.package
        return self.store.resolve(ref, pkg)

    def _obj(self, full: str):
        return self.store.objects[full]

    def _approved(self, kind: str):
        for full, obj in self.store.of_kind(kind).items():
            if obj.status == "approved" and self._visible(full):
                yield full, obj

    def metric(self, ref: str) -> MetricInfo:
        full = self._res(ref) or (ref if ref in self.store.objects else None)
        if not full:
            for t in self.store.find(ref, self.package):
                if t in self.store.objects and self._obj(t).kind == "metric":
                    full = t
                    break
        if not full or self._obj(full).kind != "metric":
            names = sorted(f"{f}（{o.name}）" for f, o in self._approved("metric"))
            raise ComputeError(f"沒有這個指標：{ref}", available_metrics=names)
        obj = self._obj(full)
        if obj.status != "approved":
            raise ComputeError(f"指標 {full} 還沒核可（{obj.status}），compute 只用核可過的指標")
        if not obj.sql.strip():
            raise ComputeError(f"指標 {full} 沒有 sql")
        src = self._res(obj.source, full)
        if not src:
            raise ComputeError(f"指標 {full} 的 source {obj.source} 找不到")
        url = url_for(self._obj(src), self.store.root.parent)
        dialect = dialect_of(url)
        try:
            tree = sqlglot.parse_one(obj.sql, read=parse_dialect(self._obj(src).dialect or dialect))
            cols = [c for c in tree.named_selects]
        except Exception as e:  # noqa: BLE001
            raise ComputeError(f"指標 {full} 的 sql 無法解析輸出欄位：{str(e).splitlines()[0]}") from e
        if not cols or "*" in cols:
            raise ComputeError(f"指標 {full} 的 sql 要明確列出輸出欄位（不能用 *）")
        tf = self._res(obj.time_field, full) if obj.time_field else None
        time_col = None
        fmt, base = "", "string"
        if tf:
            for c in (self._obj(tf).id, TIME_COLUMN):
                if c in cols:
                    time_col = c
                    break
            f = self._obj(tf)
            st = self._res(f.semantic_type, tf) if f.semantic_type else None
            fmt = f.format or (self._obj(st).format if st else "")
            base = self._obj(st).base if st else ("string" if fmt else "date")
            if base == "date":
                fmt = ""
        mi = MetricInfo(full, obj, src, url, dialect, cols, time_col, fmt, base)
        if not tf:
            mi.problems.append(f"指標 {full} 沒有 time_field，不能依期間過濾或依時間分組")
        elif not time_col:
            mi.problems.append(f"指標 {full} 的 sql 沒有時間欄（輸出欄要叫 {TIME_COLUMN} 或 {self._obj(tf).id}），"
                               "不能依期間過濾或依時間分組")
        need = [] if obj.aggregate == "count" else [obj.value_column]
        if obj.aggregate == "ratio":
            need.append(DENOMINATOR_COLUMN)
        missing = [c for c in need if c not in cols]
        if missing:
            raise ComputeError(f"指標 {full} 的 sql 缺少輸出欄 {'、'.join(missing)}（aggregate={obj.aggregate} 的慣例）")
        return mi

    def _role_columns(self, mi: MetricInfo) -> set[str]:
        return {mi.obj.value_column, WEIGHT_COLUMN, DENOMINATOR_COLUMN, *( [mi.time_col] if mi.time_col else [])}

    def dimensions(self, mi: MetricInfo) -> dict[str, Dim]:
        """這個指標可用的維度：時間粒度、輸出欄本身、經鍵欄與關聯到得了的核可欄位（最短路徑優先）。"""
        if mi.full in self._dims:
            return self._dims[mi.full]
        dims: dict[str, Dim] = {}
        if mi.time_col:
            for g in GRAINS:
                dims[g] = Dim(g, "time", grain=g, path=f"{mi.time_col} 依{g}")
        roles = self._role_columns(mi)
        for c in mi.columns:
            if c not in roles:
                dims.setdefault(c, Dim(c, "column", column=c, path=f"指標輸出欄 {c}"))
        fields_by_table: dict[str, list[tuple[str, object]]] = {}
        for ffull, f in self._approved("field"):
            t = self._res(f.table, ffull)
            if t:
                fields_by_table.setdefault(t, []).append((ffull, f))
        rels = list(self._approved("relation"))

        def add_field(ffull, f, column, hops, path):
            if f.id in dims:
                return
            cs = self._res(f.codeset, ffull) if f.codeset else None
            dims[f.id] = Dim(f.id, "field", column=column, field=ffull, hops=hops, path=path, codeset=cs)

        queue: list[tuple[str, tuple, str]] = []
        for c in mi.columns:
            st = self._res(c, mi.full)
            if not st or self._obj(st).kind != "semantic_type":
                continue
            for t, flist in sorted(fields_by_table.items()):
                tobj = self._obj(t)
                for ffull, f in flist:
                    if self._res(f.semantic_type, ffull) == st and list(tobj.keys) == [f.column]:
                        add_field(ffull, f, c, (), f"指標輸出欄 {c}（= {f.id}）")
                        queue.append((t, ((t, ((c, f.column),)),), f"{c} → {tobj.id}"))
        while queue:
            t, hops, path = queue.pop(0)
            for ffull, f in sorted(fields_by_table.get(t, []), key=lambda x: x[0]):
                add_field(ffull, f, f.column, hops, f"{path}.{f.id}")
            if len(hops) >= MAX_HOPS:
                continue
            seen = {h[0] for h in hops}
            for rfull, r in sorted(rels, key=lambda x: x[0]):
                for src, dst, ok in ((r.from_fields, r.to_fields, r.cardinality in ("n-1", "1-1")),
                                     (r.to_fields, r.from_fields, r.cardinality in ("1-n", "1-1"))):
                    if not ok or len(src) != len(dst) or not src:
                        continue
                    sf = [self._res(x, rfull) for x in src]
                    df = [self._res(x, rfull) for x in dst]
                    if None in sf or None in df:
                        continue
                    if any(self._res(self._obj(x).table, x) != t for x in sf):
                        continue
                    t2s = {self._res(self._obj(x).table, x) for x in df}
                    if len(t2s) != 1:
                        continue
                    t2 = t2s.pop()
                    if t2 in seen or t2 == t:
                        continue
                    on = tuple((self._obj(a).column, self._obj(b).column) for a, b in zip(sf, df))
                    queue.append((t2, hops + ((t2, on),), f"{path} → {r.id} → {self._obj(t2).id}"))
        self._dims[mi.full] = dims
        return dims

    def _dim(self, mi: MetricInfo, ref: str) -> Dim:
        dims = self.dimensions(mi)
        if ref in dims:
            return dims[ref]
        cands = [self._res(ref)] if self._res(ref) else []
        cands += self.store.find(ref, self.package)
        for c in cands:
            for d in dims.values():
                if d.field and d.field == c:
                    return d
        raise ComputeError(f"維度 {ref} 從指標 {mi.full} 到不了", available_dimensions=self._dim_list(mi))

    def _dim_list(self, mi: MetricInfo) -> list[dict]:
        out = []
        for d in self.dimensions(mi).values():
            j = d.to_json()
            if d.field:
                j["name"] = self._obj(d.field).name
            out.append(j)
        return out

    def list_dimensions(self, metric: str) -> dict:
        try:
            mi = self.metric(metric)
        except ComputeError as e:
            return {"error": str(e), **e.extra}
        out = {"metric": mi.full, "name": mi.obj.name, "aggregate": mi.obj.aggregate,
               "time_column": mi.time_col, "dimensions": self._dim_list(mi)}
        if mi.problems:
            out["problems"] = mi.problems
        return out

    # ---------------------------------------------------------- 組 SQL

    def _q(self, mi: MetricInfo, name: str) -> str:
        return quote(mi.url, name)

    def _from(self, mi: MetricInfo, cte: str, dims: list[Dim]) -> tuple[str, dict]:
        """FROM 子句（指標明細 m 與維度需要的 LEFT JOIN）與每段 hop 前綴對應的別名。"""
        q = lambda n: self._q(mi, n)  # noqa: E731
        aliases: dict[tuple, str] = {}
        joins = [f"FROM {cte} m"]
        for d in dims:
            for i in range(len(d.hops)):
                pre = d.hops[: i + 1]
                if pre in aliases:
                    continue
                a = f"j{len(aliases) + 1}"
                aliases[pre] = a
                src = "m" if i == 0 else aliases[d.hops[:i]]
                t, on = pre[-1]
                cond = " AND ".join(f"{a}.{q(dst)} = {src}.{q(s)}" for s, dst in on)
                joins.append(f"LEFT JOIN {q(self._obj(t).physical)} {a} ON {cond}")
        return "\n  ".join(joins), aliases

    def _expr(self, mi: MetricInfo, d: Dim, aliases: dict) -> str:
        q = lambda n: self._q(mi, n)  # noqa: E731
        if d.kind == "time":
            try:
                return time_bucket_sql(mi.dialect, f"m.{q(mi.time_col)}", d.grain, mi.time_fmt, mi.time_base)
            except ValueError as e:
                raise ComputeError(f"指標 {mi.full}：{e}") from e
        if d.kind == "column" or not d.hops:
            return f"m.{q(d.column)}"
        return f"{aliases[d.hops]}.{q(d.column)}"

    def _agg(self, mi: MetricInfo) -> str:
        q = lambda n: self._q(mi, n)  # noqa: E731
        v = f"m.{q(mi.obj.value_column)}"
        a = mi.obj.aggregate
        if a == "sum":
            return f"SUM({v})"
        if a == "count":
            return "COUNT(*)"
        if a == "count_distinct":
            return f"COUNT(DISTINCT {v})"
        if a == "avg":
            if WEIGHT_COLUMN in mi.columns:
                w = f"m.{q(WEIGHT_COLUMN)}"
                return f"SUM({v} * {w}) * 1.0 / NULLIF(SUM({w}), 0)"
            return f"AVG({v})"
        if a == "ratio":
            return f"SUM({v}) * 1.0 / NULLIF(SUM(m.{q(DENOMINATOR_COLUMN)}), 0)"
        raise ComputeError(f"不支援的彙總方式 {a}")

    def _time_cond(self, mi: MetricInfo, p: Period, tag: str, params: dict) -> str:
        if not mi.time_col:
            raise ComputeError(mi.problems[0] if mi.problems else f"指標 {mi.full} 沒有時間欄")
        try:
            params[f"{tag}_from"] = time_bound(mi.dialect, p.start, mi.time_fmt, mi.time_base)
            params[f"{tag}_to"] = time_bound(mi.dialect, p.end, mi.time_fmt, mi.time_base)
        except ValueError as e:
            raise ComputeError(f"指標 {mi.full}：{e}") from e
        c = f"m.{self._q(mi, mi.time_col)}"
        return f"{c} >= :{tag}_from AND {c} < :{tag}_to"

    def _code(self, d: Dim, v):
        """代碼欄位：值可以是代碼、代碼名稱或代碼同義詞。"""
        if not d.codeset or not isinstance(v, str):
            return v
        t = norm_term(v)
        for cv in self._obj(d.codeset).values:
            if t == norm_term(cv.code):
                return cv.code
        for cv in self._obj(d.codeset).values:
            if t in {norm_term(cv.label), *(norm_term(a) for a in cv.aliases)}:
                return cv.code
        return v

    def _filters(self, mi: MetricInfo, filters: list[tuple[Dim, str, object]], aliases: dict, params: dict) -> list[str]:
        out = []
        for i, (d, op, val) in enumerate(filters):
            e = self._expr(mi, d, aliases)
            n = f"f{i}"
            if op in ("in", "not_in"):
                vals = [self._code(d, x) for x in (val if isinstance(val, (list, tuple)) else [val])]
                if not vals:
                    raise ComputeError(f"篩選 {d.id} 的 {op} 清單是空的")
                params[n] = vals
                out.append(f"{e} {'IN' if op == 'in' else 'NOT IN'} :{n}")
            else:
                params[n] = self._code(d, val)
                out.append(f"{e} {'<>' if op == '!=' else op} :{n}")
        return out

    def _series(self, mi, cte, dims, filters, period, tag, params) -> str:
        """一組彙總：依維度分組的指標值（欄位：各維度 id、value）。"""
        q = lambda n: self._q(mi, n)  # noqa: E731
        frm, aliases = self._from(mi, cte, dims + [d for d, _, _ in filters])
        exprs = [self._expr(mi, d, aliases) for d in dims]
        where = self._filters(mi, filters, aliases, params)
        if period:
            where.insert(0, self._time_cond(mi, period, tag, params))
        sel = [f"{e} AS {q(d.id)}" for e, d in zip(exprs, dims)] + [f"{self._agg(mi)} AS {q('value')}"]
        sql = f"SELECT {', '.join(sel)}\n  {frm}"
        if where:
            sql += "\n  WHERE " + "\n    AND ".join(where)
        if exprs:
            sql += "\n  GROUP BY " + ", ".join(exprs)
        return sql

    def _combine(self, mi, left: str, right: str, ids: list[str], cols: list[str]) -> str:
        q = lambda n: self._q(mi, n)  # noqa: E731
        if not ids:
            return f"SELECT {', '.join(cols)} FROM {left} l CROSS JOIN {right} r"
        k = ", ".join(q(i) for i in ids)
        on = lambda a: " AND ".join(null_safe_eq(mi.dialect, f"{a}.{q(i)}", f"k.{q(i)}") for i in ids)  # noqa: E731
        return (f"SELECT {', '.join(f'k.{q(i)}' for i in ids)}, {', '.join(cols)}\n"
                f"  FROM (SELECT {k} FROM {left} UNION SELECT {k} FROM {right}) k\n"
                f"  LEFT JOIN {left} l ON {on('l')}\n  LEFT JOIN {right} r ON {on('r')}")

    # ---------------------------------------------------------- compute

    def _parse_filters(self, mi: MetricInfo, filters) -> list[tuple[Dim, str, object]]:
        out = []
        if not filters:
            return out
        if not isinstance(filters, dict):
            raise ComputeError("filters 要是物件：{維度: 值} 或 {維度: [值…]} 或 {維度: {\"op\": \">=\", \"value\": 值}}")
        for k, v in filters.items():
            d = self._dim(mi, k)
            if isinstance(v, dict):
                op, val = str(v.get("op", "=")).lower(), v.get("value")
                if op not in OPS or set(v) - {"op", "value"}:
                    raise ComputeError(f"篩選 {k}：op 只能是 {'、'.join(OPS)}，鍵只能是 op、value")
            elif isinstance(v, (list, tuple)):
                op, val = "in", list(v)
            else:
                op, val = "=", v
            if isinstance(val, (dict,)) or (op not in ("in", "not_in") and isinstance(val, (list, tuple))):
                raise ComputeError(f"篩選 {k} 的值格式不對")
            out.append((d, op, val))
        return out

    def compute(self, metric: str, period=None, group_by: list[str] | None = None, filters: dict | None = None,
                order: str | None = None, top: int | None = None, ratio_to: str | None = None, compare=None,
                fill_zero: bool = False, limit: int = 1000) -> dict:
        try:
            return self._compute(metric, period, group_by, filters, order, top, ratio_to, compare, fill_zero, limit)
        except ComputeError as e:
            return {"path": "compute", "error": str(e), **e.extra}

    def _compute(self, metric, period, group_by, filters, order, top, ratio_to, compare, fill_zero, limit) -> dict:
        from .server import jsonable   # 避免循環匯入
        mi = self.metric(metric)
        q = lambda n: self._q(mi, n)  # noqa: E731
        group_by = [group_by] if isinstance(group_by, str) else list(group_by or [])
        dims = [self._dim(mi, g) for g in group_by]
        ids = [d.id for d in dims]
        if len(set(ids)) != len(ids):
            raise ComputeError(f"group_by 有重複的維度：{ids}")
        if {"value", "rank", "numerator", "denominator", "compare_value", "diff", "growth"} & set(ids):
            raise ComputeError("維度名稱與結果欄位同名，請改用欄位 id")
        flt = self._parse_filters(mi, filters)
        cur = parse_period(period)
        cmp_p = parse_period(compare)
        if cmp_p and not cur:
            raise ComputeError("compare 要搭配 period（本期）一起給")
        if cmp_p and cur and cmp_p.start < cur.end and cur.start < cmp_p.end:
            raise ComputeError("period 與 compare 的期間重疊")
        if (cur or any(d.kind == "time" for d in dims + [d for d, _, _ in flt])) and not mi.time_col:
            raise ComputeError(mi.problems[0])
        mi2 = None
        if ratio_to:
            mi2 = self.metric(ratio_to)
            if mi2.url != mi.url:
                raise ComputeError(f"ratio_to 的指標 {mi2.full} 和 {mi.full} 不在同一個資料來源")
            if cur and not mi2.time_col:
                raise ComputeError(mi2.problems[0])
            dims2 = [self._dim(mi2, g) for g in ids]
            flt2 = [(self._dim(mi2, d.id), op, v) for d, op, v in flt]
        if top is not None:
            top = int(top)
            if top < 1:
                raise ComputeError("top 要是正整數")
        order = (order or ("desc" if top else "")).lower()
        if order not in ("", "desc", "asc"):
            raise ComputeError("order 只能是 desc（值大到小）、asc（值小到大）或不給（依維度排序）")
        additive = mi.obj.aggregate in ADDITIVE and not mi2

        params: dict = {}
        ctes = [f"m1 AS (\n{mi.obj.sql.strip().rstrip(';')}\n)"]
        if mi2:
            ctes.append(f"m2 AS (\n{mi2.obj.sql.strip().rstrip(';')}\n)")

        def one(p: Period | None, tag: str) -> str:
            ctes.append(f"{tag}_a AS (\n  {self._series(mi, 'm1', dims, flt, p, tag, params)}\n)")
            if not mi2:
                return f"{tag}_a"
            ctes.append(f"{tag}_b AS (\n  {self._series(mi2, 'm2', dims2, flt2, p, tag, params)}\n)")
            ctes.append(f"{tag} AS (\n  " + self._combine(
                mi, f"{tag}_a", f"{tag}_b", ids,
                [f"l.{q('value')} AS {q('numerator')}", f"r.{q('value')} AS {q('denominator')}",
                 f"COALESCE(l.{q('value')}, 0) * 1.0 / NULLIF(r.{q('value')}, 0) AS {q('value')}"]) + "\n)")
            return tag

        res = one(cur, "cur")
        out_cols = ids + (["numerator", "denominator"] if mi2 else []) + ["value"]
        if cmp_p:
            prev = one(cmp_p, "cmp")
            z = (lambda x: f"COALESCE({x}, 0)") if additive else (lambda x: x)
            c, p = z(f"l.{q('value')}"), z(f"r.{q('value')}")
            extra = [f"l.{q(x)} AS {q(x)}" for x in ("numerator", "denominator")] if mi2 else []
            ctes.append("res AS (\n  " + self._combine(mi, res, prev, ids, extra + [
                f"{c} AS {q('value')}", f"{p} AS {q('compare_value')}", f"{c} - {p} AS {q('diff')}",
                f"({c} - {p}) * 1.0 / NULLIF({p}, 0) AS {q('growth')}"]) + "\n)")
            res = "res"
            out_cols += ["compare_value", "diff", "growth"]

        applied = []
        if fill_zero and dims:
            grids = []
            for d in dims:
                if d.kind == "time" and cur:
                    bs = buckets(cur, d.grain)
                    grids.append(" UNION ALL ".join(f"SELECT '{b}' AS {q(d.id)}" for b in bs))
                else:
                    frm, aliases = self._from(mi, "m1", [d] + [x for x, _, _ in flt])
                    where = self._filters(mi, flt, aliases, params)
                    grids.append(f"SELECT DISTINCT {self._expr(mi, d, aliases)} AS {q(d.id)} {frm}"
                                 + (" WHERE " + " AND ".join(where) if where else ""))
            ctes.append("grid AS (\n  SELECT * FROM " + " CROSS JOIN ".join(
                f"({g}) g{i}" for i, g in enumerate(grids)) + "\n)")
            nums = [c for c in out_cols if c not in ids]
            z = (lambda x: f"COALESCE(r.{q(x)}, 0)") if additive else (lambda x: f"r.{q(x)}")
            on = " AND ".join(null_safe_eq(mi.dialect, f"r.{q(i)}", f"g.{q(i)}") for i in ids)
            ctes.append("filled AS (\n  SELECT " + ", ".join([f"g.{q(i)}" for i in ids] + [
                f"{z(c)} AS {q(c)}" for c in nums]) + f"\n  FROM grid g LEFT JOIN {res} r ON {on}\n)")
            res = "filled"
            applied.append("fill_zero：範圍內每個組合都列出" + ("，沒有資料的值為 0" if additive
                                                               else "（非加總型指標，沒有資料的值留空）"))
            if any(d.kind == "time" for d in dims) and not cur:
                applied.append("沒有給 period：時間桶位只列資料裡出現過的")

        dim_order = ", ".join(q(i) for i in ids)
        if top:
            params["top"] = top
            direction = "ASC" if order == "asc" else "DESC"
            final = (f"SELECT * FROM (\n  SELECT x.*, RANK() OVER (ORDER BY x.{q('value')} {direction}) AS {q('rank')}\n"
                     f"  FROM {res} x WHERE x.{q('value')} IS NOT NULL AND x.{q('value')} <> 0\n) t\n"
                     f"WHERE t.{q('rank')} <= :top ORDER BY t.{q('rank')}" + (f", {dim_order}" if ids else ""))
            out_cols.append("rank")
            applied.append(f"排名用 RANK（同值並列），取前 {top} 名；值為 0 或空的不列入排名")
        elif order:
            final = f"SELECT * FROM {res} ORDER BY {q('value')} {order.upper()}" + (f", {dim_order}" if ids else "")
        else:
            final = f"SELECT * FROM {res}" + (f" ORDER BY {dim_order}" if ids else "")
        sql = "WITH " + ",\n".join(ctes) + "\n" + final

        limit = min(max(1, int(limit)), MAX_ROWS)
        try:
            cols, rows = run(mi.url, sql, params, limit=limit + 1)
        except Exception as e:  # noqa: BLE001
            return {"path": "compute", "error": f"執行失敗：{str(e).splitlines()[0]}", "sql": sql,
                    "params": jsonable_params(params)}
        truncated = len(rows) > limit
        rows = [list(r) for r in rows[:limit]]
        # 代碼欄位附上代碼名稱
        for d in reversed(dims):
            if d.codeset and d.id in cols:
                i = cols.index(d.id)
                lab = {v.code: v.label for v in self._obj(d.codeset).values}
                cols.insert(i + 1, f"{d.id}_label")
                for r in rows:
                    r.insert(i + 1, lab.get(r[i]) if r[i] is not None else None)
        if cmp_p:
            applied.append("growth＝(value − compare_value) ÷ compare_value（小數；要百分比請 ×100）")
        if mi2:
            applied.append(f"value＝{mi.full} ÷ {mi2.full}（同維度、同期間）")

        rule_ids: list[str] = []
        for full in [mi.full] + ([mi2.full] if mi2 else []) + [d.field for d in dims + [x for x, _, _ in flt] if d.field]:
            for r in self.store.rules_for(full):
                if r not in rule_ids:
                    rule_ids.append(r)
        out = {
            "path": "compute",
            "metric": mi.full, "name": mi.obj.name, "aggregate": mi.obj.aggregate,
            "definition": (mi.obj.definition or "").strip().splitlines()[0] if mi.obj.definition else "",
            "period": cur.to_json() if cur else None,
            "columns": cols, "rows": [[jsonable(v) for v in r] for r in rows], "row_count": len(rows),
            "truncated": truncated,
            "sql": sql, "params": jsonable_params(params),
            "dimensions": [d.to_json() for d in dims],
            "rules": [f"{self._obj(r).name}（{r}）：{self._obj(r).statement}" for r in rule_ids],
            "applied": applied,
        }
        if cmp_p:
            out["compare_period"] = cmp_p.to_json()
        if mi2:
            out["ratio_to"] = {"metric": mi2.full, "name": mi2.obj.name,
                               "definition": (mi2.obj.definition or "").strip().splitlines()[0]}
        if filters:
            out["filters"] = [{"dimension": d.id, "op": op, "value": params.get(f"f{i}")}
                              for i, (d, op, _) in enumerate(flt)]
        return out


def jsonable_params(params: dict) -> dict:
    from .server import jsonable
    return {k: ([jsonable(x) for x in v] if isinstance(v, list) else jsonable(v)) for k, v in params.items()}

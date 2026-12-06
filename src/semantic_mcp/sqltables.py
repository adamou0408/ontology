"""SQL 用到哪些表、規則片段（T-071：從 server.py 移出，分析工作行程只載入這個輕量模組，不載入 server／compute／pandas）。

cte_key、_real_table：T-031／T-032；_sql_table_hits、_norm_contains：Tools.tables_in_sql／rule_warnings 的分析部分，
在分析工作行程裡跑（analysis.TASKS）。"""
from __future__ import annotations

from .sources import parse_dialect
from .store import norm_sql


def cte_key(ident, dialect: str | None):
    """CTE 名稱／表名的比對鍵（T-032 T31V-3）。ident 是 sqlglot 的 Identifier（或 CTE、Table）。
    postgresql：沒加引號的轉小寫，加引號的照原樣（分大小寫）；mssql、sqlite：不分大小寫；
    mysql：照原樣（CTE 名稱大小寫規則依伺服器設定，比不出來就當真表）；方言不明：PostgreSQL 規則與原樣都要相同。"""
    from sqlglot import exp

    from .store import canonical_dialect
    if isinstance(ident, exp.CTE):
        ident = ident.args.get("alias")
    if isinstance(ident, (exp.TableAlias, exp.Table)):
        ident = ident.this
    name = ident.name if ident is not None else ""
    quoted = bool(isinstance(ident, exp.Identifier) and ident.quoted)
    d = canonical_dialect(dialect)
    pg = name if quoted else name.lower()
    if d == "postgresql":
        return pg
    if d in ("mssql", "sqlite"):
        return name.lower()
    if d == "mysql":
        return name
    return pg, name


def _real_table(t, ctes: set, dialect: str | None, cache: dict | None = None) -> bool:
    """FROM／JOIN 的這個表是真正的表，不是 CTE（T-031 T30V-1）。
    帶 schema／資料庫前綴的一律算真表（CTE 名稱不能加前綴）。沒有前綴、又和某個 CTE 同名時，看它所在位置看得到哪些 CTE：
    非遞迴 WITH 裡，CTE 內文只看得到排在它前面的 CTE（PostgreSQL、SQLite、MySQL），同名或排在後面的就是真表；
    WITH RECURSIVE（以及 SQL Server：CTE 引用自己就是遞迴）裡看得到自己。
    名稱比對用 cte_key（T-032 T31V-3：PostgreSQL 的引號識別字分大小寫）。
    cache：同一棵語法樹共用的 dict，每個 WITH 的名稱與位置只算一次（T58V-4：不然是 O(CTE 數²)）。"""
    from sqlglot import exp

    from .store import canonical_dialect
    cache = {} if cache is None else cache

    def with_info(w):
        """(名稱 → 第一次出現的位置, id(CTE) → 位置)"""
        info = cache.get(id(w))
        if info is None:
            first: dict = {}
            for i, c in enumerate(w.expressions):
                first.setdefault(cte_key(c, dialect), i)
            info = cache[id(w)] = (first, {id(c): i for i, c in enumerate(w.expressions)}, w)
        return info
    name = cte_key(t, dialect)
    if t.args.get("db") or t.args.get("catalog") or name not in ctes:
        return True
    always_rec = canonical_dialect(dialect) == "mssql"
    child, node = t, t.parent
    while node is not None:
        if isinstance(node, exp.CTE) and isinstance(node.parent, exp.With):
            w = node.parent
            first, pos, _ = with_info(w)
            if name in first:
                idx = pos[id(node)]
                return not (first[name] <= idx if (w.args.get("recursive") or always_rec) else first[name] < idx)
            child, node = w, w.parent
            continue
        w = node.args.get("with_") or node.args.get("with")
        if isinstance(w, exp.With) and child is not w and name in with_info(w)[0]:
            return False
        child, node = node, node.parent
    return True

def _sql_table_hits(sql: str, dialect: str | None, phys: list[str]) -> list[str]:
    """Tools.tables_in_sql 的分析部分（在分析工作行程裡跑，T-071）：phys（實體表名，小寫）裡哪些出現在 FROM／JOIN。"""
    import sqlglot
    from sqlglot import exp

    from .sources import _PARAM
    from .store import Store, sql_comments_ambiguous
    names: set[str] = set()
    fallback = sql_comments_ambiguous(sql, dialect)
    try:
        trees = sqlglot.parse(_PARAM.sub("NULL", sql), read=parse_dialect(dialect))
    except Exception:  # noqa: BLE001  解析不了：改在原文比對表名（執行時 guard 也會擋）
        trees, fallback = [], True
    for tree in trees:
        if tree is None:
            continue
        ctes = {cte_key(c, dialect) for c in tree.find_all(exp.CTE)}
        cache: dict = {}
        names |= {t.name.lower() for t in tree.find_all(exp.Table) if t.name and _real_table(t, ctes, dialect, cache)}
    out = {p for p in phys if p in names}
    if fallback:
        out |= Store._sql_tables(None, sql, dialect, set(phys))
    return sorted(out)


def _norm_contains(sql: str, dialect: str | None, frags: list[str]) -> list[str]:
    """rule_warnings 的比對（在分析工作行程裡跑，T-071）：frags 裡正規化後出現在 SQL 裡的。"""
    s = norm_sql(sql, dialect)
    return [f for f in frags if norm_sql(f, dialect) in s]

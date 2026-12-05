"""敏感欄位遮罩（T-010 R-03，D-034；T-015 補強整列參照與別名欄位清單）。

規則：輸出欄位的運算式裡直接用到敏感欄位（直接選取、CAST、運算、CASE、MIN／MAX、string_agg、視窗函式…）就遮罩成 ***；
只在 SUM／AVG／COUNT／STDDEV／VARIANCE（非視窗）裡用到的不遮罩（彙總數字允許）。
經過 CTE、子查詢、UNION 改名的欄位會追到底（名稱層級：改名後的別名也當成敏感）。SELECT * 依結果欄名比對。

T-015（驗收 I-1、I-2）另外當成「沾到敏感欄位」、一律遮罩（不確定就遮，安全的一側）：
- 整列參照：把表名、別名、CTE 名當欄位用（`SELECT c FROM coptd c`、`row_to_json(c)`、`json_agg(c)`、
  `to_jsonb(c) -> 'x'`），以及出現在運算式裡的 `c.*`、`*`（`to_jsonb(c.*)`、`ROW(c.*)`）。COUNT(*) 不算
- 實體表的別名欄位清單（`coptd AS c(a, b, …)`）：這裡不知道實體欄位順序，清單裡的名字全部當成敏感
- VALUES、unnest、表函式、LATERAL 等來源：參數或內容沾到敏感欄位，就把它的別名和別名欄位都當成敏感

這是應用層的縱深防禦，擋不住所有繞法（例如 WHERE 條件逐步試值、以唯一鍵 GROUP BY 再 SUM）；
真正的防線是資料庫：各部門角色對敏感欄位 REVOKE SELECT（docs/deploy.md）。
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp

from .sources import _PARAM, parse_dialect

_SAFE_AGGS = tuple(getattr(exp, n) for n in ("Sum", "Avg", "Count", "Stddev", "StddevPop", "StddevSamp",
                                             "Variance", "VariancePop") if hasattr(exp, n))
_SETOP = getattr(exp, "SetOperation", exp.Union)


def _leaks(node, names: set[str], rels: set[str] = frozenset(), safe: bool = True) -> bool:
    """運算式是否讓敏感欄位的值原樣（或可還原地）出現在結果裡。rels：查詢裡的表名、別名、CTE 名（整列參照）。"""
    if isinstance(node, exp.Window):
        return _leaks(node.this, names, rels, safe=False) if node.this is not None else False
    if safe and isinstance(node, _SAFE_AGGS):
        return False
    if isinstance(node, exp.Column):
        if isinstance(node.this, exp.Star):           # 運算式裡的 c.*（整列）
            return True
        name = node.name.lower()
        if name in names:
            return True
        if not node.table and name in rels:            # 表名／別名當欄位用 = 整列
            return True
    if isinstance(node, exp.Star):                     # 運算式裡的 *（COUNT(*) 在上面已放行）
        return True
    if isinstance(node, exp.Dot) and isinstance(node.expression, exp.Identifier) \
            and node.expression.name.lower() in names:
        return True
    return any(_leaks(c, names, rels, safe) for c in node.iter_expressions())


def _branches(node) -> list:
    """UNION／INTERSECT／EXCEPT 的各段 SELECT（由左到右）；一般 SELECT 就是自己。"""
    if isinstance(node, exp.Subquery):
        return _branches(node.this)
    if isinstance(node, _SETOP):
        return _branches(node.left) + _branches(node.right)
    return [node] if isinstance(node, exp.Select) else []


def _is_star(p) -> bool:
    return isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star))


def _relations(tree) -> set[str]:
    """查詢裡所有表名、別名、CTE 名（小寫）。"""
    out = set()
    for t in tree.find_all(exp.Table):
        if t.name:
            out.add(t.name.lower())
    for ta in tree.find_all(exp.TableAlias):
        if ta.name:
            out.add(ta.name.lower())
    return out


def masked_columns(sql: str, dialect: str | None, sensitive: set[str], result_cols: list[str]) -> list[int]:
    """結果裡要遮罩的欄位位置。sensitive 是敏感欄位的實體欄名（小寫）。解析不了就全部遮罩（安全的一側）。"""
    if not sensitive or not result_cols:
        return []
    try:
        tree = sqlglot.parse_one(_PARAM.sub("NULL", sql), read=parse_dialect(dialect))
    except Exception:  # noqa: BLE001
        return list(range(len(result_cols)))
    if tree is None:
        return list(range(len(result_cols)))
    names = {n.lower() for n in sensitive}
    rels = _relations(tree)

    def leaks(node) -> bool:
        return _leaks(node, names, rels)

    def add(new) -> bool:
        new = {a for a in new if a} - names
        names.update(new)
        return bool(new)

    def add_positional(bs, targets) -> bool:
        return add(a for i, a in enumerate(targets)
                   if any(i < len(b.expressions) and leaks(b.expressions[i]) for b in bs))

    changed = True
    while changed:   # 別名、欄位清單、UNION 同位置欄位：沾到敏感欄位的名稱都加入，直到不再增加
        changed = False
        for sel in tree.find_all(exp.Select):
            changed |= add(p.alias_or_name.lower() for p in sel.expressions if not _is_star(p) and leaks(p))
        for node in list(tree.find_all(_SETOP)):
            bs = _branches(node)
            if bs:
                changed |= add_positional(bs, [p.alias_or_name.lower() for p in bs[0].expressions])
        for ta in tree.find_all(exp.TableAlias):
            cols = [c.name.lower() for c in ta.args.get("columns") or []]
            parent = ta.parent
            if isinstance(parent, exp.Lateral) and isinstance(parent.this, exp.Subquery):
                parent = parent.this
            if isinstance(parent, (exp.Subquery, exp.CTE)) and _branches(parent.this):
                if cols:
                    changed |= add_positional(_branches(parent.this), cols)
                continue
            if isinstance(parent, exp.Table) and isinstance(parent.this, exp.Identifier):
                # 實體表（或 CTE）改名：不知道實體欄位順序，清單裡的名字都當成敏感
                changed |= add(cols)
                continue
            # VALUES、unnest、表函式、LATERAL 函式…：內容沾到敏感欄位就把別名和別名欄位都當成敏感
            body = [c for c in parent.iter_expressions() if c is not ta] if parent is not None else []
            if any(leaks(c) for c in body):
                changed |= add([ta.name.lower(), *cols])
    outer = _branches(tree)
    if not outer:
        return list(range(len(result_cols)))
    n = len(result_cols)
    out: set[int] = {i for i, c in enumerate(result_cols) if str(c).lower() in names}
    for b in outer:
        ps = b.expressions
        stars = [i for i, p in enumerate(ps) if _is_star(p)]
        if not stars:
            out |= {i for i, p in enumerate(ps) if leaks(p)}
            continue
        out |= {i for i, p in enumerate(ps[:stars[0]]) if leaks(p)}          # * 前面的欄位位置固定
        tail = ps[stars[-1] + 1:]                                               # * 後面的欄位從結尾數
        out |= {n - len(tail) + j for j, p in enumerate(tail) if leaks(p)}
    return sorted(i for i in out if 0 <= i < n)

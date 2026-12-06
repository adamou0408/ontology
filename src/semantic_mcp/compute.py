"""受控計算 compute（T-011；D-033、D-037）：AI 只選指標、期間、分組維度、篩選、排名，SQL 由伺服器組。

AI 不傳任何 SQL 片段。伺服器只用核可過的東西，以 sqlglot AST 組查詢（不拼字串）：
- 指標的 `sql`（明細，每筆貢獻一列）當成 CTE `m1`，外層彙總；
- 維度：鍵欄的語意型別 → 以該型別為主鍵（唯一鍵）的表 → 只沿多對一（n-1，或 1-n 的反向、1-1）關聯走；
  同一個維度有多條路徑時要用 `via` 指定，不猜；只走與指標同一個 Source 的表（T-017：不跨資料庫 JOIN），
  別的 Source 的欄位要求時回錯誤，請分兩次 compute；
- 期間：條件轉成時間欄的原生格式比較（不對欄位套函式），值一律參數綁定；
- 基準日：指標 sql 裡的 `:as_of` 綁定成今天（SEMANTIC_TODAY）；
- 比率：衍生指標＝分子指標 ÷ 分母指標（ratio_to），各自在分組粒度彙總後相除；不支援 aggregate: ratio；
- 存量型指標（additivity: snapshot）不跨期間加總：不依時間分組、不做期間比較；給 period 時取期末的存量（D-064）：
  :as_of 綁期末（期間最後一天，不超過今天）。時間欄是事件日（輸出欄由 time_field 的實體欄算出，而且 sql 用到
  :as_of）時，期末那天的存量就是整個結果，不再依時間欄篩列；否則時間欄當成快照日，只取期間內最後一個
  快照日（time_col = 期間內 MAX(time_col)），不會把多個月底相加；
- 實體快照表（指標宣告 snapshot_field：時間欄本身就是快照日，T-022）：給 period 時一律只取期間內最後一個快照日；
- 受控計算用 Source 的 compute_url_env（較高權限角色，D-065）；沒設就用一般連線。business 角色（不能用 query 的身分）
  對讀到機密／個資欄位的指標，不能依細粒度維度（欄位宣告 grain: row，或是表的主鍵；指標的鍵欄）分組或篩選，
  避免單列反推單價（D-065）；
- 跨期不可加的流量指標（additivity: per_period，粒度 period_grain，預設 month）：period 跨多個桶位時要依同粒度或更細的
  時間分組，否則拒絕；更粗的時間分組也拒絕（D-064）。

指標輸出欄的宣告（Metric.outputs）與退回慣例：
| 角色 | 有 outputs | 沒有 outputs（慣例） |
| 時間欄 | 型別與 time_field 的語意型別相同的欄 | `doc_date` 或與 time_field 同名的欄 |
| 鍵欄 | 型別能接到某表主鍵的欄 | 欄名等於某個語意型別 id 的欄 |
| 度量欄 | value_column | value_column（預設 `value`） |
| 加權 | aggregate=avg 且有 `weight` 欄時做加權平均 SUM(value×weight)÷SUM(weight) | 同左 |

方言差異（時間粒度、期間邊界、NULL 相等的寫法）在 sources.py；SQL 由 sqlglot 依方言輸出。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

import sqlglot
from sqlglot import exp

from . import analysis, citation
from .masking import (connection_peers, declared_tables, field_mask, mask_note, precise_dialect, precise_for,
                      sensitive_names)
from .derived import _NUM, FormulaError, Node
from .meta import norm_term
from .sources import (GRAINS, compute_url_for, dialect_of, null_safe_eq, parse_dialect, run, safe_error, time_bound,
                      time_bucket)

TIME_COLUMN = "doc_date"
WEIGHT_COLUMN = "weight"
MAX_HOPS = 3            # 從錨點表最多沿幾條關聯
MAX_ROWS = 10_000
OPS = {"=": exp.EQ, "!=": exp.NEQ, ">": exp.GT, ">=": exp.GTE, "<": exp.LT, "<=": exp.LTE, "in": None, "not_in": None}
ADDITIVE = ("sum", "count", "count_distinct")
MASK = "***"
COUNT_PREFIX = "__rows_"                          # 最小分組人數用的明細列數欄（D-070；不回傳）
SMALL_N, SMALL_RN = "__small_n", "__small_rn"     # top 時被略過的小組數與佔位列（D-075；不回傳）
GROUP_VALUE_COLUMNS = {"value", "numerator", "denominator", "compare_value", "diff", "growth"}
MASKED_SENSITIVITY = {"confidential", "pii"}    # 與 server.MASKED_SENSITIVITY 相同（D-034）
GRAIN_NAMES = {"day": "日", "month": "月", "quarter": "季", "year": "年"}
RESULT_COLUMNS = {"value", "rank", "numerator", "denominator", "compare_value", "diff", "growth"}
PERIOD_FORMS = ("YYYY", "YYYYQn", "YYYYHn", "YYYYMM", "YYYY-MM", "YYYYMMDD", "YYYY-MM-DD",
                "{'from': …, 'to': …}（兩端都含）", "'起..迄'")


class ComputeError(ValueError):
    """輸入不合法或指標不符慣例；extra 會併進錯誤回應（例如可用維度）。"""

    def __init__(self, message: str, **extra):
        super().__init__(message)
        self.extra = extra


# ------------------------------------------------------------ AST 小工具

def _id(name: str) -> exp.Identifier:
    return exp.to_identifier(name, quoted=True)


def _col(name: str, table: str | None = None) -> exp.Column:
    return exp.Column(this=_id(name), table=exp.to_identifier(table) if table else None)


def _param(name: str) -> exp.Expression:
    return exp.Var(this=f":{name}")      # 綁定參數，交給 sources.run（SQLAlchemy text）綁值


def _tbl(name: str, alias: str, quoted: bool = True) -> exp.Table:
    return exp.Table(this=exp.to_identifier(name, quoted=quoted), alias=exp.TableAlias(this=exp.to_identifier(alias)))


def _num(n) -> exp.Literal:
    return exp.Literal.number(n)


def _div(a: exp.Expression, b: exp.Expression) -> exp.Expression:
    """a × 1.0 ÷ NULLIF(b, 0)：小數除法，分母為 0 時得 NULL。"""
    return exp.Div(this=exp.Mul(this=a, expression=_num("1.0")), expression=exp.Nullif(this=b, expression=_num(0)),
                   typed=True)


def _coalesce0(e: exp.Expression) -> exp.Expression:
    return exp.Coalesce(this=e, expressions=[_num(0)])


def _and(conds: list[exp.Expression]) -> exp.Expression:
    out = conds[0]
    for c in conds[1:]:
        out = exp.And(this=out, expression=c)
    return out


# ------------------------------------------------------------ 存量型時間欄的來源（T-043、T-048）

SNAPSHOT_MODES = {"as_of": "end", "event": "event", "last": "last"}   # Metric.snapshot_mode → 內部算法名稱
SNAPSHOT_MODE_MEANINGS = {
    "as_of": "時間欄是事件日，sql 用 :as_of 篩出期末那天仍有效的對象（期末存量）",
    "event": "時間欄是事件日，依 period 篩事件日、取目前的狀態（不是期末那天的存量）",
    "last": "時間欄是快照日（日曆、月底、快照表），只取期間內最後一個快照日，不把多個快照相加",
}
UNCERTAIN = "推斷不確定"


SNAPSHOT_QUESTION = ("這張表一列代表一個事件（例如一筆交易、一次登記，發生後不再變），還是某天的狀態"
                     "（例如每天或每月底記一次的餘額、名單）？是事件的話，sql 有沒有用 :as_of 篩出期末那天仍有效的對象"
                     "（有＝as_of，沒有＝event）；是某天的狀態＝last")


def no_suggestion_text(why: str = "") -> str:
    """沒宣告 snapshot_mode 時的說明（compute 與 governance 共用）。D-122：不給任何單一建議、不顯示推斷值，
    只列三種模式的意思與判斷問題，由人回答後宣告。why 只放「推斷不了／宣告本身有問題」的原因（例如 snapshot_field 指錯欄）。"""
    out = ("系統不從 sql 推斷、也不給單一建議（D-122：從 sql 結構推取期末方式已多次被找到會算錯的寫法），請回答："
           + SNAPSHOT_QUESTION + "。三種模式：" + "；".join(f"{k}＝{v}" for k, v in SNAPSHOT_MODE_MEANINGS.items())
           + "。不確定時可以分別宣告後 compute，比對期末數字與手算是否相符")
    return out + (f"（另外：{why}）" if why else "")


def _cross_text(full: str, declared: str, d: dict) -> str:
    """宣告與推斷不同時的交叉警告（D-122）：只在推斷確定（白名單，D-117）時比對；推斷不出來、不確定都不警告。
    不顯示推斷值、不寫「建議改成 X」，只請人再確認。d 是內部推斷（_snapshot_inference），不是回應給人的建議。"""
    name = d.get("inferred")
    if not name or name == declared or d.get("uncertain"):
        return ""
    return (f"存量算法交叉檢查：{full} 宣告 snapshot_mode: {declared}，與依 sql 結構的推斷不一致；"
            f"數字以宣告為準，請再確認：{SNAPSHOT_QUESTION}")


_DEFAULT_SCHEMAS = {"public", "main", "dbo"}


def _shape_notes(tree: exp.Expression, tkey: str, physical: str) -> list[str]:
    """整段 sql 層級的已知不可靠結構（T48V-2 同名 CTE 遮蔽實體表、T48V-5 別的 schema 的同名表）。"""
    out = []
    for w in tree.find_all(exp.With):
        if w.args.get("recursive"):
            continue
        for c in w.expressions:
            name = physical_key(c.alias_or_name or "")
            if name and any(physical_key(t.name) == name for t in c.this.find_all(exp.Table)
                            if isinstance(t.this, exp.Identifier)):
                out.append(f"CTE {name} 與它本體裡讀的實體表同名（同名 CTE 遮蔽實體表，各資料庫解析方式不同）")
    parts = [x.strip('"[]`').lower() for x in (physical or "").split(".")]
    own = parts[-2] if len(parts) > 1 else ""
    schemas = {(t.db or "").strip('"[]`').lower() for t in tree.find_all(exp.Table)
               if isinstance(t.this, exp.Identifier) and physical_key(t.name) == tkey}
    named = schemas - {""}
    other = {x for x in named if x != own} if own else named - _DEFAULT_SCHEMAS
    if other or len(named) > 1:
        out.append(f"sql 讀了不同 schema 的同名表 {tkey}（{'、'.join(sorted(x or '（未寫 schema）' for x in schemas))}），"
                   "不一定是 time_field 的那張表")
    return out


def _cte_for(table: exp.Table) -> tuple[exp.Expression, list[str]] | None:
    """表名參照對到的 CTE：由參照處往外找最近一層定義了這個名稱的 WITH（子查詢裡的同名 CTE 不蓋掉外層，T43V-3）。
    回傳（查詢, 欄名清單；WITH m(d) AS … 的 (d)，沒寫是空的）；不是 CTE（實體表）回傳 None。"""
    if table.args.get("db"):
        return None
    name = table.name.lower()
    n = table.parent
    while n is not None:
        w = n.args.get("with") or n.args.get("with_")
        if isinstance(w, exp.With):
            for c in w.expressions:
                if (c.alias_or_name or "").lower() == name:
                    alias = c.args.get("alias")
                    return c.this, [x.name.lower() for x in (alias.columns if alias is not None else [])]
        n = n.parent
    return None


def _merge(results: list[bool | None]) -> bool | None:
    """任一來源確定由 time_field 的實體欄算出 → True；全部確定不是實體欄 → False；其他（有追不到的）→ None。"""
    if any(r is True for r in results):
        return True
    return False if results and all(r is False for r in results) else None


_UNKNOWN = object()   # 產生資料的來源（generate_series 等函式表、VALUES）：它的欄不是實體欄


@dataclass(frozen=True)
class _Phys:
    """FROM／JOIN 裡的實體表（physical_key 正規化的表名）。"""
    key: str


@dataclass(frozen=True)
class _Target:
    """推斷的目標：time_field 的實體表（physical_key）與欄（小寫）；snaps＝語意包宣告的實體快照表的快照日欄
    （同一個 Source 的表、複合主鍵裡的欄，T-022 的推論）{(physical_key, 欄)}。"""
    key: str
    col: str
    snaps: frozenset = frozenset()
    union: bool = False   # 頂層是 UNION（平行事件表的同名欄規則只在這裡可靠）
    # 推斷途中碰到「已知不可靠」的結構（T48V-1～6）：只收集、不改推斷結果；建議據此標「不確定」（T-056）
    notes: list = field(default_factory=list, compare=False, hash=False)
    # 時間欄追到的源頭種類（T-059 白名單用）：tf＝time_field 的實體欄、gen＝常數／函式表／VALUES、
    # snap＝依複合主鍵推成快照日的欄、other＝別的實體表或別的實體欄、unknown＝追不到
    leaves: set = field(default_factory=set, compare=False, hash=False)


def _sources(sel: exp.Select) -> dict[str, object]:
    """SELECT 的 FROM／JOIN 來源：別名（小寫）→ 實體表 _Phys／（衍生查詢, 欄名清單）／_UNKNOWN（函式表、VALUES）。"""
    out: dict[str, object] = {}
    frm = sel.args.get("from") or sel.args.get("from_")
    items = ([frm.this] if frm is not None else []) + [j.this for j in sel.args.get("joins") or []]
    for it in items:
        sub = it.this if isinstance(it, exp.Lateral) and isinstance(it.this, (exp.Subquery, exp.Query)) else it
        if isinstance(sub, exp.Subquery) or sub is not it:
            alias = it.args.get("alias")
            cols = [x.name.lower() for x in (alias.columns if alias is not None else [])]
            out[(it.alias_or_name or "").lower()] = (sub.this if isinstance(sub, exp.Subquery) else sub, cols)
        elif isinstance(it, exp.Table) and isinstance(it.this, exp.Identifier):
            out[(it.alias_or_name or it.name).lower()] = _cte_for(it) or _Phys(physical_key(it.name))
        else:
            out[(getattr(it, "alias_or_name", "") or "").lower()] = _UNKNOWN
    return out


def _derived_from(q: exp.Expression, name: str, tf: _Target, seen: frozenset = frozenset(),
                  cols: list[str] | None = None) -> bool | None:
    """查詢 q 的輸出欄 name 是否由 time_field 的實體欄 tf＝(physical_key 表名, 欄名) 算出：True／False／None（追不到）。
    頂層 UNION 的每個分支依位置追；欄位經子查詢、CTE（含 WITH m(d) 欄名清單、遞迴 CTE）、改名（AS）都往回追到實體表。
    實體表的欄要「表＋欄」都對到 time_field 才算 True；宣告過的實體快照表的快照日欄（複合主鍵裡的欄）、常數、函式表、
    VALUES 產生的值才確定不是事件日（False）；其他實體欄（另一個事件日、同名的日曆表欄）是 None（T-048 T43V-1、T43V-2）。"""
    if len(seen) > 16:
        return None
    while isinstance(q, exp.Subquery):
        q = q.this
    key = name.lower()
    if cols:
        if key not in cols:
            return None
        return _at(q, cols.index(key), tf, seen)
    first = q
    while isinstance(first, exp.SetOperation):
        first = first.left
        while isinstance(first, exp.Subquery):
            first = first.this
    if not isinstance(first, exp.Select):
        return None
    names = [(e.alias_or_name or "").lower() for e in first.expressions]
    if key in names:
        return _at(q, names.index(key), tf, seen)
    if isinstance(q, exp.Select) and any(isinstance(e, exp.Star) or (isinstance(e, exp.Column) and isinstance(e.this, exp.Star))
                                         for e in q.expressions):
        return _column_from(exp.column(name), q, tf, seen)   # SELECT *：照欄名到來源去找
    return None


def _at(q: exp.Expression, idx: int, tf: _Target, seen: frozenset) -> bool | None:
    """查詢 q 第 idx 個輸出欄的來源；UNION 各分支都要同一個結論，否則追不到（None）。"""
    branches, stack = [], [q]
    while stack:
        n = stack.pop()
        while isinstance(n, exp.Subquery):
            n = n.this
        if isinstance(n, exp.SetOperation):
            stack += [n.right, n.left]
        else:
            branches.append(n)
    out = []
    for br in branches:
        if not isinstance(br, exp.Select) or idx >= len(br.expressions):
            return None
        e = br.expressions[idx]
        if isinstance(e, exp.Star) or (isinstance(e, exp.Column) and isinstance(e.this, exp.Star)):
            return None
        out.append(_expr_from(e, br, tf, seen))
    return out[0] if out and len(set(out)) == 1 else None


def _expr_from(e: exp.Expression, sel: exp.Select, tf: _Target, seen: frozenset) -> bool | None:
    cols = [c for c in e.find_all(exp.Column) if not isinstance(c.this, exp.Star)]
    if not cols:
        tf.leaves.add("gen")
        return False          # 常數、函式產生的日期（generate_series 等）：不是實體欄
    res = [_column_from(c, sel, tf, seen) for c in cols]
    if True in res and any(r is not True for r in res):   # T48V-4：事件日與非事件日混在同一個運算式
        tf.notes.append("時間欄是混合運算式（同時取自事件日與別的來源，例如 COALESCE、MAX、CASE）")
    return _merge(res)


def _column_from(c: exp.Column, sel: exp.Select, tf: _Target, seen: frozenset) -> bool | None:
    srcs = _sources(sel)
    name = c.name.lower()
    if c.table:
        t = c.table.lower()
        if t not in srcs:
            tf.leaves.add("unknown")
            return None             # 外層查詢的欄位（相關子查詢）等：來源追不到
        targets = [srcs[t]]
    elif not srcs:
        tf.leaves.add("unknown")
        return None
    elif len(srcs) == 1:
        targets = list(srcs.values())
    else:
        # 多個來源、欄位沒寫別名：衍生來源有這欄就追它，否則是某個實體表的欄（是哪個表看不出來）
        derived = [v for v in srcs.values() if isinstance(v, tuple)]
        hits = [v for v in derived if name in (v[1] or [x.lower() for x in v[0].named_selects])]
        if hits:
            targets = hits
        elif any(v is _UNKNOWN for v in srcs.values()) or len(derived) == len(srcs):
            tf.leaves.add("unknown")
            return None
        else:
            phys = {v.key for v in srcs.values() if isinstance(v, _Phys)}
            targets = [_Phys(phys.pop())] if len(phys) == 1 else [None]
    out: list[bool | None] = []
    for v in targets:
        if v is None:
            out.append(None)         # 多個實體表、欄位沒寫別名：看不出是哪張表的欄
        elif isinstance(v, _Phys):
            # 表＋欄都是 time_field 的 → 事件日。欄名不同（另一個日期欄，T43V-1）→ 追不到，請宣告。
            # 別的實體表的同名欄：time_field 的表也在同一層 FROM／JOIN 裡（例如日曆表 JOIN 事實表，T43V-2）→ 那張表是
            # 驅動的日曆、不是事件 → 追不到；同一層沒有讀 time_field 的表（UNION 各支是平行的事件表）→ 事件日
            # 宣告過的實體快照表（複合主鍵含這個日期欄，例如 keys: [snap, cust]）的快照日欄 → 確定是快照日
            if v.key == tf.key and name == tf.col:
                if sum(1 for x in srcs.values() if isinstance(x, _Phys) and x.key == tf.key) > 1:   # T48V-6
                    tf.notes.append("time_field 的表在同一層自我 JOIN（其中一份可能是當快照日用）")
                tf.leaves.add("tf")
                out.append(True)
            elif (v.key, name) in tf.snaps:
                tf.notes.append(f"snaps:{v.key}.{name}")   # 依複合主鍵推成快照日（T48V-3：事件表也可能這樣設主鍵）
                tf.leaves.add("snap")
                out.append(False)
            elif name != tf.col:
                tf.leaves.add("other")
                out.append(None)
            else:
                tf.leaves.add("other")
                hit = None if _reads_table(sel, tf.key) else True
                if hit and (seen or not tf.union):   # T48V-1、T48V-5：別的實體表的同名欄（日曆表、快照表）
                    tf.notes.append(f"時間欄取自別的實體表 {v.key} 的同名欄 {name}"
                                    + ("（經過 CTE／子查詢／LATERAL）" if seen else "") +
                                    "，可能是日曆表或快照表，不一定是事件日")
                out.append(hit)
        elif v is _UNKNOWN:
            tf.leaves.add("gen")
            out.append(False)        # 函式表、VALUES 產生的值（例如 generate_series 的月底）
        else:
            q, qcols = v
            if id(q) in seen:
                out.append(False)    # 遞迴 CTE 引用自己：不帶來新的來源
            else:
                out.append(_derived_from(q, c.name, tf, seen | {id(q)}, qcols))
    if None in out:
        tf.leaves.add("unknown")
    return _merge(out)


def _reads_table(sel: exp.Select, key: str) -> bool:
    """SELECT 這一層的 FROM／JOIN（含其中的子查詢、CTE 定義）有沒有讀實體表 key（physical_key）。"""
    frm = sel.args.get("from") or sel.args.get("from_")
    items = ([frm.this] if frm is not None else []) + [j.this for j in sel.args.get("joins") or []]
    for it in items:
        for t in it.find_all(exp.Table):
            if not isinstance(t.this, exp.Identifier):
                continue
            cte = _cte_for(t)
            if cte is None and physical_key(t.name) == key:
                return True
            if cte is not None and any(physical_key(x.name) == key and _cte_for(x) is None
                                       for x in cte[0].find_all(exp.Table) if isinstance(x.this, exp.Identifier)):
                return True
    return False


def _uses_param(tree: exp.Expression, name: str) -> bool:
    """語法樹裡有沒有綁定參數 :name（字串常數、註解、:name_x 都不算；T43V-4）。"""
    return any((isinstance(n, exp.Var) and n.name == f":{name}") or (isinstance(n, exp.Placeholder) and n.name == name)
               for n in tree.walk())


# ------------------------------------------------------------ 期間

OPEN_START, OPEN_END = date(1, 1, 1), date(9999, 12, 31)   # 開放期間（'2026-11..'、'..2026-11'）的哨兵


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
    start = _point(lo)[0] if lo else OPEN_START
    end = _point(hi)[1] if hi else OPEN_END
    if end <= start:
        raise ComputeError(f"期間的迄 {hi} 早於起 {lo}")
    return Period(start, end, f"{lo or ''}..{hi or ''}")


def buckets(p: Period, grain: str) -> list[str]:
    """期間內每個時間桶位（寫法與 sources.time_bucket 相同）。"""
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


# ------------------------------------------------------------ 指標與維度

@dataclass
class Dim:
    id: str
    kind: str                         # time / field / column
    column: str = ""                  # field：最後一張表的實體欄（沒有 hop 時是指標輸出欄）；column：輸出欄
    field: str | None = None          # 欄位全名
    hops: tuple = ()                  # ((表全名, ((來源欄, 目標欄), ...)), ...)
    grain: str = ""
    path: str = ""
    via: tuple = ()                   # 路徑經過的鍵欄、關聯、表 id（給 via 比對）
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
    url: str
    dialect: str
    columns: list[str]
    keys: dict[str, str]              # 鍵欄 → 語意型別全名
    time_col: str | None
    time_fmt: str
    time_base: str
    declared: bool                    # True＝有 outputs 宣告；False＝退回慣例
    source: str = ""                  # Source 全名
    leaky: set | None = None          # 值源自機密／個資欄位的輸出欄（延後計算）
    problems: list[str] = field(default_factory=list)


class Computer:
    def __init__(self, store, package: str, today: str | None = None, restricted: bool | None = None):
        self.store = store
        self.package = package
        self.today = date.fromisoformat(today) if today else date.today()
        self._dims: dict[str, dict[str, list[Dim]]] = {}
        if restricted is None:     # 沒指定：看目前請求的身分（HTTP；auth.ToolHook 設定）
            from .auth import fine_grain_restricted
            restricted = fine_grain_restricted()
        self.restricted = restricted   # True＝business 等不能用 query 的身分（D-065）
        self._snap_cross: dict[str, str] = {}   # 存量算法：宣告與推斷不同時的警告（T-053）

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

    def _table_source(self, t: str) -> str | None:
        return self._res(self._obj(t).source, t)

    def _is_type(self, full: str | None) -> bool:
        return bool(full) and self._obj(full).kind == "semantic_type"

    def lookup(self, ref: str) -> str:
        """指標 id、全名或名稱 → 全名（受可見範圍限制）；找不到丟 ComputeError 並列出可用指標。"""
        if not isinstance(ref, str) or not ref.strip():
            raise ComputeError(f"指標要是字串（指標 id、全名或名稱），收到 {ref!r}")
        full = self._res(ref)          # 全名也受可見範圍限制（imports），不退回到全部物件（V-03）
        if not full:
            for t in self.store.find(ref, self.package):
                if t in self.store.objects and self._obj(t).kind == "metric":
                    full = t
                    break
        if not full or self._obj(full).kind != "metric":
            names = sorted(f"{f}（{o.name}）" for f, o in self._approved("metric"))
            raise ComputeError(f"沒有這個指標：{ref}", available_metrics=names)
        return full

    def metric(self, ref: str, drafts: bool = False) -> MetricInfo:
        """drafts=True：不擋草稿指標與草稿 Source（只給 snapshot_mode 建議用，不連線、不計算；T-053）。"""
        full = self.lookup(ref)
        obj = self._obj(full)
        if getattr(obj, "derived", None) is not None:
            raise ComputeError(f"指標 {full} 是衍生指標（由其他指標依公式算出），這裡不能用；"
                               "請直接 compute(metric=它)，或改用它的項指標")
        if obj.status != "approved" and not drafts:
            raise ComputeError(f"指標 {full} 還沒核可（{obj.status}），compute 只用核可過的指標")
        if obj.aggregate == "ratio":
            raise ComputeError(f"指標 {full} 是 aggregate: ratio，compute 不支援（D-037 改為衍生比率）；"
                               "請用 compute(metric=分子指標, ratio_to=分母指標)")
        if not obj.sql.strip():
            raise ComputeError(f"指標 {full} 沒有 sql")
        src = self._res(obj.source, full)
        if not src or self._obj(src).kind != "source":
            raise ComputeError(f"指標 {full} 的 source {obj.source} 找不到")
        if self._obj(src).status != "approved" and not drafts:    # 與 query 相同：草稿 Source 不連線（V-02）
            raise ComputeError(f"指標 {full} 的 Source {src} 狀態是 {self._obj(src).status}，還沒核可，"
                               "compute 不連線；請先 approve 這個 Source")
        try:   # 正式環境沒設連線、連不上、帳號權限太大：回 ComputeError，不丟例外（T-019 VC-4）
            url = compute_url_for(self._obj(src), self.store.root.parent)   # 受控計算的角色（D-065）
            dialect = dialect_of(url)
        except Exception as e:  # noqa: BLE001
            if not drafts or not self._obj(src).dialect:
                if isinstance(e, RuntimeError):
                    raise ComputeError(f"指標 {full} 的 Source {src} 不能連線：{e}") from e
                raise ComputeError(f"指標 {full} 的 Source {src} 連不上：{safe_error(e)}") from e
            url, dialect = "", self._obj(src).dialect   # 只要建議（不連線）：有宣告方言就夠解析 sql
        selected = self._selects(full, obj.sql, self._obj(src).dialect or dialect)
        tf = self._res(obj.time_field, full) if obj.time_field else None
        if obj.snapshot_field:   # 實體快照表（T-022）：snapshot_field 就是時間欄
            sf = self._res(obj.snapshot_field, full)
            if obj.additivity != "snapshot":
                raise ComputeError(f"指標 {full} 宣告了 snapshot_field，additivity 要是 snapshot")
            if tf and sf != tf:
                raise ComputeError(f"指標 {full} 的 snapshot_field（{sf}）要與 time_field（{tf}）相同")
            tf = sf
        if obj.snapshot_mode and obj.additivity != "snapshot":
            raise ComputeError(f"指標 {full} 宣告了 snapshot_mode，additivity 要是 snapshot")
        tf_type = None
        fmt, base = "", "string"
        if tf:
            f = self._obj(tf)
            tf_type = self._res(f.semantic_type, tf) if f.semantic_type else None
            fmt = f.format or (self._obj(tf_type).format if tf_type else "")
            base = self._obj(tf_type).base if tf_type else ("string" if fmt else "date")
            if base == "date":
                fmt = ""
        declared = bool(obj.outputs)
        if declared:
            cols = [o.column for o in obj.outputs]
            missing = [c for c in cols if c not in selected]
            if missing:
                raise ComputeError(f"指標 {full} 的 outputs 宣告了 sql 沒有輸出的欄：{'、'.join(missing)}")
            typed = {o.column: self._res(o.type, full) for o in obj.outputs if o.type}
            time_col = next((c for c, t in typed.items() if tf_type and t == tf_type), None)
            if not time_col and tf and self._obj(tf).id in cols:
                time_col = self._obj(tf).id
            keys = {c: t for c, t in typed.items() if c != time_col and self._is_type(t)}
        else:
            cols = selected
            time_col = next((c for c in ((self._obj(tf).id, TIME_COLUMN) if tf else ()) if c in cols), None)
            keys = {c: t for c in cols if c != time_col and self._is_type(t := self._res(c, full))}
        mi = MetricInfo(full, obj, url, dialect, cols, keys, time_col, fmt, base, declared, src)
        if not tf:
            mi.problems.append(f"指標 {full} 沒有 time_field，不能依期間過濾或依時間分組")
        elif not time_col:
            mi.problems.append(f"指標 {full} 的 sql 沒有時間欄（outputs 宣告型別與 time_field 相同的欄，"
                               f"或輸出欄叫 {TIME_COLUMN}／{self._obj(tf).id}），不能依期間過濾或依時間分組")
        if obj.aggregate != "count" and obj.value_column not in cols:
            raise ComputeError(f"指標 {full} 的 sql 沒有度量欄 {obj.value_column}（value_column）")
        return mi

    def _selects(self, full: str, sql: str, dialect: str) -> list[str]:
        try:
            cols = list(self._parse(sql, dialect).named_selects)
        except Exception as e:  # noqa: BLE001
            raise ComputeError(f"指標 {full} 的 sql 無法解析輸出欄位：{str(e).splitlines()[0]}") from e
        if not cols or "*" in cols:
            raise ComputeError(f"指標 {full} 的 sql 要明確列出輸出欄位（不能用 *）")
        return cols

    @staticmethod
    def _parse(sql: str, dialect: str) -> exp.Expression:
        tree = analysis.parse_one(sql.strip().rstrip(";"), read=parse_dialect(dialect))   # 先在工作行程試解析（T-071）
        return tree.transform(lambda n: _param(n.name) if isinstance(n, exp.Placeholder) and n.name else n)

    def dimensions(self, mi: MetricInfo) -> dict[str, list[Dim]]:
        """這個指標可用的維度：時間粒度、輸出欄本身、經鍵欄與多對一關聯到得了的核可欄位（每條路徑一個候選）。"""
        if mi.full in self._dims:
            return self._dims[mi.full]
        dims: dict[str, list[Dim]] = {}
        if mi.time_col and mi.obj.additivity != "snapshot":
            for g in GRAINS:
                dims[g] = [Dim(g, "time", grain=g, path=f"{mi.time_col} 依 {g}")]
        roles = {mi.obj.value_column, WEIGHT_COLUMN, mi.time_col}
        for c in mi.columns:
            if c not in roles:
                dims.setdefault(c, []).append(Dim(c, "column", column=c, path=f"指標輸出欄 {c}", via=(c,)))
        fields_by_table: dict[str, list[tuple[str, object]]] = {}
        for ffull, f in self._approved("field"):
            t = self._res(f.table, ffull)
            # 只用與指標同一個 Source 的表：跨資料庫不能 JOIN（T-017）
            if t and self._table_source(t) == mi.source:
                fields_by_table.setdefault(t, []).append((ffull, f))
        rels = sorted(self._approved("relation"), key=lambda x: x[0])

        def add(ffull, f, column, hops, path, via, skip_col=None):
            if f.column == skip_col:
                return
            cs = self._res(f.codeset, ffull) if f.codeset else None
            dims.setdefault(f.id, []).append(Dim(f.id, "field", column=column, field=ffull, hops=hops, path=path,
                                                 via=via, codeset=cs))

        queue: list[tuple[str, tuple, str, tuple]] = []
        for c, st in mi.keys.items():
            for t, flist in sorted(fields_by_table.items()):
                tobj = self._obj(t)
                for ffull, f in flist:
                    if self._res(f.semantic_type, ffull) == st and list(tobj.keys) == [f.column]:
                        add(ffull, f, c, (), f"指標輸出欄 {c}（= {f.id}）", (c, tobj.id))
                        queue.append((t, ((t, ((c, f.column),)),), f"{c} → {tobj.id}", (c, tobj.id)))
        while queue:
            t, hops, path, via = queue.pop(0)
            anchor_col = hops[0][1][0][1] if len(hops) == 1 else None   # 錨點表的主鍵已經等於鍵欄，不重複列
            for ffull, f in sorted(fields_by_table.get(t, []), key=lambda x: x[0]):
                add(ffull, f, f.column, hops, f"{path}.{f.id}", via, skip_col=anchor_col)
            if len(hops) >= MAX_HOPS:
                continue
            seen = {h[0] for h in hops}
            for rfull, r in rels:
                # 只走多對一：from→to 要 n-1／1-1；反向（to→from）要 1-n／1-1
                for src, dst, ok in ((r.from_fields, r.to_fields, r.cardinality in ("n-1", "1-1")),
                                     (r.to_fields, r.from_fields, r.cardinality in ("1-n", "1-1"))):
                    if not ok or len(src) != len(dst) or not src:
                        continue
                    sf = [self._res(x, rfull) for x in src]
                    df = [self._res(x, rfull) for x in dst]
                    if None in sf or None in df or any(self._res(self._obj(x).table, x) != t for x in sf):
                        continue
                    t2s = {self._res(self._obj(x).table, x) for x in df}
                    if len(t2s) != 1:
                        continue
                    t2 = t2s.pop()
                    if t2 in seen or t2 == t or self._table_source(t2) != mi.source:
                        continue
                    on = tuple((self._obj(a).column, self._obj(b).column) for a, b in zip(sf, df))
                    # 不只信宣告的 cardinality：目的端欄位要剛好是目的表的鍵，才保證每列最多接到一列（V-01）
                    if {b for _, b in on} != set(self._obj(t2).keys) or len(on) != len(self._obj(t2).keys):
                        msg = (f"關聯 {rfull} 宣告為 {r.cardinality}，但目的端欄位 {[b for _, b in on]} 不是表 "
                               f"{t2} 的鍵 {list(self._obj(t2).keys)}，沿它走會重複計算，所以不提供經過它的維度")
                        if msg not in mi.problems:
                            mi.problems.append(msg)
                        continue
                    queue.append((t2, hops + ((t2, on),), f"{path} → {r.id} → {self._obj(t2).id}",
                                  via + (r.id, self._obj(t2).id)))
        self._dims[mi.full] = dims
        return dims

    def _snapshot_mode(self, mi: MetricInfo) -> str:
        """存量型指標給 period 時的算法（D-064）：
        "end"＝時間欄是事件日（例如看診日、結帳日）而且 sql 用 :as_of 算存量
               → :as_of 綁期末、不依時間欄篩列（期末那天的存量就是整個結果）；
        "event"＝時間欄是事件日但 sql 沒有 :as_of → 存量算不到期末，沿用「依期間篩事件日」（例如用目前累計欄算的未結餘額，
               '..2026-10-31'＝10/31 以前發生、到今天仍未結的部分），applied 註明不是期末存量；
               要過去期末就該依 :as_of 回推並宣告 as_of（ar_balance 即是，T-065）；
        "last"＝時間欄是快照日（例如常數、generate_series、VALUES 產生的月底）→ :as_of（有用到時）綁期末、
               只取期間內最後一個快照日，不把多個快照相加。
        以指標宣告為準（D-104、T-053）：snapshot_mode（as_of／event／last），或 snapshot_field（實體快照表＝last，T-022）。
        沒宣告就拒絕，附上從 sql 推斷的建議（推斷只當建議，不拿來算：T-043、T-048 兩輪驗收都找到推斷靜默算錯的寫法）；
        有宣告而推斷結果不同時，在 applied 交叉警告（不改數字）。"""
        declared = getattr(mi.obj, "snapshot_mode", "") or ""
        if not declared and not mi.obj.snapshot_field:
            d = self.snapshot_suggestion(mi)
            raise ComputeError(f"指標 {mi.full} 是存量型（additivity: snapshot），沒有宣告 snapshot_mode；"
                               f"存量算法以宣告為準、不靠推斷（D-104）。{d['why']}",
                               suggested_snapshot_mode=None, possible_snapshot_modes=d["options"],
                               snapshot_question=SNAPSHOT_QUESTION)
        if not declared:   # 只宣告了實體快照表（snapshot_field）：時間欄就是快照日（T-022）
            # 也做交叉檢查（T53V-2）：推斷不看 snapshot_field，正確的快照表（複合主鍵含快照日）會推成 last，不誤報
            self._snap_cross[mi.full] = self._cross_check(mi, "last")
            return "last"
        mode = SNAPSHOT_MODES[declared]
        if mi.obj.snapshot_field and mode != "last":
            raise ComputeError(f"指標 {mi.full} 宣告了 snapshot_field（實體快照表），snapshot_mode 只能是 last")
        if mode == "end":
            try:
                has = _uses_param(self._parse(mi.obj.sql, mi.dialect), "as_of")
            except Exception as e:  # noqa: BLE001
                raise ComputeError(f"指標 {mi.full} 的 snapshot_mode 是 as_of，但 sql 解析不了，確認不了有沒有用到 :as_of"
                                   f"（{str(e).splitlines()[0] if str(e) else type(e).__name__}）") from e
            if not has:   # 只認綁定參數：字串常數、註解裡的 ':as_of'、:as_of_x 都不算（T43V-4）
                raise ComputeError(f"指標 {mi.full} 的 snapshot_mode 是 as_of，但 sql 沒有用到 :as_of 參數，"
                                   "算不到期末的存量")
        if mode != "last" and not mi.time_col:
            raise ComputeError(f"指標 {mi.full} 的 snapshot_mode 是 {declared}，但 sql 沒有時間欄")
        self._snap_cross[mi.full] = self._cross_check(mi, declared)
        return mode

    def _cross_check(self, mi: MetricInfo, declared: str) -> str:
        """宣告與推斷不同時的警告文字（不改數字；推斷不出來或不確定時不警告，D-122）。推斷不確定時在 applied
        說明沒有比對、數字照宣告（D-119；不顯示推斷值）。"""
        d = self._snapshot_inference(mi)
        if d.get("uncertain"):
            return (f"存量算法推斷：{mi.full} 依 sql {UNCERTAIN}（{'；'.join(d['reasons'])}），不與宣告比對；"
                    f"數字照宣告的 {declared} 算")
        return _cross_text(mi.full, declared, d)

    def suggest_snapshot_mode(self, mi: MetricInfo) -> tuple[str | None, str]:
        """D-122：不再給單一建議，一律回傳（None, 三種模式的意思與判斷問題）。保留介面給舊呼叫。"""
        return None, self.snapshot_suggestion(mi)["why"]

    def snapshot_suggestion(self, mi: MetricInfo) -> dict:
        """回應給人的內容（D-122）：mode、inferred 一律 None（不給單一建議、不顯示推斷值）；options 是三種模式的意思，
        question 是判斷問題，why 是完整說明（不推斷；指標本身載入出錯，例如 snapshot_field 指錯欄，由模組層的
        snapshot_suggestion 附在最後）。
        uncertain 恆為 True：系統不確定，由人回答。推斷只留在 _snapshot_inference，給交叉警告用。"""
        return {"mode": None, "inferred": None, "uncertain": True, "reasons": [],
                "options": dict(SNAPSHOT_MODE_MEANINGS), "question": SNAPSHOT_QUESTION, "why": no_suggestion_text()}

    def _snapshot_inference(self, mi: MetricInfo) -> dict:
        """內部推斷（只給交叉警告用，不放進回應）：inferred（as_of／event／last 或 None）、uncertain、reasons。
        白名單（D-117、T-059）：只有下列寫法算「確定」，其他不確定（不確定就不做交叉比對）：
        1. 時間欄只取自 time_field 的實體欄，而且那張表在整段 sql 只出現一次 → 依 :as_of 有無給 as_of／event
        2. 時間欄完全不是實體欄（常數、generate_series 等函式表、VALUES）→ last
        3. 宣告了 snapshot_field 的實體快照表（複合主鍵含這個日期欄）只出現一次 → last
        白名單仍有已知會推錯的寫法（view、累計視窗、未宣告的快照表、函式表讀事件表：T59V-1～4），所以它只用來提醒人再確認。
        回傳 mode（推斷確定時才有）、inferred（推斷值，不論確不確定）、uncertain、reasons、why（推斷不出的原因）。"""
        try:
            internal, notes, misses = self._infer_snapshot_full(mi)
        except ComputeError as e:
            return {"mode": None, "inferred": None, "uncertain": False, "reasons": [], "why": str(e)}
        name = {v: k for k, v in SNAPSHOT_MODES.items()}[internal]
        if not misses:
            return {"mode": name, "inferred": name, "uncertain": False, "reasons": [], "why": ""}
        reasons = list(dict.fromkeys(misses + notes))
        return {"mode": None, "inferred": name, "uncertain": True, "reasons": reasons,
                "why": f"{UNCERTAIN}（{'；'.join(reasons)}）"}

    def _infer_snapshot_mode(self, mi: MetricInfo) -> str:
        return self._infer_snapshot_full(mi)[0]

    def _infer_snapshot_detail(self, mi: MetricInfo) -> tuple[str, list[str]]:
        """回傳（內部算法名稱, 不確定的原因）；原因非空＝不在白名單（D-117）。"""
        internal, notes, misses = self._infer_snapshot_full(mi)
        return internal, list(dict.fromkeys(misses + notes))

    def _infer_snapshot_full(self, mi: MetricInfo) -> tuple[str, list[str], list[str]]:
        """回傳（內部算法名稱, 已知不可靠結構的註記, 不在白名單的原因）。第三項是空的才是確定的建議（D-117、T-059）。
        沿輸出的時間欄往回追（頂層 UNION 的每個分支、子查詢、CTE（依範圍）、改名都追）：
        由 time_field 的實體欄算出＝事件日（有 :as_of → end，沒有 → event）；確定不是實體欄＝快照日（last）；
        推斷不到（各分支不一致、解析不了、欄位來源不明、時間欄來自 time_field 以外的實體表或實體欄）→ ComputeError。
        推斷本身只當參考：已知會推錯的寫法見 eval/runs/2026-12-06-t048-verify.md、t056-verify.md，
        所以確定與否不靠列舉會錯的形狀，而是只認白名單（見 snapshot_suggestion）。"""
        if not mi.time_col:
            return "last", [], []
        tf = self._res(mi.obj.time_field, mi.full) if mi.obj.time_field else None
        phys = (self._obj(tf).column or "").lower() if tf else ""
        t = self._res(self._obj(tf).table, tf) if tf else None
        tobj = self._obj(t) if t and t in self.store.objects else None
        tkey = physical_key(tobj.physical or tobj.id) if tobj else ""
        try:
            tree = self._parse(mi.obj.sql, mi.dialect)
        except Exception as e:  # noqa: BLE001
            raise ComputeError(f"指標 {mi.full} 是存量型，sql 解析不了，推斷不出時間欄是事件日還是快照日"
                               f"（{str(e).splitlines()[0] if str(e) else type(e).__name__}）") from e
        snaps = set()
        for tfull, tt in self.store.of_kind("table").items():
            if len(tt.keys) > 1 and tt.source and self._res(tt.source, tfull) == mi.source:
                snaps |= {(physical_key(tt.physical or tt.id), k.lower()) for k in tt.keys}
        target = _Target(tkey, phys, frozenset(snaps), union=isinstance(tree, exp.SetOperation))
        event = _derived_from(tree, mi.time_col, target) if phys else False
        if event is None:
            raise ComputeError(f"指標 {mi.full} 是存量型，推斷不出時間欄 {mi.time_col} 是不是由 time_field 的實體欄"
                               f"（{tkey}.{phys}）算出（時間欄來自別的實體表或別的實體欄、頂層 UNION 各分支不一致，"
                               f"或欄位來源追不到）")
        as_of = _uses_param(tree, "as_of")
        notes = [n for n in target.notes if not n.startswith("snaps:")]
        notes += _shape_notes(tree, tkey, (tobj.physical or "") if tobj else "")
        # 依複合主鍵推成快照日、sql 卻用 :as_of 篩到期末：也可能是把事件日放進主鍵的事件表（T48V-3）
        composite = ("時間欄所在的表是複合主鍵、主鍵含這個日期欄，又用 :as_of 篩期末："
                     "可能是快照表（每個日期×對象一列），也可能是把事件日放進主鍵的事件表")
        keys = {k.lower() for k in tobj.keys} if tobj else set()
        if not event:
            if as_of and any(n.startswith("snaps:") for n in target.notes):
                notes.append(composite)
            internal = "last"
        elif len(keys) > 1 and phys in keys:
            # 實體快照表沒宣告 snapshot_field：time_field 的實體欄是「複合」主鍵的一部分（每個日期 × 對象一列）
            # → 推成快照日（T-022 T21V-2）；單欄主鍵（一天一列）不推論
            if as_of:
                notes.append(composite)
            internal = "last"
        else:
            internal = "end" if as_of else "event"
        return internal, list(dict.fromkeys(notes)), self._whitelist_misses(mi, tree, target, tkey, keys, notes)

    def _whitelist_misses(self, mi: MetricInfo, tree: exp.Expression, target: _Target, tkey: str,
                          keys: set, notes: list[str]) -> list[str]:
        """不在白名單（D-117）的原因；空＝確定。只看語法樹結構：時間欄源頭的種類、time_field 實體表出現的次數。"""
        leaves = target.leaves
        if not target.col:
            return ["指標沒有可追的 time_field，看不出時間欄是事件日還是快照日"]
        if leaves and leaves <= {"gen"}:
            return []                                    # 規則 2：常數、generate_series、VALUES → last
        out = []
        if leaves != {"tf"}:
            kinds = {"snap": "依複合主鍵推成快照日的欄", "other": "別的實體表或別的實體欄", "unknown": "追不到來源的欄",
                     "gen": "常數或函式產生的值"}
            mix = "、".join(kinds[k] for k in ("other", "snap", "unknown", "gen") if k in leaves)
            out.append(f"時間欄不是只取自 time_field 的表 {tkey}（還來自{mix}）")
        n = sum(1 for x in tree.find_all(exp.Table)
                if isinstance(x.this, exp.Identifier) and physical_key(x.name) == tkey and _cte_for(x) is None)
        if n != 1:
            out.append(f"time_field 的表 {tkey} 在整段 sql 出現 {n} 次（自我 JOIN、子查詢、CTE、LATERAL、UNION 分支、"
                       "EXISTS 都算），其中一份可能是當快照日用")
        if notes and not out:
            out.append("sql 有已知會推錯的結構")
        if not out and len(keys) > 1 and target.col in keys and not mi.obj.snapshot_field:
            out.append("時間欄所在的表是複合主鍵、主鍵含這個日期欄，但指標沒宣告 snapshot_field：可能是快照表"
                       "（每個日期×對象一列），也可能是把事件日放進主鍵的事件表")
        return out

    @staticmethod
    def _check_per_period(m: MetricInfo, period, dims: list[Dim], label: str = "period") -> None:
        """per_period 指標（D-064）：每個 period_grain 桶位各自成立，跨桶位相加會失真。"""
        if m.obj.additivity != "per_period":
            return
        g = m.obj.period_grain
        order = {x: i for i, x in enumerate(GRAINS)}
        coarse = [d.id for d in dims if d.kind == "time" and order[d.grain] > order[g]]
        hint = ("每個桶位的值不能相加：要跨期的數字請改用規則定義的指標（例如季初、季末直接比較的流失數），"
                f"或依 {g} 分組逐期查看")
        if coarse:
            raise ComputeError(f"指標 {m.full} 是逐期流量（additivity: per_period，粒度 {g}），不能依較粗的 {coarse[0]} "
                               f"分組")
        if any(d.kind == "time" for d in dims):
            return
        n = len(buckets(period, g)) if period else None
        if n is None or n > 1:
            what = f"{label} 跨了 {n if n is not None and n < 5000 else '多'} 個 {g}" if period else "沒有給 period（等於全部期間）"
            raise ComputeError(f"指標 {m.full} 是逐期流量（additivity: per_period，粒度 {g}），{what}；{hint}",
                               period_grain=g)

    def _dim(self, mi: MetricInfo, ref: str, via: list[str]) -> Dim:
        if not isinstance(ref, str) or not ref.strip():
            raise ComputeError(f"維度要是字串（維度 id 或欄位名稱），收到 {ref!r}",
                               available_dimensions=self._dim_list(mi))
        dims = self.dimensions(mi)
        cands = dims.get(ref)
        if not cands:
            want = {x for x in ([self._res(ref)] + self.store.find(ref, self.package)) if x}
            cands = next((ds for ds in dims.values() if ds[0].field and ds[0].field in want), None)
        if not cands:
            hint = "（存量型指標不能依時間分組）" if ref in GRAINS and mi.obj.additivity == "snapshot" else ""
            if (other := self._foreign_source(mi, ref)):
                hint = (f"：它在另一個 Source {other}，指標在 {mi.source}；compute 不跨資料庫 JOIN，"
                        "請分兩次 compute（各自依共同的鍵分組）再對照")
            extra = {"problems": mi.problems} if mi.problems else {}
            raise ComputeError(f"維度 {ref} 從指標 {mi.full} 到不了{hint}", available_dimensions=self._dim_list(mi),
                               **extra)
        if len(cands) > 1 and via:
            picked = [d for d in cands if set(via) & set(d.via)]
            cands = picked or cands
        if len(cands) > 1:
            raise ComputeError(f"維度 {ref} 從指標 {mi.full} 有多條路徑，請用 via 指定經過的鍵欄或關聯",
                               paths=[{"path": d.path, "via": list(d.via)} for d in cands])
        return cands[0]

    def _foreign_source(self, mi: MetricInfo, ref: str) -> str | None:
        """維度名稱指到別的 Source 的欄位時回傳那個 Source 全名（給錯誤訊息用）。"""
        want = {x for x in ([self._res(ref)] + self.store.find(ref, self.package)) if x}
        for ffull, f in self._approved("field"):
            if ffull in want or f.id == ref:
                t = self._res(f.table, ffull)
                if t and (src := self._table_source(t)) != mi.source:
                    return src
        return None

    def _dim_list(self, mi: MetricInfo) -> list[dict]:
        out = []
        for ds in self.dimensions(mi).values():
            for d in ds:
                j = d.to_json()
                if d.field:
                    j["name"] = self._obj(d.field).name
                if len(ds) > 1:
                    j["via"] = list(d.via)
                    j["ambiguous"] = True
                out.append(j)
        return out

    def derived_term_infos(self, full: str) -> list[tuple[str, str, MetricInfo]]:
        """衍生指標各項的（項名, 指標全名, MetricInfo）；項找不到、沒核可、不能算就丟 ComputeError（T813BV-2）。"""
        obj = self._obj(full)
        pkg = self.store.package_of(full)
        out = []
        for t in obj.derived.terms:
            target = self.store.resolve(t.metric, pkg)
            if not target or self.store.objects[target].kind != "metric":
                raise ComputeError(f"項 {t.name} 的指標 {t.metric} 找不到", term=t.name)
            try:
                out.append((t.name, target, self.metric(target)))
            except ComputeError as e:
                raise ComputeError(f"項 {t.name}（{target}）：{e}", term=t.name, **e.extra) from e
        return out

    def _derived_dimensions(self, full: str) -> dict:
        """衍生指標的 list_dimensions：各項共通（每個項都到得了）的維度，加上 period_grain 的時間維度（T813BV-2）。"""
        obj = self._obj(full)
        infos = self.derived_term_infos(full)
        common = None
        for _, _, mi in infos:
            ids = {j["id"] for j in self._dim_list(mi) if j.get("kind") != "time"}
            common = ids if common is None else common & ids
        first = self._dim_list(infos[0][2])
        dims = [{**j} for j in first if j["id"] in (common or set()) and j.get("kind") != "time"]
        g = obj.period_grain
        dims.insert(0, Dim(g, "time", grain=g, path=f"依 {g}（衍生指標逐{g}計算）").to_json())
        return {"metric": full, "name": obj.name, "aggregate": "derived", "additivity": obj.additivity,
                "period_grain": g, "terms": [{"name": n, "metric": t} for n, t, _ in infos],
                "dimensions": dims,
                "note": "只列每個項都到得了的維度；分組與篩選要每個項都到得了（DM-R9）"}

    def list_dimensions(self, metric: str) -> dict:
        try:
            full = self.lookup(metric)
            if getattr(self._obj(full), "derived", None) is not None:
                return self._derived_dimensions(full)
            mi = self.metric(metric)
        except ComputeError as e:
            return {"error": str(e), **e.extra}
        out = {"metric": mi.full, "name": mi.obj.name, "aggregate": mi.obj.aggregate,
               "additivity": mi.obj.additivity, "time_column": mi.time_col, "key_columns": mi.keys,
               "outputs_declared": mi.declared, "dimensions": self._dim_list(mi)}
        if mi.problems:
            out["problems"] = mi.problems
        return out

    # ---------------------------------------------------------- 機密／個資（D-034、D-038）

    def _sensitive_physical(self, src: str) -> set[str]:
        """這個 Source 底下 confidential／pii 欄位的實體欄名（小寫；與 query 遮罩同一個函式，T-046）。"""
        return set(sensitive_names(self.store, src))

    def _leaky_outputs(self, mi: MetricInfo) -> set[str]:
        """指標 sql 的輸出欄裡，值源自機密／個資欄位的（依欄位血緣；解析不了就全部算）。"""
        if mi.leaky is None:
            from .server import masked_columns   # 避免循環匯入
            sel = self._selects(mi.full, mi.obj.sql, mi.dialect)
            sens = self._sensitive_physical(mi.source)
            precise = bool(sens) and precise_for(self.store, mi.source)   # T-049；方言確定 sqlite／PG（T61V-3）
            tables = (declared_tables(self.store, mi.source, [mi.url]) if precise
                      else None)   # 指標 SQL 在受控計算連線跑：那個角色的 search_path 也要確認（T-060）
            d = precise_dialect(self.store, mi.source) if precise else mi.dialect
            mi.leaky = {sel[i] for i in masked_columns(mi.obj.sql, d, sens, sel, tables)} if sens else set()
        return mi.leaky

    def _field_phys(self, ffull: str) -> tuple[str, str] | None:
        """欄位指到的（Source 全名＋實體表名, 實體欄名），小寫、去 schema 與引號；解析不了回 None。"""
        f = self._obj(ffull)
        t = self._res(f.table, ffull) if f.table else None
        if not t or t not in self.store.objects or not f.column:
            return None
        tobj = self._obj(t)
        src = self._res(tobj.source, t) or ""
        return (src + "|" + physical_key(tobj.physical or tobj.id), f.column.lower())

    def _sensitive_cols(self) -> set[tuple[str, str]]:
        """標 confidential／pii 的 Field 精確指到的實體欄（表＋欄；含草稿）。T-046 後只是 _sensitive 的快速路徑：
        遮罩判斷再放寬到 masking.field_mask 的「同 Source 同實體欄名」（與 query 一致）。"""
        return {k for ffull, f in self.store.of_kind("field").items()
                if f.sensitivity in MASKED_SENSITIVITY and (k := self._field_phys(ffull))}

    def _sensitive(self, mi: MetricInfo, d: Dim) -> bool:
        """維度的值是否機密／個資：欄位維度用 masking.field_mask（宣告，或同 Source 同實體欄名有欄位標機密；
        與 query 遮罩、profile 樣本值同一個判斷，T-046、T24V-3）；直接取指標輸出欄的看血緣。"""
        if d.field and (self._field_phys(d.field) in self._sensitive_cols()
                        or field_mask(self.store, d.field, [mi.url])):   # 維度 JOIN 在受控計算連線跑（T60V-1）
            return True
        if d.kind == "time":
            return mi.time_col in self._leaky_outputs(mi)
        if d.kind == "column" or not d.hops:
            return d.column in self._leaky_outputs(mi)
        return False

    def _reads_sensitive(self, mi: MetricInfo) -> bool:
        """指標 sql 是否讀到這個 Source 的機密／個資欄位（不論是否輸出；解析不了就當成有）。"""
        sens = self._sensitive_physical(mi.source)
        if not sens:
            return False
        try:
            tree = self._parse(mi.obj.sql, mi.dialect)
        except Exception:  # noqa: BLE001
            return True
        return reads_columns(tree, sens, self._sensitive_tables(mi.source))

    def _sensitive_tables(self, src: str) -> set[str]:
        """這個 Source（與連到同一個實體資料庫的其他 Source，T-061 T60V-5，同 sensitive_names）底下有機密／個資欄位的
        實體表名（小寫、去 schema 與引號；整列參照判斷用，T-024 T22V-8）。"""
        out = set()
        peers = connection_peers(self.store, src, wide=True)   # 名稱層級：寬規則（T-063 T61V-1）
        for ffull, f in self.store.of_kind("field").items():
            if f.sensitivity in MASKED_SENSITIVITY:
                t = self._res(f.table, ffull)
                if t and t in self.store.objects and self._res(self._obj(t).source, t) in peers:
                    out.add(physical_key(self._obj(t).physical or self._obj(t).id))
        return out

    def _fine_dims(self, mi: MetricInfo, dims: list[Dim]) -> list[str]:
        """細粒度維度（D-065）：欄位宣告 grain: row、單獨就是表主鍵的欄位、指標的鍵欄（接到某表主鍵），
        或同一張表的主鍵欄全部出現在分組／篩選裡（複合主鍵）。"""
        out, by_table = [], {}
        for d in dims:
            if d.kind == "time":
                continue
            if d.kind == "column":
                if d.column in mi.keys:
                    out.append(d.id)
                continue
            if not d.field:
                continue
            f = self._obj(d.field)
            t = self._res(f.table, d.field)
            keys = [k.lower() for k in self._obj(t).keys] if t and t in self.store.objects else []
            if f.grain == "row" or (keys and keys == [f.column.lower()]):
                out.append(d.id)
            elif keys and f.column.lower() in keys:
                by_table.setdefault(t, {})[f.column.lower()] = d.id
        for t, cols in by_table.items():
            if set(cols) >= {k.lower() for k in self._obj(t).keys}:
                out += [i for i in cols.values() if i not in out]
        return out

    def _min_group(self, mi: MetricInfo | None) -> int | None:
        """最小分組人數（D-070）：受細粒度限制的身分算讀到機密欄位的指標時，Source 的 min_group_rows；其他情況 None。"""
        if not mi or not self.restricted or not self._reads_sensitive(mi):
            return None
        return int(getattr(self._obj(mi.source), "min_group_rows", 3) or 3)

    def _check_sensitive_dims(self, mi: MetricInfo, dims: list[Dim]) -> None:
        """受細粒度限制的身分不能以機密／個資欄位當分組維度（T-024 T22V-2）：值雖然遮成 ***，結果的排序、
        fill_zero 的組合、各組的值仍會洩漏機密值的大小順序；這段 SQL 又跑在讀得到機密欄的 compute 角色上。"""
        if not self.restricted:
            return
        bad = [d.id for d in dims if self._sensitive(mi, d)]
        if bad:
            raise ComputeError(f"維度 {'、'.join(bad)} 是機密／個資欄位；你的角色不能依它分組（值會遮罩，"
                               "但分組結果的順序與各組的值仍會洩漏機密值的大小；T-024）。請改用其他維度",
                               sensitive_dimensions=bad)

    def _check_fine(self, mi: MetricInfo, dims: list[Dim]) -> None:
        if not self.restricted or not self._reads_sensitive(mi):
            return
        fine = self._fine_dims(mi, dims)
        if fine:
            raise ComputeError(f"指標 {mi.full} 讀到機密／個資欄位；你的角色不能依細粒度維度 {'、'.join(fine)} 分組或篩選"
                               "（每組幾乎只有一列，會反推出明細值，D-065）。請改用較粗的維度（分類欄位或月份等時間粒度）",
                               fine_grained=fine)

    # ---------------------------------------------------------- 組 SQL（sqlglot AST）

    def _joins(self, dims: list[Dim]) -> tuple[list[tuple[str, str, exp.Expression]], dict]:
        """維度需要的 LEFT JOIN：[(實體表, 別名, ON 條件)] 與每段 hop 前綴對應的別名。"""
        aliases: dict[tuple, str] = {}
        joins = []
        for d in dims:
            for i in range(len(d.hops)):
                pre = d.hops[: i + 1]
                if pre in aliases:
                    continue
                a = f"j{len(aliases) + 1}"
                aliases[pre] = a
                src = "m" if i == 0 else aliases[d.hops[:i]]
                t, on = pre[-1]
                cond = _and([exp.EQ(this=_col(dst, a), expression=_col(s, src)) for s, dst in on])
                joins.append((self._obj(t).physical, a, cond))
        return joins, aliases

    def _expr(self, mi: MetricInfo, d: Dim, aliases: dict, remap: dict | None = None) -> exp.Expression:
        if d.kind == "time":
            try:
                e = time_bucket(_col(mi.time_col, "m"), d.grain, mi.time_fmt, mi.time_base)
            except ValueError as err:
                raise ComputeError(f"指標 {mi.full}：{err}") from err
            if remap and d.id in remap:     # 比較期的桶位換成本期對應的桶位（依順序對齊，V-06）
                e = exp.Case(this=e, ifs=[exp.If(this=exp.Literal.string(a), true=exp.Literal.string(b))
                                          for a, b in remap[d.id].items()])
            return e
        if d.kind == "column" or not d.hops:
            return _col(d.column, "m")
        return _col(d.column, aliases[d.hops])

    def _agg(self, mi: MetricInfo) -> exp.Expression:
        v = _col(mi.obj.value_column, "m")
        a = mi.obj.aggregate
        if a == "sum":
            return exp.Sum(this=v)
        if a == "count":
            return exp.Count(this=exp.Star())
        if a == "count_distinct":
            return exp.Count(this=exp.Distinct(expressions=[v]))
        if a == "avg":
            if WEIGHT_COLUMN in mi.columns:
                w = _col(WEIGHT_COLUMN, "m")
                return _div(exp.Sum(this=exp.Mul(this=v, expression=w.copy())), exp.Sum(this=w))
            return exp.Avg(this=v)
        raise ComputeError(f"不支援的彙總方式 {a}")

    def _base(self, mi: MetricInfo, cte: str, need: list[Dim]) -> tuple[exp.Select, dict]:
        joins, aliases = self._joins(need)
        sel = exp.select().from_(_tbl(cte, "m", quoted=False))
        for physical, a, cond in joins:
            sel = sel.join(_tbl(physical, a), on=cond, join_type="left")
        return sel, aliases

    def _time_cond(self, mi: MetricInfo, p: Period, tag: str, params: dict, alias: str = "m") -> exp.Expression:
        if not mi.time_col:
            raise ComputeError(mi.problems[0] if mi.problems else f"指標 {mi.full} 沒有時間欄")
        c = _col(mi.time_col, alias)
        conds = []
        try:   # 原生格式比較，欄位不套函式（D-037）；開放的一側不加條件（民國年寫不出哨兵日期，T-021 T20V-3）
            if p.start != OPEN_START:
                params[f"{tag}_from"] = time_bound(mi.dialect, p.start, mi.time_fmt, mi.time_base)
                conds.append(exp.GTE(this=c.copy(), expression=_param(f"{tag}_from")))
            if p.end != OPEN_END:
                params[f"{tag}_to"] = time_bound(mi.dialect, p.end, mi.time_fmt, mi.time_base)
                conds.append(exp.LT(this=c.copy(), expression=_param(f"{tag}_to")))
        except ValueError as e:
            raise ComputeError(f"指標 {mi.full}：{e}") from e
        return _and(conds) if conds else exp.Boolean(this=True)

    def _code(self, d: Dim, v, op: str = "="):
        """代碼欄位：值可以是代碼、代碼名稱或代碼同義詞；=／!=／in／not_in 對不到任何代碼時報錯並列出可用代碼（V-09）。"""
        if not d.codeset or not isinstance(v, str):
            return v
        t = norm_term(v)
        vals = self._obj(d.codeset).values
        for cv in vals:
            if t == norm_term(cv.code):
                return cv.code
        for cv in vals:
            if t in {norm_term(cv.label), *(norm_term(a) for a in cv.aliases)}:
                return cv.code
        if op in ("=", "!=", "in", "not_in"):
            raise ComputeError(f"篩選 {d.id} 的值 {v!r} 不是代碼表 {d.codeset} 裡的代碼、名稱或同義詞",
                               valid_codes=[{"code": cv.code, "label": cv.label} for cv in vals])
        return v

    def _filters(self, mi, filters, aliases, params, prefix: str = "f") -> list[exp.Expression]:
        out = []
        for i, (d, op, val) in enumerate(filters):
            e = self._expr(mi, d, aliases)
            n = f"{prefix}{i}"
            if op in ("in", "not_in"):
                vals = [self._code(d, x, op) for x in (val if isinstance(val, (list, tuple)) else [val])]
                if not vals:
                    raise ComputeError(f"篩選 {d.id} 的 {op} 清單是空的")
                params[n] = vals
                cond = exp.In(this=e, field=_param(n))
                out.append(exp.Not(this=cond) if op == "not_in" else cond)
            else:
                params[n] = self._code(d, val, op)
                out.append(OPS[op](this=e, expression=_param(n)))
        return out

    def _series(self, mi, cte, dims, filters, period, tag, params, remap=None, snap=None,
                count_as: str | None = None, fprefix: str = "f") -> exp.Select:
        """一組彙總：依維度分組的指標值（欄位：各維度 id、value）。
        snap：存量型＋period 的算法（"end"＝不依時間欄篩列；"last"＝只取期間內最後一個快照日；D-064）。
        count_as：另外輸出每組的明細列數（最小分組人數，D-070）。"""
        sel, aliases = self._base(mi, cte, dims + [d for d, _, _ in filters])
        exprs = [self._expr(mi, d, aliases, remap) for d in dims]
        sel = sel.select(*[e.as_(_id(d.id)) for e, d in zip(exprs, dims)], self._agg(mi).as_(_id("value")))
        if count_as:
            sel = sel.select(exp.Count(this=exp.Star()).as_(_id(count_as)))
        where = self._filters(mi, filters, aliases, params, fprefix)
        if period and snap == "last":
            last = exp.select(exp.Max(this=_col(mi.time_col, "s"))).from_(_tbl(cte, "s", quoted=False)).where(
                self._time_cond(mi, period, tag, params, "s"))
            where.insert(0, exp.EQ(this=_col(mi.time_col, "m"), expression=exp.Subquery(this=last)))
        elif period and snap == "end":
            # 期末求值仍保留上界（期末之後的事件不算；SQL 只寫了下界時也正確，T-022 T21V-3）
            upto = Period(OPEN_START, min(period.end, self.today + timedelta(days=1)), period.label)
            where.insert(0, self._time_cond(mi, upto, f"{tag}_end", params))
        elif period:
            where.insert(0, self._time_cond(mi, period, tag, params))
        for w in where:
            sel = sel.where(w)
        if exprs:
            sel = sel.group_by(*[e.copy() for e in exprs])
        return sel

    @staticmethod
    def _combine(left: str, right: str, ids: list[str], cols: list[exp.Expression]) -> exp.Select:
        """兩組彙總依維度對齊（維度值聯集，NULL 也算相等）。"""
        if not ids:
            return exp.select(*cols).from_(_tbl(left, "l", False)).join(_tbl(right, "r", False), join_type="cross")
        keys = exp.union(exp.select(*[_col(i) for i in ids]).from_(exp.Table(this=exp.to_identifier(left))),
                         exp.select(*[_col(i) for i in ids]).from_(exp.Table(this=exp.to_identifier(right))), distinct=True)
        sel = exp.select(*[_col(i, "k") for i in ids], *cols).from_(keys.subquery("k"))
        for t, a in ((left, "l"), (right, "r")):
            sel = sel.join(_tbl(t, a, False), on=_and([null_safe_eq(_col(i, a), _col(i, "k")) for i in ids]),
                           join_type="left")
        return sel

    # ---------------------------------------------------------- compute

    def _parse_filters(self, mi: MetricInfo, filters, via) -> list[tuple[Dim, str, object]]:
        out = []
        if not filters:
            return out
        if not isinstance(filters, dict):
            raise ComputeError("filters 要是物件：{維度: 值} 或 {維度: [值…]} 或 {維度: {\"op\": \">=\", \"value\": 值}}")
        for k, v in filters.items():
            d = self._dim(mi, k, via)
            if self._sensitive(mi, d):   # 篩選會洩漏遮罩的值（範圍二分、= 列舉都行），一律不收（V-04）
                raise ComputeError(f"維度 {d.id} 是機密／個資欄位，不能當篩選條件（分組時值會遮罩）")
            if isinstance(v, dict):
                op, val = str(v.get("op", "=")).lower(), v.get("value")
                if op not in OPS or set(v) - {"op", "value"}:
                    raise ComputeError(f"篩選 {k}：op 只能是 {'、'.join(OPS)}，鍵只能是 op、value")
            elif isinstance(v, (list, tuple)):
                op, val = "in", list(v)
            else:
                op, val = "=", v
            if isinstance(val, dict) or (op not in ("in", "not_in") and isinstance(val, (list, tuple))):
                raise ComputeError(f"篩選 {k} 的值格式不對")
            out.append((d, op, val))
        return out

    def compute(self, metric: str, period=None, group_by: list[str] | None = None, filters: dict | None = None,
                order: str | None = None, top: int | None = None, ratio_to: str | None = None, compare=None,
                fill_zero: bool = False, limit: int = 1000, via: list[str] | None = None) -> dict:
        try:
            return self._compute(metric, period, group_by, filters, order, top, ratio_to, compare, fill_zero, limit,
                                 via)
        except ComputeError as e:
            return {"path": "compute", "error": str(e), **e.extra}

    def _compute(self, metric, period, group_by, filters, order, top, ratio_to, compare, fill_zero, limit,
                 via) -> dict:
        from .server import jsonable   # 避免循環匯入
        via = [via] if isinstance(via, str) else _str_list(via, "via")
        full = self.lookup(metric)
        if getattr(self._obj(full), "derived", None) is not None:   # 衍生指標（T-081-3B）：逐桶位依公式組 SQL
            return compute_derived(self, full, period, group_by, filters, order, top, ratio_to, compare, fill_zero,
                                   limit, via)
        mi = self.metric(full)
        group_by = [group_by] if isinstance(group_by, str) else _str_list(group_by, "group_by")
        top = None if top is None else _int(top, "top")
        limit = _int(limit, "limit")
        dims = [self._dim(mi, g, via) for g in group_by]
        ids = [d.id for d in dims]
        if len(set(ids)) != len(ids):
            raise ComputeError(f"group_by 有重複的維度：{ids}")
        if RESULT_COLUMNS & set(ids):
            raise ComputeError(f"維度 {sorted(RESULT_COLUMNS & set(ids))} 與結果欄位同名，請改用欄位 id")
        flt = self._parse_filters(mi, filters, via)
        self._check_sensitive_dims(mi, dims)
        self._check_fine(mi, dims + [d for d, _, _ in flt])
        cur = parse_period(period)
        cmp_p = parse_period(compare)
        if cmp_p and mi.obj.additivity == "snapshot":
            raise ComputeError(f"指標 {mi.full} 是存量型（additivity: snapshot），不能做期間比較")
        self._check_per_period(mi, cur, dims)
        if cmp_p:
            self._check_per_period(mi, cmp_p, dims, "compare")
        if cmp_p and not cur:
            raise ComputeError("compare 要搭配 period（本期）一起給")
        if cmp_p and cmp_p.start < cur.end and cur.start < cmp_p.end:
            raise ComputeError("period 與 compare 的期間重疊")
        if cur and not mi.time_col:
            raise ComputeError(mi.problems[0])
        if cmp_p and any(d.kind == "time" for d, _, _ in flt):
            # 時間維度的篩選值屬於本期，套到比較期會把比較期篩空、compare_value 靜默變 0（T-019 VC-3）
            raise ComputeError("compare 時不能用時間維度（day／month／quarter／year）篩選；"
                               "請改用 period 與 compare 表達要比較的期間")
        mi2 = None
        if ratio_to:
            mi2 = self.metric(ratio_to)
            if mi2.url != mi.url:
                # 跨 Source 不能在資料庫裡相除（T-017 不跨庫 JOIN）：說清楚，並給兩步算法（T-043）。
                # 第二步只放分母到得了的 group_by／filters，照提示做不會失敗（T-048 T43V-6）
                shared = sorted(set(self.dimensions(mi)) & set(self.dimensions(mi2)) - set(GRAINS))

                def reach(ref) -> str | None:   # 分母指標上的維度 id；到不了回傳 None
                    try:
                        return self._dim(mi2, ref, via).id
                    except ComputeError:
                        return None
                gb2 = [x for x in map(reach, group_by) if x]
                fl2 = {k: v for k, v in (filters or {}).items() if reach(k)}
                lost = list(dict.fromkeys([g for g in group_by if not reach(g)] + [k for k in (filters or {}) if k not in fl2]))

                def step(m, gb, fl) -> dict:
                    return {"metric": m.full, **({"period": period} if period is not None else {}),
                            **({"group_by": list(gb)} if gb else {}), **({"filters": dict(fl)} if fl else {})}

                def call(st: dict) -> str:
                    return "compute(" + ", ".join(f"{k}={v!r}" for k, v in st.items()) + ")"
                s1, s2 = step(mi, [d.id for d in dims], filters or {}), step(mi2, gb2, fl2)
                if lost:
                    align = (f"分母指標 {mi2.full} 到不了維度 {'、'.join(map(str, lost))}（只有分子那邊有），第二步不用它們；"
                             + ("依第二步的 group_by 對齊後分子 ÷ 分母（分母 0 或缺列時不算）" if gb2
                                else "分母是整體一個數，分子每一列都除以它（分母 0 時不算）")
                             + "；或兩邊都改用共同維度"
                             + (f"（{'、'.join(shared)}）" if shared else "（目前沒有共同維度）") + "。")
                else:
                    align = "兩次用同一個 period、group_by、filters，再依 group_by 的值對齊、分子 ÷ 分母（分母 0 或缺列時不算）。"
                raise ComputeError(
                    f"ratio_to 的指標 {mi2.full}（Source {mi2.source}）和 {mi.full}（Source {mi.source}）不在同一個"
                    "資料來源：compute 不跨資料庫相除，也不跨庫 JOIN。請分兩步算："
                    f"(1) {call(s1)} 取分子；(2) {call(s2)} 取分母；{align}"
                    "回答時寫明兩個數字各自的來源與期間。",
                    numerator_source=mi.source, denominator_source=mi2.source,
                    two_step=[s1, s2], shared_dimensions=shared)
            if cur and not mi2.time_col:
                raise ComputeError(mi2.problems[0])
            if cmp_p and mi2.obj.additivity == "snapshot":
                raise ComputeError(f"指標 {mi2.full} 是存量型（additivity: snapshot），不能做期間比較")
            dims2 = [self._dim(mi2, g, via) for g in ids]
            self._check_per_period(mi2, cur, dims2)
            if cmp_p:
                self._check_per_period(mi2, cmp_p, dims2, "compare")
            flt2 = [(self._dim(mi2, d.id, via), op, v) for d, op, v in flt]
            self._check_sensitive_dims(mi2, dims2)
            self._check_fine(mi2, dims2 + [d for d, _, _ in flt2])
            for d2, _, _ in flt2:   # 分母指標同名的維度也可能源自機密欄位（T-019 VC-1）
                if self._sensitive(mi2, d2):
                    raise ComputeError(f"維度 {d2.id} 在 ratio_to 指標 {mi2.full} 裡是機密／個資欄位，不能當篩選條件")
        if top is not None:
            if top < 1:
                raise ComputeError("top 要是正整數")
        if order is not None and not isinstance(order, str):
            raise ComputeError(f"order 要是字串（desc／asc），收到 {order!r}")
        order = (order or ("desc" if top else "")).lower()
        if order not in ("", "desc", "asc"):
            raise ComputeError("order 只能是 desc（值大到小）、asc（值小到大）或不給（依維度排序）")
        additive = mi.obj.aggregate in ADDITIVE and not mi2

        # 存量型沒給 period 又沒有可用的時間欄（沒寫 time_field、snapshot_field 不在輸出欄）：沒辦法只取最後一個
        # 快照，直接相加會把所有快照加在一起，拒絕（T-024 T22V-3）
        if not cur:
            for m in (mi, mi2):
                if m and m.obj.additivity == "snapshot" and not m.time_col:
                    why = m.problems[0] if m.problems else f"指標 {m.full} 沒有時間欄"
                    raise ComputeError(f"指標 {m.full} 是存量型（additivity: snapshot），沒有可用的時間欄，又沒有給 period："
                                       "分不出各次快照，直接相加會把所有快照加在一起，所以不算（T-024）。"
                                       f"原因：{why}。請在 sql 輸出並在 outputs 宣告快照日欄，或給 period",
                                       problems=m.problems)
        # 存量型沒給 period（T-022 T21V-1）：當成「..今天」，只取今天以前的最後狀態，不把所有快照相加
        implicit = None
        if (not cur and any(m and m.obj.additivity == "snapshot" for m in (mi, mi2))
                and all(m.time_col for m in (mi, mi2) if m)):
            cur = implicit = Period(OPEN_START, self.today + timedelta(days=1), f"..{self.today.isoformat()}")
        if cur and cur.start > self.today and any(m and m.obj.additivity == "snapshot" for m in (mi, mi2)):
            raise ComputeError(f"period {cur.label} 整段在今天（{self.today.isoformat()}）之後，存量型指標還沒有那時的值")
        params: dict = {}
        ctes: list[tuple[str, exp.Expression]] = []
        # 存量型＋period（D-064）：:as_of 綁期末（不超過今天），快照日欄只取期間內最後一個快照日
        snap = {m.full: self._snapshot_mode(m) for m in (mi, mi2)
                if m and cur and m.obj.additivity == "snapshot"}
        period_end = min(cur.end - timedelta(days=1), self.today) if cur else self.today
        today_asof = any(":as_of" in m.obj.sql for m in (mi, mi2) if m and m.full not in snap)
        end_asof = "as_of_end" if today_asof else "as_of"   # 同一次計算兩種基準日並存時，期末的改名綁定
        if today_asof:
            params["as_of"] = time_bound(mi.dialect, self.today, "", "date")
        if any(":as_of" in m.obj.sql for m in (mi, mi2) if m and m.full in snap):
            params[end_asof] = time_bound(mi.dialect, period_end, "", "date")

        def metric_cte(m: MetricInfo, name: str) -> str:
            # 每次使用各給一份指標 CTE：只被引用一次，PostgreSQL 會內聯，期間條件下推到來源表（V-08）
            tree = self._parse(m.obj.sql, m.dialect)
            if m.full in snap and end_asof != "as_of":     # 存量型＋period：:as_of 換成期末
                tree = tree.transform(lambda n: _param(end_asof) if isinstance(n, exp.Var)
                                      and n.name == ":as_of" else n)
            ctes.append((name, tree))
            return name

        remap = None
        if cmp_p and any(d.kind == "time" for d in dims):
            remap = {}
            for d in dims:
                if d.kind != "time":
                    continue
                bu, bc = buckets(cur, d.grain), buckets(cmp_p, d.grain)
                if len(bu) >= 5000 or len(bc) >= 5000:
                    raise ComputeError(f"compare 搭配時間分組 {d.id} 時，period 與 compare 都要是有起迄的期間")
                if len(bu) != len(bc):
                    raise ComputeError(f"compare 搭配時間分組 {d.id}：本期有 {len(bu)} 個桶位、比較期有 {len(bc)} 個，"
                                       "無法依順序一對一對齊；請給長度相同的兩段期間，或改用較粗的粒度、或不依時間分組")
                remap[d.id] = dict(zip(bc, bu))

        # 最小分組人數（D-070）：受限身分算讀到機密欄位的指標時，每組另外算明細列數，少於門檻的組值回 ***
        k_min = {"a": self._min_group(mi), "b": self._min_group(mi2)}
        counts: dict[str, int] = {}      # 列數欄名 → 門檻

        def one(p: Period | None, tag: str) -> str:
            rm = remap if tag == "cmp" else None
            name = "m1" if tag == "cur" else f"m1_{tag}"
            ca = f"{COUNT_PREFIX}{tag}_a" if k_min["a"] else None
            ctes.append((f"{tag}_a", self._series(mi, metric_cte(mi, name), dims, flt, p, tag, params, rm,
                                                  snap.get(mi.full), ca)))
            if ca:
                counts[ca] = k_min["a"]
            if not mi2:
                return f"{tag}_a"
            name2 = "m2" if tag == "cur" else f"m2_{tag}"
            cb = f"{COUNT_PREFIX}{tag}_b" if k_min["b"] else None
            ctes.append((f"{tag}_b", self._series(mi2, metric_cte(mi2, name2), dims2, flt2, p, tag, params, rm,
                                                  snap.get(mi2.full), cb)))
            if cb:
                counts[cb] = k_min["b"]
            ctes.append((tag, self._combine(f"{tag}_a", f"{tag}_b", ids, [
                _col("value", "l").as_(_id("numerator")), _col("value", "r").as_(_id("denominator")),
                _div(_coalesce0(_col("value", "l")), _col("value", "r")).as_(_id("value")),
                *[_col(c, a).as_(_id(c)) for c, a in ((ca, "l"), (cb, "r")) if c]])))
            return tag

        res = one(cur, "cur")
        out_cols = ids + (["numerator", "denominator"] if mi2 else []) + ["value"]
        if cmp_p:
            cur_counts = list(counts)
            prev = one(cmp_p, "cmp")

            def z(e):
                return _coalesce0(e) if additive else e
            extra = [_col(x, "l").as_(_id(x)) for x in ("numerator", "denominator")] if mi2 else []
            extra += [_col(c, "l" if c in cur_counts else "r").as_(_id(c)) for c in counts]
            c, p = _col("value", "l"), _col("value", "r")
            ctes.append(("res", self._combine(res, prev, ids, extra + [
                z(c.copy()).as_(_id("value")), z(p.copy()).as_(_id("compare_value")),
                exp.Sub(this=z(c.copy()), expression=z(p.copy())).as_(_id("diff")),
                _div(exp.Paren(this=exp.Sub(this=z(c.copy()), expression=z(p.copy()))), z(p.copy())).as_(_id("growth"))])))
            res = "res"
            out_cols += ["compare_value", "diff", "growth"]
        out_cols += list(counts)

        applied = []
        if fill_zero and dims:
            grid = None
            for i, d in enumerate(dims):
                if d.kind == "time" and cur:
                    bs = buckets(cur, d.grain)
                    g = exp.select(exp.Literal.string(bs[0]).as_(_id(d.id)))
                    for b in bs[1:]:
                        g = exp.union(g, exp.select(exp.Literal.string(b)), distinct=False)
                else:
                    g, aliases = self._base(mi, metric_cte(mi, f"m1_g{i}"), [d] + [x for x, _, _ in flt])
                    g = g.select(self._expr(mi, d, aliases).as_(_id(d.id))).distinct()
                    for w in self._filters(mi, flt, aliases, params):
                        g = g.where(w)
                sub = g.subquery(f"g{i}")
                grid = exp.select("*").from_(sub) if grid is None else grid.join(sub, join_type="cross")
            ctes.append(("grid", grid))
            nums = [c for c in out_cols if c not in ids]
            # growth 在比較期為 0 時沒有定義，補 0 會變成「0% 成長」：保持 NULL（T-019 VC-2）
            filled = exp.select(*[_col(i, "g") for i in ids], *[
                (_coalesce0(_col(c, "r")) if additive and c != "growth" else _col(c, "r")).as_(_id(c)) for c in nums])
            filled = filled.from_(_tbl("grid", "g", False)).join(
                _tbl(res, "r", False), on=_and([null_safe_eq(_col(i, "r"), _col(i, "g")) for i in ids]),
                join_type="left")
            ctes.append(("filled", filled))
            res = "filled"
            applied.append("fill_zero：範圍內每個組合都列出" + ("，沒有資料的值為 0" if additive
                                                               else "（非加總型，沒有資料的值留空）"))
            if any(d.kind == "time" for d in dims) and not cur:
                applied.append("沒有給 period：時間桶位只列資料裡出現過的")

        dim_order = [exp.Ordered(this=_col(i)) for i in ids]

        def small_cond(alias: str | None = None) -> exp.Expression | None:
            """最小分組（D-070）會遮掉的組：任一列數欄在 1～門檻-1（NULL 當 0，與 Python 端一致）。"""
            conds = [exp.Paren(this=_and([exp.GT(this=_coalesce0(_col(c, alias)), expression=_num(0)),
                                          exp.LT(this=_coalesce0(_col(c, alias)), expression=_num(k))]))
                     for c, k in counts.items()]
            if not conds:
                return None
            e = conds[0]
            for c in conds[1:]:
                e = exp.Or(this=e, expression=c)
            return exp.Paren(this=e)
        small_rank = small_cond("x")
        small_last = small_cond()
        if top:
            params["top"] = top
            desc = order != "asc"
            v = _col("value", "x")
            keys = [exp.Ordered(this=v.copy(), desc=desc, nulls_first=not desc)]
            nonzero = _and([exp.Not(this=exp.Is(this=v.copy(), expression=exp.Null())),
                            exp.NEQ(this=v.copy(), expression=_num(0))])
            if small_rank is not None:
                # 被最小分組遮掉的組不參與排名（T-024；D-073 不採納 B4）：排序鍵先放「是否小組」，小組全排在
                # 一般組之後，一般組的名次不受小組影響；小組的 rank 為 NULL、列在最後（依維度），不依真實值過濾或排序
                keys.insert(0, exp.Ordered(this=exp.Case(ifs=[exp.If(this=small_rank.copy(), true=_num(1))],
                                                         default=_num(0))))
                rank = exp.Case(ifs=[exp.If(this=small_rank.copy(), true=exp.Null())], default=exp.Window(
                    this=exp.Anonymous(this="RANK"), order=exp.Order(expressions=keys)))
                keep = exp.Or(this=small_rank.copy(), expression=exp.Paren(this=nonzero))
            else:
                rank = exp.Window(this=exp.Anonymous(this="RANK"), order=exp.Order(expressions=keys))
                keep = nonzero
            inner = exp.select(exp.Column(this=exp.Star(), table=exp.to_identifier("x")), rank.as_(_id("rank")))
            cond = exp.LTE(this=_col("rank", "t"), expression=_param("top"))
            if small_rank is not None:
                # D-075：小組不附在結果後面；只留一列佔位（rank NULL、__small_rn＝1）帶出小組數，Python 端移除
                flag = exp.Case(ifs=[exp.If(this=small_rank.copy(), true=_num(1))], default=_num(0))
                inner = inner.select(
                    exp.Window(this=exp.Sum(this=flag.copy())).as_(_id(SMALL_N)),
                    exp.Window(this=exp.Anonymous(this="ROW_NUMBER"), order=exp.Order(
                        expressions=[exp.Ordered(this=flag.copy(), desc=True)])).as_(_id(SMALL_RN)))
                cond = exp.Or(this=cond, expression=exp.Paren(this=_and([
                    exp.Is(this=_col("rank", "t"), expression=exp.Null()),
                    exp.EQ(this=_col(SMALL_RN, "t"), expression=_num(1))])))
            inner = inner.from_(_tbl(res, "x", False)).where(keep)
            final = exp.select("*").from_(inner.subquery("t")).where(cond)
            final = final.order_by(exp.Ordered(this=_col("rank", "t"), nulls_first=False), *dim_order)
            out_cols.append("rank")
            applied.append(f"排名用 RANK（同值並列），取前 {top} 名；值為 0 或空的不列入排名"
                           + ("；明細列數少於最小分組門檻的組不參與排名、不列出（D-075）"
                              if small_rank is not None else ""))
        elif order:
            last, vkey = [], _col("value")
            if small_last is not None:   # 被遮掉的組排到最後（依維度），不以真實值排序（T-024）
                last = [exp.Ordered(this=exp.Case(ifs=[exp.If(this=small_last.copy(), true=_num(1))],
                                                  default=_num(0)))]
                # T24V-1：小組之間的值排序鍵換成 NULL，彼此只依維度排，順序不洩漏大小
                vkey = exp.Case(ifs=[exp.If(this=small_last.copy(), true=exp.Null())], default=_col("value"))
                applied.append("明細列數少於最小分組門檻的組排在最後（依維度排序），不依值排序")
            final = exp.select("*").from_(exp.Table(this=exp.to_identifier(res))).order_by(
                *last, exp.Ordered(this=vkey, desc=order == "desc"), *dim_order)
        else:
            final = exp.select("*").from_(exp.Table(this=exp.to_identifier(res)))
            if ids:
                final = final.order_by(*dim_order)
        for name, q in ctes:
            final = final.with_(name, as_=q)
        sql = final.sql(dialect=parse_dialect(mi.dialect), pretty=True)

        limit = min(max(1, limit), MAX_ROWS)
        try:
            cols, rows = run(mi.url, sql, params, limit=limit + 1)
        except Exception as e:  # noqa: BLE001
            return {"path": "compute", "error": f"執行失敗：{safe_error(e)}", "sql": sql,
                    "params": jsonable_params(params)}
        cols = list(cols)
        omitted = 0
        if SMALL_N in cols:   # D-075：top 時小組不列出，只回報組數
            i_n, i_rn, i_rank = cols.index(SMALL_N), cols.index(SMALL_RN), cols.index("rank")
            omitted = int(rows[0][i_n] or 0) if rows else 0
            rows = [r for r in rows if r[i_rank] is not None]
            keep_c = [i for i in range(len(cols)) if i not in (i_n, i_rn)]
            rows = [[r[i] for i in keep_c] for r in rows]
            cols = [cols[i] for i in keep_c]
        truncated = len(rows) > limit
        rows = [list(r) for r in rows[:limit]]
        small = 0
        if counts:   # D-070：明細列數 1～門檻-1 的組，指標值（含分子、分母、比較值）回 ***；列數欄不回傳
            cidx = {i: counts[c] for i, c in enumerate(cols) if c in counts}
            vidx = [i for i, c in enumerate(cols) if c in GROUP_VALUE_COLUMNS]
            keep = [i for i in range(len(cols)) if i not in cidx]
            for r in rows:
                if any(0 < (r[i] or 0) < k for i, k in cidx.items()):
                    small += 1
                    for i in vidx:
                        if r[i] is not None:
                            r[i] = MASK
            rows = [[r[i] for i in keep] for r in rows]
            cols = [cols[i] for i in keep]
        # 機密／個資維度遮罩（D-034）：只看維度欄，彙總後的指標值不遮（V-07）
        hidden = {d.id for d in dims if self._sensitive(mi, d)}
        if mi2:
            hidden |= {d.id for d in dims2 if self._sensitive(mi2, d)}
        for d in reversed(dims):     # 代碼欄位附上代碼名稱
            if d.codeset and d.id in cols:
                i = cols.index(d.id)
                lab = {v.code: v.label for v in self._obj(d.codeset).values}
                cols.insert(i + 1, f"{d.id}_label")
                for r in rows:
                    r.insert(i + 1, lab.get(r[i]) if r[i] is not None else None)
                if d.id in hidden:
                    hidden.add(f"{d.id}_label")
        masked = [c for c in cols if c in hidden]
        if masked:
            rows = [[MASK if c in hidden and v is not None else v for c, v in zip(cols, r)] for r in rows]
            for d in [*dims, *(dims2 if mi2 else [])]:   # 只因同名欄被遮的維度：說明依據（T-046）
                fm = field_mask(self.store, d.field) if d.field and d.id in hidden else None
                if fm and fm["basis"] != "declared":
                    note = mask_note(self.store, d.field)
                    if note not in applied:
                        applied.append(note)
        if mi.obj.value_column in self._leaky_outputs(mi) or (mi2 and mi2.obj.value_column in self._leaky_outputs(mi2)):
            applied.append("指標值源自機密／個資欄位，依 D-034 只提供彙總值（不遮罩）")
        if remap:
            applied.append("比較期的時間桶位依順序對齊本期（第 i 個對第 i 個）；對應見 compare_buckets")
        if cmp_p:
            applied.append("growth＝(value − compare_value) ÷ compare_value（小數；要百分比請 ×100）")
        if mi2:
            applied.append(f"value＝{mi.full} ÷ {mi2.full}（各自在分組粒度彙總後相除，同期間）")
        if today_asof:
            applied.append(f"基準日 :as_of＝{self.today.isoformat()}")
        elif "as_of" in params:
            applied.append(f"基準日 :as_of＝{period_end.isoformat()}（存量型指標的期末）")
        if implicit:
            for full, mode in snap.items():
                if mode == "event":   # 事件日模式：實際是「今天以前所有事件日的列」（T-024 T22V-4）
                    applied.append(f"沒有給 period：{full} 算 {self.today.isoformat()}（今天）以前所有事件日的列"
                                   "（時間欄是事件日、不是快照日；結果是目前的存量，不是取某一天的快照）")
                else:
                    applied.append(f"沒有給 period：{full} 取 {self.today.isoformat()}（今天）以前的最後狀態，"
                                   "不把各期相加")
        for full, mode in snap.items():
            if implicit and mode == "event":
                continue
            if mode == "event":
                applied.append(f"存量：{full} 的時間欄是事件日、sql 沒有 :as_of，period 篩的是事件日（目前的餘額），"
                               "不是期末那天的存量")
                continue
            how = ("期末那天的存量就是整個結果，不再依時間欄篩列" if mode == "end"
                   else "只取期間內最後一個快照日（時間欄的最大值），不把多個快照相加")
            m_info = mi if full == mi.full else mi2
            try:   # 只認綁定參數；字串、註解裡的 ':as_of' 不算（T48V-7）
                uses = _uses_param(self._parse(m_info.obj.sql or "", m_info.dialect), "as_of")
            except Exception:  # noqa: BLE001
                uses = False
            bind = ":as_of 綁期末；" if uses else ""
            applied.append(f"存量：{full} 以 {period_end.isoformat()} 計（{bind}{how}）")
        for full, mode in snap.items():   # 算法是宣告的還是推斷的，照實寫（T-043：不靜默換模式）
            m_obj = (mi if full == mi.full else mi2).obj
            name = {v: k for k, v in SNAPSHOT_MODES.items()}[mode]
            why = "snapshot_mode 宣告" if m_obj.snapshot_mode else "snapshot_field 宣告"
            applied.append(f"存量算法：{full} 用 {name}（{why}）")
            if self._snap_cross.get(full):   # 宣告與推斷不同：警告，不改數字（D-104）
                applied.append(self._snap_cross[full])

        rule_ids: list[str] = []
        for full in [mi.full] + ([mi2.full] if mi2 else []):
            for r in self.store.rules_for(full):
                if r not in rule_ids:
                    rule_ids.append(r)
        out = {
            "path": "compute",
            "metric": mi.full, "name": mi.obj.name, "aggregate": mi.obj.aggregate,
            "definition": _first_line(mi.obj.definition),
            "period": cur.to_json() if cur and not implicit else None,
            "columns": cols, "rows": [[jsonable(v) for v in r] for r in rows], "row_count": len(rows),
            "truncated": truncated,
            "sql": sql, "params": jsonable_params(params),
            "dimensions": [d.to_json() for d in dims],
            "rules": [f"{self._obj(r).name}（{r}）：{self._obj(r).statement}" for r in rule_ids],
            "applied": applied,
        }
        if masked:
            out["masked"] = masked
        if small:
            k = min(counts.values())
            out["warnings"] = [f"{small} 組的明細列數少於 {k}（Source 的 min_group_rows），指標值以 {MASK} 表示："
                               "指標讀到機密欄位，組太小時彙總值可反推個別明細（D-070）；請改用較粗的維度或放寬篩選"]
            out["small_groups_masked"] = small
        if omitted:
            k = min(counts.values())
            out.setdefault("warnings", []).append(
                f"另有 {omitted} 組明細列數少於 {k}（Source 的 min_group_rows），未列入排名也不列出：指標讀到機密欄位，"
                "組太小時彙總值可反推個別明細（D-070、D-075）")
            out["small_groups_omitted"] = omitted
        if cmp_p:
            out["compare_period"] = cmp_p.to_json()
        if remap:
            out["compare_buckets"] = {k: {b: a for a, b in v.items()} for k, v in remap.items()}
        if mi2:
            out["ratio_to"] = {"metric": mi2.full, "name": mi2.obj.name, "definition": _first_line(mi2.obj.definition)}
        if flt:
            out["filters"] = [{"dimension": d.id, "op": op, "value": jsonable_params(params).get(f"f{i}")}
                              for i, (d, op, _) in enumerate(flt)]
        if not mi.declared:
            out["conventions"] = "指標沒有宣告 outputs，時間欄與鍵欄依慣例推得"
        out["citation"] = self._citation(mi, mi2, cur, implicit, cmp_p, snap, period_end, today_asof, dims, flt,
                                         params, rule_ids, applied, masked, small, omitted, counts)
        out["citation_text"] = citation.compute_text(out["citation"])
        return out

    def _citation(self, mi, mi2, cur, implicit, cmp_p, snap, period_end, today_asof, dims, flt, params, rule_ids,
                  applied, masked, small, omitted, counts) -> dict:
        """出處（T-072）：server 依這次實際算的東西產生；不含連線、SQL 參數值與資料列的值。"""
        def mref(m: MetricInfo) -> dict:
            return {"id": m.full, "name": m.obj.name, **citation.approval(self.store, m.full)}

        open_end = OPEN_END - timedelta(days=1)

        def ptext(p: Period) -> str:
            return citation.period_text(p.start, p.end - timedelta(days=1), self.today, OPEN_START, open_end)
        flows = [m for m in (mi, mi2) if m and m.full not in snap]
        stock = f"截至 {period_end.isoformat()}"
        if not snap:
            text = ptext(cur) if cur else f"全部期間（未指定 period；資料截至 {self.today.isoformat()}）"
        elif not flows:
            text = stock + (f"（期間 {cur.label} 的期末）" if cur and not implicit else "（未指定 period，取今天的存量）")
        else:
            text = (ptext(cur) if cur and not implicit else "全部期間") + f"；存量{stock}"
        if today_asof:
            text += f"；基準日 {self.today.isoformat()}"
        period = {"text": text, "label": None if implicit or not cur else cur.label,
                  "from": None if not cur or cur.start <= OPEN_START else cur.start.isoformat(),
                  "to": None if not cur or cur.end - timedelta(days=1) >= open_end
                  else (cur.end - timedelta(days=1)).isoformat(),
                  "as_of": (self.today.isoformat() if today_asof else None) or (
                      period_end.isoformat() if snap else None),
                  "today": self.today.isoformat()}

        def dname(d: Dim) -> str:
            if d.kind == "time":
                return f"{d.id}（{GRAIN_NAMES.get(d.grain, d.grain)}）"
            if d.field and d.field in self.store.objects:
                return f"{d.id}（{self._obj(d.field).name}）"
            return d.id
        jp = jsonable_params(params)
        fl = []
        for i, (d, op, _) in enumerate(flt):
            v = jp.get(f"f{i}")
            v = MASK if d.id in masked else v
            fl.append(f"{dname(d)} {op} {json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v}")
        srcs = []
        for m in (mi, mi2):
            if m and m.source:
                s = f"{self._obj(m.source).name}（{m.source}）"
                if s not in srcs:
                    srcs.append(s)
        out = {
            "metric": mref(mi),
            "period": period,
            "group_by": [dname(d) for d in dims],
            "filters": fl,
            "rules": [f"{self._obj(r).name}（{r}）" for r in rule_ids],
            "applied": list(applied),
            "masking": {"masked_columns": list(masked), "small_groups_masked": small,
                        "small_groups_omitted": omitted, "min_group_rows": min(counts.values()) if counts else None},
            "sources": srcs,
        }
        if mi2:
            out["ratio_to"] = mref(mi2)
        if cmp_p:
            out["compare_period"] = {"text": ptext(cmp_p), "label": cmp_p.label}
        return out


# ------------------------------------------------------------ 衍生指標（T-081-3B；規格 docs/specs/T-081-3-derived-metric.md）

def formula_sql(n: Node, col):
    """語法樹 → sqlglot 運算式（DM-I4：除法一律 a × 1.0 ÷ NULLIF(b, 0)）。col(項名) 給該項的欄。"""
    if n.op == "num":
        if not _NUM.fullmatch(n.value):      # 只輸出 ASCII 十進位（D-194）
            raise FormulaError(f"數字 {n.value!r} 不是 ASCII 十進位")
        return exp.Literal.number(n.value)
    if n.op == "name":
        return col(n.value)
    if n.op == "neg":
        return exp.Neg(this=exp.Paren(this=formula_sql(n.args[0], col)))
    a, b = (exp.Paren(this=formula_sql(x, col)) for x in n.args)
    if n.op == "/":
        return _div(a, b)
    return {"+": exp.Add, "-": exp.Sub, "*": exp.Mul}[n.op](this=a, expression=b)


def compute_derived(cp, full: str, period, group_by, filters, order, top, ratio_to, compare, fill_zero, limit,
                    via) -> dict:
    """衍生指標的 compute（規格 DM-S1～S6、S9～S12）：依 period_grain 切桶位，每個 項 × 桶位 用與單獨 compute 相同的
    組法（Computer._series：期間、分組、篩選、存量算法、最小分組列數）算一份，依 桶位＋分組維度 對齊後套公式。
    一段 SQL 送到 Source。"""
    from itertools import product

    from .derived import (_BUCKET_ZH, _KIND_ZH, _RATIO_ZH, BUCKET, MAX_CELLS, RESERVED, TERM_NAME, _add_months,
                          _shift_months, _shift_text, _term_kind, _walk, parse_formula)
    from .server import jsonable   # 避免循環匯入
    TIME_GRAINS = GRAINS

    store = cp.store
    obj = cp._obj(full)
    d = obj.derived
    grain = obj.period_grain
    gzh = _BUCKET_ZH.get(grain, grain)
    if obj.status != "approved":
        raise ComputeError(f"指標 {full} 還沒核可（{obj.status}），compute 只用核可過的指標")
    if ratio_to or compare:
        raise ComputeError(f"衍生指標 {full} 不支援 ratio_to、compare：衍生指標請用 period 範圍＋依 {grain} 分組比較各期"
                           "（公式本身就能寫除法）")
    via = [via] if isinstance(via, str) else _str_list(via, "via")
    group_by = [group_by] if isinstance(group_by, str) else _str_list(group_by, "group_by")
    top = None if top is None else _int(top, "top")
    limit = _int(limit, "limit")
    if top is not None and top < 1:
        raise ComputeError("top 要是正整數")
    if order is not None and not isinstance(order, str):
        raise ComputeError(f"order 要是字串（desc／asc），收到 {order!r}")
    order = (order or ("desc" if top else "")).lower()
    if order not in ("", "desc", "asc"):
        raise ComputeError("order 只能是 desc（值大到小）、asc（值小到大）或不給（依維度排序）")
    if len(set(group_by)) != len(group_by):
        raise ComputeError(f"group_by 有重複的維度：{group_by}")
    try:      # 語意檔被手改壞時也回 ComputeError，不丟未攔截例外（T813BV-1）
        ftree = parse_formula(d.formula).tree
    except FormulaError as e:
        raise ComputeError(f"衍生指標 {full} 的公式不合規則：{e}") from e
    bad = [t.name for t in d.terms if not TERM_NAME.fullmatch(t.name) or t.name in RESERVED]
    if bad:
        raise ComputeError(f"衍生指標 {full} 的項名 {bad} 不合規則（小寫英文字母開頭，只用小寫英數字與底線，最多 31 字，"
                           "且不能是保留字）；請 update 修正", terms=bad)
    cur = parse_period(period)
    if not cur:
        raise ComputeError(f"衍生指標 {full} 逐{gzh}計算，要給 period（例如 period=\"2025\" 或 \"2024..2025\"）",
                           period_grain=grain)
    bks = buckets(cur, grain)
    if len(bks) * len(d.terms) > MAX_CELLS:
        raise ComputeError(f"衍生指標 {full}：period 有 {len(bks) if len(bks) < 5000 else '太多'} 個桶位 × "
                           f"{len(d.terms)} 個項，超過 {MAX_CELLS}；請縮短 period 或改用較粗粒度")
    tgs = [g for g in group_by if g in TIME_GRAINS]
    for g in tgs:
        if g != grain:
            raise ComputeError(f"衍生指標 {full} 逐{gzh}計算，時間分組只能用 {grain}（收到 {g}）", period_grain=grain)
    if len(bks) > 1 and not tgs:
        raise ComputeError(f"衍生指標 {full} 逐{gzh}計算，period 跨了 {len(bks)} 個 {grain}；每個桶位的值不能相加，"
                           f"請在 group_by 加 \"{grain}\" 逐期查看", period_grain=grain)
    refs = [g for g in group_by if g not in TIME_GRAINS]
    if filters is not None and not isinstance(filters, dict):
        raise ComputeError("filters 要是物件：{維度: 值} 或 {維度: [值…]} 或 {維度: {\"op\": \">=\", \"value\": 值}}")
    fkeys = list((filters or {}).keys())

    # ---- 項：每個都要已核可、可計算；分組與篩選維度每個項都要到得了（DM-R9）
    def wrap(t, target, e: ComputeError) -> ComputeError:
        return ComputeError(f"項 {t.name}（{target}）：{e}", term=t.name, **e.extra)

    infos: list[dict] = []
    unreach: dict[str, list[str]] = {}
    pkg = store.package_of(full)
    for t in d.terms:
        target = store.resolve(t.metric, pkg)
        if not target or store.objects[target].kind != "metric":
            raise ComputeError(f"項 {t.name} 的指標 {t.metric} 找不到", term=t.name)
        tobj = store.objects[target]
        if tobj.status == "deprecated":
            alt = f"，改用 {tobj.replaced_by}" if tobj.replaced_by else ""
            raise ComputeError(f"項 {t.name} 的指標 {target} 已停用{alt}；請 update 衍生指標 {full}", term=t.name)
        if tobj.status != "approved":
            raise ComputeError(f"項 {t.name} 的指標 {target} 還沒核可（{tobj.status}），compute 只用核可過的指標",
                               term=t.name)
        try:
            mi = cp.metric(target)
        except ComputeError as e:
            raise wrap(t, target, e) from e
        for ref in dict.fromkeys(refs + fkeys):
            try:
                cp._dim(mi, ref, via)
            except ComputeError:
                unreach.setdefault(ref, []).append(t.name)
        infos.append({"t": t, "target": target, "mi": mi})
    if unreach:
        parts = []
        for ref, bad in unreach.items():
            ok = [i["t"].name for i in infos if i["t"].name not in bad]
            parts.append(f"維度 {ref}：" + (f"只有 {'、'.join(ok)} 到得了，" if ok else "")
                         + f"{'、'.join(bad)} 到不了")
        raise ComputeError(f"衍生指標 {full} 的分組與篩選維度要每個項都到得了（避免只篩分子沒篩分母，DM-R9）；"
                           + "；".join(parts), unreachable_terms=unreach)
    for i in infos:
        t, mi, target = i["t"], i["mi"], i["target"]
        try:
            i["dims"] = [cp._dim(mi, g, via) for g in refs]
            i["flt"] = cp._parse_filters(mi, filters, via)
            cp._check_sensitive_dims(mi, i["dims"])
            cp._check_fine(mi, i["dims"] + [x for x, _, _ in i["flt"]])
            i["mode"] = cp._snapshot_mode(mi) if mi.obj.additivity == "snapshot" else None
        except ComputeError as e:
            raise wrap(t, target, e) from e
        i["kmin"] = cp._min_group(mi)
    first = infos[0]
    ids = [x.id for x in first["dims"]]
    tnames = [i["t"].name for i in infos]
    clash = set(ids) & (RESERVED | set(tnames) | {BUCKET})
    if clash:
        raise ComputeError(f"維度 {sorted(clash)} 與結果欄位或項名同名，請改用欄位 id")
    mi0 = first["mi"]
    dialect = mi0.dialect

    # ---- 桶位：整段在今天之後的不算；還沒結束（含今天）的值給空值（A-2 預設、D-185）
    today = cp.today
    live, unfinished, not_started = [], [], []
    for b in bks:
        bp = parse_period(b)
        if bp.start > today:
            not_started.append(b)
            continue
        live.append((b, bp))
        if bp.end - timedelta(days=1) >= today:
            unfinished.append(b)

    def shifted(bp: Period, shift) -> Period:
        n = _shift_months(shift)
        s, e = _add_months(bp.start, n), _add_months(bp.end, n)
        return Period(s, e, buckets(Period(s, e, ""), grain)[0])

    params: dict = {}
    ctes: list[tuple[str, exp.Expression]] = []
    today_asof = any(":as_of" in i["mi"].obj.sql for i in infos if not i["mode"])
    if today_asof:
        params["as_of"] = time_bound(dialect, today, "", "date")
    plan: dict[tuple[str, str], dict] = {}     # (項名, 桶位) → 位移後期間、期末
    applied = [f"衍生指標：逐{gzh}計算，value＝{d.formula}（各項依桶位＋分組對齊後套公式；除法為小數除法，"
               "分母為 0 或空值時結果為空值）"]
    counts: dict[str, tuple[str, int]] = {}    # 列數欄 → (項名, 門檻)
    for i in infos:
        t, mi = i["t"], i["mi"]
        tn = t.name
        parts = []
        ca = f"{COUNT_PREFIX}{tn}" if i["kmin"] else None
        if ca:
            counts[ca] = (tn, i["kmin"])
        base_tree = cp._parse(mi.obj.sql, mi.dialect) if live else None    # 每個項只解析一次，各桶位用複本
        for b, bp in live:
            p2 = shifted(bp, t.shift)
            tag = f"{tn}_{b.lower()}"
            try:
                cp._check_per_period(mi, p2, i["dims"])
            except ComputeError as e:
                raise wrap(t, i["target"], e) from e
            pend = min(p2.end - timedelta(days=1), today)
            plan[(tn, b)] = {"period": p2, "end": pend}
            tree = base_tree.copy()
            if i["mode"] and ":as_of" in mi.obj.sql:     # 存量項：:as_of 綁位移後桶位的期末（不超過今天）
                pname = f"as_of_{tag}"
                params[pname] = time_bound(dialect, pend, "", "date")
                tree = tree.transform(lambda n, pn=pname: _param(pn) if isinstance(n, exp.Var)
                                      and n.name == ":as_of" else n)
            cname, sname = f"m_{tag}", f"s_{tag}"
            ctes.append((cname, tree))
            ctes.append((sname, cp._series(mi, cname, i["dims"], i["flt"], p2, tag, params, snap=i["mode"],
                                           count_as=ca, fprefix=f"f_{tn}_")))
            sel = exp.select(exp.Literal.string(b).as_(_id(BUCKET)),
                             *[_col(x.id).as_(_id(o)) for x, o in zip(i["dims"], ids)],
                             _col("value").as_(_id(tn)), *([_col(ca)] if ca else [])).from_(
                exp.Table(this=exp.to_identifier(sname)))
            parts.append(sel)
            if i["mode"]:
                applied.append(f"{tn}：{mi.obj.name}，存量，以 {pend.isoformat()} 計（{b} 列）")
            else:
                applied.append(f"{tn}：{mi.obj.name}，{_KIND_ZH[_term_kind(mi.obj)]}，{p2.start.isoformat()}～"
                               f"{(p2.end - timedelta(days=1)).isoformat()} 加總（{b} 列）")
        if parts:
            u = parts[0]
            for p in parts[1:]:
                u = exp.union(u, p, distinct=False)
            ctes.append((f"t_{tn}", u))
    for i in infos:
        if i["mode"]:
            name = {v: k for k, v in SNAPSHOT_MODES.items()}[i["mode"]]
            why = "snapshot_mode 宣告" if i["mi"].obj.snapshot_mode else "snapshot_field 宣告"
            note = f"存量算法：{i['target']} 用 {name}（{why}）"
            if note not in applied:
                applied.append(note)
            cross = cp._snap_cross.get(i["target"])
            if cross and cross not in applied:
                applied.append(cross)
    if today_asof:
        applied.append(f"基準日 :as_of＝{today.isoformat()}")
    if any(i["mi"].obj.value_column in cp._leaky_outputs(i["mi"]) for i in infos):
        applied.append("項的值源自機密／個資欄位，依 D-034 只提供彙總值（不遮罩）")

    keycols = [BUCKET] + ids
    sql = ""
    raw: list[list] = []
    if live:
        keys = None
        for tn in tnames:
            s = exp.select(*[_col(c) for c in keycols]).from_(exp.Table(this=exp.to_identifier(f"t_{tn}")))
            keys = s if keys is None else exp.union(keys, s, distinct=True)
        ctes.append(("k", keys))
        try:
            val = formula_sql(ftree, lambda n: _col(n, f"t_{n}"))
        except FormulaError as e:
            raise ComputeError(f"衍生指標 {full} 的公式不合規則：{e}") from e
        if unfinished:
            val = exp.Case(ifs=[exp.If(this=exp.In(this=_col(BUCKET, "k"),
                                                   expressions=[exp.Literal.string(b) for b in unfinished]),
                                       true=exp.Null())], default=val)
        res = exp.select(*[_col(c, "k") for c in keycols], *[_col(tn, f"t_{tn}") for tn in tnames],
                         val.as_(_id("value")),
                         *[_col(ca, f"t_{tn}") for ca, (tn, _) in counts.items()]).from_(_tbl("k", "k", False))
        for tn in tnames:
            res = res.join(_tbl(f"t_{tn}", f"t_{tn}", False),
                           on=_and([null_safe_eq(_col(c, f"t_{tn}"), _col(c, "k")) for c in keycols]),
                           join_type="left")
        final = exp.select("*").from_(res.subquery("r")).order_by(*[exp.Ordered(this=_col(c)) for c in keycols])
        for name, q in ctes:
            final = final.with_(name, as_=q, copy=False)   # 不每次複製整棵樹（CTE 多時是平方成本）
        sql = final.sql(dialect=parse_dialect(dialect), pretty=True)
        try:
            cols, rws = run(mi0.url, sql, params, limit=MAX_ROWS + 1)
        except Exception as e:  # noqa: BLE001
            return {"path": "compute", "error": f"執行失敗：{safe_error(e)}", "sql": sql,
                    "params": jsonable_params(params)}
        cols = list(cols)
        raw = [list(r) for r in rws]
    else:
        cols = keycols + tnames + ["value"] + list(counts)
    truncated = len(raw) > MAX_ROWS
    if truncated and (order or top or fill_zero):
        raise ComputeError(f"衍生指標 {full} 的結果超過 {MAX_ROWS} 組，不能排序／排名／補齊；請縮小 period 或分組")
    raw = raw[:MAX_ROWS]
    ix = {c: n for n, c in enumerate(cols)}

    # ---- fill_zero：範圍內每個組合都列出（非加總型，沒資料的組留空）
    if fill_zero and (tgs or ids):
        axes = [[b for b, _ in live]] + [sorted({r[ix[c]] for r in raw}, key=lambda v: (v is None, str(v)))
                                         for c in ids]
        have = {tuple(r[ix[c]] for c in keycols): r for r in raw}
        raw = [have.get(k) or [*k, *[None] * (len(cols) - len(keycols))] for k in product(*axes)]
        applied.append("fill_zero：範圍內每個組合都列出（非加總型，沒有資料的值留空）")

    # ---- 最小分組（D-070）：任一項的組太小 → 該列的該項欄與 value 回 ***
    small_rows: dict[int, set[str]] = {}
    small_terms: list[str] = []
    for n, r in enumerate(raw):
        for ca, (tn, k) in counts.items():
            if 0 < (r[ix[ca]] or 0) < k:
                small_rows.setdefault(n, set()).add(tn)
                if tn not in small_terms:
                    small_terms.append(tn)

    # ---- incomplete（DM-I5）：空值的每一列都說明原因
    tree = ftree
    incomplete: list[dict] = []
    for b in not_started:
        incomplete.append({"bucket": b, "reason": f"{b} 還沒開始（整段在今天 {today.isoformat()} 之後），不計算"})
    seen = set()
    for n, r in enumerate(raw):
        if r[ix["value"]] is not None:
            continue
        b = r[ix[BUCKET]]
        grp = {c: jsonable(r[ix[c]]) for c in ids}
        base = {"bucket": b, **({"group": grp} if ids else {})}
        if b in unfinished:
            key = (b, json.dumps(grp, ensure_ascii=False, sort_keys=True))
            if key in seen:
                continue
            seen.add(key)
            what = "、".join(f"{i['t'].name}＝{i['mi'].obj.name}" for i in infos)
            incomplete.append({**base, "reason": f"{b} {gzh}還沒結束（到 {today.isoformat()}）；"
                               f"{_RATIO_ZH.get(grain, grain)}比率只算完整期間。可以改問構成指標（{what}）"
                               f"截至 {today.isoformat()} 的值"})
            continue
        if n in small_rows:
            incomplete.append({**base, "reason": "明細列數少於最小分組門檻（D-070），不說明原因"})
            continue
        missing = [i for i in infos if r[ix[i["t"].name]] is None]
        for i in missing:
            p2 = plan[(i["t"].name, b)]["period"]
            when = "前期" if i["t"].shift is not None else "本期"
            incomplete.append({**base, "term": i["t"].name, "period": p2.label,
                               "reason": f"{when}（{p2.label}）沒有資料"})
        if missing:
            continue
        zero: list[str] = []
        _walk(tree, {tn: r[ix[tn]] for tn in tnames}, zero)
        incomplete.append({**base, "reason": f"分母為 0（{'；'.join(zero)}）" if zero else "計算結果為空值"})

    # ---- 遮罩、排序、排名、limit
    out_rows = []
    for n, r in enumerate(raw):
        r = list(r)
        if n in small_rows:
            for c in small_rows[n] | {"value"}:
                if r[ix[c]] is not None:
                    r[ix[c]] = MASK
        out_rows.append((n in small_rows, r))
    omitted = 0
    rank_col = False

    def vkey(v, desc):
        return -float(v) if desc else float(v)
    if top:
        desc = order != "asc"
        cand = [r for s, r in out_rows if not s and r[ix["value"]] is not None and r[ix["value"]] != 0]
        omitted = sum(1 for s, _ in out_rows if s)
        cand.sort(key=lambda r: vkey(r[ix["value"]], desc))
        rows, prev, rk = [], None, 0
        for pos, r in enumerate(cand, 1):
            if r[ix["value"]] != prev:
                rk, prev = pos, r[ix["value"]]
            if rk > top:
                break
            rows.append(r + [rk])
        rank_col = True
        applied.append(f"排名用 RANK（同值並列），取前 {top} 名；值為 0 或空的不列入排名"
                       + ("；明細列數少於最小分組門檻的組不參與排名、不列出（D-075）" if omitted else ""))
    elif order:
        desc = order == "desc"
        normal = [r for s, r in out_rows if not s]
        rows = (sorted([r for r in normal if r[ix["value"]] is not None], key=lambda r: vkey(r[ix["value"]], desc))
                + [r for r in normal if r[ix["value"]] is None] + [r for s, r in out_rows if s])
        if small_rows:
            applied.append("明細列數少於最小分組門檻的組排在最後（依維度排序），不依值排序")
    else:
        rows = [r for _, r in out_rows]
    limit = min(max(1, limit), MAX_ROWS)
    truncated = truncated or len(rows) > limit
    rows = rows[:limit]
    keep = [c for c in cols if c not in counts and (c != BUCKET or tgs)]
    oc = [(grain if c == BUCKET else c) for c in keep] + (["rank"] if rank_col else [])
    rows = [[r[ix[c]] for c in keep] + ([r[-1]] if rank_col else []) for r in rows]
    # 機密／個資維度（D-034）：在任一項上源自機密欄位就遮
    hidden = {o for n, o in enumerate(ids) if any(cp._sensitive(i["mi"], i["dims"][n]) for i in infos)}
    for n in range(len(ids) - 1, -1, -1):       # 代碼欄位附上代碼名稱
        dm = first["dims"][n]
        if dm.codeset and ids[n] in oc:
            p = oc.index(ids[n])
            lab = {v.code: v.label for v in cp._obj(dm.codeset).values}
            oc.insert(p + 1, f"{ids[n]}_label")
            for r in rows:
                r.insert(p + 1, lab.get(r[p]) if r[p] is not None else None)
            if ids[n] in hidden:
                hidden.add(f"{ids[n]}_label")
    masked = [c for c in oc if c in hidden]
    if masked:
        rows = [[MASK if c in hidden and v is not None else v for c, v in zip(oc, r)] for r in rows]

    # ---- 回應與出處
    tdim = Dim(grain, "time", grain=grain, path=f"衍生指標逐 {grain} 的桶位")
    dims_out = [tdim if g in TIME_GRAINS else first["dims"][refs.index(g)] for g in group_by]
    rule_ids = store.rules_for(full)
    terms_json = []
    for i in infos:
        t, m = i["t"], i["mi"].obj
        j = {"name": t.name, "metric": i["target"], "kind": _term_kind(m)}
        if i["mode"]:
            j["snapshot_mode"] = m.snapshot_mode or "last"
        if t.shift is not None:
            j["shift"] = t.shift.model_dump(exclude_none=True)
        terms_json.append(j)
    jp = jsonable_params(params)
    out = {
        "path": "compute",
        "metric": full, "name": obj.name, "aggregate": "derived",
        "definition": _first_line(obj.definition),
        "derived": {"formula": d.formula, "terms": terms_json},
        "period": cur.to_json(),
        "columns": oc, "rows": [[jsonable(v) for v in r] for r in rows], "row_count": len(rows),
        "truncated": truncated,
        "incomplete": incomplete,
        "sql": sql, "params": jp,
        "dimensions": [x.to_json() for x in dims_out],
        "rules": [f"{cp._obj(r).name}（{r}）：{cp._obj(r).statement}" for r in rule_ids],
        "applied": applied,
    }
    if masked:
        out["masked"] = masked
    kmin = min((k for _, k in counts.values()), default=None)
    shown_small = 0 if top else len(small_rows)
    if shown_small:
        out["warnings"] = [f"{shown_small} 組的項 {'、'.join(small_terms)} 明細列數少於 {kmin}（Source 的 "
                           f"min_group_rows），該列各項與 value 以 {MASK} 表示：項讀到機密欄位，組太小時彙總值可反推"
                           "個別明細（D-070）；請改用較粗的維度或放寬篩選"]
        out["small_groups_masked"] = shown_small
    if omitted:
        out.setdefault("warnings", []).append(
            f"另有 {omitted} 組的項 {'、'.join(small_terms)} 明細列數少於 {kmin}（Source 的 min_group_rows），"
            "未列入排名也不列出（D-070、D-075）")
        out["small_groups_omitted"] = omitted
    flt0 = first["flt"]
    fp = f"f_{first['t'].name}_"
    if flt0:
        out["filters"] = [{"dimension": x.id, "op": op, "value": jp.get(f"{fp}{n}")}
                          for n, (x, op, _) in enumerate(flt0)]

    def mref(f: str) -> dict:
        return {"id": f, "name": cp._obj(f).name, **citation.approval(store, f)}
    open_end = OPEN_END - timedelta(days=1)
    cterms = []
    for i in infos:
        tn = i["t"].name
        ps = []
        for b, _ in live:
            pl = plan[(tn, b)]
            txt = (f"截至 {pl['end'].isoformat()}" if i["mode"] else
                   citation.period_text(pl["period"].start, pl["period"].end - timedelta(days=1), today,
                                        OPEN_START, open_end))
            ps.append({"bucket": b, "text": txt})
        cterms.append({"name": tn, "metric": mref(i["target"]), "shift": _shift_text(i["t"].shift), "periods": ps})

    def dname(x: Dim) -> str:
        if x.kind == "time":
            return f"{x.id}（{GRAIN_NAMES.get(x.grain, x.grain)}）"
        if x.field and x.field in store.objects:
            return f"{x.id}（{cp._obj(x.field).name}）"
        return x.id
    fl = []
    for n, (x, op, _) in enumerate(flt0):
        v = jp.get(f"{fp}{n}")
        v = MASK if x.id in masked else v
        fl.append(f"{dname(x)} {op} {json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v}")
    src = mi0.source
    out["citation"] = {
        "metric": mref(full),
        "derived": {"formula": d.formula, "terms": cterms},
        "period": {"text": citation.period_text(cur.start, cur.end - timedelta(days=1), today, OPEN_START, open_end),
                   "label": cur.label, "from": cur.start.isoformat(),
                   "to": (cur.end - timedelta(days=1)).isoformat(), "as_of": None, "today": today.isoformat()},
        "group_by": [dname(x) for x in dims_out],
        "filters": fl,
        "rules": [f"{cp._obj(r).name}（{r}）" for r in rule_ids],
        "applied": list(applied),
        "masking": {"masked_columns": list(masked), "small_groups_masked": shown_small,
                    "small_groups_omitted": omitted, "min_group_rows": kmin},
        "sources": [f"{cp._obj(src).name}（{src}）"],
    }
    out["citation_text"] = citation.compute_text(out["citation"])
    return out


def physical_key(name: str) -> str:
    """實體表名比對用：去 schema、引號，小寫。"""
    return (name or "").split(".")[-1].strip('"[]`').lower()


def reads_columns(tree: exp.Expression, cols: set[str], tables: set[str]) -> bool:
    """SQL 是否讀到 cols（小寫實體欄名）；tables＝含這些欄的實體表（physical_key）。
    寫出欄名之外，也認 `別名.*`、整列參照（to_jsonb(別名)、row_to_json(別名)）與 SELECT *（COUNT(*) 不算）：
    指到 tables 的表或指不出是哪張表（子查詢別名等）都當成有讀（保守；T-024 T22V-8）。"""
    refs: dict[str, str] = {}
    for t in tree.find_all(exp.Table):
        key = physical_key(t.name)
        refs[key] = key
        if t.alias:
            refs[t.alias.lower()] = key
    has_sensitive_table = any(v in tables for v in refs.values())

    def hit(ref: str) -> bool:
        key = refs.get(ref.lower())
        return key is None or key in tables
    for c in tree.find_all(exp.Column):
        if isinstance(c.this, exp.Star):
            if not c.table or hit(c.table):
                return True
        elif c.name.lower() in cols:
            return True
        elif not c.table and c.name.lower() in refs and refs[c.name.lower()] in tables:
            return True       # 以表別名當值（整列）
    for st in tree.find_all(exp.Star):
        if isinstance(st.parent, exp.Column) or isinstance(st.parent, exp.Count):
            continue
        if has_sensitive_table:
            return True
    return False


def _int(v, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, str)) or not str(v).strip().lstrip("-").isdigit():
        raise ComputeError(f"{name} 要是整數，收到 {v!r}")
    return int(v)


def _str_list(v, name: str) -> list[str]:
    items = list(v or []) if isinstance(v, (list, tuple)) or v is None else None
    if items is None or not all(isinstance(x, str) for x in items):
        raise ComputeError(f"{name} 要是字串清單，收到 {v!r}")
    return items


def _first_line(s: str) -> str:
    return (s or "").strip().splitlines()[0] if (s or "").strip() else ""


def jsonable_params(params: dict) -> dict:
    from .server import jsonable
    return {k: ([jsonable(x) for x in v] if isinstance(v, list) else jsonable(v)) for k, v in params.items()}


def snapshot_suggestion(store, full: str, today: str | None = None) -> dict:
    """草稿或核可的存量指標：回應給人的內容（見 Computer.snapshot_suggestion；D-122 起不給單一建議）。"""
    try:
        c = Computer(store, store.package_of(full), today=today, restricted=False)
        return c.snapshot_suggestion(c.metric(full, drafts=True))
    except Exception as e:  # noqa: BLE001
        why = str(e) if isinstance(e, ComputeError) else f"{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"
        return {"mode": None, "inferred": None, "uncertain": True, "reasons": [], "options": dict(SNAPSHOT_MODE_MEANINGS),
                "question": SNAPSHOT_QUESTION, "why": no_suggestion_text(why)}


def snapshot_inference(store, full: str, today: str | None = None) -> dict:
    """內部推斷（交叉警告用，不放進回應；見 Computer._snapshot_inference）。"""
    try:
        c = Computer(store, store.package_of(full), today=today, restricted=False)
        return c._snapshot_inference(c.metric(full, drafts=True))
    except Exception as e:  # noqa: BLE001
        return {"mode": None, "inferred": None, "uncertain": False, "reasons": [], "why": str(e)}


def suggest_snapshot_mode(store, full: str, today: str | None = None) -> tuple[str | None, str]:
    """D-122：不給單一建議。propose／update／approve 擋「沒宣告」時附上三種模式的意思與判斷問題；不連線、不計算。"""
    return None, snapshot_suggestion(store, full, today)["why"]


def snapshot_cross_warnings(store) -> list[str]:
    """fly check／semantic_mcp check 用：核可的存量指標宣告的 snapshot_mode 與依 sql 推斷的不同時警告（不改數字，D-104）。
    推斷不出來時不警告（推斷只當建議）。"""
    out = []
    for full, obj in store.objects.items():
        if (obj.kind != "metric" or obj.additivity != "snapshot" or obj.status != "approved"
                or not (obj.snapshot_mode or obj.snapshot_field)):   # snapshot_field＝宣告 last，也比對（T53V-2）
            continue
        msg = _cross_text(full, obj.snapshot_mode or "last", snapshot_inference(store, full))
        if msg:
            out.append(f"{full}：{msg}")
    return out

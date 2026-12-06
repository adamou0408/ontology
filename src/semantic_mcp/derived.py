"""衍生指標（T-081-3A）：公式解析與格式驗證。規格：docs/specs/T-081-3-derived-metric.md。

衍生指標＝`kind: metric` 帶 `derived` 區塊、不寫 `sql`：用哪幾個已核可指標（項）、各取哪一期（位移）、
怎麼加減乘除（公式）。這裡只認形狀與規則，不計算（計算見 T-081-3B）。

公式文法（只認文法，不 eval、不用 sqlglot）：
    expr   := term (('+'|'-') term)*
    term   := factor (('*'|'/') factor)*
    factor := 數字 | 項名 | '(' expr ')' | '-' factor
數字只允許十進位（0.17），不允許科學記號；巢狀括號 ≤ 10 層；公式 ≤ 300 字。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_TERMS = 8
MAX_FORMULA = 300
MAX_DEPTH = 10
SHIFT_MIN, SHIFT_MAX = -60, -1
GRAINS = ("month", "quarter", "year")
TERM_NAME = re.compile(r"[a-z][a-z0-9_]{0,30}")
# 結果欄名與時間粒度名：項名會成為回應的欄名，不能撞
RESERVED = {"value", "rank", "numerator", "denominator", "compare_value", "diff", "growth",
            "day", "month", "quarter", "year"}
# 衍生指標必須不寫（維持預設值）的欄位
FORBIDDEN = {"sql": "", "time_field": None, "outputs": [], "value_column": "value", "aggregate": "sum",
             "snapshot_mode": "", "snapshot_field": None}
_SHIFT_UNIT = {"months": 0, "quarters": 1, "years": 2}
_GRAIN_RANK = {"month": 0, "quarter": 1, "year": 2}
_GRAIN_ZH = {"day": "逐日", "month": "逐月", "quarter": "逐季", "year": "逐年"}


# ---------------------------------------------------------------- 公式解析

class FormulaError(ValueError):
    """公式不合文法。訊息指出第幾個字（從 1 起算）與原因。"""


@dataclass(frozen=True)
class Node:
    op: str                          # num／name／neg／+／-／*／/
    value: str = ""                  # num 的十進位字串、name 的項名
    args: tuple = ()


@dataclass
class Formula:
    tree: Node
    names: set[str] = field(default_factory=set)


_TOKEN = re.compile(r"\s*(?:(?P<num>\d+(?:\.\d+)?)|(?P<name>[a-z][a-z0-9_]*)|(?P<op>[-+*/()]))")


def _tokens(text: str) -> list[tuple[str, str, int]]:
    out, i = [], 0
    while i < len(text):
        if text[i].isspace():
            i += 1
            continue
        m = _TOKEN.match(text, i)
        if not m:
            raise FormulaError(f"公式第 {i + 1} 個字「{text[i]}」不認得；只能用項名、數字、+ - * / 與括號")
        kind = m.lastgroup
        start = m.start(kind)
        tok = m.group(kind)
        end = m.end()
        if kind == "num" and end < len(text) and (text[end].isalnum() or text[end] in "._"):
            if text[end] in "eE":
                raise FormulaError(f"公式第 {start + 1} 個字起的數字用了科學記號；數字只允許十進位（例如 0.17）")
            raise FormulaError(f"公式第 {end + 1} 個字「{text[end]}」不能接在數字後面")
        out.append((kind, tok, start + 1))
        i = end
    return out


def parse_formula(text: str) -> Formula:
    """解析公式；不合文法丟 FormulaError。回傳語法樹與用到的項名。"""
    if not isinstance(text, str) or not text.strip():
        raise FormulaError("公式是空的")
    if len(text) > MAX_FORMULA:
        raise FormulaError(f"公式 {len(text)} 字，超過 {MAX_FORMULA} 字上限")
    toks = _tokens(text)
    pos = 0
    names: set[str] = set()

    def peek():
        return toks[pos] if pos < len(toks) else None

    def where() -> str:
        t = peek()
        return f"第 {t[2]} 個字「{t[1]}」" if t else "結尾"

    def expr(depth: int) -> Node:
        nonlocal pos
        node = term(depth)
        while (t := peek()) and t[0] == "op" and t[1] in "+-":
            pos += 1
            node = Node(t[1], args=(node, term(depth)))
        return node

    def term(depth: int) -> Node:
        nonlocal pos
        node = factor(depth)
        while (t := peek()) and t[0] == "op" and t[1] in "*/":
            pos += 1
            node = Node(t[1], args=(node, factor(depth)))
        return node

    def factor(depth: int) -> Node:
        nonlocal pos
        t = peek()
        if t is None:
            raise FormulaError(f"公式第 {len(text.rstrip())} 個字之後（結尾）少了數字、項名或左括號")
        kind, tok, at = t
        if kind == "num":
            pos += 1
            return Node("num", tok)
        if kind == "name":
            pos += 1
            names.add(tok)
            return Node("name", tok)
        if tok == "-":
            pos += 1
            return Node("neg", args=(factor(depth),))
        if tok == "(":
            if depth + 1 > MAX_DEPTH:
                raise FormulaError(f"公式第 {at} 個字：巢狀括號超過 {MAX_DEPTH} 層")
            pos += 1
            node = expr(depth + 1)
            if (c := peek()) is None or c[1] != ")":
                raise FormulaError(f"公式第 {at} 個字的左括號沒有對應的右括號（在{where()}）")
            pos += 1
            return node
        raise FormulaError(f"公式{where()}這裡應該是數字、項名或左括號")

    tree = expr(0)
    if pos < len(toks):
        raise FormulaError(f"公式{where()}多出來了（前面的算式已經完整）")
    return Formula(tree, names)


# ---------------------------------------------------------------- 格式驗證（propose／update／載入時）

def _shift_problems(name: str, shift, grain: str) -> list[str]:
    if shift is None:
        return []
    keys = [k for k in _SHIFT_UNIT if getattr(shift, k) is not None]
    if len(keys) != 1:
        return [f"項 {name} 的 shift 只能有一個鍵（years、quarters 或 months），現在有 {len(keys)} 個"]
    unit, v = keys[0], getattr(shift, keys[0])
    out = []
    if not SHIFT_MIN <= v <= SHIFT_MAX:
        out.append(f"項 {name} 的 shift {unit} 是 {v}；值要是 {SHIFT_MIN} 到 {SHIFT_MAX} 的整數")
    if grain in _GRAIN_RANK and _SHIFT_UNIT[unit] < _GRAIN_RANK[grain]:
        out.append(f"項 {name} 的 shift 單位 {unit} 比衍生指標的 period_grain（{grain}）細；"
                   f"{_GRAIN_ZH[grain]}的衍生指標不能用 {unit} 位移")
    return out


def derived_problems(store, full: str) -> list[str]:
    """衍生指標的格式錯誤（DM-R1、R3、R6 粒度、R7、R8、期間與位移、欄位表）。不是衍生指標回 []。
    項指到不存在的物件或不是指標，已由參照檢查回報，這裡略過。"""
    obj = store.objects[full]
    d = getattr(obj, "derived", None)
    if getattr(obj, "kind", "") != "metric" or d is None:
        return []
    out: list[str] = []
    wrote = [k for k, default in FORBIDDEN.items()
             if (getattr(obj, k).strip() if isinstance(getattr(obj, k), str) else getattr(obj, k)) != default]
    if wrote:
        out.append(f"衍生指標不能寫 {'、'.join(wrote)}（由伺服器依公式組 SQL，DM-R1）；請刪掉這些欄位")
    if obj.additivity != "per_period":
        out.append(f"衍生指標的 additivity 要寫 per_period（現在是 {obj.additivity}）：衍生指標一律逐桶位計算")
    if obj.period_grain not in GRAINS:
        out.append(f"衍生指標的 period_grain 只能是 month、quarter、year（現在是 {obj.period_grain}）")
    if not 1 <= len(d.terms) <= MAX_TERMS:
        out.append(f"derived.terms 要有 1～{MAX_TERMS} 項（現在 {len(d.terms)} 項）")
    seen: set[str] = set()
    for t in d.terms:
        if not TERM_NAME.fullmatch(t.name):
            out.append(f"項名「{t.name}」不合規則：名稱要是小寫英文字母開頭，只用小寫英數字與底線，最多 31 字")
        elif t.name in RESERVED:
            out.append(f"項名「{t.name}」是保留字（結果欄名或時間粒度名），請換一個")
        if t.name in seen:
            out.append(f"項名「{t.name}」重複")
        seen.add(t.name)
        out += _shift_problems(t.name, t.shift, obj.period_grain)
    try:
        f = parse_formula(d.formula)
    except FormulaError as e:
        out.append(f"derived.formula：{e}")
    else:
        for n in sorted(f.names - seen):
            out.append(f"公式用了未宣告的名稱 {n}（derived.terms 裡沒有這個項）")
        for t in d.terms:
            if t.name not in f.names:
                out.append(f"項 {t.name} 有宣告但公式沒用到")
    pkg = store.package_of(full)
    my_src = store.resolve(obj.source, pkg)
    for t in d.terms:
        target = store.resolve(t.metric, pkg)
        if target is None or store.objects[target].kind != "metric":
            continue                      # 參照檢查已回報
        m = store.objects[target]
        if target == full:
            out.append(f"項 {t.name} 不能引用自己（{full}）")
            continue
        if getattr(m, "derived", None) is not None:
            out.append(f"項 {t.name} 指到衍生指標 {target}；衍生指標不能再引用衍生指標（第一版深度 1）")
        elif m.aggregate == "ratio":
            out.append(f"項 {t.name} 指到 aggregate: ratio 的指標 {target}；請改用它的分子、分母指標當項")
        src = store.resolve(m.source, store.package_of(target))
        if src != my_src:
            out.append(f"項 {t.name} 的指標 {target} 在 Source {src or m.source}，與衍生指標的 Source "
                       f"{my_src or obj.source} 不同；第一版所有項要在同一個 Source，跨 Source 請分兩步算"
                       "（先各自 compute，再相除）")
        if m.additivity == "per_period" and m.period_grain != obj.period_grain:
            out.append(f"項 {t.name} 的指標是{_GRAIN_ZH.get(m.period_grain, m.period_grain)}，"
                       f"衍生指標是{_GRAIN_ZH.get(obj.period_grain, obj.period_grain)}")
    return out


def unapproved_terms(store, full: str, content: dict) -> list[str]:
    """DM-R10：核可衍生指標前，所有項的指標都要已核可。回傳「項名 → 指標（狀態）」說明；都核可回 []。"""
    d = (content or {}).get("derived")
    if not isinstance(d, dict):
        return []
    pkg = store.package_of(full)
    out = []
    for t in d.get("terms") or []:
        if not isinstance(t, dict):
            continue
        target = store.resolve(str(t.get("metric", "")), pkg)
        st = store.objects[target].status if target else "不存在"
        if st != "approved":
            out.append(f"項 {t.get('name')} → {target or t.get('metric')}（{st}）")
    return out

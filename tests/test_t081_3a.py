"""T-081-3A：衍生指標的格式與驗證（docs/specs/T-081-3-derived-metric.md，格式與驗證部分）。

逐條對應規格：DM-R1／I1（不寫 sql 與其他欄位）、DM-R3／I3（公式文法、未宣告、沒用到、長度、層數）、
DM-R6／I6（逐期項的粒度）、DM-R7／I7（同一 Source）、DM-R8／I8（不衍生再衍生、不引用 ratio、不引用自己）、
DM-R10／I10（核可時項都已核可）、期間與位移、欄位表、DM-S7、DM-S8、impact 列出衍生指標、DM-I12 參照閉包。
計算（compute）屬 T-081-3B，不在這裡。
"""
import sqlite3
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.derived import FormulaError, parse_formula
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools
from test_governance import setup, snapshot
from test_store import write

OK = {"status": "approved"}
FILLED = {"definition": "測試口徑", "not_": ["不是別的"], "examples": [{"question": "q", "correct": "c"}]}


def _metric(sql: str, **kw) -> dict:
    return {"source": "db", "sql": sql, "time_field": "order_date", "uses": ["orders"], **FILLED, **kw}


def build(tmp_path: Path) -> Path:
    root = setup(tmp_path)
    write(root, "core/metrics/order_cnt.yaml", {"name": "訂單筆數", **OK, **_metric(
        "SELECT d, no AS value FROM orders WHERE ok = 'Y'", aggregate="count")})
    write(root, "core/metrics/draft_amt.yaml", {"name": "草稿金額", **_metric(
        "SELECT d, amt AS value FROM orders WHERE ok = 'Y'")})
    write(root, "core/metrics/amt_ratio.yaml", {"name": "金額比率", **OK, **_metric(
        "SELECT d, amt AS value, 1 AS denominator FROM orders WHERE ok = 'Y'", aggregate="ratio")})
    write(root, "core/metrics/monthly_new.yaml", {"name": "當月新客", **OK, **_metric(
        "SELECT d, cust AS value FROM orders WHERE ok = 'Y'", aggregate="count_distinct",
        additivity="per_period", period_grain="month")})
    write(root, "core/metrics/yearly_new.yaml", {"name": "當年新客", **OK, **_metric(
        "SELECT d, cust AS value FROM orders WHERE ok = 'Y'", aggregate="count_distinct",
        additivity="per_period", period_grain="year")})
    db2 = tmp_path / "other.db"
    con = sqlite3.connect(db2)
    con.executescript("create table t(v real); insert into t values (1);")
    con.commit()
    con.close()
    write(root, "core/sources/db2.yaml", {"name": "另一個系統", "type": "database", "dialect": "sqlite",
                                          "dev_url": f"sqlite:///{db2}", **OK})
    write(root, "core/metrics/other_amt.yaml", {"name": "別系統金額", **OK, "source": "db2",
                                                "sql": "SELECT v AS value FROM t", **FILLED})
    write(root, "core/metrics/avg_order.yaml", {"name": "平均單價", **FILLED, "source": "db",
                                                "additivity": "per_period", "period_grain": "month",
                                                "derived": {"terms": [{"name": "amt", "metric": "intake"},
                                                                      {"name": "cnt", "metric": "order_cnt"}],
                                                            "formula": "amt / cnt"}})
    return root


@pytest.fixture
def root(tmp_path):
    r = build(tmp_path)
    errs = Store(r).errors()
    assert errs == [], "\n".join(map(str, errs))
    return r


def gov(root: Path, user: str = "alice") -> Governance:
    return Governance(root, "core", user=user, eval_file=root.parent / "eval" / "questions.yaml")


def derived_metric(terms=None, formula="amt / cnt", **kw) -> dict:
    terms = terms if terms is not None else [{"name": "amt", "metric": "intake"},
                                             {"name": "cnt", "metric": "order_cnt"}]
    return {"name": kw.pop("name", "每單金額"), "source": "db", **FILLED, "additivity": "per_period",
            "period_grain": "month", "derived": {"terms": terms, "formula": formula}, **kw}


def blocked(root: Path, data: dict, *needles: str, id: str = "new_d"):
    before = snapshot(root)
    res = gov(root).propose("metric", id, data)
    assert res.get("ok") is False, res
    text = "\n".join(res["errors"])
    for n in needles:
        assert n in text, text
    assert snapshot(root) == before            # 沒有寫檔
    return text


# ---------------------------------------------------------------- 公式文法（DM-R3，不 eval）

@pytest.mark.parametrize("f", ["rev / ((ta + ta_prev) / 2)", "(pti_after_tax + fin_cost * (1 - 0.17)) / ((ta + ta_prev) / 2)",
                               "-a", "a - -b", "a*b/c", " 2 * a ", "0.5"])
def test_formula_grammar_accepts(f):
    parse_formula(f)


@pytest.mark.parametrize("f,why", [
    ("", "空"), ("a +", "第"), ("a b", "第"), ("(a + b", "括號"), ("a + b)", "第"), ("a ** b", "第"),
    ("1e5 * a", "科學記號"), ("1.5E3", "科學記號"), (".5 * a", "第"), ("a % b", "%"), ("abs(a)", "第"),
    ("A + b", "A"), ("__import__('os')", "第"), ("a; b", ";"),
])
def test_formula_grammar_rejects_with_position(f, why):
    with pytest.raises(FormulaError) as e:
        parse_formula(f)
    assert why in str(e.value)


def test_formula_nesting_limit():
    parse_formula("(" * 10 + "a" + ")" * 10)
    with pytest.raises(FormulaError, match="10 層"):
        parse_formula("(" * 11 + "a" + ")" * 11)


def test_formula_returns_names():
    assert parse_formula("rev / ((ta + ta_prev) / 2)").names == {"rev", "ta", "ta_prev"}


def test_parser_does_not_use_eval():
    import ast
    tree = ast.parse((Path(__file__).resolve().parent.parent / "src/semantic_mcp/derived.py").read_text(encoding="utf-8"))
    calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert not calls & {"eval", "exec", "compile", "__import__"}
    mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
           {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any("sqlglot" in m for m in mods)


# ---------------------------------------------------------------- 合法的衍生指標

def test_valid_derived_proposes_without_sql_gap(root):
    g = gov(root)
    res = g.propose("metric", "new_d", derived_metric())
    assert res["ok"], res
    assert not any("SQL" in x for x in res.get("gaps", [])), res        # DM-I1：derived 存在時不要求 sql
    obj = g.store.objects["core.new_d"]
    assert obj.derived.formula == "amt / cnt" and [t.name for t in obj.derived.terms] == ["amt", "cnt"]
    assert not any("SQL" in p.message for p in Store(root).gaps() if p.where == "core.new_d")


def test_spec_examples_shape_with_shift(root):
    data = derived_metric(terms=[{"name": "rev", "metric": "intake"},
                                 {"name": "ta", "metric": "intake"},
                                 {"name": "ta_prev", "metric": "intake", "shift": {"years": -1}}],
                          formula="rev / ((ta + ta_prev) / 2)", period_grain="year")
    res = gov(root).propose("metric", "e7d", data)
    assert res["ok"], res
    t = Store(root).objects["core.e7d"].derived.terms[2]
    assert t.shift.years == -1


def test_impact_lists_derived_metric_and_closure(root):
    """項以 Ref["metric"] 進參照閉包：impact、刪除擋、驗收題範圍都靠它（DM-I12）。"""
    g = gov(root)
    imp = g.impact("order_cnt")
    assert "core.avg_order" in [i["id"] for i in imp["impact"]] and imp["can_delete"] is False
    s = Store(root)
    assert "core.order_cnt" in s.closure("core.avg_order") and "core.intake" in s.closure("core.avg_order")
    assert g.delete("order_cnt").get("ok") is not True


def test_get_shows_formula_and_terms(root):
    t = Tools(Store(root), "core", today="2026-12-01")
    r = t.get("avg_order")
    assert r["derived"]["formula"] == "amt / cnt"
    assert [x["name"] for x in r["derived"]["terms"]] == ["amt", "cnt"]


# ---------------------------------------------------------------- DM-S7：DM-R3、R7、R8 各一個錯誤 yaml

def test_s7_r3_undeclared_name(root):
    blocked(root, derived_metric(formula="amt / avg_ta"), "未宣告", "avg_ta")


def test_s7_r7_other_source(root):
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake"}, {"name": "fx", "metric": "other_amt"}],
                                 formula="amt / fx"), "fx", "Source", "兩步")


def test_s7_r8_derived_of_derived(root):
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake"}, {"name": "avg", "metric": "avg_order"}],
                                 formula="amt / avg"), "avg", "衍生")


# ---------------------------------------------------------------- DM-R3 其他

def test_unused_term(root):
    blocked(root, derived_metric(formula="amt * 2"), "cnt", "沒用到")


def test_formula_syntax_error_blocked(root):
    blocked(root, derived_metric(formula="amt / (cnt"), "公式")


def test_formula_too_long(root):
    blocked(root, derived_metric(formula="amt / cnt" + " + 0" * 100), "300")


def test_formula_too_deep(root):
    blocked(root, derived_metric(formula="(" * 11 + "amt / cnt" + ")" * 11), "10 層")


# ---------------------------------------------------------------- DM-R8 其他

def test_ratio_metric_term(root):
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake"}, {"name": "r", "metric": "amt_ratio"}],
                                 formula="amt / r"), "r", "ratio")


def test_self_reference(root):
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake"}, {"name": "me", "metric": "new_d"}],
                                 formula="amt / me"), "自己")


def test_missing_metric_and_wrong_kind(root):
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake"}, {"name": "x", "metric": "no_such"}],
                                 formula="amt / x"), "no_such")
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake"}, {"name": "x", "metric": "orders"}],
                                 formula="amt / x"), "metric")


# ---------------------------------------------------------------- DM-R1 / I1：不該寫的欄位

@pytest.mark.parametrize("field,value", [
    ("sql", "SELECT 1 AS value"), ("time_field", "order_date"), ("outputs", [{"column": "d"}]),
    ("value_column", "amt"), ("aggregate", "count"), ("snapshot_mode", "last"),
])
def test_forbidden_fields(root, field, value):
    blocked(root, derived_metric(**{field: value}), field)


def test_additivity_must_be_per_period(root):
    blocked(root, derived_metric(additivity="additive"), "per_period", "逐桶位")


def test_period_grain_day_rejected(root):
    blocked(root, derived_metric(period_grain="day"), "period_grain")


# ---------------------------------------------------------------- DM-R6 / I6：逐期項的粒度

def test_per_period_term_grain_mismatch(root):
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake"}, {"name": "nc", "metric": "yearly_new"}],
                                 formula="amt / nc"), "項 nc 的指標是逐年，衍生指標是逐月")


def test_per_period_term_same_grain_ok(root):
    res = gov(root).propose("metric", "new_d", derived_metric(
        terms=[{"name": "amt", "metric": "intake"}, {"name": "nc", "metric": "monthly_new"}], formula="amt / nc"))
    assert res["ok"], res


# ---------------------------------------------------------------- 項名與數量

@pytest.mark.parametrize("name,why", [("Amt", "名稱"), ("1a", "名稱"), ("value", "保留"), ("year", "保留"),
                                      ("numerator", "保留"), ("a" * 32, "名稱")])
def test_term_name_rules(root, name, why):
    blocked(root, derived_metric(terms=[{"name": name, "metric": "intake"}, {"name": "cnt", "metric": "order_cnt"}],
                                 formula=f"{name if name.islower() and name.isidentifier() else 'x'} / cnt"), why)


def test_duplicate_term_name(root):
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake"}, {"name": "amt", "metric": "order_cnt"}],
                                 formula="amt / amt"), "重複")


def test_term_count_limits(root):
    blocked(root, derived_metric(terms=[], formula="1"), "1～8")
    many = [{"name": f"t{i}", "metric": "intake"} for i in range(9)]
    blocked(root, derived_metric(terms=many, formula=" + ".join(t["name"] for t in many)), "1～8")


# ---------------------------------------------------------------- 位移

def test_shift_finer_than_grain(root):
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake", "shift": {"months": -1}},
                                        {"name": "cnt", "metric": "order_cnt"}], period_grain="year"), "細")


@pytest.mark.parametrize("shift", [{"years": 0}, {"years": 1}, {"months": -61}])
def test_shift_range(root, shift):
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake", "shift": shift},
                                        {"name": "cnt", "metric": "order_cnt"}]), "-60")


def test_shift_exactly_one_key(root):
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake", "shift": {"years": -1, "months": -1}},
                                        {"name": "cnt", "metric": "order_cnt"}]), "一個鍵")
    blocked(root, derived_metric(terms=[{"name": "amt", "metric": "intake", "shift": {"weeks": -1}},
                                        {"name": "cnt", "metric": "order_cnt"}]), "weeks")


def test_monthly_shift_years_ok(root):
    """DM-S11 的形狀（月度衍生、shift years -1）在格式上合法。"""
    res = gov(root).propose("metric", "new_d", derived_metric(
        terms=[{"name": "amt", "metric": "intake"}, {"name": "ly", "metric": "intake", "shift": {"years": -1}}],
        formula="amt / ly"))
    assert res["ok"], res


# ---------------------------------------------------------------- update 也擋；fly check 報錯

def test_update_blocks_bad_formula(root):
    g = gov(root)
    before = snapshot(root)
    res = g.update("avg_order", {"derived": {"terms": [{"name": "amt", "metric": "intake"},
                                                        {"name": "cnt", "metric": "order_cnt"}],
                                              "formula": "amt / nope"}})
    assert res["ok"] is False and any("nope" in e for e in res["errors"])
    assert snapshot(root) == before


def test_store_load_reports_errors_for_fly_check(root):
    write(root, "core/metrics/bad_d.yaml", {"name": "壞的", **derived_metric(formula="amt / zz", name="壞的")})
    errs = [str(p) for p in Store(root).errors()]
    assert any("bad_d" in e and "zz" in e for e in errs), errs


# ---------------------------------------------------------------- DM-S8 / DM-R10：核可時項都要已核可

def test_s8_approve_rejected_when_term_is_draft(root):
    g = gov(root)
    assert g.propose("metric", "new_d", derived_metric(
        terms=[{"name": "rev", "metric": "draft_amt"}, {"name": "cnt", "metric": "order_cnt"}],
        formula="rev / cnt"))["ok"]
    res = gov(root, "bob").approve("new_d")
    assert res["ok"] is False, res
    assert "rev" in res["error"] and "draft_amt" in res["error"] and "draft" in res["error"]
    assert Store(root).objects["core.new_d"].status == "draft"


def test_approve_with_all_terms_approved_passes_term_check(root):
    g = gov(root)
    assert g.propose("metric", "new_d", derived_metric())["ok"]
    res = gov(root, "bob").approve("new_d")
    assert res.get("ok") is True or "項" not in res.get("error", ""), res

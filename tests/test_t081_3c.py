"""T-081-3C：衍生指標文件與收尾（T813BV-1／2、錯誤訊息附格式範例、文件章節）。沿用 test_t081_3b 的中性小語意（SQLite）。"""
from pathlib import Path

import pytest
from test_t081_3b import root, tools  # noqa: F401  （root 是 fixture）

from semantic_mcp import Store
from semantic_mcp.derived import FORMAT_EXAMPLE, derived_problems
from semantic_mcp.server import Tools

REPO = Path(__file__).resolve().parent.parent
TODAY = "2026-12-01"


def _broken(root, mid: str, **change) -> Tools:
    st = Store(root)
    d = st.objects[next(k for k in st.objects if k.endswith("." + mid) or k.endswith("/" + mid) or k == mid)].derived
    for k, v in change.items():
        if k == "term0_name":
            d.terms[0].name = v
        else:
            setattr(d, k, v)
    return Tools(st, "d", today=TODAY)


# ---- T813BV-1：語意檔被手改壞時 compute 回錯誤，不丟例外
@pytest.mark.parametrize("formula", ["rev /", "rev / ((ta + ta_prev) / 2", "rev ^ 2", "rev / 1e3"])
def test_bad_formula_is_compute_error(root, formula):
    res = _broken(root, "turnover", formula=formula).compute("turnover", period="2025")
    assert "error" in res and "公式" in res["error"]


def test_bad_term_name_is_compute_error(root):
    res = _broken(root, "turnover", term0_name='x" FROM t --').compute("turnover", period="2025")
    assert "error" in res and "項名" in res["error"]


# ---- T813BV-2：list_dimensions(衍生指標) 回各項共通的維度
def test_list_dimensions_derived_common(root):
    res = tools(root).list_dimensions("big_share")           # big_cnt、order_cnt 同在銷售表，維度相同
    assert "error" not in res, res
    ids = [d["id"] for d in res["dimensions"]]
    assert "cust_region" in ids and "year" in ids
    assert res["aggregate"] == "derived" and [t["name"] for t in res["terms"]] == ["big", "cnt"]


def test_list_dimensions_derived_intersection(root):
    res = tools(root).list_dimensions("turnover")            # 資產（餘額表）到不了客戶地區
    assert "error" not in res, res
    ids = [d["id"] for d in res["dimensions"]]
    assert "cust_region" not in ids and ids[0] == "year"


def test_list_dimensions_derived_term_problem(root):
    res = tools(root).list_dimensions("draft_d")             # 項是草稿
    assert "error" in res and "rev" in res["error"]


def test_list_dimensions_plain_metric_unchanged(root):
    res = tools(root).list_dimensions("revenue")
    assert "dimensions" in res and res["aggregate"] != "derived"


# ---- 錯誤訊息與 guide 附格式範例
def test_problem_message_has_format_example(root):
    st = Store(root)
    st.objects[next(k for k in st.objects if k.endswith("turnover"))].additivity = "additive"
    msgs = derived_problems(st, next(k for k in st.objects if k.endswith("turnover")))
    assert msgs and "格式範例" in msgs[0] and "formula" in msgs[0]


def test_guide_propose_has_derived_format():
    from semantic_mcp import onboarding
    assert "derived" in FORMAT_EXAMPLE
    src = Path(onboarding.__file__).read_text(encoding="utf-8")
    assert "derived_metric_format" in src and "FORMAT_EXAMPLE" in src


def test_guide_propose_runtime(root):
    t = tools(root)
    from semantic_mcp.onboarding import Caller, topic_body
    import inspect
    assert "derived_metric_format" in inspect.getsource(topic_body)
    assert Caller is not None


# ---- 文件
def test_docs_cover_derived():
    sg = (REPO / "docs/semantic-guide.md").read_text(encoding="utf-8")
    ag = (REPO / "docs/analyst-guide.md").read_text(encoding="utf-8")
    for needle in ("衍生指標", "period_grain", "shift: {years: -1}", "期末", "jcic_e7d", "pti / ((eq + eq_prev) / 2)",
                   "(ta - ta_prev) / ta_prev", "常見錯誤訊息對照", "項名「"):
        assert needle in sg, needle
    for needle in ("衍生指標", "shift: {years: -1}", "rev / ((ta + ta_prev) / 2)", "(ta - ta_prev) / ta_prev"):
        assert needle in ag, needle

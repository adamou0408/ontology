"""T-081-3B：衍生指標的 compute（docs/specs/T-081-3-derived-metric.md 計算部分）。

逐條對應規格：DM-S1／S2（finance 的 E7、P6 用測試內建的衍生指標定義，與既有 jcic_e7、jcic_p6 比對；examples/finance 不改，
fin_gl 只讀，連不上就略過）、DM-S3（跨桶位、前期缺值 incomplete）、DM-S4（DM-I2：項＝單獨 compute）、DM-S5（DM-I4：
count ÷ count 是小數）、DM-S6（分母 0）、DM-S9（細粒度限制與單獨 compute 相同）、DM-S10（項口徑改了、快取不回舊值）、
DM-S11（月度同期位移）、DM-S12（未結束桶位空值、D-185 替代問法）；另含 DM-R9（維度每個項都到得了）、ratio_to／compare
拒絕、桶位 × 項上限、項停用／未核可／存量沒宣告算法、遮罩（最小分組）、citation、context 簡報（D-193）、
T813AV-1（數字只收 ASCII）。中性小語意用 SQLite。
"""
import shutil
import sqlite3
from pathlib import Path

import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.audit import AuditLog
from semantic_mcp.auth import AuthTable, ToolHook, hash_token
from semantic_mcp.compute import Computer
from semantic_mcp.derived import FormulaError, parse_formula
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools
from test_store import write
from test_t012_verify import _auth

REPO = Path(__file__).resolve().parent.parent
TODAY = "2026-12-01"
OK = {"status": "approved"}
META = {"definition": "測試口徑", "not_": ["不是別的"], "examples": [{"question": "q", "correct": "c"}], **OK}


def _db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript("""
        create table customers(cust text, region text);
        create table sales(id integer, d text, cust text, amt real, fee real, qty integer, price real);
        create table bal(prd text, acct text, bal real);
        insert into customers values ('C1','N'),('C2','N'),('C3','S');
        insert into sales values
          (1,'2024-03-01','C1',100,0,1,100),(2,'2024-11-05','C1',100,0,1,100),(3,'2024-06-01','C2',150,0,1,150),
          (4,'2025-02-01','C1',300,10,3,100),(5,'2025-05-01','C2',100,5,1,100),(6,'2025-07-01','C3',200,5,2,100),
          (7,'2025-11-10','C1',40,0,1,40),(8,'2026-03-01','C2',500,9,5,100);
        insert into bal values ('202406','A1',999),('202412','A1',1000),('202412','A2',600),
          ('202512','A1',1200),('202512','A2',800),('202611','A1',1500);
    """)
    con.commit()
    con.close()


def build(tmp_path: Path) -> Path:
    db = tmp_path / "d.db"
    _db(db)
    r = tmp_path / "sem"
    write(r, "d/package.yaml", {"description": "衍生指標計算測試"})
    write(r, "d/sources/db.yaml", {"name": "資料庫", "type": "database", "dialect": "sqlite",
                                   "dev_url": f"sqlite:///{db}", **OK})
    write(r, "d/types/ymd.yaml", {"name": "日期", "format": "YYYY-MM-DD", **OK})
    write(r, "d/types/ym.yaml", {"name": "年月", "format": "YYYYMM", **OK})
    write(r, "d/types/cust_id.yaml", {"name": "客戶編號", **OK})
    write(r, "d/tables/sales.yaml", {"name": "銷售", "source": "db", "physical": "sales", "grain": "一筆", "keys": ["id"],
                                     **OK})
    write(r, "d/tables/customers.yaml", {"name": "客戶", "source": "db", "physical": "customers", "grain": "一位",
                                         "keys": ["cust"], **OK})
    write(r, "d/tables/bal.yaml", {"name": "月底餘額", "source": "db", "physical": "bal", "grain": "一月一科目",
                                   "keys": ["prd", "acct"], **OK})
    for fid, t, c, extra in [
        ("sale_date", "sales", "d", {"semantic_type": "ymd"}),
        ("sale_cust", "sales", "cust", {"semantic_type": "cust_id"}),
        ("sale_price", "sales", "price", {"sensitivity": "confidential"}),
        ("cust_key", "customers", "cust", {"semantic_type": "cust_id"}),
        ("cust_region", "customers", "region", {}),
        ("bal_prd", "bal", "prd", {"semantic_type": "ym"}),
    ]:
        write(r, f"d/fields/{fid}.yaml", {"name": fid, "table": t, "column": c, "meaning": fid, **extra, **OK})
    write(r, "d/relations/sale_cust_link.yaml", {"name": "銷售 → 客戶", "from_fields": ["sale_cust"],
                                                 "to_fields": ["cust_key"], "cardinality": "n-1", "use_when": "x",
                                                 **OK})
    write(r, "d/rules/all_sales.yaml", {"name": "銷售全收", "statement": "銷售都算", "applies_to": ["sales"], **OK})
    sale = "SELECT s.d AS doc_date, s.cust AS cust_id, {v} FROM sales s"
    outs = [{"column": "doc_date", "type": "ymd"}, {"column": "cust_id", "type": "cust_id"}, {"column": "value"}]

    def flow(mid, name, v, **kw):
        write(r, f"d/metrics/{mid}.yaml", {"name": name, "source": "db", "sql": sale.format(v=v) + kw.pop("where", ""),
                                           "time_field": "sale_date", "outputs": outs, "uses": ["sales"],
                                           **META, **kw})
    flow("revenue", "營收", "s.amt AS value")
    flow("fee", "手續費", "s.fee AS value")
    flow("cost", "成本", "s.qty * s.price AS value")
    flow("order_cnt", "筆數", "s.id AS value", aggregate="count")
    flow("big_cnt", "大單筆數", "s.id AS value", aggregate="count", where=" WHERE s.amt >= 200")
    flow("draft_rev", "草稿營收", "s.amt AS value", status="draft")
    flow("old_rev", "舊營收", "s.amt AS value", status="deprecated", replaced_by="revenue")
    write(r, "d/metrics/assets.yaml", {
        "name": "資產", "source": "db", "sql": "SELECT b.prd AS prd, b.acct AS acct, b.bal AS value FROM bal b",
        "time_field": "bal_prd", "outputs": [{"column": "prd", "type": "ym"}, {"column": "acct"}, {"column": "value"}],
        "additivity": "snapshot", "snapshot_field": "bal_prd", "uses": ["bal"], **META})
    write(r, "d/metrics/assets_nomode.yaml", {
        "name": "資產（沒宣告算法）", "source": "db", "sql": "SELECT b.prd AS prd, b.bal AS value FROM bal b",
        "time_field": "bal_prd", "outputs": [{"column": "prd", "type": "ym"}, {"column": "value"}],
        "additivity": "snapshot", "uses": ["bal"], **META})

    def derived(mid, name, terms, formula, grain="year"):
        write(r, f"d/metrics/{mid}.yaml", {"name": name, "source": "db", "additivity": "per_period",
                                           "period_grain": grain, "derived": {"terms": terms, "formula": formula},
                                           **META})
    derived("turnover", "資產週轉率", [{"name": "rev", "metric": "revenue"}, {"name": "ta", "metric": "assets"},
                                       {"name": "ta_prev", "metric": "assets", "shift": {"years": -1}}],
            "rev / ((ta + ta_prev) / 2)")
    derived("big_share", "大單比例", [{"name": "big", "metric": "big_cnt"}, {"name": "cnt", "metric": "order_cnt"}],
            "big / cnt")
    derived("fee_ratio", "營收手續費倍數", [{"name": "rev", "metric": "revenue"}, {"name": "f", "metric": "fee"}],
            "rev / f")
    derived("yoy_m", "月營收對去年同月", [{"name": "rev", "metric": "revenue"},
                                          {"name": "rev_ly", "metric": "revenue", "shift": {"years": -1}}],
            "rev / rev_ly", grain="month")
    derived("cost_share", "成本占營收", [{"name": "c", "metric": "cost"}, {"name": "rev", "metric": "revenue"}],
            "c / rev")
    derived("net", "營收淨額", [{"name": "rev", "metric": "revenue"}, {"name": "f", "metric": "fee"}],
            "rev - f * (1 - 0.5)")
    derived("draft_d", "用草稿項", [{"name": "rev", "metric": "draft_rev"}], "rev * 1")
    derived("dep_d", "用停用項", [{"name": "rev", "metric": "old_rev"}], "rev * 1")
    derived("nomode_d", "用沒宣告算法的存量", [{"name": "a", "metric": "assets_nomode"}], "a * 1")
    return r


@pytest.fixture
def root(tmp_path):
    r = build(tmp_path)
    errs = Store(r).errors()
    assert errs == [], "\n".join(map(str, errs))
    return r


def tools(root: Path) -> Tools:
    return Tools(Store(root), "d", today=TODAY)


def ok(res: dict) -> dict:
    assert "error" not in res, res
    assert res["path"] == "compute"
    return res


def col(res: dict, name: str) -> list:
    i = res["columns"].index(name)
    return [r[i] for r in res["rows"]]


# ---------------------------------------------------------------- DM-S4／DM-I2：項＝單獨 compute

def test_s4_terms_equal_single_compute(root):
    t = tools(root)
    res = ok(t.compute("turnover", period="2025"))
    assert res["aggregate"] == "derived"
    assert res["columns"] == ["rev", "ta", "ta_prev", "value"]
    rev, ta, ta_prev, value = res["rows"][0]
    assert rev == ok(t.compute("revenue", period="2025"))["rows"][0][0] == 640
    assert ta == ok(t.compute("assets", period="2025"))["rows"][0][0] == 2000
    assert ta_prev == ok(t.compute("assets", period="2024"))["rows"][0][0] == 1600
    assert value == pytest.approx(640 / ((2000 + 1600) / 2), rel=1e-9)
    assert res["incomplete"] == []
    assert res["derived"]["formula"] == "rev / ((ta + ta_prev) / 2)"
    assert res["derived"]["terms"][2] == {"name": "ta_prev", "metric": "d.assets", "kind": "snapshot",
                                          "snapshot_mode": "last", "shift": {"years": -1}}
    assert res["derived"]["terms"][0]["kind"] == "additive"


def test_s4_terms_with_group_and_filter_equal_single_compute(root):
    t = tools(root)
    res = ok(t.compute("big_share", period="2025", group_by=["cust_region"], filters={"cust_region": ["N", "S"]}))
    assert res["columns"][:3] == ["cust_region", "big", "cnt"]
    single_big = ok(t.compute("big_cnt", period="2025", group_by=["cust_region"], filters={"cust_region": ["N", "S"]}))
    single_cnt = ok(t.compute("order_cnt", period="2025", group_by=["cust_region"],
                              filters={"cust_region": ["N", "S"]}))
    assert {r[0]: r[1] for r in res["rows"]} == {r[0]: r[1] for r in single_big["rows"]}
    assert {r[0]: r[2] for r in res["rows"]} == {r[0]: r[1] for r in single_cnt["rows"]}
    assert res["filters"][0]["dimension"] == "cust_region"


def test_one_sql_sent(root, monkeypatch):
    import ast

    import semantic_mcp.compute as cm
    import semantic_mcp.derived as dv
    calls = []
    real = cm.run
    monkeypatch.setattr(cm, "run", lambda *a, **k: calls.append(a[1]) or real(*a, **k))
    ok(tools(root).compute("turnover", period="2024..2025", group_by=["year"]))
    assert len(calls) == 1 and "NULLIF" in calls[0].upper()
    for mod in (cm, dv):                                       # 不用 eval（任務單注意事項）
        tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
        assert not [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                    and n.func.id in ("eval", "exec", "compile")]


# ---------------------------------------------------------------- DM-S3：跨桶位、前期缺值

def test_s3_two_buckets_prev_missing(root):
    res = ok(tools(root).compute("turnover", period="2024..2025", group_by=["year"]))
    assert res["columns"] == ["year", "rev", "ta", "ta_prev", "value"]
    assert [r[0] for r in res["rows"]] == ["2024", "2025"]
    assert res["rows"][0][3] is None and res["rows"][0][4] is None          # 2024：ta_prev（2023）沒有資料
    assert res["rows"][1][4] == pytest.approx(640 / 1800, rel=1e-9)
    assert res["incomplete"] == [{"bucket": "2024", "term": "ta_prev", "period": "2023",
                                  "reason": "前期（2023）沒有資料"}]
    assert any("ta_prev：資產，存量，以 2024-12-31 計（2025 列）" == a for a in res["applied"])


def test_multi_bucket_requires_time_group(root):
    res = tools(root).compute("turnover", period="2024..2025")
    assert "error" in res and "group_by" in res["error"] and "year" in res["error"]


def test_time_group_must_equal_grain(root):
    res = tools(root).compute("turnover", period="2025", group_by=["month"])
    assert "error" in res and "year" in res["error"]


def test_period_required(root):
    assert "period" in tools(root).compute("turnover")["error"]


# ---------------------------------------------------------------- DM-S5／DM-I4：小數除法

def test_s5_count_over_count_is_decimal(root):
    res = ok(tools(root).compute("big_share", period="2025"))
    assert res["rows"][0] == [2, 4, 0.5]
    assert "1.0" in res["sql"]


def test_constant_in_formula(root):
    res = ok(tools(root).compute("net", period="2025"))
    assert res["rows"][0][-1] == pytest.approx(640 - 20 * 0.5)


# ---------------------------------------------------------------- DM-S6：分母為 0

def test_s6_zero_denominator(root):
    res = ok(tools(root).compute("fee_ratio", period="2024"))
    assert res["rows"][0] == [350, 0, None]
    assert res["incomplete"] == [{"bucket": "2024", "reason": "分母為 0（f）"}]


# ---------------------------------------------------------------- DM-S11：月度、同期位移

def test_s11_monthly_same_month_last_year(root):
    t = tools(root)
    res = ok(t.compute("yoy_m", period="202511"))
    assert res["rows"][0] == [40, 100, 0.4]
    assert res["rows"][0][1] == ok(t.compute("revenue", period="202411"))["rows"][0][0]
    assert any("rev_ly：營收，可加，2024-11-01～2024-11-30 加總（202511 列）" == a for a in res["applied"])


# ---------------------------------------------------------------- DM-S12：未結束、還沒開始（A-2 預設、D-185）

def test_s12_unfinished_bucket_null_with_reason(root):
    res = ok(tools(root).compute("turnover", period="2026"))
    assert res["rows"][0][-1] is None
    assert res["rows"][0][0] == 500                                         # 項照算，只有 value 空值
    (inc,) = res["incomplete"]
    assert inc["bucket"] == "2026"
    assert "2026 年還沒結束（到 2026-12-01）" in inc["reason"] and "年度比率只算完整期間" in inc["reason"]
    assert "構成指標" in inc["reason"] and "rev＝營收" in inc["reason"]


def test_not_started_bucket_skipped(root):
    res = ok(tools(root).compute("turnover", period="2026..2027", group_by=["year"]))
    assert [r[0] for r in res["rows"]] == ["2026"]
    assert {"bucket": "2027", "reason": "2027 還沒開始（整段在今天 2026-12-01 之後），不計算"} in res["incomplete"]


def test_all_buckets_future_no_sql(root):
    res = ok(tools(root).compute("turnover", period="2027"))
    assert res["rows"] == [] and res["sql"] == "" and res["incomplete"][0]["bucket"] == "2027"


def test_null_rows_always_explained(root):
    """DM-I5：結果空值的每一列在 incomplete 都有原因。"""
    t = tools(root)
    for m, p in [("turnover", "2024..2026"), ("fee_ratio", "2024..2026"), ("yoy_m", "202501..202512")]:
        g = "month" if m == "yoy_m" else "year"
        res = ok(t.compute(m, period=p, group_by=[g]))
        nulls = {r[0] for r in res["rows"] if r[-1] is None}
        assert nulls <= {x["bucket"] for x in res["incomplete"]}, (m, res["incomplete"])


# ---------------------------------------------------------------- DM-R9：維度每個項都到得了

def test_r9_filter_dimension_unreachable_rejected(root):
    res = tools(root).compute("turnover", period="2025", filters={"cust_id": "C1"})
    assert "error" in res
    assert "rev 到得了" in res["error"] and "ta、ta_prev 到不了" in res["error"]
    assert res["unreachable_terms"] == {"cust_id": ["ta", "ta_prev"]}


def test_r9_group_dimension_unreachable_rejected(root):
    res = tools(root).compute("turnover", period="2025", group_by=["cust_region"])
    assert "error" in res and "到不了" in res["error"]


# ---------------------------------------------------------------- 拒絕

@pytest.mark.parametrize("kw", [{"ratio_to": "revenue"}, {"compare": "2024"}])
def test_ratio_to_and_compare_rejected(root, kw):
    res = tools(root).compute("turnover", period="2025", **kw)
    assert "衍生指標請用 period 範圍＋依 year 分組比較各期" in res["error"]


def test_bucket_times_terms_limit(root):
    res = tools(root).compute("yoy_m", period="202001..202512", group_by=["month"])   # 72 × 2 = 144
    assert "超過 120" in res["error"] and "縮短 period" in res["error"]


def test_term_draft_rejected(root):
    res = tools(root).compute("draft_d", period="2025")
    assert "項 rev" in res["error"] and "還沒核可" in res["error"]


def test_term_deprecated_rejected(root):
    res = tools(root).compute("dep_d", period="2025")
    assert "項 rev 的指標 d.old_rev 已停用，改用 revenue；請 update 衍生指標 d.dep_d" == res["error"]


def test_term_snapshot_without_mode_rejected_with_term_name(root):
    res = tools(root).compute("nomode_d", period="2025")
    assert res["error"].startswith("項 a（d.assets_nomode）：") and "D-104" in res["error"]


def test_derived_metric_not_usable_as_ratio_to(root):
    res = tools(root).compute("revenue", period="2025", ratio_to="turnover")
    assert "衍生指標" in res["error"]


# ---------------------------------------------------------------- DM-S9：遮罩（細粒度、最小分組）

def test_s9_restricted_fine_dim_same_rejection(root):
    s = Store(root)
    single = Computer(s, "d", TODAY, restricted=True).compute("cost", period="2025", group_by=["cust_id"])
    both = Computer(s, "d", TODAY, restricted=True).compute("cost_share", period="2025", group_by=["cust_id"])
    assert "error" in single and "error" in both
    assert both["error"] == f"項 c（d.cost）：{single['error']}"
    assert both["fine_grained"] == single["fine_grained"]


def test_min_group_masks_term_and_value(root):
    s = Store(root)
    res = ok(Computer(s, "d", TODAY, restricted=True).compute("cost_share", period="2025",
                                                              group_by=["cust_region"]))
    by = {r[0]: r for r in res["rows"]}
    assert by["S"][1:] == ["***", 200, "***"]                  # S 只有 1 筆：成本項與 value 遮；營收項不讀機密
    assert by["N"][1] == 300 * 1 + 100 + 40 and by["N"][3] == pytest.approx(440 / 440)
    assert res["small_groups_masked"] == 1 and "項 c" in res["warnings"][0]
    assert not any(c.startswith("__rows_") for c in res["columns"])


# ---------------------------------------------------------------- 排序、排名、fill_zero

def test_order_and_top(root):
    t = tools(root)
    res = ok(t.compute("big_share", period="2025", group_by=["cust_id"], order="asc"))
    vals = [r[-1] for r in res["rows"]]
    assert vals == sorted(v for v in vals if v is not None) + [None]       # C2 沒有大單：value 空值排最後
    res = ok(t.compute("big_share", period="2025", group_by=["cust_id"], top=1))
    assert res["columns"][-1] == "rank" and [r[0] for r in res["rows"]] == ["C3"]


def test_fill_zero_lists_every_bucket(root):
    res = ok(tools(root).compute("yoy_m", period="202509..202512", group_by=["month"], fill_zero=True))
    assert [r[0] for r in res["rows"]] == ["202509", "202510", "202511", "202512"]


# ---------------------------------------------------------------- 規則、citation（DM-R11、T-072）

def test_rules_and_citation(root):
    res = ok(tools(root).compute("turnover", period="2025"))
    assert any("銷售全收" in r for r in res["rules"])                      # 規則經參照閉包（項 revenue）
    c = res["citation"]
    assert c["derived"]["formula"] == "rev / ((ta + ta_prev) / 2)"
    names = [x["name"] for x in c["derived"]["terms"]]
    assert names == ["rev", "ta", "ta_prev"]
    assert c["derived"]["terms"][2]["periods"] == [{"bucket": "2025", "text": "截至 2024-12-31"}]
    lines = res["citation_text"].split("\n")
    assert len(lines) == 5
    assert "資產週轉率（d.turnover）" in lines[0] and "公式：rev / ((ta + ta_prev) / 2)" in lines[0]
    assert lines[1].startswith("項：rev＝營收（d.revenue）") and "ta_prev＝資產（d.assets）" in lines[1]
    assert "截至 2024-12-31" in lines[1] and "2025-01-01～2025-12-31" in lines[1]


def test_plain_citation_unchanged(root):
    res = ok(tools(root).compute("revenue", period="2025"))
    assert len(res["citation_text"].split("\n")) == 4


# ---------------------------------------------------------------- D-193：context 簡報

def test_context_shows_formula_and_terms(root):
    md = tools(root).context("資產週轉率")["markdown"]
    sec = md.split("## 指標：資產週轉率（d.turnover）")[1].split("\n## ")[0]
    assert "彙總：sum" not in sec
    assert "value＝`rev / ((ta + ta_prev) / 2)`" in sec and "逐年計算" in sec
    assert "ta_prev＝資產（d.assets），前 1 年" in sec and "rev＝營收（d.revenue），本期" in sec


# ---------------------------------------------------------------- DM-S10：項口徑改了，快取不回舊值

def test_s10_term_change_no_stale_cache(root, tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_RATE_LIMIT_PER_MIN", "0")
    t = tools(root)
    g = Governance(root, "d", user=None, tools=t)
    table = AuthTable.load(_auth(tmp_path / "auth.yaml", [
        {"name": "ana", "token_sha256": hash_token("t-ana"), "role": "analyst", "read": ["*"]}]))
    hook = ToolHook("d", AuditLog(tmp_path / "audit.jsonl"), table, g)
    hook.identity = lambda: "ana"

    def compute(metric, period=None, group_by=None, filters=None, order=None, top=None, ratio_to=None,
                compare=None, fill_zero=False, limit=1000, via=None):
        return t.compute(metric, period, group_by, filters, order, top, ratio_to, compare, fill_zero, limit, via)
    fn = hook(compute)
    assert ok(fn("turnover", period="2025"))["rows"][0][0] == 640
    assert ok(fn("turnover", period="2025"))["rows"][0][0] == 640 and t.compute_cache.hits == 1
    p = root / "d/metrics/revenue.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("s.amt AS value", "s.amt * 2 AS value"), encoding="utf-8")
    g.refresh()
    res = ok(fn("turnover", period="2025"))
    assert res["rows"][0][0] == 1280 and res["rows"][0][-1] == pytest.approx(1280 / 1800)
    assert t.compute_cache.hits == 1


# ---------------------------------------------------------------- T813AV-1／D-194：數字只收 ASCII

@pytest.mark.parametrize("f", ["٣ + a", "１+a", "a * ٣"])
def test_unicode_digits_rejected(f):
    with pytest.raises(FormulaError):
        parse_formula(f)


# ---------------------------------------------------------------- DM-S1／S2：finance 的 E7、P6（fin_gl 只讀）

E7D = {"terms": [{"name": "rev", "metric": "revenue"}, {"name": "ta", "metric": "total_assets"},
                 {"name": "ta_prev", "metric": "total_assets", "shift": {"years": -1}}],
       "formula": "rev / ((ta + ta_prev) / 2)"}
P6D = {"terms": [{"name": "pti", "metric": "pretax_income"}, {"name": "eq", "metric": "total_equity"},
                 {"name": "eq_prev", "metric": "total_equity", "shift": {"years": -1}}],
       "formula": "pti / ((eq + eq_prev) / 2)"}


@pytest.fixture(scope="module")
def finance(tmp_path_factory):
    from semantic_mcp.sources import run
    try:
        run("postgresql://dev:dev@localhost/fin_gl", "SELECT 1")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"fin_gl 連不上：{e}")
    dst = tmp_path_factory.mktemp("fin") / "semantics"
    shutil.copytree(REPO / "examples/finance/semantics", dst)       # 臨時語意根；examples/finance 不改
    for mid, name, d in (("jcic_e7d", "總資產週轉率（E7 衍生版）", E7D), ("jcic_p6d", "權益報酬率稅前（P6 衍生版）", P6D)):
        (dst / f"finance/metrics/{mid}.yaml").write_text(yaml.safe_dump({
            "id": mid, "name": name, "status": "approved", "source": "fin_gl", "definition": "測試用衍生版",
            "not_": ["平均數直接用期末數代替"], "additivity": "per_period", "period_grain": "year", "derived": d,
            "examples": [{"question": "q", "correct": "c"}]}, allow_unicode=True), encoding="utf-8")
    s = Store(dst)
    assert [e for e in s.errors() if "jcic_e7d" in str(e) or "jcic_p6d" in str(e)] == []
    return Tools(s, "finance", today=TODAY)


@pytest.mark.parametrize("new,old", [("jcic_e7d", "jcic_e7"), ("jcic_p6d", "jcic_p6")])
def test_s1_s2_finance_matches_copied_metric(finance, new, old):
    d = ok(finance.compute(new, period="2025"))
    o = ok(finance.compute(old, period="2025"))
    dv, ov = d["rows"][0][-1], o["rows"][0][-1]
    assert dv is not None and ov is not None
    assert abs(dv - ov) / abs(ov) < 0.005, (dv, ov)
    assert abs(dv - ov) / abs(ov) < 1e-9, (dv, ov)          # 規格 DM-S1：相對差 < 1e-9


def test_s3_finance_2024_prev_missing(finance):
    res = ok(finance.compute("jcic_e7d", period="2024..2025", group_by=["year"]))
    assert [r[0] for r in res["rows"]] == ["2024", "2025"]
    assert res["rows"][0][-1] is None
    assert {"bucket": "2024", "term": "ta_prev", "period": "2023", "reason": "前期（2023）沒有資料"} in res["incomplete"]


def test_s12_finance_2026_unfinished(finance):
    res = ok(finance.compute("jcic_e7d", period="2026"))
    assert res["rows"][0][-1] is None and "2026 年還沒結束（到 2026-12-01）" in res["incomplete"][0]["reason"]


def test_r9_finance_customer_filter_rejected(finance):
    res = finance.compute("jcic_e7d", period="2025", filters={"customer_id": "C001"})
    assert "error" in res and "ta、ta_prev 到不了" in res["error"]

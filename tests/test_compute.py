"""T-011 受控計算 compute：中性小語意（SQLite）＋實際 core 指標（PostgreSQL mock，連不上就略過）。

每一題都對照手寫的 gold SQL：compute 的結果必須與 gold 相同。
"""
import sqlite3
from pathlib import Path

import anyio
import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer, parse_period
from semantic_mcp.server import Tools, build_server
from semantic_mcp.sources import run
from test_store import write

ROOT = Path(__file__).resolve().parent.parent
OK = {"status": "approved"}


def meta(name):
    return {"definition": f"{name}的定義", "not_": ["別的東西"], "examples": [{"question": "q", "correct": "c"}], **OK}


@pytest.fixture
def lib(tmp_path):
    """圖書館：分館 → 會員 → 借閱。日期是 YYYY-MM-DD 字串。"""
    db = tmp_path / "lib.db"
    con = sqlite3.connect(db)
    con.executescript("""
        create table branches(code text, title text);
        create table members(no text, branch text, kind text, phone text);
        create table loans(id integer, member text, out_on text, fee real, ok text);
        insert into branches values ('A','東館'),('B','西館'),('C','南館');
        insert into members values ('M1','A','S','0911'),('M2','A','T','0922'),('M3','B','S','0933'),('M4','C','T','0944');
        insert into loans values
          (1,'M1','2026-09-03',10,'Y'),(2,'M1','2026-10-05',20,'Y'),(3,'M2','2026-10-20',30,'Y'),
          (4,'M3','2026-10-21',30,'Y'),(5,'M3','2026-11-02',5,'Y'),(6,'M2','2026-11-09',40,'N'),
          (7,'M1','2026-11-15',15,'Y'),(8,'M3','2026-12-01',8,'Y');
    """)
    con.commit()
    con.close()
    r = tmp_path / "sem"
    write(r, "lib/package.yaml", {"description": "圖書館"})
    write(r, "lib/sources/db.yaml", {"name": "館藏系統", "type": "database", "dialect": "sqlite",
                                     "dev_url": f"sqlite:///{db}", **OK})
    write(r, "lib/types/member_id.yaml", {"name": "會員號", **OK})
    write(r, "lib/types/branch_code.yaml", {"name": "分館代號", **OK})
    write(r, "lib/types/ymd.yaml", {"name": "日期", "format": "YYYY-MM-DD", **OK})
    write(r, "lib/codesets/kind_codes.yaml", {"name": "會員類別", "values": [
        {"code": "S", "label": "學生", "aliases": ["學生會員"]}, {"code": "T", "label": "教師"}], **OK})
    write(r, "lib/tables/branches.yaml", {"name": "分館", "source": "db", "physical": "branches", "grain": "一個分館",
                                          "keys": ["code"], **OK})
    write(r, "lib/tables/members.yaml", {"name": "會員", "source": "db", "physical": "members", "grain": "一位會員",
                                         "keys": ["no"], **OK})
    write(r, "lib/tables/loans.yaml", {"name": "借閱", "source": "db", "physical": "loans", "grain": "一筆借閱",
                                       "keys": ["id"], **OK})
    for fid, t, c, extra in [
        ("member_no", "members", "no", {"semantic_type": "member_id"}),
        ("member_branch", "members", "branch", {"semantic_type": "branch_code"}),
        ("member_kind", "members", "kind", {"codeset": "kind_codes"}),
        ("member_phone", "members", "phone", {"sensitivity": "pii"}),
        ("branch_code_key", "branches", "code", {"semantic_type": "branch_code"}),
        ("branch_title", "branches", "title", {}),
        ("loan_member", "loans", "member", {"semantic_type": "member_id"}),
        ("loan_date", "loans", "out_on", {"semantic_type": "ymd"}),
    ]:
        write(r, f"lib/fields/{fid}.yaml", {"name": fid, "table": t, "column": c, "meaning": fid, **extra, **OK})
    write(r, "lib/relations/member_branch_link.yaml", {"name": "會員 → 分館", "from_fields": ["member_branch"],
                                                        "to_fields": ["branch_code_key"], "cardinality": "n-1",
                                                        "use_when": "會員所屬分館", **OK})
    write(r, "lib/rules/ok_only.yaml", {"name": "只算有效借閱", "statement": "ok = 'Y' 才算", "applies_to": ["loans"],
                                        "sql_any": ["ok = 'Y'"], **OK})
    base = "SELECT l.out_on AS doc_date, l.member AS member_id, {v} FROM loans l WHERE l.ok = 'Y'"
    write(r, "lib/metrics/fees.yaml", {"name": "借閱費", "source": "db", "sql": base.format(v="l.fee AS value"),
                                       "time_field": "loan_date", "uses": ["loans"], **meta("借閱費")})
    write(r, "lib/metrics/loan_count.yaml", {"name": "借閱筆數", "source": "db", "aggregate": "count",
                                             "sql": base.format(v="l.id AS value"), "time_field": "loan_date",
                                             "uses": ["loans"], **meta("借閱筆數")})
    write(r, "lib/metrics/avg_fee.yaml", {"name": "平均借閱費", "source": "db", "aggregate": "avg",
                                          "sql": base.format(v="l.fee AS value, 1 AS weight"),
                                          "time_field": "loan_date", "uses": ["loans"], **meta("平均借閱費")})
    write(r, "lib/metrics/no_time.yaml", {"name": "無時間指標", "source": "db",
                                          "sql": "SELECT member AS member_id, fee AS value FROM loans WHERE ok = 'Y'",
                                          "uses": ["loans"], **meta("無時間指標")})
    write(r, "lib/metrics/draft_metric.yaml", {"name": "草稿指標", "source": "db", "sql": "SELECT 1 AS value"})
    # D-037：宣告 outputs（欄名不必照慣例）、兩個同型別鍵欄（路徑有歧義）、存量型、:as_of、aggregate: ratio、n-n 關聯
    decl = "SELECT l.out_on AS d, l.member AS who, {extra}l.fee AS amount FROM loans l WHERE l.ok = 'Y'"
    outs = [{"column": "d", "type": "ymd"}, {"column": "who", "type": "member_id"}, {"column": "amount"}]
    write(r, "lib/metrics/fees_declared.yaml", {"name": "借閱費（宣告）", "source": "db", "sql": decl.format(extra=""),
                                                "value_column": "amount", "outputs": outs, "time_field": "loan_date",
                                                "uses": ["loans"], **meta("借閱費宣告")})
    write(r, "lib/metrics/pair_fees.yaml", {"name": "雙鍵借閱費", "source": "db",
                                            "sql": decl.format(extra="l.member AS payer, "), "value_column": "amount",
                                            "outputs": outs + [{"column": "payer", "type": "member_id"}],
                                            "time_field": "loan_date", "uses": ["loans"], **meta("雙鍵借閱費")})
    write(r, "lib/metrics/fees_snapshot.yaml", {"name": "借閱費存量", "source": "db", "additivity": "snapshot",
                                                "sql": base.format(v="l.fee AS value"), "time_field": "loan_date",
                                                "uses": ["loans"], "snapshot_mode": "event", **meta("借閱費存量")})   # T-053：宣告＝原本推斷值
    write(r, "lib/metrics/due_fees.yaml", {"name": "基準日前借閱費", "source": "db", "time_field": "loan_date",
                                           "sql": base.format(v="l.fee AS value") + " AND l.out_on < :as_of",
                                           "uses": ["loans"], **meta("基準日前借閱費")})
    write(r, "lib/metrics/fee_ratio.yaml", {"name": "舊式比率", "source": "db", "aggregate": "ratio",
                                            "value_column": "numerator", "time_field": "loan_date",
                                            "sql": base.format(v="l.fee AS numerator, 1 AS denominator"),
                                            "uses": ["loans"], **meta("舊式比率")})
    write(r, "lib/tables/cards.yaml", {"name": "借書證", "source": "db", "physical": "cards", "grain": "一張證",
                                       "keys": ["card"], **OK})
    write(r, "lib/fields/card_holder.yaml", {"name": "持證人", "table": "cards", "column": "holder", "meaning": "m",
                                             **OK})
    write(r, "lib/fields/card_color.yaml", {"name": "證顏色", "table": "cards", "column": "color", "meaning": "c", **OK})
    write(r, "lib/relations/member_cards.yaml", {"name": "會員 ↔ 借書證", "from_fields": ["member_no"],
                                                 "to_fields": ["card_holder"], "cardinality": "n-n", "use_when": "x",
                                                 **OK})
    write(r, "lib/relations/member_cards_1n.yaml", {"name": "會員 → 多張借書證", "from_fields": ["member_no"],
                                                    "to_fields": ["card_holder"], "cardinality": "1-n",
                                                    "use_when": "x", **OK})
    store = Store(r)
    assert store.errors() == [], "\n".join(map(str, store.errors()))
    return Tools(store, "lib", today="2026-12-01"), f"sqlite:///{db}"


def gold(url, sql):
    return [list(x) for x in run(url, sql)[1]]


def rows(r):
    assert "error" not in r, r
    assert r["path"] == "compute"
    return r["rows"]


# ------------------------------------------------------------ 中性小語意

def test_total_and_period_forms(lib):
    t, url = lib
    g = gold(url, "SELECT SUM(fee) FROM loans WHERE ok = 'Y' AND out_on >= '2026-10-01' AND out_on < '2026-11-01'")
    assert rows(t.compute("fees", period="202610")) == g
    assert rows(t.compute("fees", period="2026-10")) == g
    assert rows(t.compute("fees", period={"from": "2026-10-01", "to": "2026-10-31"})) == g
    assert rows(t.compute("fees", period="20261001..20261031")) == g
    assert rows(t.compute("fees"))[0][0] == gold(url, "SELECT SUM(fee) FROM loans WHERE ok = 'Y'")[0][0]
    q4 = t.compute("fees", period="2026Q4")
    assert q4["period"] == {"from": "2026-10-01", "to": "2026-12-31", "label": "2026Q4"}
    assert q4["params"]["cur_from"] == "2026-10-01"            # 依欄位格式綁定，不拼字串


def test_group_by_relation_dimension_and_month(lib):
    t, url = lib
    r = t.compute("fees", period="2026Q4", group_by=["branch_title", "month"])
    assert rows(r) == gold(url, """
        SELECT b.title, substr(l.out_on,1,4)||substr(l.out_on,6,2), SUM(l.fee) FROM loans l
        JOIN members m ON m.no = l.member JOIN branches b ON b.code = m.branch
        WHERE l.ok = 'Y' AND l.out_on >= '2026-10-01' AND l.out_on < '2027-01-01' GROUP BY 1, 2 ORDER BY 1, 2""")
    assert r["columns"] == ["branch_title", "month", "value"]
    assert "member_branch_link" in r["dimensions"][0]["path"]
    assert any("只算有效借閱" in x for x in r["rules"])
    assert "WITH m1 AS (" in r["sql"]


def test_filters_bound_codes_labels_and_ops(lib):
    t, url = lib
    g = gold(url, "SELECT SUM(l.fee) FROM loans l JOIN members m ON m.no = l.member WHERE l.ok='Y' AND m.kind='S'")
    assert rows(t.compute("fees", filters={"member_kind": "S"})) == g
    assert rows(t.compute("fees", filters={"member_kind": "學生會員"})) == g          # 代碼同義詞 → 代碼
    r = t.compute("fees", filters={"branch_title": ["東館", "南館"]}, group_by="member_kind")
    assert rows(r) == [["S", "學生", 45.0], ["T", "教師", 30.0]] == [
        x[:1] + [{"S": "學生", "T": "教師"}[x[0]]] + x[1:] for x in gold(url, """
        SELECT m.kind, SUM(l.fee) FROM loans l JOIN members m ON m.no = l.member
        WHERE l.ok='Y' AND m.branch IN ('A','C') GROUP BY 1 ORDER BY 1""")]
    r = t.compute("fees", filters={"member_id": {"op": "!=", "value": "M1"}})
    assert rows(r) == gold(url, "SELECT SUM(fee) FROM loans WHERE ok='Y' AND member <> 'M1'")
    evil = "x' OR '1'='1"
    r = t.compute("fees", filters={"member_id": evil})
    assert rows(r) == [[None]] and evil not in r["sql"]


def test_top_rank_keeps_ties_and_skips_zero(lib):
    t, url = lib
    r = t.compute("fees", period="202610", group_by="member_id", top=1)
    # M2 與 M3 都是 30：並列第一
    assert rows(r) == [["M2", 30.0, 1], ["M3", 30.0, 1]]
    assert "RANK()" in r["sql"]
    r = t.compute("fees", period="202610", group_by="member_id", top=1, order="asc")
    assert rows(r) == [["M1", 20.0, 1]]


def test_compare_ratio_fill_zero(lib):
    t, url = lib
    r = t.compute("fees", period="202611", compare="202610")
    cur = gold(url, "SELECT SUM(fee) FROM loans WHERE ok='Y' AND out_on LIKE '2026-11%'")[0][0]
    prev = gold(url, "SELECT SUM(fee) FROM loans WHERE ok='Y' AND out_on LIKE '2026-10%'")[0][0]
    assert rows(r) == [[cur, prev, cur - prev, (cur - prev) / prev]]
    r = t.compute("fees", period="2026Q4", ratio_to="loan_count", group_by="member_id")
    assert r["columns"] == ["member_id", "numerator", "denominator", "value"]
    g = gold(url, """SELECT member, SUM(fee) * 1.0 / COUNT(*) FROM loans
                     WHERE ok='Y' AND out_on >= '2026-10-01' GROUP BY 1 ORDER BY 1""")
    assert [[x[0], x[-1]] for x in rows(r)] == g
    r = t.compute("fees", period="2026-09..2026-11", group_by=["month"], filters={"member_id": "M2"}, fill_zero=True)
    assert rows(r) == [["202609", 0], ["202610", 30.0], ["202611", 0]]
    r = t.compute("avg_fee", period="202610")
    assert rows(r)[0][0] == pytest.approx(80 / 3)


def test_errors_are_readable_and_list_dimensions(lib):
    t, _ = lib
    e = t.compute("nope")
    assert "沒有這個指標" in e["error"] and any("fees" in m for m in e["available_metrics"])
    e = t.compute("fees", group_by=["no_such_dim"])
    assert "到不了" in e["error"] and {"branch_title", "month", "member_kind"} <= {d["id"] for d in e["available_dimensions"]}
    assert "看不懂期間" in t.compute("fees", period="last year")["error"]
    assert "不是合法日期" in t.compute("fees", period="202613")["error"]
    assert "沒有 time_field" in t.compute("no_time", period="202610")["error"]
    assert rows(t.compute("no_time", group_by="member_id"))                   # 沒有時間也能分組
    assert "還沒核可" in t.compute("draft_metric")["error"]
    assert "重疊" in t.compute("fees", period="2026Q4", compare="202611")["error"]
    d = t.list_dimensions("fees")
    ids = {x["id"] for x in d["dimensions"]}
    assert {"month", "quarter", "year", "member_id", "member_no", "member_kind", "branch_title"} <= ids
    assert "problems" in t.list_dimensions("no_time")


def test_period_parser():
    assert parse_period("2026H2").to_json()["from"] == "2026-07-01"
    assert parse_period("2026").to_json() == {"from": "2026-01-01", "to": "2026-12-31", "label": "2026"}
    assert parse_period(None) is None


def test_declared_outputs_and_conventions(lib):
    t, url = lib
    r = t.compute("fees_declared", period="2026Q4", group_by=["branch_title", "month"])
    assert rows(r) == rows(t.compute("fees", period="2026Q4", group_by=["branch_title", "month"]))
    assert "conventions" not in r and "conventions" in t.compute("fees")
    d = t.list_dimensions("fees_declared")
    assert d["outputs_declared"] is True and d["time_column"] == "d" and d["key_columns"] == {"who": "lib.member_id"}


def test_only_many_to_one_and_ambiguous_paths_need_via(lib):
    t, url = lib
    ids = {x["id"] for x in t.list_dimensions("fees")["dimensions"]}
    assert "card_color" not in ids                       # n-n 與 1-n（往多的那邊）都不走
    e = t.compute("pair_fees", group_by=["branch_title"])
    assert "多條路徑" in e["error"] and len(e["paths"]) == 2
    r = t.compute("pair_fees", group_by=["branch_title"], via=["payer"])
    assert rows(r) == rows(t.compute("fees", group_by=["branch_title"]))
    assert "多條路徑" in t.compute("pair_fees", filters={"member_kind": "S"})["error"]


def test_snapshot_ratio_aggregate_and_as_of(lib):
    t, url = lib
    assert "存量型" in t.compute("fees_snapshot", period="202611", compare="202610")["error"]
    assert "存量型" in t.compute("fees_snapshot", group_by=["month"])["error"]
    assert rows(t.compute("fees_snapshot", period="202611"))                # 單一期間仍可
    assert "ratio_to" in t.compute("fee_ratio")["error"]
    r = t.compute("due_fees")
    assert r["params"]["as_of"] == "2026-12-01" and any("as_of" in a for a in r["applied"])
    assert rows(r) == gold(url, "SELECT SUM(fee) FROM loans WHERE ok='Y' AND out_on < '2026-12-01'")


def test_sql_is_built_from_ast_not_ai_text(lib):
    t, _ = lib
    r = t.compute("fees", period="202610", group_by=["branch_title"], filters={"member_kind": ["S"]}, top=2)
    assert ":f0" in r["sql"] and ":cur_from" in r["sql"] and "'2026-10-01'" not in r["sql"]
    assert '"m"."doc_date" >= :cur_from' in r["sql"] or 'm."doc_date" >= :cur_from' in r["sql"]   # 欄位不套函式


def test_sensitive_dimension_masked(lib):
    t, _ = lib
    r = t.compute("fees", group_by=["member_phone"])
    assert r["masked"] == ["member_phone"] and {x[0] for x in rows(r)} == {"***"}
    assert "masked" not in t.compute("fees", group_by=["member_kind"])


def test_query_marks_free_sql_and_tools_registered(lib):
    t, _ = lib
    r = t.query("SELECT 1 AS x")
    assert r["path"] == "free_sql" and "compute" in r["hint"]
    names = {x.name for x in anyio.run(build_server(t).list_tools)}
    assert {"compute", "list_dimensions"} <= names


def test_compare_with_time_grouping_aligns_buckets_by_offset(lib):
    """T-016 V-06：比較期的桶位依順序對齊本期，長度不同就拒絕；V-08：每次使用各給一份指標 CTE。"""
    t, url = lib
    r = t.compute("fees", period="2026-10..2026-11", compare="2026-08..2026-09", group_by=["month"])
    assert [r2[:3] for r2 in rows(r)] == [["202610", 80.0, 0.0], ["202611", 20.0, 10.0]]
    assert r["compare_buckets"] == {"month": {"202610": "202608", "202611": "202609"}}
    assert "WITH m1 AS (" in r["sql"] and "m1_cmp AS (" in r["sql"]
    e = t.compute("fees", period="202611", compare="202610", group_by=["day"])
    assert "無法依順序一對一對齊" in e["error"]


def test_filters_on_sensitive_or_unknown_codes_and_bad_types_rejected(lib):
    """T-016 V-04／V-09／V-05。"""
    t, _ = lib
    assert "不能當篩選條件" in t.compute("fees", group_by=["member_id"], filters={"member_phone": "0911"})["error"]
    e = t.compute("fees", filters={"member_kind": "火星"})
    assert "不是代碼表" in e["error"] and {"code": "S", "label": "學生"} in e["valid_codes"]
    assert "error" not in t.compute("fees", filters={"member_kind": {"op": ">=", "value": "S"}})
    for kw in (dict(top="x"), dict(limit="1; drop"), dict(group_by=[1]), dict(via=[{"x": 1}]), dict(order=3)):
        r = t.compute("fees", **{"group_by": ["member_id"], **kw})
        assert r["path"] == "compute" and "error" in r, kw


def test_no_industry_terms_in_compute_module():
    src = (ROOT / "src" / "semantic_mcp" / "compute.py").read_text(encoding="utf-8")
    for w in ("營收", "訂單", "客戶", "copma", "coptc", "acrta", "出貨", "應收"):
        assert w not in src, w


# ------------------------------------------------------------ 實際 core 指標（holdout2）

def _pg_ok() -> bool:
    try:
        run("postgresql+psycopg://dev:dev@localhost/erp_mock", "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture(scope="module")
def core():
    if not _pg_ok():
        pytest.skip("PostgreSQL mock 沒有啟動（tools/dev-setup.sh）")
    import yaml
    qs = {q["id"]: q for q in yaml.safe_load((ROOT / "eval" / "holdout2.yaml").read_text(encoding="utf-8"))["questions"]}
    return Computer(Store(ROOT / "semantics"), "core"), qs, "postgresql+psycopg://dev:dev@localhost/erp_mock"


def _num(x):
    return round(float(x), 6) if x is not None else None


def _norm(rs):
    return sorted([tuple(_num(v) if isinstance(v, (int, float)) or type(v).__name__ == "Decimal" else v for v in r)
                   for r in rs], key=str)


CASES = {   # holdout2 題號 → compute 參數、取哪些欄對照 gold
    "G01": (dict(metric="revenue", period="202610", group_by=["region_name"], top=1), ["region_name"]),
    "G02": (dict(metric="gross_shipments", period="2026Q3", group_by=["month"]), ["month", "value"]),
    "G03": (dict(metric="revenue", period="202611", compare="202610"), ["growth100"]),
    "G04": (dict(metric="gross_shipments", filters={"customer_region": "北區"}, group_by=["customer_id"], top=5),
            ["customer_id", "value"]),
    "G05": (dict(metric="ar_balance", group_by=["salesperson_name"], top=1), ["salesperson_name"]),
    "G06": (dict(metric="receipts"), ["value"]),
    "G07": (dict(metric="gross_shipments", group_by=["customer_type_code"]), ["customer_type_code_label", "value"]),
    "G08": (dict(metric="receipts", period="202609..202611", group_by=["month"]), ["month", "value"]),
    "G10": (dict(metric="order_intake", period="202608", group_by=["customer_name"], top=1), ["customer_name"]),
    "G11": (dict(metric="returns_amount", group_by=["month"], top=1), ["month"]),
    "G12": (dict(metric="revenue", period="202610", group_by=["salesperson_name"]), ["salesperson_name", "value"]),
    "G13": (dict(metric="ar_settled_amount", ratio_to="ar_billed_amount", period="202611",       # T-012：收款率改衍生比率
                 filters={"customer_region": "南區"}), ["value"]),
    "G15": (dict(metric="ar_balance", group_by=["customer_id"], top=1), ["customer_id"]),
    "G17": (dict(metric="returns_amount", period="2026-06..2026-11", group_by=["month"],
                 filters={"customer_region": "東區"}, fill_zero=True), ["month", "value"]),
    "G19": (dict(metric="revenue", period="202609", filters={"customer_region": "中區", "customer_type_code": "經銷商"}),
            ["value"]),
}


@pytest.mark.parametrize("qid", sorted(CASES))
def test_core_holdout2_matches_gold(core, qid):
    comp, qs, url = core
    kw, pick = CASES[qid]
    r = comp.compute(**kw)
    assert "error" not in r, r
    cols = r["columns"]
    got = []
    for row in r["rows"]:
        d = dict(zip(cols, row))
        if "growth" in d:
            d["growth100"] = d["growth"] * 100
        got.append([d[c] for c in pick])
    want = [list(x) for x in run(url, qs[qid]["gold"])[1]]
    assert _norm(got) == _norm(want), (r["sql"], got, want)


def test_core_ratio_metric_refused(core):
    comp, _, _ = core
    assert "ratio_to" in comp.compute("ar_collection_rate", period="202611")["error"]


def test_core_snapshot_metric_has_time_column_but_no_time_grouping(core):
    """T-012：overdue_ar 輸出結帳日期（doc_date）、標 additivity: snapshot；可依結帳期間過濾，不能依時間分組；基準日 :as_of。"""
    comp, _, _ = core
    r = comp.compute("overdue_ar", period="202610")
    assert "error" not in r, r
    assert "as_of" in r["params"] and any(a.startswith("基準日 :as_of") for a in r["applied"])
    r = comp.compute("overdue_ar", group_by=["month"])
    assert "error" in r and r["path"] == "compute"
    assert "error" not in comp.compute("overdue_ar", filters={"overdue_days": {"op": ">", "value": 60}})

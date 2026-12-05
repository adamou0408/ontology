"""T-015（查詢安全第二輪）與 T-016（compute 第二輪）獨立驗收（verifier 寫，不是 implementer）。

確認的缺陷用 strict xfail 標示（修好之後會 XPASS → 紅燈，提醒拿掉標記）；其餘是通過的對抗測試。
寫入只用 SQLite 暫存檔；PostgreSQL mock（erp_mock）只讀，沒有啟動就略過。
"""
import os
import pathlib
import time

import pytest

from semantic_mcp import Store
from semantic_mcp.masking import masked_columns
from semantic_mcp.server import Tools
from semantic_mcp.sources import QueryTimeout, ResultTooLarge, guard, run
from test_query_safety import sem_masked
from test_server import sem
from test_store import write
from test_t011_verify import OK, PG_MOCK, build_sem, gold, load_sqlite, meta, pick

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _pg_ok() -> bool:
    try:
        run(PG_MOCK, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
def mt(tmp_path):
    """SQLite：orders.amt 是 confidential。"""
    return Tools(Store(sem_masked(tmp_path)), "core", today="2026-12-01")


@pytest.fixture(scope="module")
def core():
    if not _pg_ok():
        pytest.skip("PostgreSQL mock 沒有啟動")
    return Tools(Store(ROOT / "semantics"), "core", today="2026-12-01")


@pytest.fixture
def shop(tmp_path):
    url = load_sqlite(tmp_path / "shop.db")
    return Tools(build_sem(tmp_path / "sem", url, "sqlite"), "shop", today="2026-12-01"), url


def _no_amt(r):
    """orders.amt 的值（100、50、30）不能原樣出現在結果裡。"""
    assert "error" not in r, r
    flat = {v for row in r["rows"] for v in row}
    assert not flat & {100, 50, 30, 100.0, 50.0, 30.0}, r


# =================================================================== T-015 遮罩（I-1、I-2）

# ---- 通過：這些繞法已經擋住
@pytest.mark.parametrize("sql,cols", [
    ("SELECT string_agg(amt::text, ',') AS s FROM orders", ["s"]),
    ("SELECT array_agg(amt) AS a FROM orders", ["a"]),
    ("SELECT json_agg(amt) AS a FROM orders", ["a"]),
    ("SELECT format('%s', amt) AS a FROM orders", ["a"]),
    ("SELECT concat(amt) AS a FROM orders", ["a"]),
    ("WITH RECURSIVE r(n, v) AS (SELECT 1, amt FROM orders UNION ALL SELECT n + 1, v FROM r WHERE n < 2) "
     "SELECT v FROM r", ["v"]),
    ("SELECT doc FROM orders EXCEPT SELECT amt::text FROM orders", ["doc"]),
    ("SELECT u.x FROM orders CROSS JOIN LATERAL (VALUES (amt)) u(x)", ["x"]),
    ("SELECT (SELECT array_agg(o) FROM orders o)[1] AS q", ["q"]),
    ("SELECT j->>'amt' AS c FROM (SELECT to_jsonb(orders) j FROM orders) s", ["c"]),
    ("SELECT y FROM (SELECT doc, amt FROM orders) s(x, y)", ["y"]),
    ("SELECT jsonb_path_query(to_jsonb(o), '$.amt') AS j FROM orders o", ["j"]),
    ("SELECT mode() WITHIN GROUP (ORDER BY amt) AS m FROM orders", ["m"]),
    ("SELECT AVG(amt) OVER (PARTITION BY doc) AS m FROM orders", ["m"]),
    ("SELECT xmlelement(name a, amt) AS m FROM orders", ["m"]),
    ("SELECT ARRAY(SELECT amt FROM orders) AS q", ["q"]),
    ("SELECT SUM(amt) * 0 + MAX(amt) AS m FROM orders", ["m"]),
    ("SELECT doc FROM orders UNION SELECT * FROM (VALUES ((SELECT max(amt)::text FROM orders))) v", ["doc"]),
])
def test_masking_blocks_common_bypasses(sql, cols):
    assert masked_columns(sql, "postgresql", {"amt"}, cols) == list(range(len(cols)))


# ---- 缺陷 VM-1：CTE／子查詢的欄位清單套在 SELECT * 上，只有第一個別名被當成敏感
@pytest.mark.xfail(strict=True, reason="VM-1：WITH x(a,…,e) AS (SELECT * FROM t) 只遮第一個別名，第 5 欄（amt）改名後不遮")
def test_cte_column_list_over_star_is_masked_sqlite(mt):
    _no_amt(mt.query("WITH x(a, b, c, d, e, f, g) AS (SELECT * FROM orders) SELECT e FROM x"))


@pytest.mark.xfail(strict=True, reason="VM-1：子查詢別名欄位清單套在 SELECT * 上")
def test_subquery_column_list_over_star_is_masked():
    assert masked_columns("SELECT e FROM (SELECT * FROM orders) AS s(a, b, c, d, e)", "postgresql",
                          {"amt"}, ["e"]) == [0]


# ---- 缺陷 VM-2：UNION 非第一段是 SELECT *：只有第 0 欄被加入敏感名單，其他位置的敏感值照原樣
@pytest.mark.xfail(strict=True, reason="VM-2：UNION 第二段 SELECT * FROM (SELECT doc, amt …)，amt 出現在 cust 欄")
def test_union_star_branch_is_masked_sqlite(mt):
    _no_amt(mt.query("SELECT doc, cust FROM orders UNION ALL SELECT * FROM (SELECT doc, amt FROM orders)"))


# ---- 缺陷 VM-3：表函式沒有欄位清單（或只有表別名）時，輸出欄名不受遮罩
@pytest.mark.xfail(strict=True, reason="VM-3：json_each(json_array(amt)) 沒有欄位清單，value 欄是 amt 原值")
def test_table_function_without_column_list_is_masked_sqlite(mt):
    _no_amt(mt.query("SELECT value FROM orders, json_each(json_array(amt))"))


@pytest.mark.xfail(strict=True, reason="VM-3：表函式只有表別名（j），j.value 不檢查別名是否沾到敏感欄位")
def test_table_function_alias_only_is_masked_sqlite(mt):
    _no_amt(mt.query("SELECT j.value FROM orders, json_each(json_object('k', amt)) j"))


@pytest.mark.xfail(strict=True, reason="VM-3：PG 的 unnest／jsonb_each_text／generate_series 沒有欄位清單")
@pytest.mark.parametrize("sql,cols", [
    ("SELECT unnest FROM orders, unnest(ARRAY[amt])", ["unnest"]),
    ("SELECT key, value FROM orders o, jsonb_each_text(to_jsonb(o))", ["key", "value"]),
    ("SELECT generate_series FROM orders, generate_series(amt::int, amt::int)", ["generate_series"]),
])
def test_table_function_without_column_list_pg(sql, cols):
    assert masked_columns(sql, "postgresql", {"amt"}, cols)[-1:] == [len(cols) - 1]


@pytest.mark.xfail(strict=True, reason="VM-1／VM-3：core（PostgreSQL）上 td011（單價，confidential）原值外流")
@pytest.mark.parametrize("sql", [
    "WITH x(a, b, c, d, e, f, g) AS (SELECT * FROM coptd) SELECT g FROM x ORDER BY a, b, c LIMIT 3",
    "SELECT g FROM (SELECT * FROM coptd) AS s(a, b, c, d, e, f, g) ORDER BY a, b, c LIMIT 3",
    "SELECT unnest FROM (SELECT * FROM coptd ORDER BY 1, 2, 3 LIMIT 3) c, unnest(ARRAY[c.td011])",
    "SELECT j.value FROM (SELECT * FROM coptd ORDER BY 1, 2, 3 LIMIT 1) c, LATERAL jsonb_each_text(to_jsonb(c)) j",
])
def test_core_price_not_leaked(core, sql):
    prices = {float(r[0]) for r in run(PG_MOCK, "SELECT td011 FROM coptd ORDER BY 1 LIMIT 100000")[1]}
    r = core.query(sql)
    assert "error" not in r, r
    leaked = set()
    for row in r["rows"]:
        for v in row:
            try:
                leaked |= {float(v)} & prices
            except (TypeError, ValueError):
                pass
    assert not leaked, r


# =================================================================== T-015 錯誤訊息（I-3、I-6）

@pytest.mark.xfail(strict=True, reason="VE-1：safe_error 只遮引號裡的片段；chr／make_date／get_byte 的錯誤不加引號，"
                                       "把機密值帶回來")
@pytest.mark.parametrize("expr", [
    "chr(td011::int + 2000000)",
    "make_date(2020, td011::int, 1)",
    "get_byte('\\x00'::bytea, td011::int)",
])
def test_error_messages_do_not_carry_values(core, expr):
    price = run(PG_MOCK, "SELECT td011 FROM coptd WHERE td011 > 100 ORDER BY td001, td002, td003 LIMIT 1")[1][0][0]
    r = core.query(f"SELECT {expr} FROM coptd WHERE td011 > 100 ORDER BY td001, td002, td003 LIMIT 1")
    assert "error" in r, r
    assert str(int(price)) not in r["error"], r["error"]


def test_quoted_value_in_error_is_redacted(core):
    r = core.query("SELECT td011::text::int FROM coptd LIMIT 1")
    assert "error" in r and '"…"' in r["error"] and "SQLSTATE 22" in r["error"]


# =================================================================== T-015 位元組上限（I-4）

def test_byte_cap_stops_wide_text(core, monkeypatch):
    monkeypatch.setenv("SEMANTIC_MAX_RESULT_BYTES", str(1024 * 1024))
    with pytest.raises(ResultTooLarge):
        run(PG_MOCK, "SELECT repeat('x', 100000) FROM generate_series(1, 500)")


@pytest.mark.xfail(strict=True, reason="VB-1：_row_bytes 把 Decimal／Range 算成 16 位元組；10 萬位的 numeric × 500 列"
                                       "（50 MB）穿過 1 MB 上限")
@pytest.mark.parametrize("expr", ["repeat('9', 100000)::numeric", "numrange(0, repeat('9', 100000)::numeric)"])
def test_byte_cap_counts_numeric_and_ranges(core, monkeypatch, expr):
    monkeypatch.setenv("SEMANTIC_MAX_RESULT_BYTES", str(1024 * 1024))
    with pytest.raises(ResultTooLarge):
        run(PG_MOCK, f"SELECT {expr} FROM generate_series(1, 500)")


# =================================================================== T-015 SQLite 時限（I-8）

def test_sqlite_timeout_interrupts_loops(tmp_path, monkeypatch):
    import sqlite3
    db = tmp_path / "t.db"
    sqlite3.connect(db).execute("create table t(x int)").connection.commit()
    monkeypatch.setenv("SEMANTIC_STATEMENT_TIMEOUT_MS", "200")
    with pytest.raises(QueryTimeout):
        run(f"sqlite:///{db}", "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT count(*) FROM r")


@pytest.mark.xfail(strict=True, reason="VT-1：progress_handler 每 10000 個指令才檢查；單一個很慢的字串函式"
                                       "（巢狀 replace(hex(zeroblob(N)))）跑完才中斷，超過時限數倍")
def test_sqlite_timeout_single_heavy_function(tmp_path, monkeypatch):
    import sqlite3
    db = tmp_path / "t.db"
    sqlite3.connect(db).execute("create table t(x int)").connection.commit()
    monkeypatch.setenv("SEMANTIC_STATEMENT_TIMEOUT_MS", "100")
    e = "hex(zeroblob(10000000))"
    for _ in range(4):
        e = f"replace(replace({e}, '0', '00'), '00', '0')"
    t0 = time.monotonic()
    try:
        run(f"sqlite:///{db}", f"SELECT length({e})", limit=1)
    except QueryTimeout:
        pass
    assert time.monotonic() - t0 < 0.5


# =================================================================== T-015 名單（I-7）、fanout 範圍（I-5、I-10）

@pytest.mark.parametrize("sql", ["SELECT pg_catalog.pg_stat_get_activity(NULL)", 'SELECT "pg_stat_get_activity"(NULL)',
                                 "SELECT * FROM pg_stat_get_activity(NULL)", 'SELECT * FROM "PG_STAT_ACTIVITY"'])
def test_deny_list_variants(sql):
    with pytest.raises(Exception):
        guard(sql, "postgresql")


@pytest.mark.xfail(strict=True, reason="VD-1：pg_stat_statements 檢視被擋，但同名函式 pg_stat_statements(true) 沒擋")
def test_pg_stat_statements_function_denied():
    with pytest.raises(Exception):
        guard("SELECT query FROM pg_stat_statements(true)", "postgresql")


def test_fanout_scope_and_input_cap(tmp_path, monkeypatch):
    r = sem(tmp_path)
    write(r, "lonely/package.yaml", {"description": "沒有 imports"})
    lonely = Tools(Store(r), "lonely")
    assert "error" in lonely.fanout("core.all_orders", {"dates": ["20261105"]})
    assert "error" in lonely.fanout("all_orders", {"dates": ["20261105"]})
    sales = Tools(Store(r), "sales")
    assert [s["fn"] for s in sales.fanout("all_orders", {"dates": ["20261105"]})["steps"]][0] == "core.all_orders"
    monkeypatch.setenv("SEMANTIC_FANOUT_MAX_INPUTS", "3")
    assert "SEMANTIC_FANOUT_MAX_INPUTS" in sales.fanout("all_orders", {"dates": ["a", "b", "c", "d"]})["error"]


# =================================================================== T-016 compute

def test_compare_time_grouping_matches_hand_sql_sqlite(shop):
    t, url = shop
    r = t.compute("amount", period="2026Q3", compare="2026Q2", group_by=["month", "client_region"])
    want = gold(url, """
        WITH b AS (SELECT t.opened d, c.region rg, t.amount v FROM tickets t LEFT JOIN clients c ON c.cid = t.cid
                   WHERE t.ok = 'Y'),
             cur AS (SELECT substr(d, 1, 6) m, rg, SUM(v) v FROM b WHERE d >= '20260701' AND d < '20261001'
                     GROUP BY substr(d, 1, 6), rg),
             cmp AS (SELECT substr(d, 1, 6) m, rg, SUM(v) v FROM b WHERE d >= '20260401' AND d < '20260701'
                     GROUP BY substr(d, 1, 6), rg),
             pairs(cb, pb) AS (VALUES ('202607', '202604'), ('202608', '202605'), ('202609', '202606')),
             k AS (SELECT p.cb, p.pb, c.rg FROM pairs p JOIN cur c ON c.m = p.cb
                   UNION SELECT p.cb, p.pb, q.rg FROM pairs p JOIN cmp q ON q.m = p.pb)
        SELECT k.cb, k.rg, COALESCE(c.v, 0), COALESCE(q.v, 0) FROM k
          LEFT JOIN cur c ON c.m = k.cb AND c.rg = k.rg LEFT JOIN cmp q ON q.m = k.pb AND q.rg = k.rg
         ORDER BY 1, 2""")
    assert pick(r, ["month", "client_region", "value", "compare_value"]) == want


def test_compare_time_grouping_matches_hand_sql_core(core):
    r = core.compute("order_intake", period="2026Q3", compare="2026Q2", group_by=["month", "customer_region"])
    want = gold(PG_MOCK, """
        WITH b AS (SELECT o.tc003 d, o.tc004 cu, o.tc029 v FROM coptc o JOIN copma c ON c.ma001 = o.tc004
                   WHERE o.tc027 = 'Y' AND o.tc001 = '220' AND c.ma017 <> '3'),
             cur AS (SELECT substr(d, 1, 6) m, c.ma018 rg, SUM(v) v FROM b LEFT JOIN copma c ON c.ma001 = b.cu
                     WHERE d >= '20260701' AND d < '20261001' GROUP BY 1, 2),
             cmp AS (SELECT to_char(to_date(substr(d, 1, 6), 'YYYYMM') + interval '3 months', 'YYYYMM') m,
                            c.ma018 rg, SUM(v) v FROM b LEFT JOIN copma c ON c.ma001 = b.cu
                     WHERE d >= '20260401' AND d < '20260701' GROUP BY 1, 2)
        SELECT COALESCE(cur.m, cmp.m), COALESCE(cur.rg, cmp.rg), COALESCE(cur.v, 0), COALESCE(cmp.v, 0)
          FROM cur FULL JOIN cmp ON cur.m = cmp.m AND cur.rg IS NOT DISTINCT FROM cmp.rg ORDER BY 1, 2""")
    assert sorted(pick(r, ["month", "customer_region", "value", "compare_value"])) == sorted(want)


def test_metric_ctes_inlined_and_period_pushed_down_pg(core):
    from sqlalchemy import create_engine, text
    eng = create_engine(PG_MOCK)
    for kw in (dict(period="2026Q3", compare="2026Q2", group_by=["month", "customer_region"]),
               dict(period="2026Q3", group_by=["customer_region"], ratio_to="revenue", fill_zero=True, top=3)):
        r = core.compute("order_intake", **kw)
        assert "error" not in r, r
        with eng.connect() as con:
            plan = "\n".join(x[0] for x in con.execute(text("EXPLAIN " + r["sql"]), r["params"]))
        assert "CTE m1" not in plan and "CTE m2" not in plan and "CTE Scan on m" not in plan, plan
        assert "tc003 >=" in plan, plan
    eng.dispose()


@pytest.mark.parametrize("kw", [
    dict(filters={"client_score": 90}),
    dict(filters={"client_score": [90, 50]}),
    dict(filters={"client_score": {"op": ">=", "value": 60}}, group_by=["client_id"]),
    dict(filters={"client_score": {"op": ">", "value": 60}}, ratio_to="visit_n"),
    dict(filters={"client_score_label": "x"}),
    dict(filters={"client_score": {"op": "!=", "value": 0}}, fill_zero=True, group_by=["client_type"]),
])
def test_confidential_filters_refused(shop, kw):
    t, _ = shop
    assert "error" in t.compute("amount", **kw)


def test_confidential_group_masked_with_order_and_top(shop):
    t, _ = shop
    r = t.compute("amount", group_by=["client_score"], order="desc", top=1)
    assert r["masked"] == ["client_score"] and r["rows"][0][0] == "***"


@pytest.mark.xfail(strict=True, reason="VC-1：機密篩選只檢查主指標的維度；ratio_to 指標同名輸出欄源自機密欄時，"
                                       "範圍篩選照樣套到分母，denominator 依門檻變化可二分出 clients.score")
def test_confidential_filter_via_ratio_to_metric(tmp_path):
    url = load_sqlite(tmp_path / "shop.db")
    build_sem(tmp_path / "sem", url, "sqlite")
    write(tmp_path / "sem", "shop/metrics/score_payer.yaml", {
        "name": "分數付款人", "source": "db", "time_field": "ticket_opened", "uses": ["tickets"], **meta("x"),
        "sql": "SELECT t.opened AS doc_date, c.score AS payer, t.amount AS value "
               "FROM tickets t JOIN clients c ON c.cid = t.cid WHERE t.ok = 'Y'"})
    t = Tools(Store(tmp_path / "sem"), "shop", today="2026-12-01")
    assert "error" in t.compute("score_payer", filters={"payer": {"op": ">=", "value": 60}})   # 直接用會擋
    r = t.compute("pair_amount", ratio_to="score_payer", filters={"payer": {"op": ">=", "value": 60}})
    assert "error" in r, r


@pytest.mark.xfail(strict=True, reason="VC-2：fill_zero 把 growth 的 NULL（比較期為 0）也補成 0；"
                                       "5 對 0 不是 0% 成長，與不加 fill_zero 的結果（None）不一致")
def test_fill_zero_does_not_turn_undefined_growth_into_zero(shop):
    t, _ = shop
    kw = dict(period="2026Q3", compare="2026Q2", group_by=["month"])
    plain = pick(t.compute("amount", **kw), ["month", "growth"])
    filled = pick(t.compute("amount", fill_zero=True, **kw), ["month", "growth"])
    assert ("202608", None) in plain
    assert filled == plain


@pytest.mark.xfail(strict=True, reason="VC-3：compare＋時間分組＋時間維度篩選：篩選值沒有對齊到比較期，"
                                       "比較期被篩成空的，compare_value 靜默變 0（應為 202604 的 70 或拒絕）")
def test_compare_with_time_filter_aligns_or_refuses(shop):
    t, _ = shop
    r = t.compute("amount", period="2026Q3", compare="2026Q2", group_by=["month"], filters={"month": "202607"})
    assert "error" in r or pick(r, ["month", "value", "compare_value"]) == [("202607", 35, 70)], r


@pytest.mark.xfail(strict=True, reason="VC-4：Source 沒有連線設定時 compute 直接丟 RuntimeError，不像 query 回 {error}")
def test_compute_missing_url_returns_error(shop, monkeypatch):
    t, _ = shop
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    assert "error" in t.compute("amount")


def test_misdeclared_relation_skipped_but_table_keys_trusted(tmp_path):
    """D-050 只不信任關聯的基數；表的 keys 仍是信任的（宣告錯的 keys 會重複計算）。記錄現況，非本輪缺陷。"""
    url = load_sqlite(tmp_path / "shop.db")
    build_sem(tmp_path / "sem", url, "sqlite")
    t = Tools(Store(tmp_path / "sem"), "shop", today="2026-12-01")
    assert "error" in t.compute("amount", group_by=["rn_title"], via=["home_region"])   # 關聯宣告錯：不提供
    write(tmp_path / "sem", "shop/tables/region_names.yaml", {"name": "region_names", "source": "db",
                                                              "physical": "region_names", "grain": "一列",
                                                              "keys": ["code"], **OK})
    t = Tools(Store(tmp_path / "sem"), "shop", today="2026-12-01")
    r = t.compute("amount", group_by=["rn_title"], via=["home_region"])
    assert sum(v for _, v in pick(r, ["rn_title", "value"])) == 2 * 475   # keys 宣告錯 → 加總翻倍

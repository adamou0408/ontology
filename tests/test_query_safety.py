"""T-010c 查詢安全（上線審查 R-03、R-04、R-06、R-07、R-09、R-13、R-14、R-19）與規模測試的回應大小、fanout 時限。

SQLite 的測試一律跑；PostgreSQL 的測試用共用 mock（postgresql+psycopg://dev:dev@localhost/erp_mock，唯讀使用），
連不上就略過。
"""
import json
import os
import resource
import sqlite3
import time
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp import server as server_mod
from semantic_mcp import sources
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools, build_server, check_roles, masked_columns
from semantic_mcp.sources import RejectedSQL, UnsafeRole, guard, run, safe_error, url_for, zero_rows_sql
from test_server import OK, sem
from test_store import write

PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"


def _pg_up() -> bool:
    try:
        run(PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


pg = pytest.mark.skipif(not _pg_up(), reason="共用 PostgreSQL mock 沒有啟動（tools/dev-setup.sh）")


def sem_masked(tmp_path: Path) -> Path:
    """test_server 的小語意，再加一個機密欄位（訂單金額）與一個會帶出金額的函式。"""
    r = sem(tmp_path)
    write(r, "core/fields/order_amt.yaml", {"name": "訂單金額", "table": "orders", "column": "amt", "meaning": "未稅金額",
                                           "sensitivity": "confidential", **OK})
    write(r, "core/functions/amt_by_cust.yaml", {
        "name": "客戶的訂單金額", "source": "db", "params": [{"name": "custs", "type": "cust_id"}],
        "outputs": [{"column": "amt"}], "sql": "SELECT cust, no, amt FROM orders WHERE cust IN :custs", **OK})
    return r


@pytest.fixture
def mt(tmp_path):
    store = Store(sem_masked(tmp_path))
    assert store.errors() == [], store.errors()
    return Tools(store, "core", today="2026-12-01")


# ---------------------------------------------------------------- R-04 只連已核可的 Source；dev_url 預設關閉


def test_dev_url_is_off_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("SEMANTIC_ALLOW_DEV_URL", raising=False)
    t = Tools(Store(sem(tmp_path)), "core")
    assert "SEMANTIC_ALLOW_DEV_URL=1" in t.query("SELECT 1")["error"]
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    assert t.query("SELECT 1")["rows"] == [[1]]


def test_draft_source_refused_everywhere(tmp_path):
    r = sem_masked(tmp_path)
    write(r, "core/sources/db.yaml", {"name": "ERP", "type": "database", "dialect": "sqlite",
                                      "dev_url": f"sqlite:///{tmp_path / 'erp.db'}", "status": "draft"})
    t = Tools(Store(r), "core")
    assert "還沒核可" in t.query("SELECT 1")["error"]
    assert "還沒核可" in t.describe_source()["error"]
    g = Governance(r, "core", user="a", tools=t)
    assert "還沒核可" in g.profile(None, "orders")["error"]
    res = t.fanout("all_orders", {"dates": ["20261105"]})
    assert res["frames"] == {} and res["steps"][0]["status"] == "refused" and "還沒核可" in res["steps"][0]["reason"]
    assert all(s["status"] in ("refused", "skipped") for s in res["steps"])


def test_startup_refuses_missing_url_env_in_production(tmp_path, monkeypatch):
    r = sem(tmp_path)
    write(r, "core/sources/db.yaml", {"name": "ERP", "type": "database", "dialect": "sqlite", "url_env": "X_ERP_URL",
                                      "dev_url": f"sqlite:///{tmp_path / 'erp.db'}", **OK})
    t = Tools(Store(r), "core")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.delenv("X_ERP_URL", raising=False)
    bad = check_roles(t)
    assert len(bad) == 1 and "X_ERP_URL" in bad[0]
    monkeypatch.setenv("X_ERP_URL", f"sqlite:///{tmp_path / 'erp.db'}")
    assert check_roles(t) == []


# ---------------------------------------------------------------- R-06／R-19 語法層


@pytest.mark.parametrize("sql", [
    "SELECT * FROM ts_stat($$SELECT to_tsvector(pg_read_file('/etc/hostname'))$$)",
    "SELECT * FROM ts_stat('SELECT to_tsvector(current_user)')",
    "SELECT ts_rewrite('a'::tsquery, 'SELECT ''a''::tsquery, ''b''::tsquery')",
    "SELECT query_to_xml('select 1', true, true, '')",
    "SELECT query_to_xmlschema('select 1', true, true, '')",
    "SELECT cursor_to_xml('c', 1, true, true, '')",
    "SELECT table_to_xml('coptd', true, true, '')",
    "SELECT database_to_xml(true, true, '')",
    "SELECT schema_to_xml('public', true, true, '')",
    "SELECT dblink_exec('x', 'select 1')",
    "SELECT pg_read_binary_file('/etc/hostname')",
    "SELECT my_unknown_exec('SELECT secret FROM t')",            # 名單外的函式：字串參數是一段 SQL 就擋
    "SELECT f('  with x as (select 1) select * from x')",
    "SELECT query FROM pg_stat_activity",
    "SELECT * FROM pg_catalog.pg_shadow",
    "SELECT * FROM pg_authid",
])
def test_guard_blocks_sql_in_strings_and_system_views(sql):
    with pytest.raises(RejectedSQL):
        guard(sql, "postgresql")


@pytest.mark.parametrize("sql", [
    "SELECT name FROM t WHERE note = 'select me please'",       # 一般的字串比較不受影響
    "SELECT upper('selection')",
    "SELECT to_tsvector('english', 'a select b')",
])
def test_guard_keeps_ordinary_strings(sql):
    guard(sql, "postgresql")


@pg
def test_superuser_role_refused_unless_allowed(monkeypatch):
    sources.engine.cache_clear()
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "0")
    try:
        with pytest.raises(UnsafeRole, match="superuser"):
            run(PG, "SELECT 1")
        monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
        assert run(PG, "SELECT 1")[1] == [(1,)]
    finally:
        sources.engine.cache_clear()


@pg
def test_startup_check_reports_unsafe_role(tmp_path, monkeypatch):
    r = tmp_path / "sem"
    write(r, "core/sources/pg.yaml", {"name": "PG", "type": "database", "dialect": "postgresql", "dev_url": PG, **OK})
    t = Tools(Store(r), "core")
    sources.engine.cache_clear()
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "0")
    try:
        bad = check_roles(t)
        assert len(bad) == 1 and "superuser" in bad[0]
    finally:
        sources.engine.cache_clear()


@pg
def test_application_name_is_the_current_user(monkeypatch):
    monkeypatch.setenv("SEMANTIC_USER", "alice")
    assert run(PG, "SELECT current_setting('application_name') AS a", limit=1)[1] == [("semantic_mcp:alice",)]


# ---------------------------------------------------------------- R-03 敏感欄位遮罩（D-034）


def test_query_masks_direct_and_derived_selection(mt):
    r = mt.query("SELECT no, amt FROM orders ORDER BY no")
    assert r["masked"] == ["amt"] and [x[1] for x in r["rows"]] == ["***"] * 3 and r["rows"][0][0] == "001"
    for sql in ["SELECT amt AS x FROM orders",
                "SELECT amt * 1 AS x FROM orders",
                "SELECT CAST(amt AS text) FROM orders",
                "SELECT CASE WHEN amt > 0 THEN amt END FROM orders",
                "WITH q AS (SELECT amt AS p FROM orders) SELECT p FROM q",
                "SELECT p FROM (SELECT amt AS p FROM orders) AS s",
                "SELECT no FROM orders UNION ALL SELECT amt FROM orders",
                "SELECT MAX(amt) FROM orders",
                "SELECT SUM(amt) OVER (PARTITION BY no) FROM orders",
                "SELECT * FROM orders",
                "SELECT o.* FROM orders o"]:
        r = mt.query(sql)
        assert r.get("masked"), (sql, r)
        i = r["columns"].index(r["masked"][0])
        assert all(row[i] in ("***", None) for row in r["rows"]), (sql, r)


def test_query_allows_aggregates_over_sensitive_columns(mt):
    r = mt.query("SELECT SUM(amt) AS total, COUNT(amt), AVG(amt) FROM orders WHERE ok = 'Y'")
    assert "masked" not in r and r["rows"] == [[130.0, 2, 65.0]]
    r = mt.query("SELECT cust, SUM(amt) FROM orders GROUP BY cust ORDER BY cust")
    assert "masked" not in r and r["rows"][0] == ["C1", 150.0]


def test_masked_columns_with_star_counts_positions_from_both_ends():
    cols = ["doc", "no", "cust", "d", "amt", "ok", "memo", "x"]
    assert masked_columns("SELECT *, amt + 1 AS x FROM orders", "sqlite", {"amt"}, cols) == [4, 7]
    assert masked_columns("SELECT nope FROM", "sqlite", {"amt"}, ["a"]) == [0]      # 解析不了：全部遮罩


def test_profile_hides_values_of_sensitive_columns(mt, tmp_path):
    g = Governance(mt.store.root, "core", user="a", tools=mt)
    p = g.profile(None, "orders")
    amt = next(c for c in p["columns"] if c["column"] == "amt")
    assert amt["masked"] is True and amt["top"] == [] and amt["samples"] == [] and amt["min"] is None
    assert amt["non_null_ratio"] == 1.0
    no = next(c for c in p["columns"] if c["column"] == "no")
    assert no["samples"] and "masked" not in no


def test_fanout_masks_frames_but_chains_with_real_values(mt):
    r = mt.fanout("all_orders", {"dates": ["20261105", "20261106"]})
    f = r["frames"]["core.amt_by_cust"]
    assert f["masked"] == ["amt"] and {row[2] for row in f["rows"]} == {"***"} and f["row_count"] == 2
    assert {row[0] for row in r["frames"]["core.orders_by_cust"]["rows"]} == {"001", "002"}


# ---------------------------------------------------------------- R-07 LIMIT 下推


@pg
def test_limit_is_pushed_into_postgres():
    run(PG, "SELECT 1")
    r0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    cols, rows = run(PG, "SELECT g, repeat('x', 500) FROM generate_series(1, 200000) g", limit=2)
    grown_mb = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - r0) / 1024
    assert len(rows) == 2 and grown_mb < 30, grown_mb                         # 修正前約 133 MB
    assert run(PG, "SELECT 1 AS a -- 結尾註解", limit=5)[1] == [(1,)]        # 包成子查詢不會被註解吃掉
    assert run(PG, "SELECT 1 AS a, 2 AS a", limit=0) == (["a", "a"], [])


def test_zero_rows_sql_is_dialect_neutral(tmp_path):
    db = tmp_path / "z.db"
    sqlite3.connect(db).executescript("create table t(a int); insert into t values (1);")
    assert run(f"sqlite:///{db}", zero_rows_sql("SELECT a FROM t -- note;")) == (["a"], [])


# ---------------------------------------------------------------- R-09 fanout 上限與參數錯誤


def test_fanout_clamps_limits_and_reports_bad_params(mt, monkeypatch):
    r = mt.fanout("all_orders", {"dates": ["20261105"]}, max_depth=99, max_rows=10**9)
    assert any("max_depth=99" in n for n in r["notes"]) and any("max_rows=1000000000" in n for n in r["notes"])
    assert "nope" in mt.fanout("all_orders", {"nope": [1]})["error"]
    assert "缺少參數" in mt.fanout("all_orders", {})["error"]
    assert "error" in mt.fanout("all_orders", {"dates": ["x"]}, max_depth="abc")
    assert "error" in mt.fanout("all_orders", {"dates": ["x"]}, target="no_such_fn")
    monkeypatch.setenv("SEMANTIC_FANOUT_MAX_ROWS", "1")
    r = mt.fanout("all_orders", {"dates": ["20261105", "20261106"]})
    assert r["steps"][0]["status"] == "stopped"


def test_fanout_deadline_returns_partial_results(mt, monkeypatch):
    from semantic_mcp import fanout as fan
    real = fan.run

    def slow(*a, **kw):
        time.sleep(0.05)
        return real(*a, **kw)
    monkeypatch.setattr(fan, "run", slow)
    r = fan.fanout(mt.store, "all_orders", {"dates": ["20261105", "20261106", "20261010"]}, batch=1, deadline_s=0.01)
    assert r.steps[0]["status"] == "timeout" and r.steps[0]["batches"] < 3
    assert all(s["status"] == "skipped" for s in r.steps[1:])
    assert any("縮小輸入範圍" in n for n in r.notes)


def test_multi_param_batch_product_is_capped(tmp_path):
    from semantic_mcp import fanout as fan
    r = sem(tmp_path)
    write(r, "core/functions/two.yaml", {
        "name": "兩參數", "source": "db", "params": [{"name": "a", "type": "cust_id"}, {"name": "b", "type": "date_ymd"}],
        "outputs": [{"column": "no"}], "sql": "SELECT no FROM orders WHERE cust IN :a AND d IN :b", **OK})
    res = fan.fanout(Store(r), "two", {"a": [f"C{i}" for i in range(30)], "b": [str(i) for i in range(30)]}, batch=2)
    assert res.steps[0]["status"] == "refused" and "上限" in res.steps[0]["reason"]


# ---------------------------------------------------------------- R-13 連線逾時、R-14 錯誤去值


def test_engine_has_connect_timeout_and_pre_ping(monkeypatch):
    monkeypatch.setenv("SEMANTIC_CONNECT_TIMEOUT_S", "2")
    monkeypatch.setenv("SEMANTIC_POOL_SIZE", "2")
    url = "postgresql+psycopg://u:p@127.0.0.1:1/none"
    sources.engine.cache_clear()
    t0 = time.time()
    with pytest.raises(Exception) as e:
        sources.engine(url)
    assert time.time() - t0 < 10
    assert safe_error(e.value) == "資料庫連不上（詳細原因記在伺服器日誌）"
    sources.engine.cache_clear()


@pg
def test_db_errors_do_not_leak_values_or_hosts(tmp_path):
    r = tmp_path / "sem"
    write(r, "core/sources/pg.yaml", {"name": "PG", "type": "database", "dialect": "postgresql", "dev_url": PG, **OK})
    t = Tools(Store(r), "core")
    err = t.query("SELECT CAST((SELECT string_agg(datname, ',') FROM pg_database) AS int)")["error"]
    assert "erp_mock" not in err and "template" not in err and "invalid input syntax" in err
    err = t.query("SELECT nope FROM pg_class")["error"]
    assert "nope" in err                                                       # 非資料類錯誤保留，agent 才能自己修
    write(r, "core/sources/pg.yaml", {"name": "PG", "type": "database", "dialect": "postgresql",
                                      "dev_url": "postgresql+psycopg://dev:dev@127.0.0.1:1/erp_mock", **OK})
    err = Tools(Store(r), "core").query("SELECT 1")["error"]
    assert "127.0.0.1" not in err and ":1" not in err and "連不上" in err


@pg
def test_masking_on_postgres_semantics(tmp_path):
    r = tmp_path / "sem"
    write(r, "core/sources/pg.yaml", {"name": "PG", "type": "database", "dialect": "postgresql", "dev_url": PG, **OK})
    write(r, "core/tables/lines.yaml", {"name": "訂單單身", "source": "pg", "physical": "coptd", "grain": "一行", **OK})
    write(r, "core/fields/price.yaml", {"name": "單價", "table": "lines", "column": "td011", "meaning": "未稅單價",
                                        "sensitivity": "confidential", **OK})
    t = Tools(Store(r), "core")
    q = t.query("SELECT td011 FROM coptd", limit=2)
    assert q["rows"] == [["***"], ["***"]]
    assert "masked" not in t.query("SELECT SUM(td011) FROM coptd")


# ---------------------------------------------------------------- 回應大小（規模測試）


def test_large_query_returns_sample_and_hint(mt, monkeypatch):
    monkeypatch.setattr(server_mod, "MAX_RESPONSE_BYTES", 10)
    r = mt.query("SELECT no, memo FROM orders")
    assert r["row_count"] == 3 and len(r["rows"]) <= server_mod.RESPONSE_SAMPLE_ROWS and "彙總" in r["note_size"]


def test_mcp_responses_are_compact_json(mt):
    import anyio
    server = build_server(mt)
    res = anyio.run(server.call_tool, "query", {"sql": "SELECT no FROM orders ORDER BY no"})
    content = res.content if hasattr(res, "content") else res[0]
    text = content[0].text
    assert "\n" not in text and ": " not in text
    assert json.loads(text)["rows"] == [["001"], ["002"], ["003"]]


def test_query_limit_cap_default_is_2000():
    assert server_mod.MAX_QUERY_ROWS == int(os.environ.get("SEMANTIC_MAX_QUERY_ROWS", 2000))

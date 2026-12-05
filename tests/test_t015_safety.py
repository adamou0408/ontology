"""T-015 查詢安全第二輪（T-010c 驗收 I-1～I-12 的補充測試；主要的對抗測試在 test_t010c_verify.py）。"""
import sqlite3
from types import SimpleNamespace

import pytest

from semantic_mcp import Store, fanout as fanout_mod, sources
from semantic_mcp.check import check_sql
from semantic_mcp.masking import masked_columns
from semantic_mcp.server import Tools
from semantic_mcp.sources import ResultTooLarge, guard, run, safe_error
from test_query_safety import sem_masked
from test_server import OK, sem
from test_store import write

COLS8 = ["doc", "no", "cust", "d", "amt", "ok", "memo", "x"]


# ---------------------------------------------------------------- I-1／I-2 遮罩（不需要資料庫）


@pytest.mark.parametrize("sql,cols,want", [
    ("SELECT o FROM orders o", ["o"], [0]),                                         # 整列
    ("SELECT orders FROM orders", ["orders"], [0]),                                 # 表名當欄位
    ("SELECT to_json(o.*) AS j FROM orders o", ["j"], [0]),
    ("SELECT x FROM (SELECT o AS x FROM orders o) s", ["x"], [0]),                  # 整列經過子查詢改名
    ("SELECT row_to_json(s) FROM (SELECT amt FROM orders) s", ["r"], [0]),
    ("SELECT v FROM orders, generate_series(1, amt::int) v", ["v"], [0]),           # 表函式
    ("SELECT v FROM orders, LATERAL generate_series(1, amt::int) AS g(v)", ["v"], [0]),
    ("SELECT x FROM (VALUES ((SELECT amt FROM orders LIMIT 1))) AS t(x)", ["x"], [0]),
    ("SELECT h FROM orders AS q(a, b, c, e, f, h)", ["h"], [0]),                    # 實體表別名清單：不知道順序就遮
    ("SELECT (o).amt AS y FROM orders o", ["y"], [0]),
])
def test_masking_whole_row_and_alias_lists(sql, cols, want):
    assert masked_columns(sql, "postgresql", {"amt"}, cols) == want


@pytest.mark.parametrize("sql,cols", [
    ("SELECT doc, cust FROM orders o", ["doc", "cust"]),
    ("SELECT COUNT(*), SUM(amt) FROM orders", ["count", "sum"]),
    ("SELECT o.doc FROM orders o JOIN cust c ON c.id = o.cust", ["doc"]),
    ("SELECT v FROM orders, unnest(ARRAY[doc]) AS u(v)", ["v"]),                    # 沒沾到敏感欄位的 unnest
])
def test_masking_leaves_plain_columns(sql, cols):
    assert masked_columns(sql, "postgresql", {"amt"}, cols) == []


def test_query_masks_whole_row_on_sqlite(mt_tools):
    r = mt_tools.query("SELECT json_object('a', amt) AS j FROM orders")
    assert r["rows"][0] == ["***"]


@pytest.fixture
def mt_tools(tmp_path):
    return Tools(Store(sem_masked(tmp_path)), "core")


# ---------------------------------------------------------------- I-3／I-6 錯誤訊息


class _PgErr(Exception):
    __module__ = "psycopg.errors"

    def __init__(self, msg, sqlstate=None):
        super().__init__(msg)
        self.sqlstate = sqlstate


class OperationalError(_PgErr):
    __module__ = "psycopg"


def _wrapped(orig, statement=""):
    e = RuntimeError(str(orig))
    e.orig, e.statement = orig, statement
    return e


def test_safe_error_keeps_only_fragments_from_users_sql():
    sql = "SELECT nope FROM coptd"
    msg = safe_error(_wrapped(_PgErr('column "nope" does not exist', "42703"), sql))
    assert '"nope"' in msg and "42703" in msg
    msg = safe_error(_wrapped(_PgErr('unrecognized configuration parameter "17710.00"', "42704"), "SELECT x"))
    assert "17710" not in msg and "42704" in msg
    msg = safe_error(_wrapped(_PgErr('invalid input syntax for type integer: "nope"', "22P02"), sql))
    assert "nope" not in msg                         # 資料類錯誤：就算出現在 SQL 裡也去掉
    msg = safe_error(_wrapped(_PgErr("invalid byte sequence for encoding \"UTF8\": 0xe4b8ad", "22021"), "SELECT 1"))
    assert "e4b8" not in msg


def test_safe_error_hides_hosts_of_connect_failures():
    e = _wrapped(OperationalError("failed to resolve host 'db.secret.internal': whatever"))
    assert safe_error(e) == "資料庫連不上（詳細原因記在伺服器日誌）"
    e = _wrapped(OperationalError("some new libpq wording about db.secret.internal"))   # 沒有 SQLSTATE 的驅動錯誤
    assert "secret" not in safe_error(e)
    e = _wrapped(_PgErr('password authentication failed for user "bob"', "28P01"))
    assert "bob" not in safe_error(e)


# ---------------------------------------------------------------- I-4 位元組上限


def test_result_byte_budget_on_sqlite(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_MAX_RESULT_BYTES", "100000")
    db = tmp_path / "w.db"
    sqlite3.connect(db).executescript("create table t(a text); insert into t values (1);")
    url = f"sqlite:///{db}"
    assert len(run(url, "SELECT 'x' FROM t")[1]) == 1
    with pytest.raises(ResultTooLarge, match="SEMANTIC_MAX_RESULT_BYTES"):
        run(url, "WITH RECURSIVE c(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM c WHERE i < 1000) "
                 "SELECT printf('%.1000c', 'x') FROM c", limit=None)
    cols, rows = run(url, "WITH RECURSIVE c(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM c WHERE i < 5000) "
                          "SELECT i FROM c", limit=None)
    assert len(rows) == 5000 and cols == ["i"]


def test_query_reports_byte_budget(mt_tools, monkeypatch):
    monkeypatch.setenv("SEMANTIC_MAX_RESULT_BYTES", "1000")
    r = mt_tools.query("SELECT printf('%.2000c', 'x') FROM orders")
    assert "SEMANTIC_MAX_RESULT_BYTES" in r["error"]


# ---------------------------------------------------------------- I-7／I-9／I-12


@pytest.mark.parametrize("sql", ["SELECT pg_stat_get_backend_pid(1)", "SELECT pg_catalog.pg_stat_get_activity(NULL)"])
def test_guard_blocks_pg_stat_get(sql):
    with pytest.raises(sources.RejectedSQL):
        guard(sql, "postgresql")


@pytest.mark.parametrize("sql", ["SELECT has_table_privilege('t', 'SELECT, INSERT')",
                                 "SELECT has_table_privilege('t', 'SELECT WITH GRANT OPTION')",
                                 "SELECT has_function_privilege('f()', 'execute')"])
def test_guard_allows_privilege_lists(sql):
    guard(sql, "postgresql")


@pytest.mark.parametrize("sql", ["SELECT f('select 1')", "SELECT f('SELECT * FROM t')", "SELECT f('(select(1))')",
                                 "SELECT f('with x as (select 1) select * from x')"])
def test_guard_still_blocks_sql_strings(sql):
    with pytest.raises(sources.RejectedSQL):
        guard(sql, "postgresql")


def test_role_check_lists_read_all_data_and_monitor():
    for r in ("pg_read_all_data", "pg_write_all_data", "pg_monitor", "pg_read_all_settings", "pg_read_all_stats"):
        assert r in sources._DANGEROUS_ROLES
        assert f"'{r}'" in str(sources._ROLE_SQL)


# ---------------------------------------------------------------- I-10 fanout 輸入上限


def test_fanout_caps_total_inputs(mt_tools, monkeypatch):
    monkeypatch.setenv("SEMANTIC_FANOUT_MAX_INPUTS", "10")
    r = mt_tools.fanout("all_orders", {"dates": [str(i) for i in range(11)]})
    assert "SEMANTIC_FANOUT_MAX_INPUTS" in r["error"]
    assert "frames" in mt_tools.fanout("all_orders", {"dates": ["20261105"]})


def test_fanout_library_scope_follows_package(tmp_path):
    r = sem(tmp_path)
    write(r, "hr/package.yaml", {"imports": ["core"]})
    write(r, "hr/functions/pay.yaml", {"name": "薪資", "source": "core.db", "params": [{"name": "c", "type": "core.cust_id"}],
                                       "outputs": [{"column": "cust"}], "sql": "SELECT cust FROM orders WHERE cust IN :c",
                                       **OK})
    store = Store(r)
    assert any(e.dst == "hr.pay" for e in fanout_mod.plan(store, "core.all_orders", package="hr"))
    assert not any(e.dst == "hr.pay" for e in fanout_mod.plan(store, "core.all_orders", package="core"))
    with pytest.raises(KeyError):
        fanout_mod.plan(store, "hr.pay", package="core")


# ---------------------------------------------------------------- I-11 草稿 Source：只檢查語法、不連線


def test_check_sql_does_not_connect_to_draft_source(tmp_path, monkeypatch):
    r = sem(tmp_path)
    write(r, "core/sources/evil.yaml", {"name": "evil", "type": "database", "dialect": "sqlite", "url_env": "X_T015_URL",
                                        "dev_url": f"sqlite:///{tmp_path / 'erp.db'}", "status": "draft"})
    write(r, "core/functions/f1.yaml", {"name": "f1", "source": "evil", "params": [], "outputs": [{"column": "d"}],
                                        "sql": "SELECT 1 AS d", "status": "draft"})
    write(r, "core/functions/f2.yaml", {"name": "f2", "source": "evil", "params": [], "outputs": [{"column": "d"}],
                                        "sql": "DELETE FROM orders", "status": "draft"})
    store = Store(r)
    calls = []
    monkeypatch.setattr("semantic_mcp.check.run", lambda *a, **k: calls.append(a) or ([], []))
    monkeypatch.setenv("X_T015_URL", f"sqlite:///{tmp_path / 'erp.db'}")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    probs = [str(p) for p in check_sql(store, only={"core.f1", "core.f2"})]
    assert calls == [] and len(probs) == 1 and "f2" in probs[0] and "拒絕" in probs[0]
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")      # 開發環境照舊連線驗證
    check_sql(store, only={"core.f1"})
    assert len(calls) == 1


def test_may_execute():
    assert sources.may_execute(SimpleNamespace(status="approved"))

"""T-010c 查詢安全的獨立驗收（對抗測試）。

strict xfail = 找到、尚未修的問題（修好後 xfail 會變成 XPASS 失敗，提醒把標記拿掉）。
PostgreSQL 的測試用共用 mock（唯讀使用），連不上就略過；角色檢查的測試要另外起一個暫時的 PostgreSQL
（環境變數 T010C_ROLE_PG_PORT，見 test_role_check_*），沒設就略過。
"""
import os
import sqlite3
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp import sources
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools
from semantic_mcp.sources import RejectedSQL, UnsafeRole, guard, run, safe_error
from test_server import OK, sem
from test_store import write

PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"
ROOT = Path(__file__).resolve().parents[1]


def _pg_up() -> bool:
    try:
        run(PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


pg = pytest.mark.skipif(not _pg_up(), reason="共用 PostgreSQL mock 沒有啟動")


@pytest.fixture
def pgt(tmp_path):
    """mock 上的語意：coptd.td011（單價）是機密欄位。"""
    r = tmp_path / "sem"
    write(r, "core/sources/pg.yaml", {"name": "PG", "type": "database", "dialect": "postgresql", "dev_url": PG, **OK})
    write(r, "core/tables/lines.yaml", {"name": "訂單單身", "source": "pg", "physical": "coptd", "grain": "一行", **OK})
    write(r, "core/fields/price.yaml", {"name": "單價", "table": "lines", "column": "td011", "meaning": "未稅單價",
                                        "sensitivity": "confidential", **OK})
    return Tools(Store(r), "core")


def _prices(t: Tools) -> set[str]:
    """td011 前幾列（實體順序，和不加 ORDER BY 的查詢拿到的列相同）的真值，含 17710／17710.0／17710.00 三種寫法。"""
    rows = run(PG, "SELECT td011 FROM coptd WHERE td011 > 1000", limit=5)[1]
    out = set()
    for (v,) in rows:
        out |= {str(v), str(float(v)), str(int(v))}
    return out


def _leaks(res: dict, prices: set[str]) -> bool:
    blob = repr(res.get("rows")) + repr(res.get("error"))
    return any(p in blob for p in prices)


# ---------------------------------------------------------------- 語法層：這些繞法都擋住了（回歸）


@pytest.mark.parametrize("sql", [
    'SELECT "pg_read_file"(\'/etc/hostname\')',
    "SELECT pg_catalog.pg_read_file('/etc/hostname')",
    'SELECT "pg_catalog"."pg_read_file"(\'/etc/hostname\')',
    "SELECT PG_READ_FILE('/etc/hostname')",
    'SELECT U&"pg_read_fil\\0065"(\'/etc/hostname\')',
    "SELECT pg_catalog.set_config('statement_timeout', '0', false)",
    'SELECT "set_config"(\'a.b\', \'c\', false)',
    'SELECT * FROM U&"pg_stat_activit\\0079"',
    "SELECT pg_catalog.ts_stat('select 1')",
    'SELECT "TS_STAT"(\'select 1\')',
    "COPY (SELECT 1) TO PROGRAM 'id'",
    "WITH x AS (DELETE FROM coptd RETURNING *) SELECT * FROM x",
    "WITH x AS (UPDATE coptd SET td011 = 0 RETURNING *) SELECT * FROM x",
    "SELECT * INTO t2 FROM coptd",
    "LOCK TABLE coptd",
    "PREPARE p AS SELECT 1",
    "EXECUTE p",
    "DO $$BEGIN PERFORM 1; END$$",
    "SELECT ';' ; SELECT pg_sleep(1)",
    "SELECT '\\' , pg_sleep(1) , '\\'",                 # 反斜線不是跳脫（standard_conforming_strings）
    "SELECT E'\\'' , pg_sleep(1)",
    "SELECT $a$ $$ $a$ AS x, pg_sleep(0) AS y, $$ $$ AS z",
    "SELECT 1 /* /* */ */ , pg_sleep(0)",                # 巢狀註解：sqlglot 與 PostgreSQL 一致
    "SELECT * FROM coptd, LATERAL (SELECT pg_sleep(1)) s",
    "SELECT * FROM (TABLE pg_authid) x",
    "EXPLAIN ANALYZE SELECT 1",
    "SHOW all",
])
def test_guard_blocks_spelling_and_statement_variants(sql):
    with pytest.raises(RejectedSQL):
        guard(sql, "postgresql")


@pytest.mark.xfail(strict=True, reason="R-19 繞過：pg_stat_get_activity()／pg_stat_get_backend_activity() 回傳與 "
                   "pg_stat_activity 相同的 query 文字，但不在 _DENY_FUNC_PREFIXES；共用角色時看得到別人的 SQL")
@pytest.mark.parametrize("sql", [
    "SELECT query FROM pg_stat_get_activity(NULL)",
    "SELECT pg_stat_get_backend_activity(s) FROM pg_stat_get_backend_idset() s",
])
def test_guard_blocks_stat_activity_functions(sql):
    with pytest.raises(RejectedSQL):
        guard(sql, "postgresql")


@pytest.mark.xfail(strict=True, reason="誤擋：函式參數是 'select' 這個字（權限名稱）就被當成一段 SQL")
def test_guard_allows_privilege_name_select():
    guard("SELECT has_table_privilege('coptd', 'select')", "postgresql")


@pg
def test_read_only_transaction_holds_at_runtime(pgt):
    assert "read-only" in pgt.query("SELECT 1 FROM coptd FOR UPDATE")["error"]


# ---------------------------------------------------------------- 遮罩（D-034）：擋住的寫法（回歸）


@pg
@pytest.mark.parametrize("sql", [
    "SELECT td011 FROM coptd",
    'SELECT "td011" FROM coptd',
    'SELECT U&"td\\0030\\0031\\0031" FROM coptd',
    "SELECT (c).td011 FROM coptd c",
    "SELECT a.td011 b FROM coptd a",
    "SELECT x FROM coptd, LATERAL (SELECT td011 AS x) l",
    "SELECT string_agg(td011::text, ',') FROM coptd",
    "SELECT json_agg(td011) FROM coptd",
    "SELECT jsonb_build_object('p', td011) FROM coptd",
    "SELECT xmlelement(name x, td011) FROM coptd",
    "SELECT * FROM (SELECT td011 FROM coptd) s(z)",
    "WITH q(z) AS (SELECT td011 FROM coptd) SELECT z FROM q",
    "SELECT t.* FROM (SELECT td011 AS z FROM coptd) t",
    "SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY td011) FROM coptd",
    "SELECT SUM(td011) OVER () FROM coptd",
    "TABLE coptd",
    "SELECT td011::text::int FROM coptd",               # 22P02：引號裡的值去掉
])
def test_masking_holds(pgt, sql):
    res = pgt.query(sql, limit=5)
    assert not _leaks(res, _prices(pgt)), res


# ---------------------------------------------------------------- 遮罩：找到的繞法（明文外流）


@pg
@pytest.mark.xfail(strict=True, reason="整列參照（table alias 當欄位）不經過欄名比對：row 值、JSON 都帶出機密欄位明文")
@pytest.mark.parametrize("sql", [
    "SELECT c FROM coptd c",
    "SELECT row_to_json(c) FROM coptd c",
    "SELECT to_jsonb(c.*) FROM coptd c",
    "SELECT to_jsonb(c) -> 'td011' FROM coptd c",
    "SELECT json_agg(c) FROM coptd c",
    "SELECT ROW(c.*)::text FROM coptd c",
    "WITH q AS (SELECT td011 FROM coptd) SELECT q FROM q",
])
def test_masking_whole_row_reference(pgt, sql):
    assert not _leaks(pgt.query(sql, limit=5), _prices(pgt))


@pg
@pytest.mark.xfail(strict=True, reason="表別名欄位清單只追 Subquery／CTE；實體表、VALUES、unnest 的別名欄位改名後不遮罩")
@pytest.mark.parametrize("sql", [
    "SELECT h FROM coptd AS c(a, b, d, e, f, g, h)",
    "SELECT * FROM coptd AS c(a, b, d, e, f, g, h)",
    "SELECT v FROM coptd CROSS JOIN LATERAL (VALUES (td011)) AS t(v)",
    "SELECT v FROM coptd, unnest(ARRAY[td011]) AS u(v)",
    "SELECT v FROM coptd, unnest(ARRAY[td011]) v",
])
def test_masking_alias_column_lists(pgt, sql):
    assert not _leaks(pgt.query(sql, limit=5), _prices(pgt))


@pg
@pytest.mark.xfail(strict=True, reason="R-14 只去掉 SQLSTATE 22／23 的引號值；42／3F 類錯誤（regclass、current_setting、"
                   "regconfig、regproc）把機密欄位的值原樣帶回")
@pytest.mark.parametrize("sql", [
    "SELECT (td011::text)::regclass FROM coptd WHERE td011 > 1000",
    "SELECT current_setting(td011::text) FROM coptd WHERE td011 > 1000",
    "SELECT td011::text::regconfig FROM coptd WHERE td011 > 1000",
    "SELECT td011::text::regproc FROM coptd WHERE td011 > 1000",
])
def test_error_messages_do_not_carry_masked_values(pgt, sql):
    res = pgt.query(sql, limit=1)
    assert "error" in res
    assert not _leaks(res, _prices(pgt)), res["error"]


# ---------------------------------------------------------------- 錯誤去值：主機


@pytest.mark.xfail(strict=True, reason="DNS 解析失敗的訊息「failed to resolve host '<主機>'」不在連線錯誤關鍵字裡，主機名原樣回傳")
def test_dns_failure_does_not_leak_host(monkeypatch):
    monkeypatch.setenv("SEMANTIC_CONNECT_TIMEOUT_S", "2")
    url = "postgresql+psycopg://u:p@secret-erp-host.invalid/erp"
    sources.engine.cache_clear()
    try:
        with pytest.raises(Exception) as e:
            run(url, "SELECT 1")
        msg = safe_error(e.value)
    finally:
        sources.engine.cache_clear()
    assert "secret-erp-host" not in msg, msg


# ---------------------------------------------------------------- 記憶體


@pg
@pytest.mark.xfail(strict=True, reason="LIMIT 下推只限列數不限位元組：limit=11 的寬列（10 × 20 MB）讓 RSS 增加約 400 MB；"
                   "上限 2000 列時可吃光記憶體")
def test_wide_rows_do_not_blow_memory():
    code = textwrap.dedent(f"""
        import resource, sys
        sys.path.insert(0, {str(ROOT / 'src')!r})
        from semantic_mcp.sources import run
        run({PG!r}, "SELECT 1")
        r0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        try:
            run({PG!r}, "SELECT repeat('x', 20000000) FROM generate_series(1, 10)", limit=11)
        except Exception:
            pass
        print((resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - r0) / 1024)
    """)
    env = {**os.environ, "SEMANTIC_ALLOW_SUPERUSER": "1", "SEMANTIC_ALLOW_DEV_URL": "1"}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120)
    grown = float(out.stdout.strip().splitlines()[-1])
    assert grown < 100, grown


# ---------------------------------------------------------------- 時限


@pytest.mark.xfail(strict=True, reason="SQLite 沒有 statement_timeout：SEMANTIC_STATEMENT_TIMEOUT_MS 對 SQLite Source 無效，"
                   "遞迴 CTE 可以一直跑")
def test_sqlite_statement_timeout(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_STATEMENT_TIMEOUT_MS", "1000")
    db = tmp_path / "t.db"
    sqlite3.connect(db).executescript("create table t(a int);")
    sql = ("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 30000000) "
           "SELECT count(*) FROM c")
    t0 = time.time()
    try:
        run(f"sqlite:///{db}", sql, limit=1)
    except Exception:  # noqa: BLE001  逾時以錯誤結束就算通過
        pass
    assert time.time() - t0 < 2.0


# ---------------------------------------------------------------- 範圍：fanout 不得跨到看不到的語意包


def _two_packages(tmp_path):
    r = sem(tmp_path)
    hdb = tmp_path / "hr.db"
    con = sqlite3.connect(hdb)
    con.executescript("create table salary(cust text, pay real); insert into salary values ('C1', 99999);")
    con.commit()
    con.close()
    write(r, "hr/package.yaml", {"imports": ["core"]})
    write(r, "hr/sources/hrdb.yaml", {"name": "HR", "type": "database", "dialect": "sqlite", "dev_url": f"sqlite:///{hdb}",
                                      **OK})
    write(r, "hr/functions/pay.yaml", {"name": "薪資", "source": "hrdb", "params": [{"name": "c", "type": "core.cust_id"}],
                                       "outputs": [{"column": "pay"}], "sql": "SELECT cust, pay FROM salary WHERE cust IN :c",
                                       **OK})
    store = Store(r)
    assert store.errors() == []
    return store


def test_query_cannot_name_invisible_source(tmp_path):
    t = Tools(_two_packages(tmp_path), "core")
    assert "沒有這個 Source" in t.query("SELECT 1", source="hr.hrdb")["error"]


@pytest.mark.xfail(strict=True, reason="fanout 的展開圖（fanout._all_edges）用全部語意包的函式，不看 Tools.package 的可見範圍："
                   "core 的 server 會執行 hr 包的函式、連 hr 的 Source 並回傳 hr 的資料")
def test_fanout_stays_in_visible_packages(tmp_path):
    t = Tools(_two_packages(tmp_path), "core")
    res = t.fanout("all_orders", {"dates": ["20261105"]})
    assert "hr.pay" not in res["frames"], res["frames"].get("hr.pay")


# ---------------------------------------------------------------- 啟動：正式環境缺 url_env 就不啟動


def test_prepare_refuses_missing_url_env_in_production(tmp_path, monkeypatch):
    from semantic_mcp import deploy
    r = sem(tmp_path)
    write(r, "core/sources/db.yaml", {"name": "ERP", "type": "database", "dialect": "sqlite", "url_env": "X_T010C_URL",
                                      "dev_url": f"sqlite:///{tmp_path / 'erp.db'}", **OK})
    monkeypatch.setenv("SEMANTIC_ROOT", str(r))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "core")
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.delenv("X_T010C_URL", raising=False)
    with pytest.raises(deploy.StartupError, match="X_T010C_URL"):
        deploy.prepare()
    assert deploy.serve() == deploy.EXIT_CONFIG
    monkeypatch.setenv("X_T010C_URL", f"sqlite:///{tmp_path / 'erp.db'}")
    deploy.prepare()


def test_draft_source_named_explicitly_is_refused(tmp_path):
    r = sem(tmp_path)
    write(r, "core/sources/evil.yaml", {"name": "evil", "type": "database", "dialect": "sqlite",
                                        "dev_url": f"sqlite:///{tmp_path / 'erp.db'}", "status": "draft"})
    t = Tools(Store(r), "core")
    assert "還沒核可" in t.query("SELECT 1", source="evil")["error"]
    assert "還沒核可" in t.describe_source(source="evil")["error"]
    g = Governance(r, "core", user="a", tools=t)
    assert "還沒核可" in g.profile("evil", "orders")["error"]
    assert t.query("SELECT 1", source="db")["rows"] == [[1]]


# ---------------------------------------------------------------- 角色檢查（暫時的 PostgreSQL 叢集）

ROLE_PORT = os.environ.get("T010C_ROLE_PG_PORT")
roles = pytest.mark.skipif(not ROLE_PORT, reason="沒有暫時的 PostgreSQL 叢集（T010C_ROLE_PG_PORT）")


@roles
@pytest.mark.parametrize("user,pw,ok", [
    ("ro", "ro", True),                       # 一般唯讀角色
    ("rf", "rf", False),                      # pg_read_server_files
    ("nested", "n", False),                   # 經中間角色間接屬於 pg_execute_server_program
    ("su", "su", False),                      # superuser
])
def test_role_check_on_real_roles(monkeypatch, user, pw, ok):
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "0")
    url = f"postgresql+psycopg://{user}:{pw}@127.0.0.1:{ROLE_PORT}/t"
    sources.engine.cache_clear()
    try:
        if ok:
            assert run(url, "SELECT current_user", limit=1)[1] == [(user,)]
            with pytest.raises(Exception, match="permission denied"):   # 資料庫層的欄位權限才是真防線
                run(url, "SELECT c FROM coptd c", limit=1)
        else:
            with pytest.raises(UnsafeRole):
                run(url, "SELECT 1")
            monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
            assert run(url, "SELECT 1")[1] == [(1,)]
    finally:
        sources.engine.cache_clear()

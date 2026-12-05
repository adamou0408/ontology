"""T-031：T-030 驗收問題 T30V-1～5 的補強，以及 MySQL／MariaDB 連線層防護（唯讀交易、語句時限、列鎖、系統表）。
沒有 MySQL 可實跑：連線層用假的 DB-API 模組（記錄送出的每一句 SQL），經過真正的 SQLAlchemy MySQL 方言與 sources.run。
不碰 PG。
"""
import types

import pytest
from sqlalchemy import create_engine as _real_create_engine

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, clear_privilege_guards, guard, mysql_session_statements
from semantic_mcp.store import physical_table_name
from test_t030 import MSSQL, MYSQL, PG, SQLITE, _tools


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _rejected(sql: str, dialect) -> bool:
    try:
        guard(sql, dialect)
    except RejectedSQL:
        return True
    return False


# ====================================================================== 假的 MySQL DB-API（記錄送出的 SQL）

class _FakeError(Exception):
    pass


def _fake_dbapi(version: str):
    log: list = []

    class Cursor:
        def __init__(self):
            self.description, self.rows, self.rowcount, self.lastrowid = None, [], -1, None

        def _set(self, cols, rows):
            self.description = [(c, None, None, None, None, None, None) for c in cols]
            self.rows = list(rows)

        def execute(self, sql, params=None):
            log.append(sql)
            u = sql.strip().upper()
            if u.startswith("SELECT VERSION()"):
                self._set(["VERSION()"], [(version,)])
            elif u.startswith("SHOW VARIABLES LIKE"):
                name = sql.split("'")[1]
                self._set(["Variable_name", "Value"], [(name, {"lower_case_table_names": "0"}.get(name, ""))])
            elif "@@TRANSACTION_ISOLATION" in u or "@@TX_ISOLATION" in u:
                self._set(["x"], [("REPEATABLE-READ",)])
            elif u.startswith("SELECT @@"):
                self._set(["x"], [({"LOWER_CASE_TABLE_NAMES": "0"}.get(u[9:].strip(), ""),)])
            elif u.startswith("SELECT DATABASE()"):
                self._set(["d"], [("db",)])
            elif u.startswith("SELECT"):
                self._set(["a", "b"], [(1, "x"), (2, "y")])
            else:
                self.description, self.rows = None, []

        def fetchone(self):
            return self.rows.pop(0) if self.rows else None

        def fetchmany(self, n=1):
            out, self.rows = self.rows[:n], self.rows[n:]
            return out

        def fetchall(self):
            out, self.rows = self.rows, []
            return out

        def close(self):
            pass

    class Conn:
        charset = "utf8mb4"

        def cursor(self, *a, **k):
            return Cursor()

        def commit(self):
            log.append("<commit>")

        def rollback(self):
            log.append("<rollback>")

        def close(self):
            pass

        def ping(self, *a, **k):
            return True

        def get_server_info(self):
            return version

        def character_set_name(self):
            return "utf8mb4"

    m = types.ModuleType("fake_mysql_dbapi")
    m.paramstyle, m.apilevel, m.threadsafety = "pyformat", "2.0", 1
    m.Error, m.Warning = _FakeError, Warning
    for n in ("InterfaceError", "DatabaseError", "DataError", "OperationalError", "IntegrityError", "InternalError",
              "ProgrammingError", "NotSupportedError"):
        setattr(m, n, type(n, (_FakeError,), {}))
    connects: list = []

    def connect(*a, **k):
        connects.append(k)
        return Conn()
    m.connect = connect
    return m, log, connects


@pytest.fixture
def fake_mysql(monkeypatch):
    """回傳 make(version) → (log, connects)；sources.create_engine 改成用假 DB-API 模組。"""
    def make(version: str):
        mod, log, connects = _fake_dbapi(version)
        monkeypatch.setattr(sources, "create_engine", lambda url, **kw: _real_create_engine(url, module=mod, **kw))
        sources.engine.cache_clear()
        return log, connects
    yield make
    sources.engine.cache_clear()


def _after(log: list, stmt: str) -> list:
    return log[log.index(stmt) + 1:]


@pytest.mark.parametrize("url,version,limit_stmt", [
    ("mysql+pymysql://u:p@h/db", "8.0.36", "SET SESSION max_execution_time = 30000"),
    ("mysql://u:p@h/db", "5.7.44-log", "SET SESSION max_execution_time = 30000"),
    ("mariadb+pymysql://u:p@h/db", "10.11.6-MariaDB", "SET SESSION max_statement_time = 30"),
    ("mysql+pymysql://u:p@h/db", "5.5.5-10.6.12-MariaDB-1:10.6.12+maria~ubu2004", "SET SESSION max_statement_time = 30"),
])
def test_mysql_connection_read_only_and_timeout(fake_mysql, monkeypatch, url, version, limit_stmt):
    monkeypatch.delenv("SEMANTIC_STATEMENT_TIMEOUT_MS", raising=False)
    log, connects = fake_mysql(version)
    cols, rows = sources.run(url, "SELECT a, b FROM t", limit=5)
    assert cols == ["a", "b"] and rows == [(1, "x"), (2, "y")]
    # 新連線：先設唯讀與時限
    assert "SET SESSION TRANSACTION READ ONLY" in log and limit_stmt in log
    # 每段查詢：先開唯讀交易、再執行使用者的 SQL，最後 rollback（不 commit）
    q = log.index("SELECT a, b FROM t")
    assert log[q - 1] == "START TRANSACTION READ ONLY"
    assert log.index("SET SESSION TRANSACTION READ ONLY") < q and log.index(limit_stmt) < q
    assert "<rollback>" in log[q:] and "<commit>" not in log[q:]
    assert connects[0].get("connect_timeout") == 5


def test_mysql_every_query_starts_read_only_transaction(fake_mysql):
    log, _ = fake_mysql("8.0.36")
    url = "mysql+pymysql://u:p@h/db"
    sources.run(url, "SELECT a FROM t")
    sources.run(url, "SELECT b FROM u")
    assert log.count("SET SESSION TRANSACTION READ ONLY") == 1           # 連線池重用，只設一次
    for q in ("SELECT a FROM t", "SELECT b FROM u"):
        assert log[log.index(q) - 1] == "START TRANSACTION READ ONLY"


def test_mysql_timeout_follows_env(fake_mysql, monkeypatch):
    monkeypatch.setenv("SEMANTIC_STATEMENT_TIMEOUT_MS", "4500")
    assert mysql_session_statements("8.0.36")[1] == "SET SESSION max_execution_time = 4500"
    assert mysql_session_statements("10.6.1-MariaDB")[1] == "SET SESSION max_statement_time = 4.5"
    log, _ = fake_mysql("8.0.36")
    sources.run("mysql+pymysql://u:p@h/db", "SELECT 1")
    assert "SET SESSION max_execution_time = 4500" in log


def test_mysql_guard_runs_before_connection_sql(fake_mysql):
    log, _ = fake_mysql("8.0.36")
    with pytest.raises(RejectedSQL):
        sources.run("mysql+pymysql://u:p@h/db", "SELECT a FROM t FOR UPDATE")
    assert not any("FOR UPDATE" in str(x) for x in log)


def test_mysql_connect_timeout_only_for_known_drivers(fake_mysql):
    _, connects = fake_mysql("8.0.36")
    sources.run("mysql+mysqlconnector://u:p@h/db", "SELECT 1")
    assert "connect_timeout" not in connects[0]


def test_mysql_session_setup_failure_fails_connection(monkeypatch):
    """設唯讀或時限失敗（例如舊版 MySQL 沒有 max_execution_time）就讓連線失敗，不在沒有防護的連線上執行。"""
    class Cur:
        def execute(self, sql):
            if "max_execution_time" in sql:
                raise RuntimeError("Unknown system variable 'max_execution_time'")

        def fetchone(self):
            return ("5.6.51",)

        def close(self):
            pass

    class Con:
        def cursor(self):
            return Cur()
    with pytest.raises(RuntimeError):
        sources.mysql_session_setup(Con())


def test_is_mysql_url():
    assert sources.is_mysql_url("mysql+pymysql://u@h/d") and sources.is_mysql_url("MariaDB://u@h/d")
    assert not sources.is_mysql_url("postgresql://u@h/d") and not sources.is_mysql_url("sqlite:///x.db")


# ====================================================================== guard：列鎖、MySQL 系統表

@pytest.mark.parametrize("dialect", ["mysql", "mariadb", None, "mssql", "sqlite"])
@pytest.mark.parametrize("sql", [
    "SELECT a FROM t FOR UPDATE", "SELECT a FROM t FOR UPDATE NOWAIT", "SELECT a FROM t FOR UPDATE SKIP LOCKED",
    "SELECT a FROM t FOR SHARE", "SELECT a FROM t LOCK IN SHARE MODE", "select a from t for  update",
    "SELECT * FROM (SELECT a FROM t FOR UPDATE) x", "SELECT 1 UNION (SELECT a FROM t FOR SHARE)",
])
def test_row_locks_rejected(dialect, sql):
    assert _rejected(sql, dialect)


@pytest.mark.parametrize("sql", [
    "SELECT user, authentication_string FROM mysql.user", "SELECT * FROM `mysql`.`user`", "SELECT * FROM MySQL.db",
    "SELECT * FROM performance_schema.events_statements_history", "SELECT * FROM PERFORMANCE_SCHEMA.threads",
    "SELECT * FROM sys.processlist", "SELECT * FROM sys.statement_analysis",
    "SELECT * FROM information_schema.processlist", "SELECT info FROM INFORMATION_SCHEMA.PROCESSLIST",
    "SELECT a FROM t WHERE a IN (SELECT user FROM mysql.user)", "SELECT a FROM t JOIN mysql.user u ON 1=1",
])
@pytest.mark.parametrize("dialect", ["mysql", "mariadb", None])
def test_mysql_system_tables_rejected(dialect, sql):
    assert _rejected(sql, dialect)


def test_processlist_rejected_any_dialect():
    for d in ("postgresql", "mssql", "sqlite"):
        assert _rejected("SELECT * FROM information_schema.processlist", d)


# ====================================================================== guard：解析錯誤一律拒絕

@pytest.mark.parametrize("sql,dialect", [
    ("SELECT 'abc", "mysql"), ("SELECT \"abc", "postgresql"), ("SELECT $$abc", "postgresql"), ("SELECT [abc", "mssql"),
    ("SELECT `abc", "mysql"), ("SELECT 'a' 'b", None),
])
def test_guard_token_errors_are_rejections(sql, dialect):
    assert _rejected(sql, dialect)


def test_guard_recursion_error_is_rejection(monkeypatch):
    def boom(*a, **k):
        raise RecursionError("maximum recursion depth exceeded")
    monkeypatch.setattr(sources.sqlglot, "parse", boom)
    with pytest.raises(RejectedSQL):
        guard("SELECT 1", "postgresql")


def test_guard_other_errors_are_rejections(monkeypatch):
    def boom(*a, **k):
        raise sources.sqlglot.errors.TokenError("Error tokenizing 'x'")
    monkeypatch.setattr(sources.sqlglot, "parse", boom)
    with pytest.raises(RejectedSQL):
        guard("SELECT 1", "mysql")


def test_guard_deep_nesting_rejected_not_crash():
    sql = "SELECT " + "(" * 5000 + "1" + ")" * 5000
    for d in ("postgresql", "mysql", None):
        try:
            guard(sql, d)
        except RejectedSQL:
            pass


# ====================================================================== T30V-2：兩種字串讀法

@pytest.mark.parametrize("sql", [
    "SELECT 'a\\' , SLEEP(5) -- '", "SELECT 'a\\' , sleep (5) # '", "SELECT 'a\\' , BENCHMARK(1e9, MD5(1)) -- '",
    "SELECT 'a\\' INTO DUMPFILE '/tmp/f' -- '", "SELECT 'a\\' FROM t FOR UPDATE -- '",
    "SELECT 'a\\' FROM t LOCK IN SHARE MODE -- '", "SELECT 'a\\' , (SELECT 1 FROM mysql.user) -- '",
    "SELECT 'a\\' FROM performance_schema.threads -- '", "SELECT 'a\\'; DROP TABLE t; -- '",
    "SELECT 'a\\' , `SLEEP`(5) -- '", "SELECT 'a\\' , SLEEP/**/(5) -- '", "SELECT 2 'a\\' --1, SLEEP(5) '",
    "SELECT a FROM t WHERE note = 'sleep(5) \\' into outfile '/tmp/x' -- '",   # 標準讀法下 into outfile 在字串外
])
@pytest.mark.parametrize("dialect", ["mysql", "mariadb", None])
def test_t30v2_other_reading_rejected(dialect, sql):
    assert _rejected(sql, dialect)


@pytest.mark.parametrize("sql", [
    "SELECT a FROM t WHERE b LIKE 'O\\'Brien%'",                     # 反斜線跳脫的單引號：另一種讀法沒有危險的字
    "SELECT a FROM t WHERE p = 'C:\\\\temp\\\\x' AND c = 1",          # \\ 兩種讀法邊界相同
    "SELECT a FROM t WHERE p = 'C:\\path\\file'",                   # 反斜線後面不是引號：邊界相同
    "SELECT a FROM t WHERE b = 'x\\'y' AND sleep_hours > 8",         # sleep_hours 不是 sleep
    "SELECT a FROM t WHERE b = 'it''s' AND c = 'O\\'Neil'",
    "SELECT REPLACE(a, '\\n', ' ') FROM t",
])
@pytest.mark.parametrize("dialect", ["mysql", "mariadb"])
def test_t30v2_legit_backslash_not_blocked(dialect, sql):
    assert not _rejected(sql, dialect)


# ====================================================================== 合法 SQL 不誤擋

@pytest.mark.parametrize("dialect,sql", [
    ("mysql", "SELECT a FROM t WHERE updated_for = 1"), ("mysql", "SELECT `for`, `update` FROM t"),
    ("mysql", "SELECT a FROM t ORDER BY a LIMIT 10"), ("mysql", "SELECT SUBSTRING(a, 1, 3) FROM t"),
    ("mysql", "SELECT a FROM mysqlx.t"), ("mysql", "SELECT a FROM erp.sys_config"), ("mysql", "SELECT a FROM sysdb.t"),
    ("mysql", "SELECT 'mysql.user' AS a, 'FOR UPDATE' AS b, 'LOCK IN SHARE MODE' AS c"),
    ("mysql", "SELECT table_name FROM information_schema.tables WHERE table_schema = 'erp'"),
    ("mysql", "SELECT a FROM t WHERE processlist_id = 1"), ("mysql", "SELECT 'into' outfile FROM t"),
    ("mysql", "SELECT a AS `into`, b AS `outfile` FROM t"),
    ("mariadb", "WITH x AS (SELECT a FROM t) SELECT a FROM x"),
    ("postgresql", "SELECT a FROM sys.t"), ("postgresql", "SELECT a FROM mysql.t"),
    ("mssql", "SELECT name FROM sys.tables"), ("sqlite", "SELECT a FROM t WHERE b = 'x\\'"),
    (None, "SELECT a FROM t WHERE b = 'x' AND c IN (1, 2)"),
])
def test_legit_sql_not_blocked(dialect, sql):
    assert not _rejected(sql, dialect)


def test_t30v4_master_gtid_wait_any_case():
    for sql in ("SELECT MASTER_GTID_WAIT('0-1-1', 1)", "SELECT `master_gtid_wait`('0-1-1')"):
        assert _rejected(sql, "mariadb") and _rejected(sql, "mysql")


@pytest.mark.parametrize("sql", ["SELECT 1 INTO OUTFILE '/tmp/x'", "SELECT 'into' outfile INTO OUTFILE '/tmp/x'",
                                 "SELECT 1 into dumpfile '/tmp/x'"])
def test_t30v5_into_keyword_still_rejected(sql):
    assert _rejected(sql, "mysql")


# ====================================================================== T30V-1：同名 CTE

@pytest.mark.parametrize("src,physical,sql", [
    (PG, "erp.ch_dan", "WITH ch_dan AS (SELECT * FROM erp.ch_dan) SELECT ch_qty FROM ch_dan"),
    (PG, "ch_dan", "WITH ch_dan AS (SELECT * FROM ch_dan) SELECT ch_qty FROM ch_dan"),      # 非遞迴：內文看不到自己
    (PG, "ch_dan", "WITH a AS (SELECT * FROM ch_dan), ch_dan AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM a"),  # 排在後面
    (SQLITE, "ch_dan", "WITH ch_dan AS (SELECT * FROM main.ch_dan) SELECT ch_qty FROM ch_dan"),
    (MYSQL, "ch_dan", "WITH ch_dan AS (SELECT * FROM erp.ch_dan) SELECT ch_qty FROM ch_dan"),
    (MSSQL, "ch_dan", "WITH ch_dan AS (SELECT * FROM dbo.ch_dan) SELECT ch_qty FROM ch_dan"),
])
def test_t30v1_cte_body_real_table_warns(tmp_path, src, physical, sql):
    assert _tools(tmp_path, src, physical=physical).rule_warnings(sql, "s.a")


@pytest.mark.parametrize("src,sql", [
    (PG, "WITH x AS (SELECT * FROM t) SELECT ch_qty FROM x"),
    (PG, "WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan"),
    (PG, "WITH a AS (SELECT 1 AS ch_qty), ch_dan AS (SELECT * FROM a) SELECT ch_qty FROM ch_dan"),
    (PG, "WITH RECURSIVE ch_dan AS (SELECT 1 AS ch_qty UNION ALL SELECT ch_qty + 1 FROM ch_dan WHERE ch_qty < 3) "
         "SELECT ch_qty FROM ch_dan"),
    (MSSQL, "WITH ch_dan AS (SELECT 1 AS ch_qty UNION ALL SELECT ch_qty + 1 FROM ch_dan WHERE ch_qty < 3) "
            "SELECT ch_qty FROM ch_dan"),
    (SQLITE, "WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan"),
])
def test_t30v1_cte_only_no_false_warning(tmp_path, src, sql):
    assert _tools(tmp_path, src, physical="ch_dan").rule_warnings(sql, "s.a") == []


# ====================================================================== T30V-3：physical 名稱

@pytest.mark.parametrize("physical,want", [
    ("ch_dan", "ch_dan"), ("erp.ch_dan", "ch_dan"), ('"erp.ch_dan"', "erp.ch_dan"), ('erp."a.b"', "a.b"),
    ("[dbo].[ch dan]", "ch dan"), ("[a.b]", "a.b"), ("`db`.`x.y`", "x.y"), ('"Ch_Dan"', "ch_dan"),
    ('"a""b"', 'a"b'), ("[a]]b]", "a]b"), ("srv.db.dbo.CH_DAN", "ch_dan"), (" erp . ch_dan ", "ch_dan"),
])
def test_physical_table_name(physical, want):
    assert physical_table_name(physical) == want


def test_t30v3_dotted_physical_plain_table_not_confused(tmp_path):
    """physical 寫 "erp.ch_dan"（名稱裡有點）時，FROM erp.ch_dan（schema erp 的表 ch_dan）是另一張表，不算。"""
    t = _tools(tmp_path, PG, physical='"erp.ch_dan"')
    assert t.tables_in_sql('SELECT ch_qty FROM "erp.ch_dan"', "s.a") == ["s.ship"]
    assert t.tables_in_sql("SELECT ch_qty FROM other", "s.a") == []

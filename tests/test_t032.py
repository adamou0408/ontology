"""T-032：T-031 驗收問題 T31V-1～4，以及 SQL Server 會拿鎖的表提示。
沒有 MySQL 可實跑：連線層沿用 test_t031 的假 DB-API，包一層讓 @@sql_mode 可以設定（也可設成讀取失敗）。不碰 PG。
"""
import pytest
from sqlalchemy import create_engine as _real_create_engine

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, clear_privilege_guards, guard, mysql_reading
from test_t030 import MSSQL, MYSQL, PG, SQLITE, UNKNOWN, _tools
from test_t031 import _fake_dbapi

URL = "mysql+pymysql://u:p@h/db"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.delenv("SEMANTIC_STATEMENT_TIMEOUT_MS", raising=False)
    clear_privilege_guards()
    sources.engine.cache_clear()
    sources._SQL_MODES.clear()
    yield
    sources.engine.cache_clear()
    sources._SQL_MODES.clear()
    clear_privilege_guards()


def _rejected(sql: str, dialect, sql_mode=None) -> bool:
    try:
        guard(sql, dialect, sql_mode)
    except RejectedSQL:
        return True
    return False


@pytest.fixture
def fake(monkeypatch):
    """make(sql_mode) → (log, connects, state)。state["mode"]＝之後新連線讀到的 @@sql_mode；設成 Exception 就讓讀取失敗。"""
    def make(sql_mode="", version="8.0.36"):
        mod, log, connects = _fake_dbapi(version)
        state = {"mode": sql_mode}
        orig = mod.connect

        def connect(*a, **k):
            c = orig(*a, **k)
            make_cur = c.cursor

            def cursor(*a2, **k2):
                cur = make_cur(*a2, **k2)
                ex = cur.execute

                def execute(sql, params=None):
                    if "@@SESSION.SQL_MODE" in sql.upper():
                        log.append(sql)
                        if isinstance(state["mode"], Exception):
                            raise mod.OperationalError(1193, "Unknown system variable 'sql_mode'")
                        cur._set(["@@SESSION.sql_mode"], [(state["mode"],)])
                        return None
                    return ex(sql, params)
                cur.execute = execute
                return cur
            c.cursor = cursor
            return c
        mod.connect = connect
        monkeypatch.setattr(sources, "create_engine", lambda url, **kw: _real_create_engine(url, module=mod, **kw))
        sources.engine.cache_clear()
        return log, connects, state
    return make


def _run_rejected(sql: str) -> bool:
    try:
        sources.run(URL, sql)
    except RejectedSQL:
        return True
    return False


# ====================================================================== T31V-1：sql_mode 決定字串讀法

def test_sql_mode_parsing():
    assert mysql_reading("") == (True, False)
    assert mysql_reading("STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION") == (True, False)
    assert mysql_reading("NO_BACKSLASH_ESCAPES") == (False, False)
    assert mysql_reading("ansi_quotes,NO_BACKSLASH_ESCAPES") == (False, True)
    assert mysql_reading("REAL_AS_FLOAT,PIPES_AS_CONCAT,ANSI_QUOTES,IGNORE_SPACE,ONLY_FULL_GROUP_BY,ANSI") == (True, True)
    assert mysql_reading(None) is None
    assert mysql_reading("PIPES_AS_CONCAT,ORACLE") is None          # 不認得的相容模式：讀法不明
    assert mysql_reading("SOMETHING_NEW") is None


def test_connection_reads_sql_mode_and_caches_per_source(fake):
    log, _, _ = fake("NO_BACKSLASH_ESCAPES")
    sources.run(URL, "SELECT a FROM t")
    assert sources._SQL_MODES[URL] == "NO_BACKSLASH_ESCAPES"
    q = log.index("SELECT a FROM t")
    assert any("sql_mode" in s for s in log[:q])
    sources.run(URL, "SELECT b FROM t")
    assert sum("@@SESSION.sql_mode" in s for s in log) == 1         # 同一條連線不重讀


HIDE = [   # 標準讀法（NO_BACKSLASH_ESCAPES）下，第二行在字串外
    "SELECT 'a\\' -- \\'\n, SLEEP(5) -- '",
    "SELECT 'a\\' # \\'\n, LOAD_FILE(0x2f6574632f706173737764) # '",
    "SELECT 'a\\' -- \\'\nFROM t FOR UPDATE -- '",
    "SELECT 'a\\' -- \\'\nINTO OUTFILE \"/tmp/x\" -- '",
    "SELECT 'a\\' -- \\'\nFROM mysql.user -- '",
]


@pytest.mark.parametrize("sql", HIDE)
def test_known_nbe_mode_rejects_hidden_second_line(sql):
    assert _rejected(sql, "mysql", "NO_BACKSLASH_ESCAPES")
    assert _rejected(sql, "mysql", "STRICT_TRANS_TABLES,NO_BACKSLASH_ESCAPES,ANSI_QUOTES")
    assert _rejected(sql, "mysql", "ORACLE")        # 讀法不明：每種讀法都檢查
    assert _rejected(sql, "mysql")


@pytest.mark.parametrize("sql", HIDE)
def test_known_default_mode_reads_as_string(sql):
    # 伺服器預設（反斜線跳脫）：整段是一個字串，伺服器也這樣讀，不擋
    assert not _rejected(sql, "mysql", "STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION")


@pytest.mark.parametrize("sql", ['SELECT "a\\" , SLEEP(5) -- "', 'SELECT "a\\" FROM t FOR UPDATE -- "'])
def test_known_ansi_quotes_mode(sql):
    assert _rejected(sql, "mysql", "ANSI_QUOTES")                  # 雙引號是識別字，反斜線不跳脫
    assert not _rejected(sql, "mysql", "")                         # 預設：雙引號字串，反斜線跳脫


def test_known_mode_still_rejects_plain_dangers():
    for mode in ("", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES", None):
        assert _rejected("SELECT SLEEP(5)", "mysql", mode)
        assert _rejected("SELECT a FROM mysql.user", "mysql", mode)
        assert _rejected("SELECT a FROM t FOR UPDATE", "mysql", mode)
        assert _rejected("SELECT 1; SELECT 2", "mysql", mode)
        assert _rejected("SELECT /*!50000 SLEEP(5) */ 1", "mysql", mode)


def test_run_uses_server_mode(fake):
    log, _, _ = fake("NO_BACKSLASH_ESCAPES")
    sources.run(URL, "SELECT a FROM t")
    for sql in HIDE:
        assert _run_rejected(sql)
        assert sql not in log


def test_run_default_mode_allows_backslash_strings(fake):
    """預設 sql_mode：只照伺服器的讀法檢查，讀法不明時會誤擋的合法 SQL 也放行（T31V-4）。"""
    log, connects, _ = fake("STRICT_TRANS_TABLES")
    sql = "SELECT a FROM t WHERE b = 'a\\'b' AND c = 'sleep' AND d = 'c\\'d'"
    assert _rejected(sql, "mysql")                                 # 讀法不明：另一種讀法下 sleep 在字串外
    sources.run(URL, sql)                                          # 第一次：先連線讀 sql_mode，再照實際讀法檢查
    assert sql in log and len(connects) == 1
    sources.run(URL, sql)
    assert log.count(sql) == 2


def test_run_first_query_unknown_mode_then_nbe_still_rejects(fake):
    log, _, _ = fake("NO_BACKSLASH_ESCAPES")
    assert _run_rejected(HIDE[0])
    assert sources._SQL_MODES[URL] == "NO_BACKSLASH_ESCAPES" and HIDE[0] not in log


def test_run_sql_mode_read_failure_falls_back_to_all_readings(fake):
    log, connects, state = fake(RuntimeError())
    sources.run(URL, "SELECT a FROM t")                            # 讀不到 sql_mode 不讓連線失敗
    assert sources._SQL_MODES[URL] is None and len(connects) == 1
    assert _run_rejected(HIDE[0])
    assert _run_rejected("SELECT a FROM t WHERE b = 'a\\'b' AND c = 'sleep' AND d = 'c\\'d'")   # 讀法不明：保守


def test_run_new_connection_with_different_mode_rechecks(fake):
    """快取是預設讀法，但新連線的 sql_mode 變成 NO_BACKSLASH_ESCAPES：照這條連線的讀法再檢查，使用者 SQL 不送出。"""
    log, connects, state = fake("")
    sources.run(URL, "SELECT a FROM t")
    state["mode"] = "NO_BACKSLASH_ESCAPES"
    sources.engine(URL).dispose()
    assert _run_rejected(HIDE[0])
    assert len(connects) == 2 and HIDE[0] not in log


# ====================================================================== T31V-2：改語句時限的優化器提示

@pytest.mark.parametrize("sql", [
    "SELECT /*+ MAX_EXECUTION_TIME(4294967295) */ a FROM t",
    "SELECT /*+ SET_VAR(max_execution_time=0) */ a FROM t",
    "SELECT /*+ BKA(t) set_var(sort_buffer_size=1M) */ a FROM t",
    "SELECT /*+max_execution_time(0)*/ a FROM t",
    "(SELECT /*+ MAX_EXECUTION_TIME(0) */ a FROM t) UNION (SELECT b FROM u)",
])
@pytest.mark.parametrize("dialect,mode", [("mysql", None), ("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"),
                                          ("mariadb", None), (None, None)])
def test_timeout_hints_rejected(dialect, mode, sql):
    assert _rejected(sql, dialect, mode)


@pytest.mark.parametrize("dialect,sql", [
    ("mysql", "SELECT /*+ BKA(t) NO_ICP(t) */ a FROM t"),
    ("mysql", "SELECT '/*+ MAX_EXECUTION_TIME(0) */' AS a FROM t"),    # 字串裡
    ("mysql", "SELECT a -- /*+ SET_VAR(x=1) */\nFROM t"),                # -- 註解裡
    ("mysql", "SELECT /* max_execution_time */ a FROM t"),               # 一般註解
    ("mysql", "SELECT max_execution_time FROM t"),                       # 欄位名
    ("postgresql", "SELECT /*+ MAX_EXECUTION_TIME(0) */ a FROM t"),      # 其他方言不認這種提示
    ("sqlite", "SELECT /*+ SET_VAR(a=1) */ a FROM t"),
])
def test_timeout_hints_not_overblocked(dialect, sql):
    assert not _rejected(sql, dialect)


# ====================================================================== T31V-3：引號 CTE 名稱

@pytest.mark.parametrize("src,sql", [
    (PG, 'WITH "CH_DAN" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan'),
    (PG, 'WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM "CH_DAN"'),
    (PG, 'WITH "Ch_Dan" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM "CH_DAN"'),
    (MYSQL, "WITH `CH_DAN` AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan"),   # 大小寫規則看伺服器：當真表
    (UNKNOWN, "WITH CH_DAN AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan"),     # 方言不明：當真表
])
def test_quoted_cte_does_not_hide_real_table(tmp_path, src, sql):
    assert _tools(tmp_path, src, physical="ch_dan").rule_warnings(sql, "s.a")


@pytest.mark.parametrize("src,sql", [
    (PG, 'WITH "ch_dan" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan'),
    (PG, "WITH CH_DAN AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan"),
    (PG, 'WITH "CH_DAN" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM "CH_DAN"'),
    (MSSQL, "WITH [CH_DAN] AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan"),
    (SQLITE, 'WITH "CH_DAN" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan'),
    (MYSQL, "WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan"),
    (UNKNOWN, "WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan"),
])
def test_same_name_cte_no_false_warning(tmp_path, src, sql):
    assert _tools(tmp_path, src, physical="ch_dan").rule_warnings(sql, "s.a") == []


# ====================================================================== SQL Server 會拿鎖的表提示

@pytest.mark.parametrize("sql", [
    "SELECT a FROM t WITH (UPDLOCK)", "SELECT a FROM t WITH (UPDLOCK, HOLDLOCK)", "SELECT a FROM t WITH (XLOCK, ROWLOCK)",
    "SELECT a FROM t WITH (TABLOCKX)", "SELECT a FROM t WITH (tablock)", "SELECT a FROM t AS x WITH (SERIALIZABLE)",
    "SELECT a FROM t WITH (REPEATABLEREAD)", "SELECT a FROM t (HOLDLOCK)",
    "SELECT a FROM t WITH (NOLOCK) JOIN u WITH (INDEX(ix), UPDLOCK) ON t.id = u.id",
    "SELECT a FROM t WHERE id IN (SELECT id FROM u WITH (XLOCK))",
])
@pytest.mark.parametrize("dialect", ["mssql", None])
def test_mssql_lock_hints_rejected(dialect, sql):
    assert _rejected(sql, dialect)


@pytest.mark.parametrize("sql", [
    "SELECT a FROM t WITH (NOLOCK)", "SELECT a FROM t WITH (READUNCOMMITTED)", "SELECT a FROM t WITH (ROWLOCK)",
    "SELECT a FROM t WITH (NOLOCK, INDEX(ix_a))", "SELECT a FROM t WITH (READPAST)", "SELECT a FROM t (NOLOCK)",
    "SELECT holdlock, updlock FROM t", "SELECT a FROM t WHERE b = 'WITH (UPDLOCK)'",
])
def test_mssql_harmless_hints_allowed(sql):
    assert not _rejected(sql, "mssql")


# ====================================================================== 合法 SQL 不誤擋（各方言）

@pytest.mark.parametrize("dialect,sql", [
    # PostgreSQL
    ("postgresql", "SELECT a FROM t WHERE b = 'O''Brien' AND c = 'sleep'"),
    ("postgresql", "SELECT a FROM t WHERE b = 'x\\' AND c = 'a;b'"),
    ("postgresql", "SELECT E'O\\'Brien', 'mysql.user'"),
    ("postgresql", "SELECT a FROM t -- for update\nWHERE b = 1"),
    ("postgresql", 'WITH "Q" AS (SELECT 1 AS a) SELECT a FROM "Q"'),
    # SQLite
    ("sqlite", "SELECT a FROM t WHERE b LIKE '%\\_%' ESCAPE '\\' AND c = 'sleep'"),
    ("sqlite", "SELECT a FROM t WHERE b = 'x\\' AND c = 'mysql.user'"),
    ("sqlite", 'SELECT "holdlock" FROM t'),
    # SQL Server
    ("mssql", "SELECT a FROM t WITH (NOLOCK) WHERE b = 'x\\' AND c = 'sleep'"),
    ("mssql", "SELECT TOP 5 [updlock] FROM [dbo].[t]"),
    ("mssql", "WITH q AS (SELECT a FROM t WITH (NOLOCK)) SELECT a FROM q"),
    # MySQL／MariaDB（讀法不明時也要放行的）
    ("mysql", "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'sleep'"),
    ("mysql", "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'mysql.user'"),
    ("mysql", "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'a;b'"),
    ("mysql", "SELECT a FROM t WHERE b = 'x\\\\' AND c = 'sleep'"),
    ("mysql", "SELECT a FROM t WHERE b = 'O''Brien' AND c = 'sleep(5)'"),
    ("mysql", "SELECT a FROM t WHERE b LIKE 'a\\_b' -- it's fine\n AND c = 1"),
    ("mysql", "SELECT a FROM t WHERE b = 'x' # don't worry\n AND c = 'y'"),
    ("mysql", "SELECT a - -1 FROM t WHERE b = 'it''s'"),
    ("mysql", "SELECT /*+ BKA(t) */ a FROM t WHERE b = 'O\\'Brien'"),
    ("mariadb", "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'sleep'"),
])
def test_legit_not_blocked(dialect, sql):
    assert not _rejected(sql, dialect)


@pytest.mark.parametrize("sql", [
    "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'sleep'",
    "SELECT a FROM t WHERE b = 'a\\'b' AND c = 'sleep' AND d = 'c\\'d'",
    "SELECT a FROM t WHERE b = 'x\\\\' AND c = 'a;b'",
    'SELECT a FROM t WHERE b = "say \\"hi\\"" AND c = \'sleep\'',
])
def test_legit_backslash_with_default_server_mode(sql):
    assert not _rejected(sql, "mysql", "STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION")


@pytest.mark.parametrize("sql", [
    "SELECT a FROM t WHERE b = 'x\\' AND c = 'sleep'",               # 標準讀法：'x\' 是完整字串
    'SELECT a FROM t WHERE b = "x\\"',
])
def test_legit_with_nbe_server_mode(sql):
    assert not _rejected(sql, "mysql", "NO_BACKSLASH_ESCAPES" if '"' not in sql else "NO_BACKSLASH_ESCAPES,ANSI_QUOTES")

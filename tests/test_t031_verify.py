"""T-031 獨立驗收（verifier）：T30V-1～5 修正、MySQL／MariaDB 連線層（唯讀交易、語句時限）、guard 的列鎖／系統表、
兩種字串讀法（B1）、CTE 判斷、physical_table_name。沒有 MySQL 可實跑：連線層用假 DB-API（經過真正的 SQLAlchemy MySQL 方言）。
確認的問題以 xfail(strict=True) 標記，reason 寫 finding id（T31V-n）。不碰 PG。
"""
import pytest
from sqlalchemy import create_engine as _real_create_engine

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, clear_privilege_guards, guard, mysql_session_statements
from semantic_mcp.store import physical_table_name
from test_t030 import MSSQL, MYSQL, PG, SQLITE, _tools
from test_t031 import _fake_dbapi

URL = "mysql+pymysql://u:p@h/db"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.delenv("SEMANTIC_STATEMENT_TIMEOUT_MS", raising=False)
    clear_privilege_guards()
    sources.engine.cache_clear()
    yield
    sources.engine.cache_clear()
    clear_privilege_guards()


def _rejected(sql: str, dialect) -> bool:
    try:
        guard(sql, dialect)
    except RejectedSQL:
        return True
    return False


# ====================================================================== 假 MySQL：可注入錯誤、ping 失敗

@pytest.fixture
def fake(monkeypatch):
    """回傳 (log, connects, state)。state["fail"]＝判斷某句 SQL 要不要丟錯（值為要丟的例外類別名），state["ping_fail"]＝ping 失敗次數。"""
    def make(version="8.0.36"):
        mod, log, connects = _fake_dbapi(version)
        state = {"fail": None, "ping_fail": 0}
        orig = mod.connect

        def connect(*a, **k):
            c = orig(*a, **k)
            make_cur = c.cursor

            def cursor(*a2, **k2):
                cur = make_cur(*a2, **k2)
                ex = cur.execute

                def execute(sql, params=None):
                    kind = state["fail"](sql) if state["fail"] else None
                    if kind:
                        log.append("FAIL:" + sql)
                        if kind == "gone":
                            raise mod.OperationalError(2006, "MySQL server has gone away")
                        raise mod.ProgrammingError(1064, "You have an error in your SQL syntax")
                    return ex(sql, params)
                cur.execute = execute
                return cur
            c.cursor = cursor

            def ping(*a2, **k2):
                if state["ping_fail"]:
                    state["ping_fail"] -= 1
                    raise mod.OperationalError(2006, "MySQL server has gone away")
                return True
            c.ping = ping
            return c
        mod.connect = connect
        monkeypatch.setattr(sources, "create_engine", lambda url, **kw: _real_create_engine(url, module=mod, **kw))
        sources.engine.cache_clear()
        return log, connects, state
    return make


def _protected(log: list, q: str) -> None:
    """q 送出前：同一條連線已設 SESSION 唯讀與時限，緊接在前的是 START TRANSACTION READ ONLY；之後 rollback、不 commit。"""
    i = log.index(q)
    assert log[i - 1] == "START TRANSACTION READ ONLY"
    before = log[:i]
    last_connect = max(k for k, s in enumerate(before) if s == "SET NAMES utf8mb4")
    tail = before[last_connect:]
    assert "SET SESSION TRANSACTION READ ONLY" in tail and any(s.startswith("SET SESSION max_") for s in tail)
    assert "<rollback>" in log[i:] and "<commit>" not in log


def test_conn_reused_after_query_error_still_read_only(fake):
    log, connects, state = fake()
    sources.run(URL, "SELECT a FROM t")
    state["fail"] = lambda s: "syntax" if s == "SELECT b FROM t" else None
    with pytest.raises(Exception):
        sources.run(URL, "SELECT b FROM t")
    state["fail"] = None
    sources.run(URL, "SELECT c FROM t")
    assert len(connects) == 1                                  # 同一條連線重用
    assert log[log.index("FAIL:SELECT b FROM t") - 1] == "START TRANSACTION READ ONLY"
    _protected(log, "SELECT c FROM t")


def test_conn_disconnect_then_new_connection_is_set_up_again(fake):
    log, connects, state = fake()
    sources.run(URL, "SELECT a FROM t")
    state["fail"] = lambda s: "gone" if s == "SELECT b FROM t" else None
    with pytest.raises(Exception):
        sources.run(URL, "SELECT b FROM t")
    state["fail"] = None
    sources.run(URL, "SELECT c FROM t")
    assert len(connects) == 2 and log.count("SET SESSION TRANSACTION READ ONLY") == 2
    _protected(log, "SELECT c FROM t")


def test_conn_pre_ping_failure_reconnect_is_set_up_again(fake):
    log, connects, state = fake()
    sources.run(URL, "SELECT a FROM t")
    state["ping_fail"] = 1
    sources.run(URL, "SELECT d FROM t")
    assert len(connects) == 2 and log.count("SET SESSION TRANSACTION READ ONLY") == 2
    _protected(log, "SELECT d FROM t")


@pytest.mark.parametrize("bad", ["SET SESSION TRANSACTION READ ONLY", "SET SESSION max_execution_time = 30000",
                                 "SELECT VERSION()"])
def test_conn_setup_failure_never_runs_user_sql(fake, bad):
    log, connects, state = fake()
    state["fail"] = lambda s: "syntax" if s == bad else None
    for _ in range(3):
        with pytest.raises(Exception):
            sources.run(URL, "SELECT secret FROM t")
    assert "SELECT secret FROM t" not in log and len(connects) == 3   # 每次都重新連線，沒有沒防護的連線留在池裡


@pytest.mark.parametrize("version,want", [
    ("11.4.2-MariaDB-ubu2404", "SET SESSION max_statement_time = 1.5"),
    ("10.3.39-MariaDB-0+deb10u1-log", "SET SESSION max_statement_time = 1.5"),
    ("8.4.0", "SET SESSION max_execution_time = 1500"),
    ("8.0.36-28 Percona Server (GPL)", "SET SESSION max_execution_time = 1500"),
])
def test_conn_timeout_statement_per_server(fake, monkeypatch, version, want):
    monkeypatch.setenv("SEMANTIC_STATEMENT_TIMEOUT_MS", "1500")
    log, _, _ = fake(version)
    sources.run(URL, "SELECT a FROM t")
    assert want in log and log.index(want) < log.index("SELECT a FROM t")


def test_conn_timeout_floor_and_bad_env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_STATEMENT_TIMEOUT_MS", "0")
    assert mysql_session_statements("8.0.36")[1] == "SET SESSION max_execution_time = 1000"   # 不會變成 0（＝無時限）
    monkeypatch.setenv("SEMANTIC_STATEMENT_TIMEOUT_MS", "abc")
    assert mysql_session_statements("10.6.1-MariaDB")[1] == "SET SESSION max_statement_time = 30"


def test_conn_no_multi_statement_flag(fake):
    _, connects, _ = fake()
    sources.run(URL, "SELECT a FROM t")
    assert not (connects[0].get("client_flag", 0) & 1 << 16)       # CLIENT_MULTI_STATEMENTS 沒開
    for sql in ("SELECT 1; SELECT 2", "SELECT 1; SET SESSION TRANSACTION READ WRITE",
                "SELECT 1; SET SESSION max_execution_time = 0", "SET SESSION TRANSACTION READ WRITE"):
        assert _rejected(sql, "mysql")


# ====================================================================== 列鎖、系統表、危險函式：更多寫法

@pytest.mark.parametrize("sql", [
    "WITH x AS (SELECT a FROM t FOR UPDATE) SELECT * FROM x", "SELECT a FROM t FOR UPDATE OF t",
    "(SELECT a FROM t) FOR UPDATE", "SELECT a FROM t UNION SELECT a FROM u FOR UPDATE",
    "SELECT a FROM t WHERE b IN (SELECT b FROM u LOCK IN SHARE MODE)", "SELECT a FROM t FOR SHARE NOWAIT",
    "SELECT a FROM t FOR/**/UPDATE", "SELECT a FROM t FOR\n\tUPDATE",
    "TABLE mysql.user", "SELECT * FROM mysql . user", "SELECT * FROM `MYSQL`.`USER`",
    "SELECT a FROM t WHERE EXISTS (SELECT 1 FROM performance_schema.threads)",
    "WITH u AS (SELECT * FROM sys.session) SELECT * FROM u", "SELECT * FROM `information_schema`.`PROCESSLIST`",
    "SELECT MASTER_GTID_WAIT('0-1-1')", "SELECT a FROM t WHERE 1 = (SELECT master_gtid_wait('0-1-1', -1))",
])
@pytest.mark.parametrize("dialect", ["mysql", "mariadb", None])
def test_more_lock_system_func_forms_rejected(dialect, sql):
    assert _rejected(sql, dialect)


@pytest.mark.parametrize("sql", [
    # 兩種純讀法（全部跳脫／全部不跳脫）：危險字在其中一種讀法的字串外
    'SELECT "a\\" , SLEEP(5) -- "', "SELECT 'a\\' , LOAD_FILE(0x2f) # '", "SELECT 'a\\' FROM t FOR SHARE -- '",
    "SELECT 'a\\' , GET_LOCK('x', 10) -- '", "SELECT 'a\\' FROM sys.session -- '",
    "SELECT 'a\\' , SLEEP\n(5) -- '", "SELECT 'a\\' FROM t FOR\nUPDATE -- '",
])
@pytest.mark.parametrize("dialect", ["mysql", "mariadb", None])
def test_other_reading_more_forms_rejected(dialect, sql):
    assert _rejected(sql, dialect)


# 標準讀法（NO_BACKSLASH_ESCAPES）下，'a\' 是字串、後面的 -- \' 是註解，下一行就在字串外；
# _code_part 不把 -- ／# 當註解，卻把註解裡的 ' 當字串開頭，把下一行包進「字串」，兩種讀法都看不到危險字
@pytest.mark.xfail(strict=True, reason="T31V-1：-- ／# 註解裡的引號讓 _code_part 誤判字串邊界，另一種讀法的危險字漏檢")
@pytest.mark.parametrize("sql", [
    "SELECT 'a\\' -- \\'\n, SLEEP(5) -- '",
    "SELECT 'a\\' # \\'\n, LOAD_FILE(0x2f6574632f706173737764) # '",
    "SELECT 'a\\' -- \\'\nFROM t FOR UPDATE -- '",
    "SELECT 'a\\' -- \\'\nINTO OUTFILE \"/tmp/x\" -- '",
    "SELECT 'a\\' -- \\'\nFROM mysql.user -- '",
])
@pytest.mark.parametrize("dialect", ["mysql", "mariadb"])
def test_t31v1_comment_quote_hides_other_reading(dialect, sql):
    assert _rejected(sql, dialect)


@pytest.mark.xfail(strict=True, reason="T31V-2：MySQL 優化器提示 /*+ MAX_EXECUTION_TIME ／ SET_VAR */ 可蓋過連線設的語句時限")
@pytest.mark.parametrize("sql", [
    "SELECT /*+ MAX_EXECUTION_TIME(4294967295) */ a FROM t",
    "SELECT /*+ SET_VAR(max_execution_time=0) */ a FROM t",
])
@pytest.mark.parametrize("dialect", ["mysql", None])
def test_t31v2_optimizer_hint_overrides_timeout(dialect, sql):
    assert _rejected(sql, dialect)


# ====================================================================== 合法 SQL 不誤擋

@pytest.mark.parametrize("dialect,sql", [
    ("postgresql", "SELECT a FROM t WHERE b = 'x\\' AND c = 1"), ("postgresql", "SELECT a FROM t FOR UPDATE"),
    ("postgresql", "SELECT a FROM t WHERE b ~ '\\d+' -- for update"), ("postgresql", "SELECT E'O\\'Brien'"),
    ("postgresql", "WITH RECURSIVE r AS (SELECT 1 n UNION ALL SELECT n+1 FROM r WHERE n<3) SELECT n FROM r"),
    ("sqlite", "SELECT a FROM t WHERE b LIKE '%\\_%' ESCAPE '\\'"), ("sqlite", "SELECT group_concat(a, ';') FROM t"),
    ("sqlite", "SELECT a FROM sys.t"),
    ("mssql", "SELECT TOP 10 name FROM sys.tables"), ("mssql", "SELECT a FROM t WITH (NOLOCK)"),
    ("mssql", "SELECT a FROM [dbo].[t] WHERE b = 'x\\'"),
    ("mysql", "SELECT a FROM t WHERE b = 'x\\\\' AND c = 'sleep'"), ("mysql", "SELECT a FROM t WHERE b REGEXP '\\\\d+'"),
    ("mysql", "SELECT a FROM t WHERE note LIKE '%\\%%'"), ("mysql", "SELECT GROUP_CONCAT(a SEPARATOR ';') FROM t"),
    ("mysql", "SELECT a FROM information_schema.columns"), ("mysql", "SELECT a FROM t WHERE b = 'O\\'Brien';"),
    ("mysql", "SELECT /*+ BKA(t) */ a FROM t"),
])
def test_legit_more_not_blocked(dialect, sql):
    assert not _rejected(sql, dialect)


@pytest.mark.xfail(strict=True, reason="T31V-4：反斜線跳脫的引號＋後面字串裡的危險字（'sleep'、';'、'mysql.user'）被誤擋")
@pytest.mark.parametrize("sql", [
    "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'sleep'",
    "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'mysql.user'",
    "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'a;b'",
])
def test_t31v4_backslash_plus_risky_string_overblocked(sql):
    assert not _rejected(sql, "mysql")


# ====================================================================== T30V-1：CTE 判斷

@pytest.mark.parametrize("src,sql", [
    (PG, "SELECT * FROM (WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT * FROM ch_dan) a, ch_dan"),   # 兄弟子查詢的 CTE
    (PG, "WITH a AS (WITH ch_dan AS (SELECT 1 AS q) SELECT * FROM ch_dan) SELECT * FROM a, ch_dan"),  # 巢狀 WITH 不外洩
    (PG, "SELECT ch_qty FROM ch_dan UNION ALL (WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan)"),
    (PG, "SELECT ch_qty FROM ch_dan WHERE EXISTS (WITH ch_dan AS (SELECT 1) SELECT 1 FROM ch_dan)"),
    (PG, "WITH RECURSIVE ch_dan AS (SELECT ch_qty FROM erp.ch_dan UNION ALL SELECT ch_qty FROM ch_dan WHERE false) "
         "SELECT ch_qty FROM ch_dan"),
    (PG, "WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan, LATERAL (SELECT * FROM public.ch_dan) z"),
    (MYSQL, "WITH ch_dan AS (SELECT * FROM `erp`.`ch_dan`) SELECT ch_qty FROM ch_dan"),
    (MSSQL, "WITH ch_dan AS (SELECT * FROM [dbo].[ch_dan]) SELECT ch_qty FROM ch_dan"),
    (SQLITE, "WITH ch_dan AS (SELECT * FROM ch_dan) SELECT ch_qty FROM ch_dan"),
])
def test_cte_cannot_hide_real_table(tmp_path, src, sql):
    assert _tools(tmp_path, src, physical="ch_dan").rule_warnings(sql, "s.a")


@pytest.mark.parametrize("sql", [
    "WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT * FROM (WITH x AS (SELECT * FROM ch_dan) SELECT * FROM x) y",
    "WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan UNION ALL SELECT ch_qty FROM ch_dan",
])
def test_cte_outer_scope_no_false_warning(tmp_path, sql):
    assert _tools(tmp_path, PG, physical="ch_dan").rule_warnings(sql, "s.a") == []


@pytest.mark.xfail(strict=True, reason="T31V-3：PG 引號 CTE \"CH_DAN\" 與真表 ch_dan 是不同名稱，_real_table 以小寫比對把真表當 CTE")
def test_t31v3_quoted_cte_case_hides_real_table(tmp_path):
    sql = 'WITH "CH_DAN" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan'
    assert _tools(tmp_path, PG, physical="ch_dan").rule_warnings(sql, "s.a")


# ====================================================================== T30V-3：physical 奇怪的引號

@pytest.mark.parametrize("physical,want", [
    ('"a"."b"."c.d"', "c.d"), ("[a].[b.c]", "b.c"), ("`a`.`b``c`", "b`c"), ('erp."CH.DAN" ', "ch.dan"),
    ('erp."ch_dan', "ch_dan"), ("erp .ch_dan  ", "ch_dan"), ('"x"."y"', "y"), ("[x]]].[y.z]]]", "y.z]"),
])
def test_physical_table_name_odd_quoting(physical, want):
    assert physical_table_name(physical) == want


def test_physical_quoted_dot_rule_applies_to_free_sql(tmp_path):
    t = _tools(tmp_path, PG, physical='erp."CH.DAN"')
    assert t.rule_warnings('SELECT ch_qty FROM erp."CH.DAN"', "s.a")
    assert t.tables_in_sql("SELECT ch_qty FROM erp.ch_dan", "s.a") == []

"""T-032 獨立驗收（T31V-1～4、MSSQL 鎖提示）。
沒有 MySQL 可實跑：連線層用 test_t031 的假 DB-API，包一層讓 @@sql_mode 可設定、ping 可失敗，經過真正的 SQLAlchemy MySQL 方言跑。
確認的問題以 xfail(strict=True) 標記，reason 寫 finding id（T32V-n）。不碰 PG。
"""
import time

import pytest
from sqlalchemy import create_engine as _real_create_engine

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, clear_privilege_guards, guard
from test_t030 import MSSQL, PG, SQLITE, UNKNOWN, _tools
from test_t031 import _fake_dbapi

URL = "mysql+pymysql://u:p@h/db"
MODES = ["", "STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES",
         "ANSI_QUOTES,NO_BACKSLASH_ESCAPES", "PIPES_AS_CONCAT,ORACLE", None]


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


def _rejected(sql, dialect="mysql", mode=None) -> bool:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL:
        return True
    return False


@pytest.fixture
def fake(monkeypatch):
    """make(mode) → (log, connects, state)。state["mode"]：新連線讀到的 sql_mode（Exception＝讀取失敗）；
    state["ping_fail"]：ping 失敗次數；state["connect_fail"]：True 時連線失敗。"""
    def make(mode=""):
        mod, log, connects = _fake_dbapi("8.0.36")
        state = {"mode": mode, "ping_fail": 0, "connect_fail": False}
        orig = mod.connect

        def connect(*a, **k):
            if state["connect_fail"]:
                raise mod.OperationalError(2003, "Can't connect")
            c = orig(*a, **k)
            make_cur = c.cursor

            def cursor(*a2, **k2):
                cur = make_cur(*a2, **k2)
                ex = cur.execute

                def execute(sql, params=None):
                    if "@@SESSION.SQL_MODE" in sql.upper():
                        log.append(sql)
                        if isinstance(state["mode"], Exception):
                            raise mod.OperationalError(1193, "Unknown system variable")
                        cur._set(["m"], [(state["mode"],)])
                        return None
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


def _run_rejected(sql) -> bool:
    try:
        sources.run(URL, sql)
    except RejectedSQL:
        return True
    return False


# 預設讀法（反斜線跳脫）下第二段在字串外，NO_BACKSLASH_ESCAPES 下整段是字串
HIDE_DEFAULT = "SELECT 'a\\'' , SLEEP(5) -- '"
# NO_BACKSLASH_ESCAPES 下第二行在字串外，預設讀法下整段是字串
HIDE_NBE = "SELECT 'a\\' -- \\'\n, SLEEP(5) -- '"


# ====================================================================== T31V-1：各種 sql_mode 讀法

@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("sql", [
    "SELECT 'a\\' -- \\'\n, BENCHMARK(1e9, MD5(1)) -- '",
    "SELECT 'a\\' # \\'\n, GET_LOCK('x', 99) # '",
    "SELECT 'a\\' -- \\'\nFROM t LOCK IN SHARE MODE -- '",
    "SELECT 'a\\' -- \\'\nFROM sys.session -- '",
    "SELECT 'a\\' -- \\'\nFROM information_schema.processlist -- '",
    "SELECT 'a\\' -- \\'\nINTO DUMPFILE '/tmp/x' -- '",
    "SELECT 'a\\' /* \\' */, SLEEP(5) -- '",
    "SELECT \"a\\\" -- \\\"\n, SLEEP(5) -- \"",
])
def test_hidden_in_nbe_rejected_when_nbe_or_unknown(sql, mode):
    exposed = mode is None or "NO_BACKSLASH" in mode or "ORACLE" in mode
    if exposed:
        assert _rejected(sql, "mysql", mode)


@pytest.mark.parametrize("mode", ["", "ANSI_QUOTES", None, "PIPES_AS_CONCAT,ORACLE"])
def test_hidden_in_default_reading_rejected(mode):
    assert _rejected(HIDE_DEFAULT, "mysql", mode)


@pytest.mark.parametrize("mode", ["sTrIcT_TrAnS_TaBlEs, no_backslash_escapes", " NO_BACKSLASH_ESCAPES ", "ANSI"])
def test_mode_string_variants(mode):
    # 大小寫、空白、ANSI 組合旗標
    sql = HIDE_NBE if "BACKSLASH" in mode.upper() else 'SELECT "a\\" , SLEEP(5) -- "'
    assert _rejected(sql, "mysql", mode)


@pytest.mark.parametrize("ch", ["\u3000", "\xa0", "\x85", "\u2028", "\u2003"])
@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", None])
@pytest.mark.xfail(strict=True, reason="T32V-1：-- 後接非 ASCII 空白（U+00A0、U+3000…）時 sqlglot 當註解（str.isspace），"
                                       "MySQL 只認 ASCII 空白／控制字元，會執行後面的 SLEEP")
def test_dash_followed_by_unicode_space_is_not_mysql_comment(ch, mode):
    # MySQL：--<U+3000> 不是註解，U+3000 是識別字字元（U+0080～U+FFFF 可當未加引號的識別字）。
    # 下面的 WHERE 是 1 - (-`<U+3000>`) AND SLEEP(5) = 0，SLEEP 會執行；sqlglot 把整行當註解。
    sql = f"SELECT * FROM (SELECT 1 AS `{ch}`) t WHERE 1 --{ch} AND SLEEP(5) = 0"
    assert _rejected(sql, "mysql", mode)


@pytest.mark.parametrize("ch", ["\t", "\x0b", "\x0c", "\r", "\x01", "\x1c", "\x7f"])
def test_dash_followed_by_ascii_space_or_control_is_comment(ch):
    # ASCII 空白／控制字元：MySQL 也當註解，SLEEP 不會執行 → 放行正確
    assert not _rejected(f"SELECT 1 --{ch}, SLEEP(5)", "mysql", "")


def test_dash_without_space_is_not_comment():
    for mode in ("", "NO_BACKSLASH_ESCAPES", None):
        assert _rejected("SELECT 1--SLEEP(5)", "mysql", mode)
        assert _rejected("SELECT 1 /* /* */ , SLEEP(5) -- */", "mysql", mode)   # MySQL 註解不巢狀


# ---------------------------------------------------------------------- run()：連線、快取、重連

def test_run_first_connection_nbe(fake):
    log, _, _ = fake("NO_BACKSLASH_ESCAPES")
    assert _run_rejected(HIDE_NBE) and HIDE_NBE not in log
    assert sources._SQL_MODES[URL] == "NO_BACKSLASH_ESCAPES"


def test_run_first_connection_default_then_hidden_default(fake):
    log, _, _ = fake("")
    assert _run_rejected(HIDE_DEFAULT) and HIDE_DEFAULT not in log


def test_run_first_connection_fails_keeps_rejection(fake):
    log, _, state = fake("")
    state["connect_fail"] = True
    assert _run_rejected(HIDE_NBE)
    assert URL not in sources._SQL_MODES and HIDE_NBE not in log


def test_run_pre_ping_reconnect_with_new_mode_rechecks(fake):
    """快取＝預設讀法；pre-ping 失敗重連，新連線是 NO_BACKSLASH_ESCAPES：照新連線讀法再檢查，SQL 不送出。"""
    log, connects, state = fake("")
    sources.run(URL, "SELECT a FROM t")
    state["mode"], state["ping_fail"] = "NO_BACKSLASH_ESCAPES", 1
    assert _run_rejected(HIDE_NBE)
    assert len(connects) == 2 and HIDE_NBE not in log


def test_run_stale_pooled_connection_older_mode_rechecks(fake):
    """兩條連線：舊的是預設讀法、新的是 NO_BACKSLASH_ESCAPES（快取存新的）。
    之後拿到舊連線時，照舊連線的讀法（預設）再檢查，HIDE_DEFAULT 不送出。"""
    log, connects, state = fake("")
    eng = sources.engine(URL)
    c1 = eng.connect()
    state["mode"] = "NO_BACKSLASH_ESCAPES"
    c2 = eng.connect()
    c1.close()
    c2.close()
    assert sources._SQL_MODES[URL] == "NO_BACKSLASH_ESCAPES"
    assert not _rejected(HIDE_DEFAULT, "mysql", "NO_BACKSLASH_ESCAPES")    # 快取讀法下是字串
    assert _run_rejected(HIDE_DEFAULT)                 # 連線池先給舊連線（預設讀法）：再檢查後拒絕
    assert HIDE_DEFAULT not in log and len(connects) == 2


def test_run_later_read_failure_falls_back_to_unknown(fake):
    log, _, state = fake("")
    sources.run(URL, "SELECT a FROM t")
    state["mode"] = RuntimeError()
    sources.engine(URL).dispose()
    sources.run(URL, "SELECT b FROM t")
    assert sources._SQL_MODES[URL] is None
    assert _run_rejected(HIDE_NBE) and _run_rejected(HIDE_DEFAULT)


def test_run_unknown_flag_mode_checks_all_readings(fake):
    log, _, _ = fake("PIPES_AS_CONCAT,ORACLE")
    assert _run_rejected(HIDE_NBE) and _run_rejected(HIDE_DEFAULT)
    assert HIDE_NBE not in log and HIDE_DEFAULT not in log


# ====================================================================== T31V-2：時限提示

@pytest.mark.parametrize("sql", [
    "SELECT /*+MAX_EXECUTION_TIME(0)*/ 1",
    "SELECT /*+ max_execution_time ( 0 ) */ 1",
    "SELECT /*+\nMAX_EXECUTION_TIME(0)\n*/ 1",
    "SELECT /*+ BKA(t) Set_Var ( MAX_EXECUTION_TIME = 0 ) */ 1",
    "SELECT /*+ SET_VAR(sql_mode='NO_BACKSLASH_ESCAPES') */ 1",
    "WITH c AS (SELECT 1) SELECT /*+ MAX_EXECUTION_TIME(0) */ * FROM c",
    "SELECT * FROM (SELECT /*+ MAX_EXECUTION_TIME(0) */ 1) x",
    "SELECT /*+ MAX_EXECUTION_TIME(0) */ 'a\\' FROM t",
])
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), ("mysql", "NO_BACKSLASH_ESCAPES"),
                                          ("mysql", "ANSI_QUOTES"), ("mariadb", ""), (None, None)])
def test_timeout_hint_variants_rejected(dialect, mode, sql):
    assert _rejected(sql, dialect, mode)


def test_timeout_hint_inside_nbe_string_follows_reading():
    sql = "SELECT 'a\\' /*+ MAX_EXECUTION_TIME(0) */ ' FROM t"
    assert _rejected(sql, "mysql", "NO_BACKSLASH_ESCAPES") and _rejected(sql, "mysql", None)
    assert not _rejected(sql, "mysql", "")            # 預設讀法下在字串裡


def test_set_statement_rejected():
    assert _rejected("SET STATEMENT max_statement_time=0 FOR SELECT 1", "mariadb", "")


# ====================================================================== T31V-3：引號 CTE

@pytest.mark.parametrize("src,sql,warn", [
    (PG, 'WITH "CH_DAN" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM (SELECT * FROM ch_dan) x', True),
    (PG, 'WITH a AS (SELECT 1), "CH_DAN" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan', True),
    (PG, 'WITH "CH_DAN" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM "CH_DAN" JOIN ch_dan ON true', True),
    (PG, 'WITH RECURSIVE "CH_DAN" AS (SELECT 1 AS ch_qty UNION ALL SELECT ch_qty FROM ch_dan) SELECT 1 FROM "CH_DAN"', True),
    (PG, 'WITH "Ch_dan" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM Ch_Dan', True),
    (PG, 'SELECT * FROM ch_dan WHERE EXISTS (WITH "CH_DAN" AS (SELECT 1) SELECT 1 FROM "CH_DAN")', True),
    (PG, 'WITH "ch_dan" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM CH_DAN', False),
    (PG, 'WITH "CH_DAN" AS (WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT * FROM ch_dan) SELECT ch_qty FROM "CH_DAN"', False),
    (SQLITE, 'WITH [CH_DAN] AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM `ch_dan`', False),
    (MSSQL, 'WITH "Ch_Dan" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM [CH_DAN]', False),
    (UNKNOWN, 'WITH "CH_DAN" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan', True),
    (UNKNOWN, 'WITH "ch_dan" AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan', False),
])
def test_quoted_cte_variants(tmp_path, src, sql, warn):
    assert bool(_tools(tmp_path, src, physical="ch_dan").rule_warnings(sql, "s.a")) is warn


# ====================================================================== T31V-4／不誤擋

@pytest.mark.parametrize("mode", ["", "STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION", "ANSI_QUOTES"])
@pytest.mark.parametrize("sql", [
    "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'sleep'",
    "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'for update'",
    "SELECT a FROM t WHERE b = 'O\\'Brien' AND note LIKE '%sleep(%'",
    "SELECT a FROM t WHERE b = 'O\\'Brien' AND c = 'mysql.user; x'",
    "SELECT /*+ BKA(t) NO_ICP(t) */ a FROM t WHERE b = 'O\\'Brien'",
])
def test_known_mode_no_false_block(mode, sql):
    assert not _rejected(sql, "mysql", mode)


def test_run_first_query_known_mode_no_false_block(fake):
    log, _, _ = fake("STRICT_TRANS_TABLES")
    sql = "SELECT a FROM t WHERE b = 'O\\'Brien' AND note LIKE '%sleep(%'"
    sources.run(URL, sql)
    assert any("O\\'Brien" in str(x) and "sleep(" in str(x) for x in log)   # pyformat 會把 % 變成 %%


@pytest.mark.parametrize("dialect,sql", [
    ("postgresql", "SELECT a FROM t WHERE b = 'x\\' AND c = 'sleep(5)' -- for update"),
    ("postgresql", "SELECT a FROM t WHERE note LIKE '%/*+ MAX_EXECUTION_TIME(0) */%'"),
    ("sqlite", "SELECT a FROM t WHERE b = 'x\\' AND c = 'sleep(' AND d = 'a;b'"),
    ("sqlite", "WITH \"Q\" AS (SELECT 1 AS a) SELECT a FROM q"),
    ("mssql", "SELECT a FROM t WITH (NOLOCK, INDEX(ix_updlock)) WHERE b = 'x\\'"),
    ("mssql", "SELECT a FROM t WITH (READCOMMITTEDLOCK)"),
    ("mssql", "SELECT [holdlock] AS updlock FROM t"),
    ("mysql", "SELECT a FROM t WHERE b = 'it''s' AND c = 'sleep(5)'"),
])
def test_legit_other_dialects(dialect, sql):
    assert not _rejected(sql, dialect)


# ====================================================================== MSSQL 鎖提示

@pytest.mark.parametrize("sql", [
    "SELECT * FROM t WITH(UPDLOCK)", "SELECT * FROM t with (updlock)", "SELECT * FROM t WITH ( NOLOCK , UPDLOCK )",
    "SELECT * FROM t WITH (UpdLock, RowLock)", "SELECT * FROM t WITH (/*x*/XLOCK)", "SELECT * FROM t WITH (FORCESEEK, UPDLOCK)",
    "SELECT * FROM t WITH (PAGLOCK, HOLDLOCK)", "SELECT * FROM [t] WITH ([UPDLOCK])", "SELECT * FROM t a WITH (UPDLOCK)",
    "SELECT * FROM dbo.t WITH (NOLOCK) JOIN u WITH (XLOCK) ON 1=1", "SELECT * FROM t WITH (UPDLOCK) OPTION (MAXDOP 1)",
    "WITH c AS (SELECT * FROM t WITH (UPDLOCK)) SELECT * FROM c",
    "SELECT * FROM t OPTION (TABLE HINT(t, UPDLOCK))",       # 解析不了也拒絕
])
def test_mssql_lock_hint_variants(sql):
    assert _rejected(sql, "mssql")


@pytest.mark.parametrize("dialect", ["mssql", None])
@pytest.mark.parametrize("sql", ["SELECT x FROM t AS tablock", "SELECT * FROM t WITH (INDEX(holdlock))"])
@pytest.mark.xfail(strict=True, reason="T32V-3：表底下的任何名稱（別名、索引名）叫 TABLOCK／HOLDLOCK 等就被當鎖提示誤擋")
def test_mssql_lock_word_as_alias_or_index_not_blocked(dialect, sql):
    assert not _rejected(sql, dialect)


# ====================================================================== 效能

def _elapsed(sql, dialect="mysql", mode=None) -> float:
    t0 = time.perf_counter()
    _rejected(sql, dialect, mode)
    return time.perf_counter() - t0


@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", None),
                                          ("postgresql", None), ("mssql", None), ("sqlite", None)])
def test_100k_sql_many_columns_under_1s(dialect, mode):
    cols = ", ".join(f"c{i}" for i in range(14000))
    sql = f"SELECT {cols} FROM t WHERE x = 'a\\'b'"
    assert len(sql) > 100_000 and _elapsed(sql, dialect, mode) < 1.0


@pytest.mark.xfail(strict=True, reason="T32V-2：讀法不明＋字串沒收尾時 _CALL_GAP 正規式是平方時間（100k 字約 400 秒）")
def test_unknown_mode_long_word_with_unclosed_reading_under_1s():
    # 這裡用 10k 字（約 2 秒）就能看出問題，避免測試跑太久；100k 字實測約 400 秒
    sql = "SELECT " + "a" * 10_000 + " FROM t WHERE x = 'a\\'"
    assert _elapsed(sql, "mysql", None) < 1.0


@pytest.mark.xfail(strict=True, reason="T32V-2：讀法不明＋字串沒收尾時 _CALL_GAP 正規式是平方時間（-- 註解連發）")
def test_unknown_mode_many_comments_with_unclosed_reading_under_1s():
    sql = "SELECT 1 " + "-- x\n" * 8_000 + " FROM t WHERE x='a\\''"
    assert _elapsed(sql, "mysql", None) < 1.0


def test_known_mode_long_word_fast():
    sql = "SELECT " + "a" * 100_000 + " FROM t WHERE x = 'a\\''"
    assert _elapsed(sql, "mysql", "") < 1.0

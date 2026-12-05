"""T-033：T-032 驗收問題 T32V-1～3 與 SQL 長度上限。
沒有 MySQL 可實跑：run() 的連線層用 test_t031 的假 DB-API（經過真正的 SQLAlchemy MySQL 方言）。不碰 PG。
"""
import time

import pytest
from sqlalchemy import create_engine as _real_create_engine

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, clear_privilege_guards, guard
from test_t031 import _fake_dbapi

URL = "mysql+pymysql://u:p@h/db"
MYSQL_MODES = ["", "STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES",
               "PIPES_AS_CONCAT,ORACLE", None]
NON_ASCII = ["　", "\xa0", "\x85", " ", " ", "​", "﻿", "說", "é"]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.delenv("SEMANTIC_STATEMENT_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)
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


def _reason(sql, dialect="mysql", mode=None) -> str:
    with pytest.raises(RejectedSQL) as e:
        guard(sql, dialect, mode)
    return str(e.value)


# ====================================================================== T32V-1：-- 後接非 ASCII 字元

@pytest.mark.parametrize("ch", NON_ASCII)
@pytest.mark.parametrize("dialect,mode", [("mysql", m) for m in MYSQL_MODES] + [("mariadb", ""), (None, None)])
def test_dash_non_ascii_rejected(dialect, mode, ch):
    sql = f"SELECT * FROM (SELECT 1 AS `{ch}`) t WHERE 1 --{ch} AND SLEEP(5) = 0"
    assert _rejected(sql, dialect, mode)


@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", None])
def test_dash_non_ascii_rejected_even_without_risky_word(mode):
    # 後面沒有危險字也拒絕：伺服器上不是註解，讀法和 sqlglot 不同
    r = _reason("SELECT a FROM t --說明", "mysql", mode)
    assert "--" in r and "ASCII" in r


@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES", None])
@pytest.mark.parametrize("sql", [
    "SELECT a FROM t WHERE b = '--說明'",                    # 字串裡
    "SELECT `--說明` FROM t",                                # 識別字裡
    "SELECT a FROM t -- 說明 --中文\nWHERE b = 1",           # 註解裡
    "SELECT a FROM t # --中文\nWHERE b = 1",
    "SELECT a /* --中文 */ FROM t",
])
def test_dash_non_ascii_inside_string_identifier_comment_ok(mode, sql):
    assert not _rejected(sql, "mysql", mode)


def test_is_mysql_comment_ascii_only():
    for ch in " \t\n\r\x0b\x0c\x01\x1c\x1f\x7f":
        assert sources._is_mysql_comment(f"--{ch}x", 0), repr(ch)
    for ch in NON_ASCII + ["a", "1", "-"]:
        assert not sources._is_mysql_comment(f"--{ch}x", 0), repr(ch)
    assert sources._is_mysql_comment("--", 0) and sources._is_mysql_comment("#x", 0)


@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES"])
def test_known_reading_strict_scan_catches_comment_mismatch(monkeypatch, mode):
    """讀法已知時的 strict 掃描本身也擋得住 T32V-1（把 -- 非 ASCII 的直接拒絕關掉後還是擋）。"""
    monkeypatch.setattr(sources, "_dash_non_ascii", lambda sql, i: False)
    sql = "SELECT * FROM (SELECT 1 AS `　`) t WHERE 1 --　 AND SLEEP(5) = 0"
    assert "SLEEP" in _reason(sql, "mysql", mode)
    sql = "SELECT * FROM t WHERE 1 --　 FOR UPDATE"
    assert _rejected(sql, "mysql", mode)


@pytest.mark.parametrize("mode", ["", "STRICT_TRANS_TABLES", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES"])
@pytest.mark.parametrize("sql", [
    "SELECT sleep FROM t",                                   # 欄名叫 sleep 不是呼叫
    "SELECT a FROM t -- 不要 sleep(5)，也不要 for update; 說明\nWHERE b = 1",
    "SELECT a FROM t # mysql.user; get_lock(1)\nWHERE b = 1",
    "SELECT a /* sleep(1); for update */ FROM t",
    "SELECT a FROM t WHERE b = 'sleep(5); for update'",
])
def test_known_reading_strict_scan_no_false_block(mode, sql):
    assert not _rejected(sql, "mysql", mode)


# ====================================================================== 合法 SQL 不誤擋（含中文註解）

LEGIT_COMMENTED = [
    "SELECT a -- 說明\nFROM t",
    "SELECT a --\t中文\nFROM t",
    "SELECT a --  說明：客戶代號\nFROM t WHERE b = 1 -- 結尾註解",
    "-- 說明\nSELECT a FROM t",
    "SELECT a /* 中文說明 */ FROM t",
    "SELECT a FROM t WHERE b = '中文' -- 說明",
    "SELECT a FROM t WHERE b = '--說明'",
    "SELECT a FROM t -- 　全形空白在一般空白後面\n",
]


@pytest.mark.parametrize("sql", LEGIT_COMMENTED)
@pytest.mark.parametrize("dialect,mode", [("postgresql", None), ("sqlite", None), ("mssql", None),
                                          ("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"),
                                          ("mysql", None), ("mariadb", ""), (None, None)])
def test_legit_chinese_comments_not_blocked(dialect, mode, sql):
    assert not _rejected(sql, dialect, mode)


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite", "mssql"])
def test_non_mysql_dash_without_space_is_comment_ok(dialect):
    # PG／SQLite／MSSQL 的 -- 後面接什麼都是註解，不受 T32V-1 影響
    assert not _rejected("SELECT a --說明\nFROM t", dialect)
    assert not _rejected("SELECT a --　說明\nFROM t", dialect)


@pytest.mark.parametrize("dialect,sql", [
    ("postgresql", "SELECT a, sum(b) AS 合計 FROM t WHERE c LIKE '%sleep%' GROUP BY a -- 依客戶"),
    ("sqlite", "WITH x AS (SELECT a FROM t) -- 中文\nSELECT a FROM x"),
    ("mssql", "SELECT TOP 10 a FROM t WITH (NOLOCK) -- 說明\nORDER BY a"),
    ("mssql", "SELECT a FROM t WITH (INDEX(ix_tablock), NOLOCK)"),
    ("mysql", "SELECT a, b FROM t WHERE c = 'it''s' -- 說明\nORDER BY a LIMIT 10"),
    ("mysql", "SELECT `客戶`, COUNT(*) FROM t GROUP BY `客戶` # 中文"),
])
def test_legit_other_queries(dialect, sql):
    assert not _rejected(sql, dialect, "" if dialect == "mysql" else None)


# ====================================================================== T32V-3：MSSQL 鎖提示只看提示本身

@pytest.mark.parametrize("dialect", ["mssql", None])
@pytest.mark.parametrize("sql", [
    "SELECT x FROM t AS tablock", "SELECT x FROM t holdlock", "SELECT * FROM t WITH (INDEX(holdlock))",
    "SELECT * FROM t WITH (INDEX(updlock), NOLOCK)", "SELECT tablock.x FROM t AS tablock JOIN u AS xlock ON 1=1",
    "SELECT updlock FROM t", "SELECT * FROM updlock",
])
def test_mssql_lock_word_names_not_blocked(dialect, sql):
    assert not _rejected(sql, dialect)


@pytest.mark.parametrize("dialect", ["mssql", None])
@pytest.mark.parametrize("sql", [
    "SELECT * FROM t WITH (INDEX(ix), HOLDLOCK)", "SELECT * FROM t AS tablock WITH (TABLOCK)",
    "SELECT * FROM t WITH (UPDLOCK)", "SELECT * FROM t (TABLOCKX)", "SELECT * FROM dbo.t (nolock, xlock) AS x",
])
def test_mssql_lock_hints_still_blocked(dialect, sql):
    assert _rejected(sql, dialect)


# ====================================================================== T32V-2：長度上限

def test_length_limit_default():
    ok = "SELECT a FROM t WHERE b = 1" + " " * (100_000 - 27)
    assert len(ok) == 100_000 and not _rejected(ok, "postgresql")
    r = _reason(ok + " ", "postgresql")
    assert "100,001" in r and "100,000" in r and "SEMANTIC_MAX_SQL_CHARS" in r


def test_length_limit_env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_MAX_SQL_CHARS", "50")
    assert _rejected("SELECT a FROM t WHERE b = 1" + " " * 30, "sqlite")
    assert not _rejected("SELECT a FROM t", "sqlite")
    for bad in ("abc", "0", "-5"):
        monkeypatch.setenv("SEMANTIC_MAX_SQL_CHARS", bad)
        assert sources.max_sql_chars() == 100_000


def test_length_limit_fast():
    t0 = time.perf_counter()
    assert _rejected("SELECT " + "a" * 5_000_000, "mysql", None)
    assert time.perf_counter() - t0 < 0.5


# ====================================================================== T32V-2：_risky_words 線性時間

def _t(fn) -> float:
    t0 = time.perf_counter()
    fn()
    return time.perf_counter() - t0


@pytest.mark.parametrize("code", [
    "SELECT " + "a" * 100_000 + " FROM t",
    "SELECT 1 " + "-- x\n" * 20_000,
    "-- sleep\n" * 20_000,
    "sleep--" * 20_000,
    "sleep " * 20_000,
    "sleep -- x\n" * 10_000,
    "a" * 50_000 + " " * 50_000,
])
@pytest.mark.parametrize("strict", [False, True])
def test_risky_words_linear(code, strict):
    assert _t(lambda: sources._risky_words(code, strict=strict)) < 1.0
    assert _t(lambda: sources._risky_words(code, strict=strict, calls_only=True)) < 1.0


@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", None])
@pytest.mark.parametrize("sql", [
    "SELECT " + "a" * 99_000 + " FROM t WHERE x = 'a\\'",
    "SELECT 1 " + "-- x\n" * 19_990 + " FROM t WHERE x='a\\''",
    "SELECT 1 " + "-- sleep\n" * 11_000 + " FROM t WHERE x='a\\''",
])
def test_guard_large_inputs_under_1s(mode, sql):
    assert len(sql) <= 100_000
    assert _t(lambda: _rejected(sql, "mysql", mode)) < 1.0


def test_guard_20k_comment_lines_under_1s(monkeypatch):
    monkeypatch.setenv("SEMANTIC_MAX_SQL_CHARS", "1000000")
    sql = "SELECT 1 " + "-- 說明 x\n" * 20_000 + " FROM t WHERE x='a\\''"
    assert _t(lambda: _rejected(sql, "mysql", None)) < 1.0


@pytest.mark.parametrize("code,found", [
    ("sleep(5)", "sleep"), ("SLEEP  (5)", "SLEEP"), ("sleep -- c\n (5)", "sleep"), ("sleep # c\n\n(5)", "sleep"),
    ("sleep --\n-- d\n(5)", "sleep"), ("x, benchmark\n(1, 2)", "benchmark"),
    ("sleep x (5)", ""), ("sleep -- (5)", ""), ("sleep", ""), ("xsleep(5)", ""), ("sleep_x(5)", ""),
    ("a sleep b, get_lock(1)", "get_lock"),
])
def test_risky_words_call_detection_unchanged(code, found):
    assert sources._risky_words(code, strict=False) == found


# ====================================================================== run()：連線讀到 sql_mode 後

@pytest.fixture
def fake(monkeypatch):
    def make(mode=""):
        mod, log, connects = _fake_dbapi("8.0.36")
        orig = mod.connect

        def connect(*a, **k):
            c = orig(*a, **k)
            make_cur = c.cursor

            def cursor(*a2, **k2):
                cur = make_cur(*a2, **k2)
                ex = cur.execute

                def execute(sql, params=None):
                    if "@@SESSION.SQL_MODE" in sql.upper():
                        cur._set(["m"], [(mode,)])
                        return None
                    return ex(sql, params)
                cur.execute = execute
                return cur
            c.cursor = cursor
            c.ping = lambda *a2, **k2: True
            return c
        mod.connect = connect
        monkeypatch.setattr(sources, "create_engine", lambda url, **kw: _real_create_engine(url, module=mod, **kw))
        sources.engine.cache_clear()
        return log
    return make


@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES"])
def test_run_dash_unicode_not_sent(fake, mode):
    log = fake(mode)
    sql = "SELECT * FROM (SELECT 1 AS `　`) t WHERE 1 --　 AND SLEEP(5) = 0"
    with pytest.raises(RejectedSQL):
        sources.run(URL, sql)
    assert not any("SLEEP" in str(x) for x in log)


def test_run_chinese_comment_sent(fake):
    log = fake("STRICT_TRANS_TABLES")
    sources.run(URL, "SELECT a FROM t -- 說明\nWHERE b = 1")
    assert any("說明" in str(x) for x in log)


def test_run_too_long_not_sent(fake, monkeypatch):
    log = fake("")
    monkeypatch.setenv("SEMANTIC_MAX_SQL_CHARS", "100")
    sql = "SELECT a FROM t WHERE b = 1" + " " * 100
    with pytest.raises(RejectedSQL):
        sources.run(URL, sql)
    assert sql not in log

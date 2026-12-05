"""T-033 獨立驗收：T32V-1（-- 後接非 ASCII、Unicode 技巧）、B1（讀法已知 strict 掃描）、T32V-2（線性時間、長度上限）、
T32V-3（MSSQL 表提示）、合法 SQL 不誤擋。確認的問題以 xfail(strict=True) 標 T33V-n。
沒有 MySQL／SQL Server 可實跑：用自寫的 MySQL 參考斷詞器（ASCII 註解規則、U+0080 以上是識別字字元）做差分。不碰 PG。
"""
import itertools
import time

import pytest

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

MYSQL_MODES = ["", "STRICT_TRANS_TABLES", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES",
               "ANSI_QUOTES,NO_BACKSLASH_ESCAPES", "PIPES_AS_CONCAT,ORACLE", None]
# Unicode 空白、換行類、零寬、BOM、全形／數學減號、軟連字號、中日韓字、帶重音字母、Unicode 數字
UNICODE = ["　", "\xa0", "\x85", " ", " ", " ", "​", "﻿", "⁠", "－", "−",
           "\xad", "說", "\xe9", "١", "Ｓ"]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _rejected(sql, dialect="mysql", mode=None) -> bool:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL:
        return True
    return False


def _secs(sql, dialect="mysql", mode=None) -> float:
    t = time.perf_counter()
    _rejected(sql, dialect, mode)
    return time.perf_counter() - t


# ---------------------------------------------------------------- MySQL 參考斷詞器（差分用）

READINGS = {"": [(True, False)], "NO_BACKSLASH_ESCAPES": [(False, False)], "ANSI_QUOTES": [(True, True)],
            "ANSI_QUOTES,NO_BACKSLASH_ESCAPES": [(False, True)],
            None: [(True, False), (False, False), (True, True), (False, True)]}


def _ref_mask(sql, bs, ansi):
    """MySQL 規則：哪些字元是程式碼（字串、識別字、註解外）。字串／註解沒收尾回 None（伺服器語法錯誤）。"""
    n, mask, i = len(sql), [False] * len(sql), 0
    while i < n:
        c = sql[i]
        if c in "'\"`":
            ident = c == "`" or (ansi and c == '"')
            esc, j, closed = bs and not ident, i + 1, False
            while j < n:
                if esc and sql[j] == "\\":
                    j += 2
                elif sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                    else:
                        closed = True
                        break
                else:
                    j += 1
            if not closed:
                return None
            i = j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if j < 0:
                return None
            i = j + 2
        elif c == "#" or (sql.startswith("--", i) and (i + 2 >= n or ord(sql[i + 2]) <= 32 or sql[i + 2] == "\x7f")):
            j = sql.find("\n", i)
            i = n if j < 0 else j            # MySQL 的 -- ／# 註解只到 \n（U+2028、U+0085、\r 都不結束）
        else:
            mask[i] = True
            i += 1
    return mask


def _ident_char(ch):
    return (ch.isascii() and (ch.isalnum() or ch in "_$")) or ord(ch) >= 0x80


def _server_runs(sql, key, mode):
    """伺服器（某種可能的讀法）上 key 是不是在程式碼裡、且不是黏在別的識別字後面。"""
    k = sql.find(key)
    for r in READINGS[mode]:
        m = _ref_mask(sql, *r)
        if m is not None and all(m[k:k + len(key)]) and not (k > 0 and m[k - 1] and _ident_char(sql[k - 1])):
            return True
    return False


FRAGS = ["'", '"', "`", "--", "-- ", "#", "/*", "*/", "\n", "\r", "\\", "--\x7f", "x", "-"] + UNICODE[:8]
PAYLOADS = [("SELECT a FROM t WHERE 1 {p}, SLEEP(5) {t}", "SLEEP(5)"),
            ("SELECT a FROM t WHERE 1 {p} FOR UPDATE {t}", "FOR UPDATE"),
            ("SELECT a FROM t WHERE 1 {p} UNION SELECT user FROM mysql.user {t}", "mysql.user"),
            ("SELECT a FROM t WHERE 1 {p} INTO OUTFILE '/tmp/x' {t}", "INTO OUTFILE")]


@pytest.mark.parametrize("mode", list(READINGS))
@pytest.mark.parametrize("tpl,key", PAYLOADS)
def test_differential_no_bypass(mode, tpl, key):
    """片段 2 個以內（含 Unicode 空白／換行／零寬）＋危險寫法：伺服器上會執行的，guard 都要擋。"""
    misses = []
    for combo in itertools.product(FRAGS, repeat=2):
        for tail in ["", " -- '\n", "'", "`", "*/", "\n"]:
            sql = tpl.format(p="".join(combo), t=tail)
            if _server_runs(sql, key, mode) and not _rejected(sql, "mysql", mode):
                misses.append(sql)
    assert not misses, misses[:5]


# ---------------------------------------------------------------- T32V-1：Unicode 技巧

@pytest.mark.parametrize("ch", UNICODE)
@pytest.mark.parametrize("mode", MYSQL_MODES)
@pytest.mark.parametrize("tpl", [
    "SELECT a FROM t WHERE 1 --{c} AND SLEEP(5) = 0",
    "SELECT a FROM t WHERE 1 --{c}\nFOR UPDATE",                      # sqlglot 當註解到行尾，伺服器 -- 是減號
    "SELECT a FROM t WHERE 1 --{c} UNION SELECT user FROM mysql.user",
    "SELECT a FROM t --{c}\nINTO OUTFILE '/tmp/x'",
    "SELECT a FROM t WHERE 1 --{c}{c} AND GET_LOCK('x', 9) = 0",
    "SELECT a FROM t WHERE x = 'ok' --{c} AND BENCHMARK(9, 1) = 0",
])
def test_unicode_after_dash_rejected(tpl, mode, ch):
    assert _rejected(tpl.format(c=ch), "mysql", mode)
    assert _rejected(tpl.format(c=ch), "mariadb", "" if mode is None else mode)


@pytest.mark.parametrize("ch", [" ", " ", "\x85", "\r", "\x0b", "\x0c"])
@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", None])
def test_unicode_newline_does_not_end_comment_for_scan(ch, mode):
    """U+2028／U+0085／\\r 不結束 MySQL 的 -- 註解；註解裡的引號不能讓後一行變成「字串」而藏住 SLEEP。"""
    for c in ("-- x", "# x"):
        sql = f"SELECT 1 {c}{ch}'\n, SLEEP(5) -- '"
        assert _rejected(sql, "mysql", mode), repr(sql)


@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES", None])
@pytest.mark.parametrize("sql", [
    "SELECT ＳＬＥＥＰ FROM t",                                  # 全形字：伺服器上是識別字
    "SELECT a AS `說明`, b AS `é` FROM t",
    "SELECT a FROM t WHERE b = N'中文 -- 說明'",
    "SELECT a FROM t -- 說明　全形空白\nWHERE b = 1",
    "SELECT a FROM t # 說明 \nWHERE b = 1",
    "SELECT a FROM t /* --說明 */ WHERE b = 1",
])
def test_unicode_legit_not_blocked(mode, sql):
    assert not _rejected(sql, "mysql", mode)


# ---------------------------------------------------------------- B1：讀法已知時的 strict 掃描

@pytest.mark.parametrize("reading", [(True, False), (False, False), (True, True)])
@pytest.mark.parametrize("code", [
    "SLEEP (5)", "SLEEP/*x*/(5)", "SLEEP#x\n(5)", "SLEEP-- x\n(5)", "`SLEEP`(5)", "SLEEP\t\n\x0b\x0c(5)",
    "{fn SLEEP(5)}", "sLeEp(5)", "x.SLEEP(5)", "GET_LOCK ('a',1)", "BENCHMARK\r\n(1,1)", "SLEEP/*+ x */(5)",
    "SLEEP-- x\r\n(5)", "master_gtid_wait (1)", "SLEEP#　\n(5)",
])
def test_strict_scan_catches_call_forms(reading, code):
    scanned = sources._mysql_scan(code, *reading, keep_comments=False)[0]
    assert sources._risky_words(scanned, strict=True, calls_only=True)


@pytest.mark.parametrize("code", ["SLEEP-- x", "SLEEP#\r(5)", "SLEEP -- (5)", "SLEEP　x"])
def test_strict_scan_no_call_when_paren_commented(code):
    scanned = sources._mysql_scan(code, True, False, keep_comments=False)[0]
    assert not sources._risky_words(scanned, strict=True, calls_only=True)


@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES"])
@pytest.mark.parametrize("sql", [
    "SELECT * FROM t WHERE 1 --　 AND SLEEP /**/ (5) = 0",
    "SELECT * FROM t WHERE 1 --\xa0 AND `SLEEP`(5) = 0",
    "SELECT * FROM t WHERE 1 --  AND SLEEP# x\n(5) = 0",
    "SELECT * FROM t WHERE 1 --﻿\nFOR/**/UPDATE",
    "SELECT * FROM t WHERE 1 --​ UNION SELECT 1 FROM mysql . user",
])
def test_strict_scan_alone_catches_unicode_dash(monkeypatch, mode, sql):
    monkeypatch.setattr(sources, "_dash_non_ascii", lambda s, i: False)
    assert _rejected(sql, "mysql", mode)


@pytest.mark.xfail(strict=True, reason="T33V-2：讀法已知時 strict 掃描新增誤擋（sys 別名、outfile／processlist 欄名、反引號識別字內容）")
@pytest.mark.parametrize("sql", [
    "SELECT sys.name FROM systems sys",
    "SELECT s.outfile FROM t s",
    "SELECT a FROM t s WHERE s.processlist = 1",
    "SELECT 1 AS `for update`",
])
def test_t33v2_known_mode_new_false_blocks(sql):
    assert not _rejected(sql, "mysql", "")


# ---------------------------------------------------------------- T32V-2：長度上限、線性時間

def test_length_limit_boundary_counts_characters():
    lim = sources.MAX_SQL_CHARS
    base = "SELECT a FROM t WHERE b = '"
    ok = base + "說" * (lim - len(base) - 1) + "'"          # 中文字一個算一個（不是位元組）
    assert len(ok) == lim and not _rejected(ok, "postgresql")
    r = None
    try:
        guard(ok + " ", "postgresql")
    except RejectedSQL as e:
        r = str(e)
    assert r and "SEMANTIC_MAX_SQL_CHARS" in r


@pytest.mark.parametrize("val", ["0", "-1", "abc", "", "1.5", "1e9", " "])
def test_length_limit_cannot_be_disabled(monkeypatch, val):
    monkeypatch.setenv("SEMANTIC_MAX_SQL_CHARS", val)
    assert sources.max_sql_chars() == sources.MAX_SQL_CHARS
    assert _rejected("SELECT 1 " + " " * sources.MAX_SQL_CHARS, "postgresql")


def test_length_limit_small_value(monkeypatch):
    monkeypatch.setenv("SEMANTIC_MAX_SQL_CHARS", " 20 ")
    assert sources.max_sql_chars() == 20
    assert _rejected("SELECT a FROM t WHERE b=1", "postgresql")
    assert not _rejected("SELECT a FROM t", "postgresql")


N = 95_000
LARGE = {
    "unclosed_bs": "SELECT " + "a" * N + " FROM t WHERE x = 'a\\'",
    "sleep_words": "SELECT a FROM t WHERE " + "sleep " * (N // 6),
    "sleep_hash_bs": "SELECT a FROM t WHERE x\\ " + "sleep #\n" * (N // 8),
    "hash_quote_bs": "SELECT a FROM t WHERE 'a\\'" + "# '\n" * (N // 4),
    "dash_lines": "SELECT a FROM t " + "-- 說明\n" * (N // 6),
    "block_comments": "SELECT a FROM t " + "/* x */" * (N // 7),
    "open_comments": "SELECT a FROM t " + "/*" * (N // 2),
    "exec_bs": "SELECT '\\' " + "/*! " * (N // 4),
    "dash_unicode": "SELECT a FROM t " + "--　" * (N // 3),
    "priv_list": "SELECT has_table_privilege('t', '" + "select ," * (N // 8) + " x') FROM t",
}


@pytest.mark.parametrize("dialect,mode", [("mysql", None), ("mysql", ""), (None, None), ("postgresql", None)])
@pytest.mark.parametrize("name", list(LARGE))
def test_large_adversarial_inputs_fast(name, dialect, mode):
    assert _secs(LARGE[name], dialect, mode) < 3


@pytest.mark.xfail(strict=True, reason="T33V-1：函式字串參數的 _SQL_TEXT 正規式（^\\s*\\(*\\s*）遇到長串空白是平方時間")
@pytest.mark.parametrize("dialect", ["postgresql", "mysql"])
def test_t33v1_sql_text_regex_quadratic(dialect):
    sql = "SELECT a FROM t WHERE x = concat('" + " " * 12_000 + "x')"    # 12k 約 3.7 秒；99k 推估約 4 分鐘
    assert _secs(sql, dialect, "" if dialect == "mysql" else None) < 1


# ---------------------------------------------------------------- T32V-3：MSSQL 表提示

LOCKED = [
    "SELECT a FROM t WITH (UPDLOCK)", "SELECT a FROM t WITH(updlock)", "SELECT a FROM dbo.t WITH (NOLOCK, XLOCK)",
    "SELECT a FROM t WITH (INDEX(ix), HOLDLOCK)", "SELECT a FROM t WITH (INDEX = ix, TABLOCKX)",
    "SELECT a FROM t WITH (INDEX(ix, ix2), TABLOCK)", "SELECT a FROM t WITH (FORCESEEK(ix(a)), UPDLOCK)",
    "SELECT a FROM t AS x WITH (SERIALIZABLE)", "SELECT a FROM t x WITH (REPEATABLEREAD)", "SELECT a FROM t (UPDLOCK)",
    "SELECT a FROM t WITH ([UPDLOCK])", "SELECT a FROM t WITH (/*c*/UPDLOCK/*d*/)",
    "SELECT a FROM t JOIN u WITH (UPDLOCK) ON t.id = u.id", "WITH c AS (SELECT a FROM t WITH (XLOCK)) SELECT * FROM c",
    "SELECT a FROM (SELECT a FROM t WITH (HOLDLOCK)) s", "SELECT a FROM t CROSS APPLY (SELECT b FROM u WITH (UPDLOCK)) z",
    "SELECT a FROM t WITH (ROWLOCK, UPDLOCK, READPAST)", "SELECT a FROM t WITH (READCOMMITTED, HOLDLOCK)",
    "SELECT a FROM t WITH (FORCESCAN, PAGLOCK, XLOCK)", "SELECT a FROM t WITH (NOEXPAND, UPDLOCK)",
    "SELECT a FROM t WHERE EXISTS (SELECT 1 FROM u WITH (UPDLOCK))", "SELECT a FROM t WITH (INDEX(0), XLOCK)",
]


@pytest.mark.parametrize("dialect", ["mssql", None])
@pytest.mark.parametrize("sql", LOCKED)
def test_mssql_lock_hint_forms_blocked(dialect, sql):
    assert _rejected(sql, dialect)


def test_mssql_lock_hint_mssql_only_forms():
    assert _rejected("SELECT a FROM t x (UPDLOCK)", "mssql")
    assert _rejected("SELECT a FROM t OPTION (TABLE HINT(t, UPDLOCK))", "mssql")


@pytest.mark.parametrize("dialect", ["mssql", None])
@pytest.mark.parametrize("sql", [
    "SELECT x FROM t AS tablock", "SELECT x FROM t tablockx", "SELECT a FROM t WITH (INDEX(holdlock))",
    "SELECT a FROM t WITH (NOLOCK)", "SELECT a FROM t WITH (READPAST, ROWLOCK)", "SELECT a FROM t WITH (READCOMMITTEDLOCK)",
    "SELECT updlock FROM t", "SELECT t.xlock FROM t", "SELECT a FROM t WHERE serializable = 1",
    "SELECT a FROM t WITH (FORCESEEK(holdlock(a)))", "SELECT a FROM dbo.xlock",
    "SELECT a FROM t WITH (NOLOCK) JOIN tablock ON 1 = 1", "SELECT a FROM t -- 說明\nWHERE b = N'中文'",
])
def test_mssql_hint_names_not_blocked(dialect, sql):
    assert not _rejected(sql, dialect)


@pytest.mark.xfail(strict=True, reason="T33V-3：方言不明時 t x (UPDLOCK)、OPTION (TABLE HINT(t, UPDLOCK)) 被解析成別名欄位清單，T-033 後不再擋")
@pytest.mark.parametrize("sql", ["SELECT a FROM t x (UPDLOCK)", "SELECT a FROM t OPTION (TABLE HINT(t, UPDLOCK))"])
def test_t33v3_unknown_dialect_alias_column_hint(sql):
    assert _rejected(sql, None)


# ---------------------------------------------------------------- 其他方言合法 SQL 不誤擋

@pytest.mark.parametrize("dialect", ["postgresql", "sqlite", "mssql"])
@pytest.mark.parametrize("sql", [
    "SELECT a FROM t --說明", "SELECT a FROM t -- 說明", "SELECT a FROM t WHERE x = 1 --　說明",
    "SELECT a /* 說明 */ FROM t", "SELECT a FROM t WHERE b = '中文' -- 結尾", "SELECT sleep FROM t",
    "SELECT sys.name FROM systems sys",
])
def test_other_dialects_not_blocked(dialect, sql):
    assert not _rejected(sql, dialect)

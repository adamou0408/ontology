"""T-034：T-033 驗收問題 T33V-1～3。
T33V-1：_SQL_TEXT 與 guard 其他正規式在長度上限內的對抗輸入是線性時間。
T33V-2：讀法已知時 strict 掃描不把 sqlglot 也看到的別名、欄名、反引號識別字當系統表／關鍵字。
T33V-3：方言不明時 t x (UPDLOCK)、OPTION (TABLE HINT(t, UPDLOCK)) 照樣擋。不碰 PG。
"""
import itertools
import re
import time

import pytest

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _rejected(sql, dialect="mysql", mode=None) -> bool:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL:
        return True
    return False


def _secs(fn) -> float:
    t0 = time.perf_counter()
    fn()
    return time.perf_counter() - t0


# ====================================================================== T33V-1：線性時間

LIM = sources.MAX_SQL_CHARS


def _fill(head: str, unit: str, tail: str) -> str:
    """head + unit 重複 + tail，總長剛好在長度上限內（不超過 MAX_SQL_CHARS）。"""
    k = (LIM - len(head) - len(tail)) // len(unit)
    sql = head + unit * k + tail
    assert len(sql) <= LIM
    return sql


ARG = "SELECT a FROM t WHERE x = concat('"
ADVERSARIAL = {
    "arg_spaces": _fill(ARG, " ", "x')"),                      # T33V-1 原始重現：12k 字 3.7 秒
    "arg_spaces_only": _fill(ARG, " ", "')"),
    "arg_parens": _fill(ARG, "(", "x')"),
    "arg_space_paren": _fill(ARG, " (", "x')"),
    "arg_paren_space": _fill(ARG, "( ", "x')"),
    "arg_newlines": _fill(ARG, "\n", "x')"),
    "arg_tabs_crlf": _fill(ARG, "\t\r\n", "x')"),
    "arg_select_spaces": _fill(ARG + "select", " ", "')"),     # 關鍵字後面全是空白（前瞻要走到結尾）
    "arg_select_parens": _fill(ARG + "select", "(", "')"),
    "arg_select_star_space": _fill(ARG + "select", "* ", "')"),
    "arg_priv_list": _fill("SELECT has_table_privilege('t', '", "select ,", " x') FROM t"),
    "arg_priv_spaces": _fill("SELECT has_table_privilege('t', 'select", " ", ",x') FROM t"),
    "arg_priv_temp": _fill("SELECT has_table_privilege('t', '", "temporary,", "temporar') FROM t"),
    "for_spaces": _fill("SELECT a FROM t WHERE 1 for", " ", "x"),
    "sys_spaces": _fill("SELECT a FROM t WHERE sys", " ", "x"),
    "for_words": _fill("SELECT a FROM t WHERE ", "for  ", "x"),
    "sys_words": _fill("SELECT a FROM t WHERE ", "sys  ", "x"),
    "sleep_gaps": _fill("SELECT a FROM t WHERE ", "sleep -- x\n", "x"),
    "parens": _fill("SELECT ", "(", "1"),
    "spaces": _fill("SELECT 1", " ", ""),
}


@pytest.mark.parametrize("dialect,mode", [("postgresql", None), ("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"),
                                          ("mysql", None), (None, None), ("mssql", None), ("sqlite", None)])
@pytest.mark.parametrize("name", list(ADVERSARIAL))
def test_adversarial_near_limit_fast(name, dialect, mode):
    sql = ADVERSARIAL[name]
    assert _secs(lambda: _rejected(sql, dialect, mode)) < 1


@pytest.mark.parametrize("unit", [" ", "(", " (", "( ", "\n", "\t", "　", "select ", "(select ", "* "])
def test_sql_text_regex_linear(unit):
    s = unit * (LIM // len(unit))
    for x in (s, s + "x", "select" + s, s + "select", "select" + s + "x"):
        assert _secs(lambda: sources._SQL_TEXT.match(x)) < 0.1
        assert _secs(lambda: sources._PRIV_LIST.match(x)) < 0.1


def test_sql_text_regex_same_as_before_on_short_strings():
    """新的 _SQL_TEXT 與舊寫法在短字串上判斷相同（舊寫法只在長字串上慢）；只有開頭空白與左括號交錯時更嚴。"""
    old = re.compile(r"^\s*\(*\s*(select|with|values|table|explain|declare|execute)\b(?=[\s(*]+\S)", re.I)
    alphabet = [" ", "(", "*", "x", "select", "WITH", "\n", ")", "1", "values"]
    for n in range(1, 6):
        for combo in itertools.product(alphabet, repeat=n):
            s = "".join(combo)
            if old.match(s):
                assert sources._SQL_TEXT.match(s), s
            elif sources._SQL_TEXT.match(s):
                assert re.match(r"[\s(]*\(\s+\(", s) or re.match(r"[\s(]*\s\(\s*\(", s), s


@pytest.mark.parametrize("arg", ["select 1", " ( select a from t", "( (select 1", "\n\tWITH x AS (select 1) select 1",
                                 "values (1)", "table t", "select*from t", "explain select 1", "execute p"])
def test_sql_text_still_blocks(arg):
    assert _rejected(f"SELECT concat('{arg}') FROM t", "postgresql")


@pytest.mark.parametrize("arg", ["select", "SELECT, INSERT", "select ", "selection", "  ", "", "with", "tables 1",
                                 "SELECT WITH GRANT OPTION", "select\n"])
def test_sql_text_not_blocked(arg):
    sql = f"SELECT has_table_privilege('t', '{arg}') FROM t" if arg.upper().startswith("SELECT,") or "GRANT" in arg \
        else f"SELECT concat('{arg}') FROM t"
    assert not _rejected(sql, "postgresql")


# ====================================================================== T33V-2：讀法已知時不誤擋

KNOWN = ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES", "STRICT_TRANS_TABLES"]


@pytest.mark.parametrize("mode", KNOWN)
@pytest.mark.parametrize("sql", [
    "SELECT sys.name FROM systems sys",
    "SELECT s.outfile FROM t s",
    "SELECT a FROM t s WHERE s.processlist = 1",
    "SELECT 1 AS `for update`",
    "SELECT `for share`, `lock in share` FROM t",
    "SELECT `mysql`.name FROM t `mysql`",
    "SELECT mysql.a FROM t AS mysql",
    "SELECT sys . name FROM systems AS sys",
    "SELECT t.performance_schema FROM t",
    "SELECT `outfile`, dumpfile FROM t",
    "SELECT a FROM t WHERE b = 'for update; mysql.user'",
    "SELECT a FROM t -- for update; sys.x\nWHERE b = 1",
    "SELECT sleep FROM t",
    "SELECT `sleep` FROM t",
])
def test_known_mode_no_false_block(mode, sql):
    assert not _rejected(sql, "mysql", mode)


@pytest.mark.parametrize("mode", KNOWN)
@pytest.mark.parametrize("sql", [
    "SELECT `SLEEP`(5)", "SELECT x.SLEEP(5) FROM t x", "SELECT SLEEP/*x*/(5)", "SELECT SLEEP#x\n(5)",
    "SELECT 1 FROM mysql.user", "SELECT 1 FROM mysql . user", "SELECT 1 FROM `mysql`.`user`", "SELECT 1 FROM sys.x",
    "SELECT 1 FROM performance_schema.threads", "SELECT 1 FROM information_schema.processlist",
    "SELECT a FROM t FOR UPDATE", "SELECT a FROM t FOR/**/UPDATE", "SELECT a FROM t LOCK IN SHARE MODE",
    "SELECT a INTO OUTFILE '/tmp/x' FROM t", "SELECT a FROM t; SELECT 2", "SELECT 1--SLEEP\n(5)",
    "SELECT 1 -- x\r'\nFOR UPDATE -- '",
])
def test_known_mode_still_blocked(mode, sql):
    assert _rejected(sql, "mysql", mode)


@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES"])
@pytest.mark.parametrize("sql", [
    "SELECT * FROM t WHERE 1 --　 AND SLEEP /**/ (5) = 0",
    "SELECT * FROM t WHERE 1 --\xa0 UNION SELECT 1 FROM sys.x",
    "SELECT * FROM t WHERE 1 --​\nFOR/**/UPDATE",
    "SELECT * FROM t WHERE 1 --﻿ UNION SELECT user FROM mysql.user",
])
def test_strict_scan_still_catches_what_sqlglot_misses(monkeypatch, mode, sql):
    """-- 後接非 ASCII 的拒絕關掉後，sqlglot 當註解、伺服器會執行的部分仍由 strict 掃描擋下。"""
    monkeypatch.setattr(sources, "_dash_non_ascii", lambda s, i: False)
    assert _rejected(sql, "mysql", mode)


def test_unseen_risky_fails_closed_when_tokenize_fails(monkeypatch):
    def boom(*a, **k):
        raise ValueError("x")
    monkeypatch.setattr(sources.sqlglot, "tokenize", boom)
    assert sources._unseen_risky("SELECT s.outfile FROM t s", True, False, "mysql") == "outfile"


@pytest.mark.parametrize("sql", ["SELECT 'a''b' /* x */ `c` -- d\n# e\nFROM t", "SELECT 'x", "a /* b", "`a``b` 'c\\'d'"])
@pytest.mark.parametrize("reading", [(True, False), (False, False), (True, True)])
def test_same_len_scan_keeps_positions(sql, reading):
    out, _, closed, _ = sources._mysql_scan(sql, *reading, keep_comments=False, same_len=True)
    if closed:
        assert len(out) == len(sql)
    for k, ch in enumerate(out):
        assert ch == " " or ch == sql[k]


# ====================================================================== T33V-3：方言不明時的 MSSQL 表提示

@pytest.mark.parametrize("dialect", [None, "mssql"])
@pytest.mark.parametrize("sql", [
    "SELECT a FROM t x (UPDLOCK)", "SELECT a FROM t AS x (HOLDLOCK)", "SELECT a FROM t x (NOLOCK, XLOCK)",
    "SELECT a FROM t OPTION (TABLE HINT(t, UPDLOCK))", "SELECT a FROM t OPTION (TABLE HINT(t, NOLOCK, TABLOCKX))",
    "SELECT a FROM t JOIN u y (SERIALIZABLE) ON t.id = y.id",
])
def test_unknown_dialect_alias_column_hint_blocked(dialect, sql):
    assert _rejected(sql, dialect)


@pytest.mark.parametrize("sql", [
    "SELECT a FROM t x (a, b)", "SELECT a FROM t OPTION (TABLE HINT(t, INDEX(updlock)))",
    "SELECT a FROM t OPTION (TABLE HINT(t, NOLOCK))", "SELECT x FROM t AS tablock",
    "SELECT a FROM (SELECT 1 AS a) AS s (updlock)",
])
def test_unknown_dialect_alias_columns_not_blocked(sql):
    assert not _rejected(sql, None)


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite"])
def test_other_dialect_alias_column_named_like_hint_not_blocked(dialect):
    assert not _rejected("SELECT updlock FROM t AS x (updlock)", dialect)


# ====================================================================== T33V-1 順手掃描：其他會回溯的正規式

_OLD_NAME_PART = re.compile(r'"((?:[^"]|"")*)"|\[((?:[^\]]|\]\])*)\]|`((?:[^`]|``)*)`|([^."\[`]+)')


def _old_parts(s):
    out = []
    for m in _OLD_NAME_PART.finditer(s):
        dq, br, bt, plain = m.groups()
        out.append(('"', dq) if dq is not None else ("[", br) if br is not None else ("`", bt) if bt is not None
                   else ("", plain))
    return out


def test_name_parts_same_as_old_regex():
    from semantic_mcp.store import _name_parts
    for n in range(0, 7):
        for combo in itertools.product(['"', "[", "]", "`", ".", "a"], repeat=n):
            s = "".join(combo)
            assert list(_name_parts(s)) == _old_parts(s), s


@pytest.mark.parametrize("unit", ["[", "[a", '"', "`", '"""', "]]", ".", "[.", "a"])
def test_physical_table_name_linear(unit):
    from semantic_mcp.store import physical_table_name
    assert _secs(lambda: physical_table_name(unit * (LIM // len(unit)))) < 0.5


@pytest.mark.parametrize("text", ["1" * LIM, "1 " * (LIM // 2), "近" + "1" * LIM, "2026" * (LIM // 4)])
def test_period_regex_linear(text):
    from semantic_mcp import matching
    assert _secs(lambda: matching._PERIOD.search(text)) < 0.5


def test_norm_sql_spaces_linear():
    from semantic_mcp.store import norm_sql
    assert _secs(lambda: norm_sql("SELECT a FROM t WHERE b" + " " * LIM + "x")) < 1

"""T-038：guard 效能（判定不變）。
1. 同一段 SQL 在一次 guard 裡只斷詞一次（讀法已知的 strict 掃描、INTO 檢查、解析共用一份 token）
2. _mysql_scan 整段抄寫一般字元，結果和逐字元掃描完全相同
3. guard 期間暫停循環 GC，離開後恢復原狀
4. 判定抽查：各類拒絕與放行不變
"""
import gc
import itertools
import random

import pytest
import sqlglot.tokens

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _reason(sql, dialect="mysql", mode=None) -> str:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL as e:
        return str(e)
    return ""


@pytest.fixture
def tokenize_calls(monkeypatch):
    """記下每一次 sqlglot 斷詞的輸入字串。"""
    calls = []
    plain = sqlglot.tokens.Tokenizer.tokenize

    def counting(self, sql):
        calls.append(sql)
        return plain(self, sql)
    monkeypatch.setattr(sqlglot.tokens.Tokenizer, "tokenize", counting)
    return calls


# ====================================================================== 1. 只斷詞一次

@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"),
                                          ("mysql", None), (None, None), ("postgresql", None), ("mssql", None),
                                          ("sqlite", None), ("mariadb", "")])
@pytest.mark.parametrize("sql", [
    "SELECT a FROM t WHERE b = 1",
    "SELECT s.outfile FROM t s",                     # 讀法已知時 strict 掃描有命中、要斷詞
    "SELECT sys.name FROM systems sys",
    "SELECT 1 " + "--x\n" * 2_000,                    # T-038 卡上剖析的寫法
    "SELECT sleep(1) FROM t",
    "SELECT a FROM t INTO OUTFILE '/tmp/x'",
])
def test_tokenize_once_per_guard(tokenize_calls, sql, dialect, mode):
    _reason(sql, dialect, mode)
    assert len(tokenize_calls) <= 1, (len(tokenize_calls), dialect, mode)


@pytest.mark.parametrize("mode", ["", "ANSI_QUOTES", "NO_BACKSLASH_ESCAPES"])
def test_params_each_text_tokenized_once(tokenize_calls, mode):
    # 有 :param 時 strict 掃描看原文、解析看換成 NULL 的版本：兩段不同的字串各斷一次
    _reason("SELECT s.outfile FROM t s WHERE b = :p", "mysql", mode)
    assert len(tokenize_calls) == len(set(tokenize_calls)) <= 2


def test_tokenize_error_still_rejected_as_unparseable():
    for sql, d in (("SELECT 'abc", "mysql"), ('SELECT "abc', "postgresql"), ("SELECT [abc", "mssql")):
        assert "無法解析" in _reason(sql, d)


# ====================================================================== 2. 掃描結果不變

def _ref_scan(sql, backslash, ansi=False, keep_comments=True, same_len=False, keep_idents=True):
    """T-037 版本的逐字元 _mysql_scan（參考實作）。"""
    out, hints, i, n, dash = [], [], 0, len(sql), -1
    while i < n:
        c = sql[i]
        if c in "'\"`":
            ident = c == "`" or (ansi and c == '"')
            esc = backslash and not ident
            j, closed = i + 1, False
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
                return "".join(out), hints, False, dash
            if ident and not keep_idents:
                out.append(" " * (j + 1 - i) if same_len else " ")
            elif same_len:
                out.append(f" {sql[i + 1:j]} " if ident else " " * (j + 1 - i))
            else:
                out.append(f" {sql[i + 1:j]} " if ident else " '' ")
            i = j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if sql.startswith("/*+", i):
                hints.append(sql[i + 3:n if j < 0 else j])
            end = n if j < 0 else j + 2
            out.append(" " * (end - i) if same_len else " ")
            i = end
        elif sources._is_mysql_comment(sql, i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            out.append(sql[i:j] if keep_comments else " " * ((j - i) if same_len else 1))
            i = j
        else:
            if dash < 0 and c == "-" and sources._dash_non_ascii(sql, i):
                dash = i
            out.append(c)
            i += 1
    return "".join(out), hints, True, dash


PIECES = ["'", '"', "`", "\\", "-", "--", "-- ", "--x", "#", "/", "/*", "*/", "/*+", "\n", " ", "a", "1", "　",
          "\xa0", "說", "''", "``", '""', "-é", "\t", "*"]


def test_scan_matches_char_by_char_reference():
    rng = random.Random(38)
    for _ in range(3_000):
        s = "".join(rng.choice(PIECES) for _ in range(rng.randint(0, 14)))
        for args in itertools.product((True, False), repeat=5):
            assert sources._mysql_scan(s, *args) == _ref_scan(s, *args), (s, args)


@pytest.mark.parametrize("sql", ["SELECT 'a\\'", "SELECT 'a\\", "SELECT `a", "SELECT 'it''s' x", "SELECT \"a\\\"\" b",
                                 "x --　y", "a /* b", "SELECT 1 # c\n'x'"])
def test_scan_edge_cases(sql):
    for args in itertools.product((True, False), repeat=5):
        assert sources._mysql_scan(sql, *args) == _ref_scan(sql, *args)


# ====================================================================== 3. GC 恢復原狀

@pytest.mark.parametrize("sql", ["SELECT a FROM t", "SELECT sleep(1)", "SELECT 'abc"])
def test_gc_state_restored(sql):
    assert gc.isenabled()
    _reason(sql)
    assert gc.isenabled()
    gc.disable()
    try:
        _reason(sql)
        assert not gc.isenabled()
    finally:
        gc.enable()


# ====================================================================== 4. 判定抽查

REJECT = [
    ("SELECT a FROM t; SELECT 1", "mysql", ""),
    ("SELECT sleep(1) FROM t", "mysql", ""),
    ("SELECT a FROM t INTO OUTFILE '/tmp/x'", "mysql", ""),
    ("SELECT * FROM mysql.user", "mysql", None),
    ("SELECT * FROM information_schema.processlıst", "mysql", ""),
    ("SELECT 1 --x\nFROM mysql.user", None, None),
    ("SELECT 1.FROM mysql.user", "mysql", ""),
    ("SELECT a FROM t WHERE x = 'a\\'' OR sleep(1) -- '", "mysql", None),
    ("SELECT a FROM t /*! , sleep(1) */", "mysql", ""),
    ("SELECT /*+ MAX_EXECUTION_TIME(1) */ a FROM t", "mysql", ""),
    ("SELECT a FROM t FOR UPDATE", "mysql", ""),
    ("SELECT * FROM t WITH (UPDLOCK)", "mssql", None),
    ("SELECT pg_read_file('/etc/passwd')", "postgresql", None),
    ("SELECT a\x00 FROM t", "postgresql", None),
    ("SELECT a FROM t --　\nWHERE 1", "mysql", ""),
    ("SELECT s.outfile FROM t s WHERE b = :p UNION SELECT sleep(1)", "mysql", ""),
    ("DELETE FROM t", "sqlite", None),
    ("SELECT " + "(" * 5000 + "1" + ")" * 5000, "mysql", ""),
    # T-082（D-154、D-160）：MySQL 的 --x 不是註解，是負號欄位串 1 - -x - -x …，超過巢狀上限（原在 ACCEPT）
    ("SELECT 1 " + "--x\n" * 24_000, "mysql", ""),
]
ACCEPT = [
    ("SELECT a, b FROM t WHERE c = 1 ORDER BY a", "mysql", ""),
    ("SELECT s.outfile FROM t s", "mysql", ""),
    ("SELECT sys.name FROM systems sys", "mysql", "ANSI_QUOTES"),
    ("SELECT `for update` FROM t", "mysql", ""),
    ("SELECT a FROM t -- 說明\nWHERE b = :p", "mysql", None),
    ("SELECT o.金額 FROM 銷售.訂單 o", "mysql", ""),
    ("SELECT a FROM t WHERE x = 'it''s'", None, None),
    ("SELECT * FROM information_schema.tables", "postgresql", None),
]


@pytest.mark.parametrize("sql,dialect,mode", REJECT)
def test_still_rejected(sql, dialect, mode):
    assert _reason(sql, dialect, mode)


@pytest.mark.parametrize("sql,dialect,mode", ACCEPT)
def test_still_accepted(sql, dialect, mode):
    assert _reason(sql, dialect, mode) == ""

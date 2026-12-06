"""T-035：T-034 驗收問題 T34V-1（讀法已知時系統表繞過，高）。
1. 讀法已知時 _split_risky 交給語法樹的命中，要語法樹裡真的有對應節點（_ast_unexplained）
2. mysql／mariadb／方言不明時，字串、識別字、註解外的「數字黏識別字字元」（1.FROM、1e1FROM）一律拒絕
3. T33V-2 修好的放行案例不退步。不碰 PG。
"""
import time

import pytest
import sqlglot

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

KNOWN = ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES", "STRICT_TRANS_TABLES"]
MYSQLISH = [("mysql", m) for m in KNOWN] + [("mariadb", ""), ("mysql", None), ("mysql", "ORACLE"), (None, None)]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _rejected(sql, dialect="mysql", mode=None) -> bool:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL:
        return True
    return False


def _reason(sql, dialect="mysql", mode=""):
    with pytest.raises(RejectedSQL) as e:
        guard(sql, dialect, mode)
    return str(e.value)


# ====================================================================== 繞過本身（T34V-1 與同類黏字）

BYPASS = [
    "SELECT u.authentication_string, 1.FROM t, mysql.user u",
    "SELECT u.authentication_string, 1e1FROM t, mysql.user u",
    "SELECT u.authentication_string, 1e+1FROM t, mysql.user u",
    "SELECT u.authentication_string, 1E-2FROM t, mysql.user u",
    "SELECT u.authentication_string, 1.5FROM t, mysql.user u",
    "SELECT u.authentication_string, 1.e5FROM t, mysql.user u",
    "SELECT u.authentication_string, .5FROM t, mysql.user u",
    "SELECT u.authentication_string, 9.from t, mysql.user u",
    "SELECT 2.FROM t, performance_schema.threads p",
    "SELECT 9.FROM t, sys.user_summary s",
    "SELECT a, 1.FROM t, `mysql`.`user` u",
    "SELECT a, 1.FROM t, information_schema.processlist p",
    "SELECT (SELECT 1 FROM z mysql), 1.FROM t, mysql.user u",
    "SELECT 1 UNION SELECT 1.FROM t, mysql.user u",
    "SELECT a FROM t WHERE a IN (SELECT 1.FROM t, mysql.user u)",
]


@pytest.mark.parametrize("dialect,mode", MYSQLISH)
@pytest.mark.parametrize("sql", BYPASS)
def test_numdot_bypass_rejected(sql, dialect, mode):
    assert _rejected(sql, dialect, mode)


@pytest.mark.parametrize("mode", KNOWN)
def test_numdot_reason_names_the_glue(mode):
    msg = _reason("SELECT u.authentication_string, 1.FROM t, mysql.user u", "mysql", mode)
    assert "1.FROM" in msg and "加空白" in msg


# ---- 條件一獨立成立：把黏字檢查關掉，語法樹對不上的系統 schema 命中仍然拒絕

@pytest.mark.parametrize("mode", KNOWN)
@pytest.mark.parametrize("sql", BYPASS)
def test_ast_must_explain_hits_without_glue_check(monkeypatch, mode, sql):
    monkeypatch.setattr(sources, "_num_glue", lambda *a: "")
    assert _rejected(sql, "mysql", mode)


@pytest.mark.parametrize("mode", KNOWN)
def test_ast_unexplained_message(monkeypatch, mode):
    monkeypatch.setattr(sources, "_num_glue", lambda *a: "")
    msg = _reason("SELECT u.authentication_string, 1.FROM t, mysql.user u", "mysql", mode)
    assert "語法樹裡沒有對應" in msg


def _unexplained(sql, word, start, n):
    root = sqlglot.parse_one(sql, read="mysql")
    toks = sqlglot.tokenize(sql, read="mysql")
    return sources._ast_unexplained(root, toks, [(word, list(range(start, start + n)))], lambda k: k)


def test_ast_unexplained_func_lock_file():
    sql = "SELECT a FROM t"
    # 危險函式：語法樹沒有同名 Func 就拒絕
    assert _unexplained(sql, "sleep", 7, 1) == "sleep"
    # 列鎖：沒有 Lock 節點、也不在加引號的識別字裡
    assert _unexplained(sql, "for update", 7, 1) == "for update"
    # 寫檔：沒有 INTO OUTFILE、位置也不是說得通的識別字（FROM 關鍵字）
    assert _unexplained(sql, "outfile", 9, 4) == "outfile"
    # 對得上的：同名函式、Lock、欄名
    assert _unexplained("SELECT sleep(1)", "sleep", 7, 5) == ""
    assert _unexplained("SELECT a FROM t FOR UPDATE", "for update", 16, 3) == ""
    assert _unexplained("SELECT s.outfile FROM t s", "outfile", 9, 7) == ""
    assert _unexplained("SELECT 1 AS `for update`", "for update", 13, 3) == ""


@pytest.mark.parametrize("sql", [
    "SELECT mysql.a FROM t",                               # 限定名指不到 FROM 來源
    "SELECT 1 FROM t GROUP BY mysql.a",
    "SELECT (SELECT 1 FROM z mysql) AS x, mysql.a FROM t",  # 別名只在子查詢裡，外層看不到
    "SELECT a FROM t WHERE b = :p AND mysql.c = 1",        # :param 之後的位置也對得上
    "SELECT mysql.user.authentication_string FROM t",       # 三段欄名
])
@pytest.mark.parametrize("mode", KNOWN)
def test_known_unresolved_qualifier_rejected(sql, mode):
    assert _rejected(sql, "mysql", mode)


@pytest.mark.parametrize("dialect,mode", MYSQLISH)
@pytest.mark.parametrize("sql", [
    "SELECT 1 FROM performance_schema.threads.p",
    "SELECT 1 FROM mysql.user.x",
    "SELECT 1 FROM information_schema.processlist.x",
])
def test_three_part_table_names_checked(sql, dialect, mode):
    assert _rejected(sql, dialect, mode)


# ====================================================================== 黏字檢查不誤擋

@pytest.mark.parametrize("dialect,mode", MYSQLISH)
@pytest.mark.parametrize("sql", [
    "SELECT '1.FROM' AS x FROM t",
    "SELECT a FROM t -- 1.FROM\nWHERE b = 1",
    "SELECT a FROM t /* 1e1FROM */ WHERE b = 1",
    "SELECT 1.5 AS ratio, a FROM t",
    "SELECT 1.5e3 AS x, 1e3 AS y, .5 AS z FROM t",
    "SELECT t1.x FROM t1",
    "SELECT a FROM t WHERE b = 1.5 ORDER BY 1",
    "SELECT SUM(x) / 1.0 FROM t",
    "SELECT 1e AS x FROM t",
])
def test_glue_check_no_false_block(sql, dialect, mode):
    assert not _rejected(sql, dialect, mode)


@pytest.mark.parametrize("mode", KNOWN)
def test_glue_inside_identifier_allowed(mode):
    assert not _rejected("SELECT `1.FROM` FROM t", "mysql", mode)


def test_glue_inside_ansi_identifier_allowed():
    assert not _rejected('SELECT "1.FROM" FROM t', "mysql", "ANSI_QUOTES")


@pytest.mark.parametrize("unit", ["1.", "1", "1e", ".1", "1.1e", "1e1", " 1.", "a1."])
def test_glue_regex_linear(unit):
    s = unit * (sources.MAX_SQL_CHARS // len(unit))
    t0 = time.perf_counter()
    sources._NUM_GLUE.search(s)
    sources._num_glue(s, True, False)
    assert time.perf_counter() - t0 < 1.0


# ====================================================================== T33V-2 不退步、合法查詢

@pytest.mark.parametrize("mode", KNOWN)
@pytest.mark.parametrize("sql", [
    "SELECT sys.name FROM systems sys",
    "SELECT s.outfile FROM t s",
    "SELECT a FROM t s WHERE s.processlist = 1",
    "SELECT 1 AS `for update`",
    "SELECT `mysql`.name FROM t `mysql`",
    "SELECT mysql.a FROM t AS mysql",
    "SELECT sys . name FROM systems AS sys",
    "SELECT sys.version_major()",
    "SELECT mysql.f(1)",
    "SELECT mysql.c FROM t JOIN u mysql ON t.id = mysql.id",
    "SELECT x FROM t WHERE y IN (SELECT mysql.c FROM u mysql)",
    "SELECT a FROM t mysql WHERE b = :p AND mysql.c = 1",
    "WITH c AS (SELECT a FROM t) SELECT mysql.a FROM c mysql",
    "SELECT x AS outfile, processlist FROM t",
])
def test_t33v2_still_allowed(mode, sql):
    assert not _rejected(sql, "mysql", mode)


@pytest.mark.parametrize("mode", KNOWN)
@pytest.mark.parametrize("sql", [
    "SELECT 1 FROM mysql.user", "SELECT 1 FROM `mysql`.`user`", "SELECT 1 FROM sys.x",
    "SELECT 1 FROM information_schema.processlist", "SELECT a FROM t FOR UPDATE",
    "SELECT a INTO OUTFILE '/tmp/x' FROM t", "SELECT `SLEEP`(5)", "SELECT SLEEP/*x*/(5)",
])
def test_known_still_blocked(mode, sql):
    assert _rejected(sql, "mysql", mode)

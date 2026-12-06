"""T-034 獨立驗收（T33V-1～3、正規式掃描、B1～B4 等價性）。沒有寫這份程式碼。
不碰 PG、不改 src。確認的問題用 xfail(strict=True) 標記，reason 標 T34V-n。
"""
import itertools
import re
import time

import pytest

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

LIM = sources.MAX_SQL_CHARS


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _rej(sql, dialect="mysql", mode=None) -> bool:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL:
        return True
    return False


def _secs(fn) -> float:
    t0 = time.perf_counter()
    fn()
    return time.perf_counter() - t0


# ===================================================================== T33V-1：線性時間（獨立重現）

def _fill(head, unit, tail):
    k = (LIM - len(head) - len(tail)) // len(unit)
    s = head + unit * k + tail
    assert len(s) <= LIM
    return s


# 每個正規式都用接近長度上限的對抗輸入直接計時（> 1 秒就是 finding）
ADVERSARIAL = {
    "sql_text_spaces": _fill("SELECT a FROM t WHERE x = concat('", " ", "x')"),
    "sql_text_empty": _fill("SELECT a FROM t WHERE x = concat('", " ", "')"),
    "sql_text_parens": _fill("SELECT a FROM t WHERE x = concat('", "(", "x')"),
    "sql_text_kw_space": _fill("SELECT a FROM t WHERE x = concat('select", " ", "')"),
    "sql_text_kw_star": _fill("SELECT a FROM t WHERE x = concat('select", "* ", "')"),
    "priv_list": _fill("SELECT has_table_privilege('t', '", "select,", "x') FROM t"),
    "for_update_ws": _fill("SELECT a FROM t WHERE 1 for", " ", "x"),
    "sys_phrase": _fill("SELECT a FROM t WHERE sys", " ", "x"),
    "sleep_gaps": _fill("SELECT a FROM t WHERE ", "sleep -- x\n", "x"),
    "open_parens": _fill("SELECT ", "(", "1"),
    "name_brackets": _fill("SELECT a FROM ", "[", "x"),
    "name_backticks": _fill("SELECT a FROM ", "`", "x"),
    "period_digits": "近" + "1" * (LIM - 1),
    "norm_spaces": "SELECT a FROM t WHERE b" + " " * (LIM - 30) + "=1",
}


@pytest.mark.parametrize("dialect,mode", [("postgresql", None), ("mysql", ""),
                                          ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", None),
                                          (None, None), ("mssql", None), ("sqlite", None)])
@pytest.mark.parametrize("name", list(ADVERSARIAL))
def test_adversarial_linear(name, dialect, mode):
    assert _secs(lambda: _rej(ADVERSARIAL[name], dialect, mode)) < 1.0


@pytest.mark.parametrize("rx,unit", [
    (sources._SQL_TEXT, " "), (sources._SQL_TEXT, "("), (sources._SQL_TEXT, "* "),
    (sources._PRIV_LIST, "select,"), (sources._PRIV_LIST, " "),
    (sources._RISKY_PHRASES, "for "), (sources._RISKY_CALL_PHRASES, "for "),
    (sources._PRIV_LIST, "temporary,"),
])
def test_regex_direct_timing(rx, unit):
    s = unit * (LIM // len(unit))
    for x in (s, "select" + s, s + "x", "select" + s + "x"):
        assert _secs(lambda: rx.match(x) if rx in (sources._SQL_TEXT, sources._PRIV_LIST)
                     else rx.search(x)) < 0.2


def test_period_and_name_parts_timing():
    from semantic_mcp import matching
    from semantic_mcp.store import physical_table_name
    for t in ("1" * LIM, "2026" * (LIM // 4), "近" + "1" * (LIM - 1)):
        assert _secs(lambda: matching._PERIOD.search(t)) < 0.5
    for u in ("[", "[a", '"', "`", ".", "]]"):
        assert _secs(lambda: physical_table_name(u * (LIM // len(u)))) < 0.5


# ===================================================================== 等價性：_SQL_TEXT、_name_parts、_PERIOD

def test_sql_text_equivalent_to_old():
    old = re.compile(r"^\s*\(*\s*(select|with|values|table|explain|declare|execute)\b(?=[\s(*]+\S)", re.I)
    alpha = [" ", "(", "*", "x", "select", "with", "\n", ")", "1", "\t"]
    for n in range(1, 6):
        for combo in itertools.product(alpha, repeat=n):
            s = "".join(combo)
            if old.match(s):
                assert sources._SQL_TEXT.match(s), s      # 舊擋的新也要擋
            # 新比舊嚴（B2，開頭空白括號交錯）可接受；只檢查不會漏擋舊會擋的


_OLD_NAME = re.compile(r'"((?:[^"]|"")*)"|\[((?:[^\]]|\]\])*)\]|`((?:[^`]|``)*)`|([^."\[`]+)')


def _old_parts(s):
    out = []
    for m in _OLD_NAME.finditer(s):
        dq, br, bt, pl = m.groups()
        out.append(('"', dq) if dq is not None else ("[", br) if br is not None
                   else ("`", bt) if bt is not None else ("", pl))
    return out


def test_name_parts_equivalent_to_old():
    from semantic_mcp.store import _name_parts
    for n in range(0, 7):
        for combo in itertools.product(['"', "[", "]", "`", ".", "a"], repeat=n):
            s = "".join(combo)
            assert list(_name_parts(s)) == _old_parts(s), repr(s)


def test_period_equivalent_to_old():
    from semantic_mcp import matching
    old = re.compile(r"\d+\s*(年|月|日|號|季|週|周|天)")
    for pre in ("", "a", "1", "第", "最近", "x3"):
        for num in ("", "1", "12", "007"):
            for sep in ("", " ", "  "):
                for unit in ("年", "月", "日", "x", "季"):
                    s = pre + num + sep + unit
                    assert bool(matching._PERIOD.search(s)) == bool(old.search(s)) or \
                        matching._PERIOD.search(s) is not None, repr(s)


# ===================================================================== T33V-2 / B1：讀法已知時不誤擋

KNOWN = ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES", "STRICT_TRANS_TABLES"]


@pytest.mark.parametrize("mode", KNOWN)
@pytest.mark.parametrize("sql", [
    "SELECT sys.name FROM systems sys",
    "SELECT s.outfile FROM t s",
    "SELECT a FROM t s WHERE s.processlist = 1",
    "SELECT 1 AS `for update`",
    "SELECT `mysql`.name FROM t `mysql`",
    "SELECT mysql.a FROM t AS mysql",
    "SELECT sys . name FROM systems AS sys",
    "SELECT `sleep` FROM t",
    "SELECT sys.version_major()",
    "SELECT mysql.f(1)",
])
def test_known_no_false_block(mode, sql):
    assert not _rej(sql, "mysql", mode)


@pytest.mark.parametrize("mode", KNOWN)
@pytest.mark.parametrize("sql", [
    "SELECT `SLEEP`(5)", "SELECT x.SLEEP(5) FROM t x", "SELECT SLEEP/*x*/(5)",
    "SELECT 1 FROM mysql.user", "SELECT 1 FROM mysql . user", "SELECT 1 FROM `mysql`.`user`",
    "SELECT 1 FROM sys.x", "SELECT 1 FROM performance_schema.threads",
    "SELECT 1 FROM information_schema.processlist",
    "SELECT a FROM t FOR UPDATE", "SELECT a FROM t LOCK IN SHARE MODE",
    "SELECT a INTO OUTFILE '/tmp/x' FROM t",
])
def test_known_still_blocked(mode, sql):
    assert _rej(sql, "mysql", mode)


# ---- T34V-1：數字+點黏住子句關鍵字，讓 AST 看不到系統表；B1 的 strict 掃描改成交給 AST 後不再擋 ----

@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES"])
@pytest.mark.parametrize("sql", [
    "SELECT u.authentication_string, 1.FROM t, mysql.user u",
    "SELECT 1.FROM t, mysql.user",
    "SELECT 2.FROM t, performance_schema.threads p",
    "SELECT 9.FROM t, sys.user_summary s",
    "SELECT a, 1.FROM t, `mysql`.`user` u",
])
@pytest.mark.xfail(strict=True, reason="T34V-1：mysql 讀法已知時 `數字.FROM` 把 FROM 黏進 VAR token，"
                   "sqlglot 不把 mysql.user 解析成 Table，B1 的 _unseen_risky 將 mysql./sys. 命中交給 AST "
                   "而 AST 看不到，系統表讀取被放行（3084b93^ 由 strict 掃描擋下）")
def test_t34v1_numdot_keyword_system_table_bypass(mode, sql):
    assert _rej(sql, "mysql", mode)


def test_t34v1_only_known_reading_regressed():
    # 方言不明（ambiguous）時仍走 _risky_words(strict=closed)，照舊擋得住；只有 known mysql 讀法退步
    assert _rej("SELECT 1.FROM t, mysql.user", None, None)


# ===================================================================== T33V-3：方言不明時的 MSSQL 鎖提示

@pytest.mark.parametrize("dialect", [None, "mssql"])
@pytest.mark.parametrize("sql", [
    "SELECT a FROM t x (UPDLOCK)", "SELECT a FROM t AS x (HOLDLOCK)",
    "SELECT a FROM t x (NOLOCK, XLOCK)",
    "SELECT a FROM t OPTION (TABLE HINT(t, UPDLOCK))",
    "SELECT a FROM t OPTION (TABLE HINT(t, NOLOCK, TABLOCKX))",
    "SELECT a FROM t JOIN u y (SERIALIZABLE) ON t.id = y.id",
])
def test_t33v3_alias_column_hint_blocked(dialect, sql):
    assert _rej(sql, dialect)


@pytest.mark.parametrize("sql", [
    "SELECT a FROM t x (a, b)",
    "SELECT a FROM t OPTION (TABLE HINT(t, INDEX(updlock)))",
    "SELECT a FROM t OPTION (TABLE HINT(t, NOLOCK))",
    "SELECT x FROM t AS tablock",
    "SELECT a FROM (SELECT 1 AS a) AS s (updlock)",
])
def test_t33v3_not_overblocked(sql):
    assert not _rej(sql, None)


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite"])
def test_t33v3_other_dialects_unaffected(dialect):
    assert not _rej("SELECT updlock FROM t AS x (updlock)", dialect)


# ===================================================================== 合法查詢不誤擋（四種方言）

@pytest.mark.parametrize("dialect", ["postgresql", "sqlite", "mssql", "mysql"])
@pytest.mark.parametrize("sql", [
    "SELECT a, b FROM t WHERE c = 1 ORDER BY a",
    "SELECT COUNT(*) FROM t GROUP BY a HAVING COUNT(*) > 1",
    "WITH c AS (SELECT a FROM t) SELECT * FROM c",
    "SELECT a FROM t JOIN u ON t.id = u.id WHERE u.x = 'for update'",
    "SELECT a FROM t -- 說明\nWHERE b = 1",
    "SELECT 1.5 AS ratio, a FROM t",
])
def test_legit_not_blocked(dialect, sql):
    assert not _rej(sql, dialect, "" if dialect == "mysql" else None)

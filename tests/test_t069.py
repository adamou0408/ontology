"""T-069：T-064 在真 MySQL 8／MariaDB 10.11 上找到的 T64-1～T64-6（guard 層，不需要伺服器）。
T64-1 長 DECIMAL 運算串讓 MariaDB 當掉 → MySQL 系方言限制運算式巢狀層數（整數與欄位的加減乘不限）
T64-2 系統 schema 的預存函式　T64-3 := 指定　T64-4 MariaDB 序列　T64-5 @@ 系統變數與設定檢視（D-133 assumed）
T64-6 ANSI_QUOTES＋反斜線跳脫時單引號字串的值
"""
import random

import pytest
import sqlglot

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

MARIA_DEFAULT = "STRICT_TRANS_TABLES,ERROR_FOR_DIVISION_BY_ZERO,NO_AUTO_CREATE_USER,NO_ENGINE_SUBSTITUTION"
MYSQLISH = [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"), ("mysql", "ANSI"),
            ("mysql", MARIA_DEFAULT), ("mysql", None), ("mariadb", ""), (None, None)]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _res(sql, dialect="mysql", mode=""):
    try:
        guard(sql, dialect, mode)
        return "PASS"
    except RejectedSQL as e:
        return str(e)


def _rejected_everywhere(sql):
    return {(d, m): _res(sql, d, m) for d, m in MYSQLISH if _res(sql, d, m) == "PASS"}


# ====================================================================== T64-1 長運算串

CRASHERS = ["SELECT " + "+".join(["1.5"] * 450), "SELECT " + "-".join(["1."] * 500), "SELECT " + "*".join([".5"] * 450),
            "SELECT " + "+".join(["1.0"] * 999), "SELECT " + "+".join(["CAST(id AS DECIMAL(10,2))"] * 450) + " FROM t",
            "SELECT localtimestamp" + " - - localtimestamp" * 450, "SELECT 0x1F" + " - 1.5 - 0x1F" * 250,
            "SELECT " + "+".join(["1"] * 449) + "+1.5",           # 小數在最外層
            "SELECT 1.5" + "+1" * 449,                            # 小數在最裡層
            "SELECT " + "/".join(["1"] * 450),                    # 整數除法的結果是 DECIMAL
            "SELECT ABS(" + "+".join(["x"] * 450) + ") FROM t",   # 長串外面再包函式
            "SELECT 1 FROM t WHERE a = " + "+".join(["1.5"] * 300),
            "SELECT " + "+".join(["1.5"] * 25_000)[:99_990]]       # 快速路徑（T-042）認得的長串


@pytest.mark.parametrize("sql", CRASHERS)
def test_t64_1_long_chain_rejected(sql):
    assert _rejected_everywhere(sql) == {}
    assert "運算式過長" in _res(sql, "mysql", "")


@pytest.mark.parametrize("sql", ["SELECT " + "+".join(["1"] * 450), "SELECT " + "*".join(["1"] * 450),
                                 "SELECT " + " - ".join(["x"] * 3_000) + " FROM t",
                                 "SELECT `localtime`" + " + `localtime`" * 450 + " FROM t",
                                 "SELECT 1 - -a" + " - - b" * 2_000 + " FROM t",
                                 "SELECT " + "+".join(["1.5"] * 150),     # 短的照常
                                 "SELECT " + "+".join(["(" + "+".join(["1.5"] * 100) + ")"] * 4),   # 括號分段
                                 "SELECT 1 FROM t WHERE " + " OR ".join(f"a = {i}.5" for i in range(400))])
def test_t64_1_legit_long_expressions_pass(sql):
    # 方言不明（sqlglot 通用方言）讀不懂反引號，本來就拒絕
    assert all(_res(sql, d, m) == "PASS" for d, m in MYSQLISH if d or "`" not in sql)


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite", "mssql"])
def test_t64_1_other_dialects_unchanged(dialect):
    assert _res("SELECT " + "+".join(["1.5"] * 450), dialect, None) == "PASS"


def test_t64_1_fast_path_falls_back_for_decimals(monkeypatch):
    """快速路徑不能放行含小數的長串；整數與欄位的長串照常走快速路徑（T-042 的計時不變）。"""
    calls = []
    plain = sqlglot.parse
    monkeypatch.setattr(sources.sqlglot, "parse", lambda *a, **k: calls.append(1) or plain(*a, **k))
    assert _res("SELECT 1 " + "--x\n" * 24_000, "mysql", "") == "PASS" and calls == []
    assert _res("SELECT 1" + " - 1" * 24_000, "mysql", None) == "PASS" and calls == []
    assert "運算式過長" in _res("SELECT 1.5" + " - 1" * 24_000, "mysql", "") and calls


# ====================================================================== T64-2 系統 schema 的函式

@pytest.mark.parametrize("sql", ["SELECT sys.ps_thread_trx_info(1)", "SELECT sys.version_major()",
                                 "SELECT `sys`.`format_statement`(a) FROM t", "SELECT mysql.f(1)",
                                 "SELECT performance_schema.f()", "SELECT information_schema.f(1)",
                                 "SELECT SYS.version_major()", "SELECT sys . version_major ( )",
                                 "SELECT 1 FROM t WHERE a = sys.format_bytes(1)", "SELECT db.sys.f(1)"])
def test_t64_2_system_schema_functions_rejected(sql):
    assert _rejected_everywhere(sql) == {}


@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES",
                                  "STRICT_TRANS_TABLES", "STRICT_TRANS_TABLES,ONLY_FULL_GROUP_BY", MARIA_DEFAULT, None])
@pytest.mark.parametrize("sql", ["SELECT sys.version_major()", "SELECT mysql.f(1)"])
def test_t64_2_d149_former_allowlist_rejected(sql, mode):
    """D-149：以前在 T-034／T-035 放行清單裡的這兩句，現在各模式都拒絕（mysql 與 mariadb）。"""
    assert "系統 schema 的函式" in _res(sql, "mysql", mode)
    assert "系統 schema 的函式" in _res(sql, "mariadb", mode)


@pytest.mark.parametrize("sql", ["SELECT a FROM t AS mysql WHERE mysql.a = 1", "SELECT 'sys.x()' AS s FROM t",
                                 "SELECT sys.a FROM t AS sys", "SELECT app.f(1)", "SELECT sysx.f(1)",
                                 "SELECT t.sys FROM t"])
def test_t64_2_legit_pass(sql):
    assert _res(sql, "mysql", "") == "PASS" and _res(sql, "mysql", MARIA_DEFAULT) == "PASS"


# ====================================================================== T64-3 := 指定

@pytest.mark.parametrize("sql", ["SELECT @leak := (SELECT MAX(a) FROM t) AS x", "SELECT @a:=1",
                                 "SELECT a FROM t WHERE (@n := @n + 1) > 0", "SELECT a, @x := a FROM t",
                                 "SELECT 1 FROM t ORDER BY @r := a"])
def test_t64_3_assignment_rejected(sql):
    assert _rejected_everywhere(sql) == {}


def test_t64_3_assignment_hidden_by_reading():
    """反斜線讀法下整段是字串；NO_BACKSLASH_ESCAPES 下 @x := 1 在字串外。讀法不明時要拒絕。"""
    sql = "SELECT 'a\\' , @x := 1 -- '"
    assert _res(sql, "mysql", "") == "PASS"
    assert _res(sql, "mysql", "NO_BACKSLASH_ESCAPES") != "PASS"
    assert _res(sql, "mysql", None) != "PASS"


def test_t64_3_user_variable_read_and_compare_pass():
    assert _res("SELECT a FROM t WHERE a = @x", "mysql", "") == "PASS"
    assert _res("SELECT ':=' AS s, a FROM t", "mysql", "") == "PASS"


# ====================================================================== T64-4 MariaDB 序列

@pytest.mark.parametrize("sql", ["SELECT NEXTVAL(s)", "SELECT SETVAL(s, 10)", "SELECT lastval(s)",
                                 "SELECT NEXT VALUE FOR s", "SELECT PREVIOUS VALUE FOR s", "SELECT s.nextval FROM dual",
                                 "SELECT a FROM t WHERE a > nextval(s)"])
def test_t64_4_sequences_rejected(sql):
    assert _rejected_everywhere(sql) == {}


# ====================================================================== T64-5 系統變數與設定檢視（D-133 assumed）

@pytest.mark.parametrize("sql", ["SELECT @@global.datadir, @@secure_file_priv", "SELECT @@datadir",
                                 "SELECT @@SESSION.sql_mode", "SELECT a FROM t WHERE @@version LIKE '10%'",
                                 "SELECT * FROM information_schema.GLOBAL_VARIABLES",
                                 "SELECT * FROM information_schema.session_variables",
                                 "SELECT * FROM INFORMATION_SCHEMA.GLOBAL_STATUS",
                                 "SELECT * FROM information_schema.session_status"])
def test_t64_5_server_settings_rejected(sql):
    assert _rejected_everywhere(sql) == {}


def test_t64_5_hidden_by_reading():
    sql = "SELECT 'a\\' , @@datadir -- '"
    assert _res(sql, "mysql", "") == "PASS"
    assert _res(sql, "mysql", "NO_BACKSLASH_ESCAPES") != "PASS" and _res(sql, "mysql", None) != "PASS"


def test_t64_5_legit_pass():
    for sql in ["SELECT 'a@@b' AS s FROM t", "SELECT table_name FROM information_schema.tables",
                "SELECT a FROM t WHERE a = @x"]:
        assert _res(sql, "mysql", "") == "PASS", sql


# ====================================================================== T64-6 ANSI_QUOTES＋反斜線跳脫的字串值

_ESC = {"0": "\0", "b": "\b", "n": "\n", "r": "\r", "t": "\t", "Z": "\x1a"}


def _server_value(s: str, backslash: bool):
    """MySQL 單引號字串（s 從 ' 開始）的值與收尾位置；沒收尾回 None。ANSI_QUOTES 不影響單引號字串。"""
    i, out = 1, []
    while i < len(s):
        c = s[i]
        if backslash and c == "\\" and i + 1 < len(s):
            d = s[i + 1]
            out.append(_ESC.get(d, "\\" + d if d in "%_" else d))
            i += 2
        elif c == "'" and s[i + 1:i + 2] == "'":
            out.append("'")
            i += 2
        elif c == "'":
            return "".join(out), i
        else:
            out.append(c)
            i += 1
    return None


@pytest.mark.parametrize("backslash,ansi", [(True, True), (False, True), (True, False), (False, False)])
def test_t64_6_string_values_match_server(backslash, ansi):
    dia = sources._reading_dialect(backslash, ansi)
    rng = random.Random(69)
    fixed = ["'\\\\a\"\\\"b'", "'a\"'", "'\"\\''", "'\"\"'", "'x\"\\\\'"]
    pieces = ["a", '"', "\\", "'", "''", "\\'", '\\"', "n", "\"'"]
    cases = fixed + ["'" + "".join(rng.choice(pieces) for _ in range(rng.randint(1, 8))) + "'" for _ in range(3_000)]
    checked = 0
    for s in cases:
        ref = _server_value(s, backslash)
        if ref is None or ref[1] != len(s) - 1:
            continue
        lits = list(sqlglot.parse_one(f"SELECT {s} AS q", read=dia).find_all(sqlglot.exp.Literal))
        assert [x.name for x in lits] == [ref[0]], s
        checked += 1
    assert checked > 500


@pytest.mark.parametrize("mode", ["ANSI_QUOTES", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES", "ANSI"])
def test_t64_6_ansi_ambiguous_strings_rejected(mode):
    """ANSI_QUOTES：'a"''b' 的值是 a"'b（舊讀法把 "' 當跳脫、字串在別處結束）。和舊讀法斷詞不同的一律拒絕（保守），
    舊讀法也一樣的（'a"'、'a""b'、"識別字"）照常。"""
    assert _res("SELECT 'a\"' , sleep(1) -- '", "mysql", mode) != "PASS"
    assert "ANSI_QUOTES" in _res("SELECT 'a\"''b' AS s FROM t", "mysql", mode)
    assert "ANSI_QUOTES" in _res("SELECT '\\\\a\"\\\"b' AS s FROM t", "mysql", mode) or "NO_BACKSLASH" in mode
    for sql in ["SELECT 'a\"' AS s FROM t", "SELECT 'a\"\"b' AS s FROM t", 'SELECT "a" FROM t',
                "SELECT 'x' AS \"y\" FROM t"]:
        assert _res(sql, "mysql", mode) == "PASS", sql

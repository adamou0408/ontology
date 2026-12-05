"""T-030 獨立驗收（verifier）：T29V-1（自由查詢用正規化 physical）、T29V-2（反引號與 [..] 是識別字）、
MySQL guard 加固（可執行註解、危險函式、INTO OUTFILE／DUMPFILE）、方言別名，以及繞過與誤擋。
確認未修的問題以 xfail(strict=True) 標記，reason 寫 finding id（T30V-n）。只用 SQLite／記憶體 fixture，不碰 PG、不連 MySQL。
"""
import sqlite3
import time

import pytest

from semantic_mcp.sources import RejectedSQL, clear_privilege_guards, guard
from semantic_mcp.store import canonical_dialect, mysql_exec_comment, norm_sql, sql_comments_ambiguous
from test_t030 import MSSQL, MYSQL, PG, SQLITE, UNKNOWN, _errors, _tools


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _rejected(sql: str, dialect) -> bool:
    try:
        guard(sql, dialect)
    except RejectedSQL:
        return True
    return False


# ====================================================================== T29V-1：更多寫法

@pytest.mark.parametrize("src,physical,sql", [
    (MSSQL, "srv.db.dbo.ch_dan", "SELECT ch_qty FROM srv.db.dbo.ch_dan"),
    (MSSQL, "[dbo].[ch dan]", "SELECT ch_qty FROM [dbo].[ch dan]"),
    (PG, 'erp."Ch_Dan"', 'SELECT ch_qty FROM erp."Ch_Dan"'),
    (PG, "ch_dan", "SELECT ch_qty FROM ONLY ch_dan"),
    (PG, "erp.ch_dan", "SELECT ch_qty FROM LATERAL (SELECT * FROM erp.ch_dan) z"),
    (PG, "erp.ch_dan", "WITH x AS (SELECT * FROM erp.ch_dan) SELECT ch_qty FROM x"),
    (MYSQL, "ch_dan", "SELECT ch_qty FROM erp . `ch_dan`"),
    (SQLITE, "main.ch_dan", "SELECT ch_qty FROM ch_dan"),
])
def test_t29v1_more_forms_warn(tmp_path, src, physical, sql):
    t = _tools(tmp_path, src, physical=physical)
    assert t.tables_in_sql(sql, "s.a") == ["s.ship"]
    assert t.rule_warnings(sql, "s.a")


@pytest.mark.xfail(strict=True, reason="T30V-1：同名 CTE 會把 CTE 內真正讀的（含 schema 前綴）表一起濾掉，自由查詢不警告、物件路徑要求")
@pytest.mark.parametrize("src,physical,sql", [
    (PG, "erp.ch_dan", "WITH ch_dan AS (SELECT * FROM erp.ch_dan) SELECT ch_qty FROM ch_dan"),
    (SQLITE, "ch_dan", "WITH ch_dan AS (SELECT * FROM main.ch_dan) SELECT ch_qty FROM ch_dan"),
])
def test_t30v1_same_name_cte_hides_qualified_table(tmp_path, src, physical, sql):
    assert _errors(tmp_path / "o", src, sql.replace("ch_qty", "ch_qty AS value", 1), physical=physical)  # 對照：物件路徑有擋
    t = _tools(tmp_path / "f", src, physical=physical)
    assert t.rule_warnings(sql, "s.a")


def test_t30v1_cte_really_reads_table():
    """SQLite 實跑：同名 CTE 的內文 main.ch_dan 讀的是真正的表（含要被規則排除的列）。"""
    con = sqlite3.connect(":memory:")
    con.executescript("CREATE TABLE ch_dan(ch_qty INT, ch_lx TEXT); INSERT INTO ch_dan VALUES (5, 'S'), (7, 'N');")
    rows = con.execute("WITH ch_dan AS (SELECT * FROM main.ch_dan) SELECT ch_qty FROM ch_dan ORDER BY 1").fetchall()
    assert rows == [(5,), (7,)]


@pytest.mark.xfail(strict=True, reason="T30V-3：_physical_name 用 split('.') 取最後一段，引號裡含點的表名比不到")
def test_t30v3_quoted_physical_with_dot(tmp_path):
    sql = 'SELECT ch_qty FROM "erp.ch_dan"'
    assert _errors(tmp_path / "o", PG, sql.replace("ch_qty", "ch_qty AS value"), physical='"erp.ch_dan"')
    assert _tools(tmp_path / "f", PG, physical='"erp.ch_dan"').rule_warnings(sql, "s.a")


# ====================================================================== T29V-2：識別字裡藏東西

@pytest.mark.parametrize("src,sql", [
    (MSSQL, "SELECT ch_qty FROM [x]]--] JOIN ch_dan ON 1=1"),          # ]] 跳脫後仍在識別字裡
    (SQLITE, "SELECT ch_qty FROM [x JOIN ch_dan ON 1=1"),              # 沒收尾的 [ → fail closed
    (MYSQL, "SELECT ch_qty FROM t AS `x\\` JOIN ch_dan ON 1=1 -- `"),   # 反引號裡的 \ 不跳脫
    (MYSQL, "SELECT ch_qty FROM ch_dan WHERE `ch_lx = 'N'` = 1"),
    (MSSQL, "SELECT ch_qty FROM ch_dan WHERE [ch_lx = 'N'] = 1"),
    (SQLITE, "SELECT ch_qty FROM ch_dan WHERE [ch_lx]] = 'N'] = 1"),
    (SQLITE, "SELECT ch_qty FROM ch_dan WHERE `ch_lx`` = 'N'` = 1"),
    (UNKNOWN, "SELECT ch_qty FROM ch_dan AS [ch_lx = 'N']"),
    (UNKNOWN, "SELECT ch_qty FROM ch_dan WHERE x[ch_lx = 'N']"),
    (PG, "SELECT ch_qty FROM ch_dan WHERE arr['ch_lx = ''N'''] IS NULL"),
])
def test_t29v2_ident_tricks_still_warn(tmp_path, src, sql):
    t = _tools(tmp_path / "f", src, physical="ch_dan")
    assert t.rule_warnings(sql, "s.a")
    assert _errors(tmp_path / "o", src, sql.replace("ch_qty", "ch_qty AS value", 1), physical="ch_dan")


@pytest.mark.parametrize("src,sql", [
    (MSSQL, "SELECT ch_qty FROM [ch_dan] WHERE 1=1 -- [ \n AND ch_lx = 'N'"),
    (UNKNOWN, "SELECT ch_qty FROM [ch_dan] WHERE [ch_lx] = 'N'"),
    (UNKNOWN, "SELECT ch_qty FROM \"ch_dan\" WHERE `ch_lx` = 'N'"),
    (PG, "SELECT ch_qty FROM ch_dan WHERE arr[1] = 2 AND ch_lx = 'N'"),
    (MYSQL, "SELECT ch_qty FROM `erp`.`ch_dan` AS `d` WHERE `d`.`ch_lx` = 'N'"),
])
def test_t29v2_legit_ident_no_false_warning(tmp_path, src, sql):
    assert _tools(tmp_path, src, physical="ch_dan").rule_warnings(sql, "s.a") == []


# ====================================================================== guard：可執行註解

@pytest.mark.parametrize("dialect", ["mysql", "MariaDB", "mysql+pymysql", None])
@pytest.mark.parametrize("sql", [
    "SELECT 1 /*!*/", "SELECT 1 /*!\n, SLEEP(1)*/", "SELECT 1 /* x */ /*!, SLEEP(1)*/", "SELECT 1 --/*!, SLEEP(1)*/",
    "SELECT 'a\\' /*!, SLEEP(1)*/ '", "SELECT \"a\\\" /*!, SLEEP(1)*/ \"", "SELECT _utf8'a\\'' /*!, SLEEP(1)*/",
    "SELECT x'41' /*!, SLEEP(1)*/", "SELECT 1 INTO /*!OUTFILE*/ '/tmp/x'", "SELECT [a /*!, SLEEP(1)*/]",
])
def test_exec_comment_variants_rejected(dialect, sql):
    assert _rejected(sql, dialect)


@pytest.mark.parametrize("sql", ["SELECT '/*!' AS a", "SELECT `a/*!` FROM t", "SELECT a FROM t -- /*! x */\n",
                                 "SELECT a FROM t # /*! x */\n", "SELECT a FROM t /* note: /*! */",
                                 "SELECT a FROM t WHERE c LIKE '%/*!%'"])
def test_exec_comment_text_not_false_block(sql):
    assert not mysql_exec_comment(sql) and not _rejected(sql, "mysql")


# ====================================================================== guard：危險函式與 INTO 檔案

@pytest.mark.parametrize("sql", [
    "SELECT sleep (1)", "SELECT SLEEP/**/(1)", "SELECT SLEEP#x\n(1)", "SELECT SLEEP-- x\n(1)", "SELECT SLEEP\t(1)",
    "SELECT `SLEEP`(1)", "SELECT mysql.sleep(1)", "SELECT `mysql`.`sleep`(1)", "SELECT {fn SLEEP(1)}",
    "SELECT 2 --1, SLEEP(5)", "SELECT * FROM t WHERE IF(1, SLEEP(1), 0)", "SELECT 1 FROM t UNION SELECT sleep(1)",
    "SELECT CONVERT(LOAD_FILE(0x2f6574632f706173737764) USING utf8)", "SELECT get_lock('a', 10)",
    "SELECT 1 INTO/**/OUTFILE '/tmp/x'", "SELECT 1 INTO # c\n OUTFILE '/tmp/x'", "SELECT 1 INTO `OUTFILE` '/tmp/x'",
    "SELECT 1 into\tdumpfile '/tmp/x'", "SELECT * FROM (SELECT 1 INTO OUTFILE '/tmp/x') t",
    "SELECT 1 INTO OUTFILE '/tmp/x' FROM t", "SELECT 2 --1 INTO OUTFILE '/tmp/f'", "TABLE t INTO OUTFILE '/tmp/x'",
])
@pytest.mark.parametrize("dialect", ["mysql", "mariadb"])
def test_dangerous_variants_rejected(dialect, sql):
    assert _rejected(sql, dialect)


@pytest.mark.parametrize("dialect,sql", [
    ("mysql", "SELECT sleep_time, benchmark_score FROM t"), ("mysql", "SELECT 'SLEEP(5)' AS a, 'INTO OUTFILE' AS b"),
    ("mysql", "SELECT t.sleep, t.outfile FROM t"), ("mysql", "SELECT `sleep` FROM t WHERE sleep > 1"),
    ("mysql", "SELECT * FROM `into` WHERE outfile = 1"), ("mysql", "SELECT JSON_EXTRACT(j, '$[0]') FROM t LIMIT 10, 20"),
    ("postgresql", "SELECT arr[1], j['k'] FROM t WHERE x ~ '/*!'"), ("postgresql", "SELECT $$/*!$$ AS a"),
    ("mssql", "SELECT TOP 10 [a b], [c]]d], [sleep] FROM [dbo].[t] WITH (NOLOCK)"),
    ("sqlite", "SELECT [a], `b`, \"c\" FROM t"), (None, "SELECT sleep_time FROM t WHERE note = 'SLEEP('"),
])
def test_legit_sql_not_blocked(dialect, sql):
    assert not _rejected(sql, dialect)


@pytest.mark.xfail(strict=True, reason="T30V-2：伺服器 sql_mode 含 NO_BACKSLASH_ESCAPES／ANSI_QUOTES 時字串邊界不同，"
                                       "guard 只用 sqlglot 的反斜線跳脫讀法檢查函式與 INTO，SLEEP／LOAD_FILE／OUTFILE 藏進「字串」")
@pytest.mark.parametrize("sql", [
    "SELECT 'a\\' , SLEEP(5) -- '",
    "SELECT 'a\\' INTO OUTFILE '/tmp/f' -- '",
    "SELECT 'a\\' , LOAD_FILE(0x2f) # '",
    "SELECT * FROM t WHERE a = 'x\\' OR SLEEP(5) -- '",
    "SELECT \"a\\\" , SLEEP(5) -- \"",
])
def test_t30v2_backslash_mode_hides_dangerous(sql):
    assert _rejected(sql, "mysql")


@pytest.mark.xfail(strict=True, reason="T30V-4：MariaDB 的 MASTER_GTID_WAIT（不給逾時會一直等）不在禁用清單")
@pytest.mark.parametrize("sql", ["SELECT MASTER_GTID_WAIT('0-1-100')", "SELECT master_gtid_wait('0-1-1', -1)"])
def test_t30v4_master_gtid_wait(sql):
    assert _rejected(sql, "mariadb")


@pytest.mark.xfail(strict=True, reason="T30V-5：INTO／OUTFILE 只比 token 文字，字串 'into' 後接別名 outfile 被誤擋")
def test_t30v5_string_into_alias_outfile_false_block():
    assert not _rejected("SELECT 'into' outfile FROM t", "mysql")


# ====================================================================== 方言別名

@pytest.mark.parametrize("raw,want", [("POSTGRES+psycopg2", "postgresql"), ("postgresql+psycopg", "postgresql"),
                                      (" TSQL ", "mssql"), ("mssql+pyodbc", "mssql"), ("MariaDB+PyMySQL", "mysql"),
                                      ("mysql+", "mysql"), ("+mysql", None), ("", None), (None, None)])
def test_alias_more(raw, want):
    assert canonical_dialect(raw) == want


def test_alias_postgres_rules_same_as_postgresql(tmp_path):
    sql = "SELECT ch_qty FROM ch_dan WHERE x = E'a\\'' AND ch_lx = 'N'"
    for i, d in enumerate(("postgres", "postgresql", "Postgres+psycopg")):
        assert _tools(tmp_path / str(i), {"dialect": d, "dev_url": "sqlite://"}, physical="ch_dan") \
            .rule_warnings(sql, "s.a") == []


# ====================================================================== 效能：10 萬字元

N = 100_000
ADVERSARIAL = ["[" * N, "[a]" * (N // 3), "]]" * (N // 2), "`" * N, "/*!" * (N // 3), "#" * N, "'\\" * (N // 2),
               "[`'\"/*!-- #\\" * (N // 12), "SELECT [" + "a" * N, "SELECT `" + "a" * N, "[x]]" * (N // 4)]


def _timed(fn, *a) -> float:
    t0 = time.perf_counter()
    try:
        fn(*a)
    except Exception:  # noqa: BLE001  只量時間（guard 拒絕也算完成）
        pass
    return time.perf_counter() - t0


@pytest.mark.parametrize("i", range(len(ADVERSARIAL)))
def test_performance_100k(tmp_path, i):
    """T-030 新增／改動的路徑（mysql_exec_comment、_scan 的 [..]／反引號、歧義判斷、guard 的斷詞與可執行註解檢查）每次 < 1 秒。
    PG 方言的 guard 不在這裡量：sqlglot 解析深層下標本身就要數秒（T-030 之前就是如此，見驗收報告）。"""
    s = ADVERSARIAL[i]
    assert _timed(mysql_exec_comment, s) < 1.0
    for d in (None, "mysql", "mssql", "sqlite", "postgresql"):
        assert _timed(sql_comments_ambiguous, s, d) < 1.0
        assert _timed(norm_sql, s, d) < 1.0
    for d in ("mysql", None, "mssql"):
        assert _timed(guard, s, d) < 1.0
    t = _tools(tmp_path, UNKNOWN, physical="ch_dan")
    assert _timed(t.rule_warnings, "SELECT ch_qty FROM ch_dan WHERE " + s, "s.a") < 1.0

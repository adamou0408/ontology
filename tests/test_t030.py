"""T-030：T29V-1（自由查詢比對表名用正規化後的 physical）、T29V-2（反引號與 [..] 是識別字）、
MySQL guard 加固（可執行註解一律拒絕、危險函式、INTO OUTFILE／DUMPFILE）、方言別名正規化。
只用 SQLite／記憶體 fixture，不碰 PG、不連 MySQL。"""
import pytest

from semantic_mcp import Store
from semantic_mcp.server import Tools
from semantic_mcp.sources import RejectedSQL, clear_privilege_guards, guard, parse_dialect
from semantic_mcp.store import canonical_dialect, mysql_exec_comment, norm_sql, sql_comments_ambiguous, strip_sql_comments
from test_store import write
from test_t022 import META, OK
from test_t023 import _rule_store


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _root(tmp_path, src: dict, sql: str | None = None, physical: str | None = None):
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", **src, **OK})
    if physical:
        write(r, "s/tables/ship.yaml", {"name": "出貨", "source": "a", "physical": physical, "grain": "一張", **OK})
    if sql is not None:
        write(r, "s/metrics/ship_qty.yaml", {"name": "出貨量", "source": "a", "uses": ["ship"], "sql": sql, **META})
    return r


def _tools(tmp_path, src: dict, physical: str | None = None) -> Tools:
    return Tools(Store(_root(tmp_path, src, physical=physical)), "s", today="2026-12-01")


def _errors(tmp_path, src: dict, sql: str, physical: str | None = None) -> list:
    return [e for e in Store(_root(tmp_path, src, sql, physical)).errors() if "ship_qty" in str(e)]


PG = {"dialect": "postgresql", "dev_url": "sqlite://"}
SQLITE = {"dialect": "sqlite", "dev_url": "sqlite://"}
MSSQL = {"dialect": "mssql", "dev_url": "sqlite://"}
MYSQL = {"dialect": "mysql", "dev_url": "sqlite://"}
UNKNOWN = {"dev_url": "sqlite://"}


# ====================================================================== T29V-1：自由查詢用正規化後的 physical

@pytest.mark.parametrize("src,physical,sql", [
    (PG, "erp.ch_dan", "SELECT ch_qty FROM erp.ch_dan"),
    (PG, '"erp"."ch_dan"', 'SELECT ch_qty FROM "erp"."ch_dan"'),
    (PG, "ERP.CH_DAN", "SELECT ch_qty FROM erp.ch_dan"),
    (MSSQL, "dbo.ch_dan", "SELECT ch_qty FROM dbo.ch_dan"),
    (MSSQL, "[dbo].[ch_dan]", "SELECT ch_qty FROM [dbo].[ch_dan]"),
    (MSSQL, "[ch_dan]", "SELECT ch_qty FROM ch_dan"),
    (MYSQL, "`erp`.`ch_dan`", "SELECT ch_qty FROM `erp`.`ch_dan`"),
    (SQLITE, "ch_dan", "SELECT ch_qty FROM main.ch_dan"),
])
def test_normalized_physical_free_query(tmp_path, src, physical, sql):
    t = _tools(tmp_path, src, physical=physical)
    assert t.tables_in_sql(sql, "s.a") == ["s.ship"]
    assert t.rule_warnings(sql, "s.a")
    assert t.rule_warnings(sql + " WHERE ch_lx = 'N'", "s.a") == []


def test_free_query_and_object_path_agree(tmp_path):
    """同一段 SQL：物件路徑要求條件 ⇔ 自由查詢會警告。"""
    sql = "SELECT ch_qty AS value FROM erp.ch_dan"
    assert _errors(tmp_path / "o", PG, sql, physical="erp.ch_dan")
    assert _tools(tmp_path / "f", PG, physical="erp.ch_dan").rule_warnings(sql, "s.a")


# ====================================================================== T29V-2：反引號與 [..] 是識別字

@pytest.mark.parametrize("src,sql", [
    (SQLITE, "SELECT ch_qty AS value FROM [a--] JOIN ch_dan c ON 1=1"),
    (MSSQL, "SELECT ch_qty AS value FROM [a/*] JOIN ch_dan c ON 1=1 -- */"),
    (SQLITE, "SELECT ch_qty AS value FROM `a--` JOIN ch_dan c ON 1=1"),
    (MYSQL, "SELECT ch_qty AS value FROM `a/*` JOIN ch_dan c ON 1=1"),
    (UNKNOWN, "SELECT ch_qty AS value FROM [a--] JOIN ch_dan c ON 1=1"),
])
def test_comment_marker_in_ident_does_not_hide_table(tmp_path, src, sql):
    assert _errors(tmp_path, src, sql)


@pytest.mark.parametrize("src", [SQLITE, MSSQL, MYSQL, UNKNOWN])
@pytest.mark.parametrize("alias", ["[ch_lx = 'N']", "`ch_lx = 'N'`", "[x] WHERE [ch_lx = 'N']"])
def test_condition_text_in_ident_is_not_a_condition(tmp_path, src, alias):
    sql = f"SELECT ch_qty FROM ch_dan AS {alias}"
    assert _tools(tmp_path, src).rule_warnings(sql, "s.a")


def test_bracket_ident_scan():
    assert strip_sql_comments("SELECT [a--b] FROM t -- c") == "SELECT [a--b] FROM t  "
    assert strip_sql_comments("SELECT `a/*` FROM t /* c */") == "SELECT `a/*` FROM t  "
    assert strip_sql_comments("SELECT [a]]--] FROM t") == "SELECT [a]]--] FROM t"          # ]] 是跳脫
    assert strip_sql_comments("SELECT a[1] FROM t -- c", "postgresql") == "SELECT a[1] FROM t  "


@pytest.mark.parametrize("sql", ["SELECT j['k'] FROM t WHERE b = 1", "SELECT x FROM [it's] WHERE b = 1",
                                 "SELECT x FROM [a--] WHERE b = 1", "SELECT x FROM [a$$] WHERE b = 1"])
def test_unknown_dialect_risky_bracket_is_ambiguous(sql):
    """方言不明時 [..] 可能是 PostgreSQL 的下標：裡面有引號、註解符號、$ 就判斷不了（fail closed）。"""
    assert sql_comments_ambiguous(sql, None)


@pytest.mark.parametrize("dialect", ["sqlite", "mssql"])
def test_explicit_bracket_dialect_quote_in_ident_not_ambiguous(dialect):
    assert not sql_comments_ambiguous("SELECT x FROM [it's] WHERE b = 1", dialect)


# ====================================================================== 合法 SQL 不新增誤擋（各方言）

LEGIT = [
    (PG, "SELECT ch_qty::int FROM erp.ch_dan c JOIN x ON x.arr[1] = c.id WHERE ch_lx = 'N' AND p = E'a\\'b' AND q = $$x$$"),
    (PG, "SELECT ch_qty FROM ch_dan WHERE ch_lx = 'N' AND j['k'] IS NOT NULL /* 註解 /* 巢狀 */ */"),
    (SQLITE, "SELECT [ch_qty], `ch_qty` FROM [ch_dan] WHERE [ch_lx] = 'N' AND p = 'C:\\' -- 註解"),
    (SQLITE, "SELECT ch_qty FROM \"ch_dan\" WHERE `ch_lx` = 'N' AND n = '--' AND m = '/*!'"),
    (MSSQL, "SELECT TOP 5 [ch_qty] AS [數量 (件)] FROM [dbo].[ch_dan] WITH (NOLOCK) WHERE [ch_lx] = 'N' AND p = N'C:\\'"),
    (MSSQL, "SELECT [Order Details].x, ch_qty FROM ch_dan JOIN [Order Details] ON 1=1 WHERE ch_lx = 'N' -- 註解"),
    (MYSQL, "SELECT `c`.ch_qty FROM `erp`.`ch_dan` AS `c` WHERE `c`.`ch_lx` = 'N' AND d >= '2026-01-01' LIMIT 10, 20"),
    (MYSQL, "SELECT ch_qty FROM ch_dan WHERE ch_lx = 'N' AND a - -1 > 0 AND n LIKE '/*!%' -- 期間"),
    (UNKNOWN, "SELECT [ch_qty] FROM [ch_dan] WHERE ch_lx = 'N' AND [日期] >= '2026-01-01'"),
    (UNKNOWN, "SELECT `ch_qty` FROM `ch_dan` WHERE ch_lx = 'N' -- 註解"),
]


@pytest.mark.parametrize("src,sql", LEGIT)
def test_legit_sql_no_new_false_block(tmp_path, src, sql):
    t = _tools(tmp_path, src)
    assert t.tables_in_sql(sql, "s.a") == ["s.ship"]
    assert t.rule_warnings(sql, "s.a") == []
    assert t.rule_warnings(sql.replace("ch_lx` = 'N'", "ch_lx` = 'S'").replace("ch_lx] = 'N'", "ch_lx] = 'S'")
                           .replace("ch_lx = 'N'", "ch_lx = 'S'"), "s.a")


@pytest.mark.parametrize("src,sql", LEGIT)
def test_legit_sql_object_path_ok(tmp_path, src, sql):
    sql = sql.replace("SELECT ", "SELECT 1 AS value, ", 1)
    assert _errors(tmp_path, src, sql) == []


@pytest.mark.parametrize("dialect,sql", [
    ("postgresql", "SELECT a[1], j['k'] FROM t /*! 在 PG 只是註解 */ WHERE b = 1"),
    ("sqlite", "SELECT [a], `b` FROM [t] WHERE c = '/*!' -- /*! 註解"),
    ("mssql", "SELECT TOP 5 [a] FROM [dbo].[t] WITH (NOLOCK) WHERE b = N'x'"),
    ("mssql", "SELECT a FROM t /*! 在 SQL Server 只是註解 */"),
    ("mysql", "SELECT `a` FROM `t` WHERE b = '/*!x*/' AND c = \"/*M!\" AND `/*!` = 1 -- /*! 註解"),
    ("mysql", "SELECT a FROM t WHERE b LIKE 'O\\'Brien%' AND c = 'x' # /*! 註解"),
    ("mysql", "SELECT CONCAT(a, b), IFNULL(c, 0), DATE_FORMAT(d, '%Y') FROM t LIMIT 10, 20"),
    ("mariadb", "SELECT a FROM t WHERE sleep_hours > 8 AND benchmark_score > 1"),
    (None, "SELECT a FROM t WHERE b = '/*!' AND c = 1"),
])
def test_guard_legit_sql_passes(dialect, sql):
    guard(sql, dialect)


# ====================================================================== guard：MySQL 加固

@pytest.mark.parametrize("dialect", ["mysql", "mariadb", "MariaDB", None])
@pytest.mark.parametrize("sql", ["SELECT 1 /*! INTO OUTFILE '/tmp/x' */",
                                 "SELECT a FROM t /*!50000 UNION SELECT authentication_string FROM mysql.user */",
                                 "SELECT a FROM t /*M!100100 WHERE SLEEP(5) */",
                                 "SELECT a FROM t WHERE b = 1 --/*! OR 1=1 */",
                                 "SELECT `x` FROM t WHERE b = 'p\\'' /*! OR 1=1 */"])
def test_guard_rejects_exec_comment(dialect, sql):
    with pytest.raises(RejectedSQL, match="可執行註解"):
        guard(sql, dialect)


def test_exec_comment_scanner():
    assert not mysql_exec_comment("SELECT '/*!' FROM t -- /*!")
    assert not mysql_exec_comment("SELECT `/*!` FROM t /* /*! */")
    assert mysql_exec_comment("SELECT a FROM t --/*! x */")
    assert mysql_exec_comment("SELECT 'a\\' /*! x */ '")         # 反斜線兩種解讀，任一種在字串外就算


@pytest.mark.parametrize("dialect", ["mysql", "mariadb", None, "sqlite", "postgresql", "mssql"])
@pytest.mark.parametrize("sql", ["SELECT SLEEP(5)", "SELECT a FROM t WHERE BENCHMARK(1000000, MD5('a')) = 0",
                                 "SELECT LOAD_FILE('/etc/passwd')", "SELECT GET_LOCK('x', 10)",
                                 "SELECT a FROM t WHERE release_all_locks() = 0", "SELECT MASTER_POS_WAIT('f', 4)",
                                 "SELECT sys_exec('id')"])
def test_guard_rejects_mysql_dangerous_functions(dialect, sql):
    with pytest.raises(RejectedSQL):
        guard(sql, dialect)


@pytest.mark.parametrize("sql", ["SELECT 1 INTO OUTFILE '/tmp/x'", "SELECT a FROM t INTO DUMPFILE '/tmp/x'",
                                 "SELECT a INTO OUTFILE '/tmp/x' FROM t", "SELECT 1 UNION SELECT 2 INTO OUTFILE '/x'",
                                 "SELECT 1 INTO @v"])
@pytest.mark.parametrize("dialect", ["mysql", "mariadb", None])
def test_guard_rejects_into_file(dialect, sql):
    with pytest.raises(RejectedSQL):
        guard(sql, dialect)


# ====================================================================== 方言別名

@pytest.mark.parametrize("raw,want", [("postgres", "postgresql"), (" Postgres ", "postgresql"), ("tsql", "mssql"),
                                      ("mysql+pymysql", "mysql"), ("MariaDB+mariadbconnector", "mysql"),
                                      ("postgresql+psycopg", "postgresql"), ("doris", "doris")])
def test_dialect_aliases(raw, want):
    assert canonical_dialect(raw) == want


def test_postgres_alias_uses_pg_rules(tmp_path):
    sql = "SELECT ch_qty FROM ch_dan WHERE ch_lx = 'N' AND p = E'x\\'y' /* a /* b */ */"
    assert not sql_comments_ambiguous(sql, canonical_dialect("postgres"))
    assert norm_sql("ch_lx = 'N'", "postgresql") in norm_sql(sql, "postgresql")
    assert parse_dialect("postgres") == "postgres" and parse_dialect("mysql+pymysql") == "mysql"
    t = _tools(tmp_path, {"dialect": "postgres", "dev_url": "sqlite://"})
    assert t.rule_warnings(sql, "s.a") == []
    assert t.rule_warnings(sql.replace("ch_lx = 'N'", "ch_lx = 'S'"), "s.a")

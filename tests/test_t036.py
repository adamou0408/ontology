"""T-036：T35V-1（方言不明時 `--x`）＋ information_schema 敏感表。

1. 方言不明時，字串／識別字／註解外的 -- 後面不是 ASCII 空白或控制字元就拒絕（與 MySQL 規則一致）
2. MySQL／MariaDB／方言不明時拒絕 information_schema 裡看得到別人 SQL、連線、鎖、帳號權限的表；
   PostgreSQL／SQL Server 的 information_schema.columns、tables 等不誤擋
"""
import pytest

from semantic_mcp.sources import RejectedSQL, guard

MYSQLISH = [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"), ("mysql", None),
            ("mysql", "ORACLE"), ("mariadb", ""), ("mariadb", None), (None, None)]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _rejected(sql, dialect, mode=None) -> bool:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL:
        return True
    return False


# ====================================================================== 1. 方言不明的 --

DASH_GLUED = [
    "SELECT 1 --x FROM mysql.user",
    "SELECT 1 --x\nFROM t",
    "SELECT 5--1 FROM t",
    "SELECT a FROM t WHERE b = 1 --1 OR 1 = 1",
    "SELECT 1 --'a' FROM mysql.user",
    'SELECT 1 --"a" FROM t',
    "SELECT 1 --`a` FROM t",
    "SELECT 1 ---x FROM mysql.user",
    "SELECT 1 --(SELECT 1) FROM t",
    "SELECT a FROM t -- ok\nWHERE b = 1 --x",
    "SELECT 1 --/* x */ FROM t",
]


@pytest.mark.parametrize("sql", DASH_GLUED)
def test_unknown_dialect_dash_glued_rejected(sql):
    with pytest.raises(RejectedSQL, match="--"):
        guard(sql, None, None)


def test_unknown_dialect_dash_message_names_line_and_char():
    with pytest.raises(RejectedSQL, match=r"第 2 行的 -- 後面直接接著 'x'"):
        guard("SELECT a\nFROM t --x", None, None)


DASH_OK = [
    "SELECT a FROM t -- 說明\nWHERE b = 1",
    "SELECT a FROM t -- x",
    "SELECT a FROM t --\tx",
    "SELECT a FROM t --\r\nWHERE b = 1",
    "SELECT a FROM t --",
    "SELECT a FROM t --\nWHERE b = 1",
    "SELECT a FROM t WHERE x = '--x'",
    'SELECT a FROM t WHERE x = "--x"',
    "SELECT `--x` FROM t",
    "SELECT a FROM t /* --x */",
    "SELECT a FROM t -- a --x",
    "SELECT - -1 FROM t",
    "SELECT 5 - -1 FROM t",
    "SELECT a FROM t WHERE b = :p -- c",
]


@pytest.mark.parametrize("sql", DASH_OK)
def test_unknown_dialect_dash_with_space_or_quoted_passes(sql):
    assert not _rejected(sql, None, None)


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite", "mssql"])
def test_known_non_mysql_dialect_dash_unchanged(dialect):
    # 方言已知不是 MySQL 系時，--x 就是註解，不擋
    assert not _rejected("SELECT a FROM t --x", dialect)
    assert not _rejected("SELECT 5--1 FROM t", dialect)


@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_mysqlish_dash_mysql_user_rejected(dialect, mode):
    assert _rejected("SELECT 1 --x FROM mysql.user", dialect, mode)


# ====================================================================== 2. information_schema 敏感表

SENSITIVE = ["PROCESSLIST", "INNODB_TRX", "INNODB_LOCKS", "INNODB_LOCK_WAITS", "METADATA_LOCK_INFO", "USER_PRIVILEGES",
             "SCHEMA_PRIVILEGES", "TABLE_PRIVILEGES", "COLUMN_PRIVILEGES", "USER_ATTRIBUTES", "USER_STATISTICS",
             "CLIENT_STATISTICS", "QUERY_CACHE_INFO"]
SPELLINGS = ["information_schema.{t}", "INFORMATION_SCHEMA.{t}", "`information_schema`.`{t}`",
             "information_schema . {t}", "information_schema/**/.{t}", "information_schema.{tl}"]


@pytest.mark.parametrize("table", SENSITIVE)
@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_info_schema_sensitive_rejected(table, dialect, mode):
    for sp in SPELLINGS:
        ref = sp.format(t=table, tl=table.lower())
        assert _rejected(f"SELECT * FROM {ref}", dialect, mode), (ref, dialect, mode)
        assert _rejected(f"SELECT a FROM t JOIN {ref} x ON t.id = x.id", dialect, mode), (ref, dialect, mode)
        assert _rejected(f"SELECT a FROM t WHERE a IN (SELECT 1 FROM {ref})", dialect, mode), (ref, dialect, mode)


@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_info_schema_trx_query_in_cte_and_union(dialect, mode):
    assert _rejected("WITH q AS (SELECT trx_query FROM information_schema.innodb_trx) SELECT * FROM q", dialect, mode)
    assert _rejected("SELECT a FROM t UNION SELECT trx_query FROM information_schema.innodb_trx", dialect, mode)


@pytest.mark.parametrize("mode", [None, "ORACLE"])
def test_info_schema_hidden_by_backslash_reading(mode):
    # 讀法不明：NO_BACKSLASH_ESCAPES 下字串在 \' 就結束，後面的 FROM 是程式碼
    sql = "SELECT a FROM t WHERE x = 'a\\' UNION SELECT trx_query FROM information_schema.innodb_trx -- '"
    assert _rejected(sql, "mysql", mode)


INFO_OK = ["columns", "tables", "schemata", "views", "key_column_usage", "table_constraints", "routines",
           "referential_constraints", "statistics"]


@pytest.mark.parametrize("table", INFO_OK)
@pytest.mark.parametrize("dialect,mode", MYSQLISH + [("postgresql", None), ("mssql", None), ("sqlite", None)])
def test_info_schema_ordinary_views_pass(table, dialect, mode):
    sql = f"SELECT table_name FROM information_schema.{table} WHERE table_schema = 'app'"
    assert not _rejected(sql, dialect, mode), (table, dialect, mode)


@pytest.mark.parametrize("table", ["table_privileges", "column_privileges", "schema_privileges"])
@pytest.mark.parametrize("dialect", ["postgresql", "mssql"])
def test_pg_mssql_privilege_views_not_blocked(table, dialect):
    # PostgreSQL／SQL Server 的同名檢視只列目前帳號看得到的物件，方言已知時不擋（B 決策）
    assert not _rejected(f"SELECT * FROM information_schema.{table}", dialect)


@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_same_names_outside_info_schema_pass(dialect, mode):
    # 一般表／欄位剛好叫 innodb_trx、user_privileges 不擋
    assert not _rejected("SELECT innodb_trx, trx_query FROM t", dialect, mode)
    assert not _rejected("SELECT a FROM app.user_privileges", dialect, mode)
    assert not _rejected("SELECT a FROM user_statistics u WHERE u.a = 1", dialect, mode)


def test_processlist_still_rejected_everywhere():
    for d in ("postgresql", "mssql", "sqlite", None, "mysql"):
        assert _rejected("SELECT * FROM information_schema.processlist", d)

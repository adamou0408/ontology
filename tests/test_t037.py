"""T-037：T36V-1（NUL）、T36V-2（系統 schema 名稱含非 ASCII／Unicode 大小寫折疊）、T36V-3（connection_control 表）。"""
import pytest

from semantic_mcp.sources import RejectedSQL, _mysql_fold, guard

MYSQLISH = [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"), ("mysql", None),
            ("mariadb", ""), ("mariadb", None), (None, None)]
OTHERS = [("postgresql", None), ("mssql", None), ("sqlite", None)]
ALL = MYSQLISH + OTHERS


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _rejected(sql, dialect, mode=None) -> bool:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL:
        return True
    return False


# ====================================================================== T36V-1 NUL

NUL_SQL = [
    "SELECT * FROM information_schema.innodb_trx\x00",
    "SELECT * FROM information_schema.processlist\x00",
    "SELECT * FROM t\x00",
    "SELECT a\x00 FROM t",
    "SELECT 1 FROM t WHERE a = 1 \x00",
    "\x00SELECT 1",
    "SELECT 1 /* \x00 */ FROM t",
    "SELECT 1 FROM t -- \x00\n",
]


@pytest.mark.parametrize("sql", NUL_SQL)
@pytest.mark.parametrize("dialect,mode", ALL)
def test_nul_rejected_all_dialects(sql, dialect, mode):
    assert _rejected(sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", ALL)
def test_nul_inside_string_also_rejected(dialect, mode):
    # B 決策：字串邊界依方言與 sql_mode 而不同，NUL 不分字串內外一律拒絕
    assert _rejected("SELECT 'a\x00b' FROM t", dialect, mode)


def test_nul_message_mentions_line():
    with pytest.raises(RejectedSQL, match="第 2 行含 NUL"):
        guard("SELECT 1\nFROM t\x00", "postgresql")


@pytest.mark.parametrize("dialect,mode", ALL)
def test_without_nul_still_passes(dialect, mode):
    assert not _rejected("SELECT a FROM t WHERE b = 1", dialect, mode)


# ====================================================================== T36V-2 非 ASCII／折疊

def test_fold():
    assert _mysql_fold("processlıst") == "processlist"
    assert _mysql_fold("İNNODB_TRX") == "innodb_trx"
    assert _mysql_fold("uſer_privileges") == "user_privileges"
    assert _mysql_fold("KILL") == "kill"
    assert _mysql_fold("訂單") == "訂單"


TRICKY = ["information_schema.processlıst", "information_schema.ınnodb_trx", "information_schema.İNNODB_TRX",
          "information_schema.uſer_privileges", "information_schema.innodb_locKs", "INFORMATION_SCHEMA.PROCESSLİST",
          "`information_schema`.`processlıst`", "information_schema.表", "mysql.uſer", "mysql.使用者",
          "performance_schema.threadſ", "sys.ſession", "`sys`.`程序`", "ınformation_schema.processlist",
          "ınformation_schema.ınnodb_trx", "information_schema.processlıst.x", "mysql.uſer.u"]


@pytest.mark.parametrize("ref", TRICKY)
@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_system_schema_non_ascii_rejected(ref, dialect, mode):
    sql = f"SELECT * FROM {ref}"
    assert _rejected(sql, dialect, mode), (sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_system_schema_non_ascii_column_rejected(dialect, mode):
    for sql in ("SELECT information_schema.processlist.ınfo FROM t",
                "SELECT mysql.user.名稱 FROM t",
                "SELECT x FROM t WHERE information_schema.tables.表名 = 1"):
        assert _rejected(sql, dialect, mode), (sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_other_forms_in_subquery_cte_union(dialect, mode):
    for sql in ("SELECT * FROM (SELECT * FROM information_schema.processlıst) d",
                "WITH c AS (SELECT * FROM information_schema.ınnodb_trx) SELECT * FROM c",
                "SELECT 1 UNION SELECT 1 FROM information_schema.uſer_privileges",
                "SELECT * FROM t WHERE EXISTS (SELECT 1 FROM information_schema.İNNODB_LOCKS)"):
        assert _rejected(sql, dialect, mode), (sql, dialect, mode)


CHINESE_OK = [
    "SELECT 訂單編號, 金額 FROM 訂單 WHERE 客戶 = '王小明'",
    "SELECT o.訂單編號, SUM(o.金額) AS 總額 FROM 銷售.訂單 o GROUP BY o.訂單編號",
    "SELECT `客戶`.`名稱` FROM `客戶` JOIN `訂單` ON `訂單`.`客戶編號` = `客戶`.`編號`",
    "SELECT 銷售.訂單.金額 FROM 銷售.訂單",
    "WITH 月報 AS (SELECT 月份, COUNT(*) AS 筆數 FROM 訂單 GROUP BY 月份) SELECT * FROM 月報",
    "SELECT s.名稱 FROM systems sys JOIN 站點 s ON s.id = sys.id WHERE sys.名稱 = 'x'",
    "SELECT mysql.名稱 FROM 帳號 mysql",
    "SELECT c.column_name FROM information_schema.columns c WHERE c.table_name = '訂單'",
    "SELECT 名稱 FROM 員工 WHERE 姓 = 'ı' OR 名 = 'ſ'",
    "SELECT ınfo, ſtate, Kelvin FROM 一般表",
    "SELECT * FROM app.processlıst_備份",
]


@pytest.mark.parametrize("sql", CHINESE_OK)
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", "ANSI_QUOTES"), ("mysql", None), ("mariadb", ""),
                                          ("postgresql", None), ("sqlite", None)])
def test_user_schema_non_ascii_names_pass(sql, dialect, mode):
    if "`" in sql and dialect in ("postgresql",):
        pytest.skip("PostgreSQL 沒有反引號識別字")
    assert not _rejected(sql, dialect, mode), (sql, dialect, mode)


@pytest.mark.parametrize("sql", ["SELECT 訂單編號 FROM 訂單", "SELECT o.名稱 FROM 銷售.訂單 o", "SELECT 名稱 FROM 客戶 -- 說明\n"])
def test_user_schema_non_ascii_unknown_dialect_pass(sql):
    assert not _rejected(sql, None, None)


@pytest.mark.parametrize("dialect", ["postgresql", "mssql", "sqlite"])
def test_non_mysql_dialects_not_folded(dialect):
    # 非 MySQL 系方言：系統 schema 非 ASCII 規則與折疊都不套用（PostgreSQL 的引號識別字大小寫與字元都精確比對）
    assert not _rejected('SELECT * FROM information_schema."表"' if dialect != "mssql"
                         else "SELECT * FROM information_schema.[表]", dialect)


# ====================================================================== T36V-3

@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_connection_control_failed_logins_rejected(dialect, mode):
    for sql in ("SELECT * FROM information_schema.connection_control_failed_login_attempts",
                "SELECT * FROM INFORMATION_SCHEMA.CONNECTION_CONTROL_FAILED_LOGIN_ATTEMPTS",
                "SELECT * FROM `information_schema`.`Connection_Control_Failed_Login_Attempts` x"):
        assert _rejected(sql, dialect, mode), (sql, dialect, mode)


@pytest.mark.parametrize("dialect", ["postgresql", "mssql"])
def test_connection_control_other_dialects_pass(dialect):
    assert not _rejected("SELECT * FROM information_schema.connection_control_failed_login_attempts", dialect)


# ====================================================================== 效能：非 ASCII 名稱很多時

NON_ASCII_BIG = [
    "SELECT " + "o.金額 + " * 11_000 + "1 FROM 銷售.訂單 o",
    "SELECT * FROM t WHERE a IN (" + "information_schema.名稱," * 3_000 + "1)",
    "SELECT 1 " + "- 欄\n" * 24_000,
]


@pytest.mark.parametrize("sql", NON_ASCII_BIG)
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), (None, None)])
def test_non_ascii_100k_under_two_seconds(sql, dialect, mode):
    import time
    t = time.perf_counter()
    _rejected(sql[:100_000], dialect, mode)
    assert time.perf_counter() - t < 2.0

"""T-036 獨立驗收：T35V-1（方言不明 `--x`）＋ MySQL information_schema 敏感表拒絕清單。

確認的問題用 xfail(strict=True) 標記，reason 寫 T36V-n。
"""
import time

import pytest

from semantic_mcp.sources import RejectedSQL, guard

MYSQLISH = [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"),
            ("mysql", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES"), ("mysql", None), ("mariadb", ""), ("mariadb", None),
            (None, None)]
OTHERS = [("postgresql", None), ("mssql", None), ("sqlite", None)]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _rejected(sql, dialect, mode=None) -> bool:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL:
        return True
    return False


# ====================================================================== 1. 方言不明的 --（T35V-1）

DASH_GLUED = [
    "SELECT 1 ---x FROM mysql.user",
    "SELECT 1 -- -x\n--y FROM mysql.user",
    "SELECT a--b FROM t",
    "SELECT 1 --; FROM t",
    "SELECT 1 --. FROM t",
    "SELECT 1 --# FROM t",
    "SELECT 1 --:p FROM t",
    "SELECT 1 --@a FROM t",
    "SELECT 1 --\\ FROM t",
    "SELECT 1 /* c */--x FROM mysql.user",
    "SELECT 'a'--x FROM mysql.user",
    "SELECT `a`--x FROM mysql.user",
    'SELECT "a"--x FROM mysql.user',
    "SELECT 1 FROM t WHERE a=1--1",
    "SELECT 1 --x",
    # NO_BACKSLASH_ESCAPES 讀法下字串在 \' 結束，後面的 --x 是程式碼
    "SELECT 'a\\'--x' FROM mysql.user",
]


@pytest.mark.parametrize("sql", DASH_GLUED)
def test_unknown_dialect_glued_dash_rejected(sql):
    assert _rejected(sql, None, None)


DASH_OK = [
    "SELECT 1 -- x", "SELECT 1 --\tx", "SELECT 1 --\rx\nFROM t", "SELECT 1 --\nFROM t", "SELECT 1 --",
    "SELECT 1 --\x0bx\nFROM t", "SELECT 1 --\x0cx\nFROM t", "SELECT 1 --\x01x\nFROM t", "SELECT 1 --\x7fx\nFROM t",
    "SELECT 1 -- -x", "SELECT 1 -- --x", "SELECT '--x' FROM t", "SELECT `--x` FROM t", 'SELECT "--x" FROM t',
    "SELECT 1 /* --x */ FROM t", "SELECT 1 /*--x*/ FROM t", "SELECT 1 -- a --x\nFROM t", "SELECT 'it''s --x' FROM t",
    "SELECT 1 ---\nFROM t", "SELECT 1 - -1 FROM t", "SELECT a - -b FROM t", "SELECT 1 FROM t WHERE a = '--'",
    "SELECT 1 FROM t -- 註解 --x", "SELECT 1 FROM t\n-- ---x\n",
]


@pytest.mark.parametrize("sql", DASH_OK)
def test_unknown_dialect_real_comments_and_quoted_pass(sql):
    assert not _rejected(sql, None, None)


@pytest.mark.parametrize("dialect,mode", OTHERS)
def test_known_dialect_dash_comment_unchanged(dialect, mode):
    for sql in ("SELECT 1 --x\n", "SELECT 5--1\n", "SELECT a FROM t ---x\n"):
        assert not _rejected(sql, dialect, mode), (sql, dialect)


# ====================================================================== 2. information_schema 敏感表

DENY = ["innodb_trx", "innodb_locks", "innodb_lock_waits", "metadata_lock_info", "user_privileges",
        "schema_privileges", "table_privileges", "column_privileges", "user_attributes", "user_statistics",
        "client_statistics", "query_cache_info"]
FORMS = [
    "SELECT * FROM {s}.{t}",
    "SELECT * FROM `{s}`.`{t}`",
    "SELECT * FROM `{S}`.{T}",
    "SELECT * FROM {s} /*x*/ . /*y*/ {t}",
    "SELECT * FROM {s}\n.\n{t}",
    "SELECT * FROM {s} -- c\n.{t}",
    "SELECT x.a FROM {S}.{T} AS x",
    "SELECT * FROM (SELECT * FROM {s}.{t}) d",
    "WITH c AS (SELECT * FROM {s}.{t}) SELECT * FROM c",
    "SELECT 1 UNION SELECT 1 FROM {s}.{t}",
    "SELECT (SELECT COUNT(*) FROM {s}.{t})",
    "SELECT * FROM t WHERE EXISTS (SELECT 1 FROM {s}.{t})",
    "SELECT * FROM t1 LEFT JOIN ({s}.{t}) ON 1 = 1",
    "SELECT {s}.{t}.a FROM {s}.{t}",
    "SELECT * FROM {s}.{t} WHERE 1 = 1 LIMIT 1",
]


@pytest.mark.parametrize("table", DENY)
@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_deny_table_all_forms(table, dialect, mode):
    for f in FORMS:
        sql = f.format(s="information_schema", t=table, S="INFORMATION_SCHEMA", T=table.upper())
        assert _rejected(sql, dialect, mode), (sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_mixed_case_and_mysql_comment_between_parts(dialect, mode):
    for sql in ("SELECT * FROM Information_Schema.Innodb_Trx", "SELECT * FROM information_schema#c\n.innodb_trx",
                "SELECT * FROM `information_schema`.`Innodb_Trx` t"):
        assert _rejected(sql, dialect, mode), (sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_other_session_views_blocked_by_schema_rules(dialect, mode):
    # 任務要求評估的其他洩漏途徑：已由 mysql／performance_schema／sys 整個 schema 拒絕或 processlist 規則擋下
    for ref in ("performance_schema.threads", "performance_schema.events_statements_current",
                "performance_schema.events_statements_history", "performance_schema.events_statements_history_long",
                "performance_schema.processlist", "performance_schema.global_variables", "sys.x$processlist",
                "sys.processlist", "sys.session", "sys.statement_analysis", "mysql.user", "mysql.global_priv",
                "information_schema.processlist"):
        assert _rejected(f"SELECT * FROM {ref}", dialect, mode), (ref, dialect, mode)


LEGIT = [
    "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'orders'",
    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'app'",
    "SELECT c.column_name FROM information_schema.columns c JOIN information_schema.tables t "
    "ON t.table_name = c.table_name",
    "SELECT COUNT(*) FROM orders WHERE created_at >= '2026-01-01'",
    "WITH innodb_trx AS (SELECT 1 AS a) SELECT a FROM innodb_trx",
    "SELECT t.user_privileges, t.table_privileges FROM app_perm t",
    "SELECT 'information_schema.innodb_trx' AS note FROM t",
]


@pytest.mark.parametrize("sql", LEGIT)
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", "ANSI_QUOTES"), ("mariadb", "")] + OTHERS)
def test_legit_not_blocked(sql, dialect, mode):
    assert not _rejected(sql, dialect, mode), (sql, dialect, mode)


@pytest.mark.parametrize("table", ["table_privileges", "column_privileges", "schema_privileges"])
@pytest.mark.parametrize("dialect", ["postgresql", "mssql"])
def test_pg_mssql_privilege_views_pass(table, dialect):
    assert not _rejected(f"SELECT grantee, privilege_type FROM information_schema.{table}", dialect)
    assert not _rejected(f"SELECT * FROM INFORMATION_SCHEMA.{table.upper()} WHERE 1 = 1", dialect)


def test_backticked_dotted_name_is_one_identifier():
    # `information_schema.innodb_trx` 在 MySQL 是目前資料庫裡名為那串字的表，不是系統表：放行正確
    assert not _rejected("SELECT * FROM `information_schema.innodb_trx`", "mysql", "")


# ====================================================================== 3. 效能

ADVERSARIAL = [
    "SELECT 1 " + "--x\n" * 25_000,
    "SELECT 1 " + "- -" * 33_000,
    "SELECT " + "'--x'," * 16_000 + "1",
    "SELECT * FROM t WHERE a IN (" + "information_schema.innodb_trx," * 3_000 + "1)",
    "SELECT " + "information_schema . " * 4_900 + "x",
    "SELECT 1 FROM t " + "-- \n" * 25_000,
]


@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), (None, None)])
@pytest.mark.parametrize("sql", ADVERSARIAL)
def test_100k_under_one_second(sql, dialect, mode):
    t = time.perf_counter()
    _rejected(sql[:100_000], dialect, mode)
    assert time.perf_counter() - t < 1.0


# ====================================================================== 4. 新發現

@pytest.mark.xfail(strict=True, reason="T36V-1：表名後緊接 NUL，sqlglot 把 \\x00 併進識別字（innodb_trx\\x00），"
                                       "方言不明與 sql_mode 不明時拒絕清單比對不到")
@pytest.mark.parametrize("dialect,mode", [("mysql", None), (None, None)])
def test_t36v1_nul_glued_table_name(dialect, mode):
    assert _rejected("SELECT * FROM information_schema.innodb_trx\x00", dialect, mode)


@pytest.mark.xfail(strict=True, reason="T36V-1：processlist 後緊接 NUL，各種讀法都放行（T-031 以來）")
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", "ANSI_QUOTES"), ("postgresql", None)])
def test_t36v1_nul_glued_processlist(dialect, mode):
    assert _rejected("SELECT * FROM information_schema.processlist\x00", dialect, mode)


@pytest.mark.xfail(strict=True, reason="T36V-2：MariaDB find_schema_table 用 utf8_general_ci 比表名，ı／ſ／İ 等同 I／S；"
                                       "guard 用 str.lower() 比對，processlıst 各讀法都放行")
@pytest.mark.parametrize("dialect,mode", [("mariadb", ""), ("mysql", ""), (None, None)])
def test_t36v2_unicode_fold_processlist(dialect, mode):
    assert _rejected("SELECT info FROM information_schema.processlıst", dialect, mode)


@pytest.mark.xfail(strict=True, reason="T36V-2：同上，讀法不明時 ınnodb_trx／uſer_privileges 放行")
@pytest.mark.parametrize("ref", ["information_schema.ınnodb_trx", "information_schema.İNNODB_TRX",
                                 "information_schema.uſer_privileges"])
@pytest.mark.parametrize("dialect,mode", [("mysql", None), (None, None)])
def test_t36v2_unicode_fold_deny_tables(ref, dialect, mode):
    assert _rejected(f"SELECT * FROM {ref}", dialect, mode)


@pytest.mark.xfail(strict=True, reason="T36V-3：CONNECTION_CONTROL_FAILED_LOGIN_ATTEMPTS 列出其他帳號的 user@host，"
                                       "與 USER／CLIENT_STATISTICS 同類，未列入拒絕清單")
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), (None, None)])
def test_t36v3_connection_control_failed_logins(dialect, mode):
    assert _rejected("SELECT * FROM information_schema.connection_control_failed_login_attempts", dialect, mode)

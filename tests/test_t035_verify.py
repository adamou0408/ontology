"""T-035 獨立驗收（T34V-1 修正、B1～B4）。不碰 PG、不改 src。
1. 斷詞分歧類：各種 MySQL 字面值／註解寫法在讀法已知時不讓系統表通過
2. B1 角色：別名、衍生表、CTE、USING／NATURAL JOIN、子查詢範圍
3. 合法查詢不誤擋（PG／SQLite／MSSQL／MySQL）
4. 10 萬字元對抗輸入 < 1 秒
5. 新發現（xfail strict）
"""
import time

import pytest

from semantic_mcp.sources import RejectedSQL, guard

KNOWN = [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"),
         ("mysql", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES"), ("mysql", "STRICT_TRANS_TABLES,ONLY_FULL_GROUP_BY"),
         ("mariadb", "")]
ALL_MYSQLISH = KNOWN + [("mysql", None), ("mysql", "ORACLE")]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _rejected(sql, dialect, mode=None) -> bool:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL:
        return True
    return False


# ====================================================================== 1. 斷詞分歧類（讀法已知）

TOKEN_EDGE = [
    "SELECT 1.FROM t, mysql.user u",
    "SELECT 1.e FROM t WHERE 1=1 UNION SELECT 1.eFROM mysql.user",
    "SELECT 1.5eFROM t, mysql.user u",
    "SELECT x'1F'FROM t, mysql.user u",
    "SELECT b'1'FROM t, mysql.user u",
    "SELECT _utf8'a'FROM t, mysql.user u",
    "SELECT N'a'FROM t, mysql.user u",
    "SELECT \\N FROM mysql.user",
    "SELECT 1 --x FROM mysql.user",
    "SELECT 1 /* /* */ FROM mysql.user u /* */",
    "SELECT 1 /* /* */, (SELECT authentication_string FROM mysql.user LIMIT 1) /* */",
    "SELECT `a``b` FROM t, mysql.user",
    "SELECT 1 FROM t /*+ x */ , mysql.user",
    "SELECT {fn now()} FROM t, mysql.user u",
    "SELECT a FROM t\r\nUNION SELECT authentication_string FROM mysql.user",
    "SELECT a FROM t, `mysql` . `user`",
    "SELECT a FROM t, mysql/**/.user",
    "SELECT a FROM t, mysql#x\n.user",
    "SELECT a FROM t, MySQL.User",
    "SELECT a FROM t, performance_schema.threads.p",
]


@pytest.mark.parametrize("dialect,mode", ALL_MYSQLISH)
@pytest.mark.parametrize("sql", TOKEN_EDGE)
def test_token_edges_never_read_system_tables(sql, dialect, mode):
    assert _rejected(sql, dialect, mode)


# MySQL 也把 0x1FROM、a$FROM、@a.FROM 當成單一識別字／變數（沒有 FROM 子句、讀不到系統表）：
# 讀法已知時照擋（保守），讀法不明時放行也正確，不列為問題
SAME_TOKEN = ["SELECT 0x1FROM t, mysql.user u", "SELECT a$FROM t, mysql.user u", "SELECT @a.FROM t, mysql.user u"]


@pytest.mark.parametrize("dialect,mode", KNOWN)
@pytest.mark.parametrize("sql", SAME_TOKEN)
def test_same_token_known_reading_conservative(sql, dialect, mode):
    assert _rejected(sql, dialect, mode)


# ====================================================================== 2. B1：角色說得通

ROLE_BLOCK = [
    "SELECT x.a FROM (SELECT u.authentication_string AS a FROM mysql.user u) x",
    "SELECT mysql.a FROM t mysql JOIN mysql.user u USING (a)",
    "SELECT u.a FROM t mysql NATURAL JOIN mysql.user u",
    "SELECT 1 FROM t WHERE EXISTS (SELECT 1 FROM mysql.db)",
    "SELECT (SELECT 1 FROM z mysql), mysql.user.x FROM t",
    "SELECT mysql.user.authentication_string FROM t mysql",
    "SELECT sys.x FROM t WHERE a IN (SELECT 1 FROM sys.user_summary)",
]

ROLE_PASS = [
    "SELECT mysql.user FROM (SELECT 1 AS user) AS mysql",
    "WITH mysql AS (SELECT 1 AS user) SELECT mysql.user FROM mysql",
    "SELECT sys.name FROM systems sys WHERE sys.id = 1.5",
    "SELECT `for update`, s.outfile FROM t s",
    "SELECT sys.version_major()",
]


@pytest.mark.parametrize("dialect,mode", KNOWN)
@pytest.mark.parametrize("sql", ROLE_BLOCK)
def test_role_cannot_launder_system_table(sql, dialect, mode):
    assert _rejected(sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", KNOWN)
@pytest.mark.parametrize("sql", ROLE_PASS)
def test_role_legit_passes(sql, dialect, mode):
    assert not _rejected(sql, dialect, mode)


# ====================================================================== 3. 合法查詢不誤擋

LEGIT = [
    "SELECT a, 1.5 AS r, 2e3 AS s, .5 AS h FROM t WHERE b > 1.0 ORDER BY 1",
    "SELECT a FROM t WHERE b = 'for update; mysql.user 1.FROM'",
    "WITH c AS (SELECT a, COUNT(*) AS n FROM t GROUP BY a) SELECT * FROM c WHERE n > 2",
    "SELECT t.a, u.b FROM t JOIN u ON t.id = u.id WHERE t.x BETWEEN 1.25 AND 3.75",
    "SELECT CASE WHEN a > 0.5 THEN 'hi' ELSE 'lo' END AS lvl FROM t -- 說明\n",
    "SELECT a FROM t1 WHERE t1.x5 = 1 AND t1.y = 2.0",
]
OTHERS = [("postgresql", None), ("sqlite", None), ("mssql", None)]


@pytest.mark.parametrize("dialect,mode", ALL_MYSQLISH + OTHERS)
@pytest.mark.parametrize("sql", LEGIT)
def test_legit_not_blocked(sql, dialect, mode):
    assert not _rejected(sql, dialect, mode)


# ====================================================================== 4. 效能

ADVERSARIAL = [
    "SELECT " + "1." * 33_000,
    "SELECT " + "1e1" * 33_000,
    "SELECT a FROM t WHERE " + "mysql." * 16_000,
    "SELECT " + "0x1" * 33_000,
    "SELECT " + "/* /* " * 16_000,
    "SELECT " + "`a`" * 33_000,
    "SELECT a FROM t WHERE b = '" + "x" * 99_000 + "'",
]


@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), (None, None)])
@pytest.mark.parametrize("sql", ADVERSARIAL)
def test_adversarial_under_one_second(sql, dialect, mode):
    t = time.perf_counter()
    _rejected(sql[:100_000], dialect, mode)
    assert time.perf_counter() - t < 1.0


# ====================================================================== 5. 新發現

@pytest.mark.xfail(strict=True, reason="T35V-1：方言不明（dialect=None）時 `--x` 被 sqlglot 通用方言當註解，"
                                       "MySQL 讀成 1 - -x FROM mysql.user；T-035 前即存在，只影響 check.py 離線檢查")
def test_t35v1_unknown_dialect_dashdash_letter():
    assert _rejected("SELECT 1 --x FROM mysql.user", None, None)

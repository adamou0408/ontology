"""T-039（T37V-1）：讀法不明（方言 mysql／mariadb／不明，sql_mode 讀不到或含不認得旗標）時，
每種字串讀法的掃描結果裡，系統 schema（information_schema、mysql、sys、performance_schema，先做 Unicode 折疊）
後面 . 接的名稱含非 ASCII 就拒絕。讀法已知時判定不變。
"""
import time

import pytest

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

UNKNOWN = [("mysql", None), ("mariadb", None), ("mysql", "ORACLE"), ("mariadb", "STRICT_TRANS_TABLES,ORACLE"),
           (None, None)]
KNOWN = [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"), ("mariadb", ""),
         ("mysql", "STRICT_TRANS_TABLES,ONLY_FULL_GROUP_BY")]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _reason(sql, dialect, mode) -> str:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL as e:
        return str(e)
    return ""


# ====================================================================== 1. 卡上的重現例

@pytest.mark.parametrize("sql,dialect,mode", [
    ("SELECT '\\' FROM information_schema.prócesslist -- '", "mysql", None),
    ("SELECT '\\' FROM information_schema.prócesslist -- '", "mariadb", None),
    ('SELECT "\\" FROM information_schema.prócesslist -- "', "mysql", "ORACLE"),
])
def test_repro_rejected(sql, dialect, mode):
    assert "非 ASCII" in _reason(sql, dialect, mode)


# ====================================================================== 2. 邊界：各種寫法都擋

HIDDEN = [   # 反斜線跳脫的讀法下是字串，NO_BACKSLASH_ESCAPES 的讀法下 FROM 子句是程式碼
    "SELECT '\\' FROM information_schema.prócesslist -- '",
    "SELECT '\\' FROM information_schema . prócesslist -- '",          # . 前後空白
    "SELECT '\\' FROM information_schema\n.\nprócesslist -- '",        # 換行
    "SELECT '\\' FROM information_schema.`prócesslist` -- '",          # 反引號名稱
    "SELECT '\\' FROM `information_schema`.`prócesslist` -- '",
    "SELECT '\\' FROM `information_schema` . `prócesslist` -- '",
    "SELECT '\\' FROM ınformation_schema.prócesslist -- '",            # schema 名稱折疊（ı → i）
    "SELECT '\\' FROM İNFORMATION_SCHEMA.PRÓCESSLIST -- '",            # İ → i、大寫
    "SELECT '\\' FROM INFORMATION_SCHEMA.innodb_trẋ -- '",
    "SELECT '\\' FROM information_schema.processlist  -- '",      # 名稱後面黏 U+00A0（MySQL 當名稱字元）
    "SELECT '\\' FROM information_schema. processlist -- '",
    "SELECT '\\' FROM information_schema.表 -- '",
    "SELECT '\\' FROM performance_schema.threadſ -- '",
    "SELECT '\\' FROM ſys.名稱 -- '",
    "SELECT '\\' FROM mysql.uſer -- '",
    "SELECT '\\' FROM mysql.sys.名稱 -- '",                             # 中間一段 sys 也再比一次
    "SELECT '\\' FROM information_schema.prócesslist /* '",            # /* 註解在 NBE 讀法下吃掉後面
]


@pytest.mark.parametrize("dialect,mode", UNKNOWN)
@pytest.mark.parametrize("sql", HIDDEN)
def test_hidden_non_ascii_after_system_schema_rejected(sql, dialect, mode):
    assert _reason(sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", [("mysql", None), ("mysql", "ORACLE")])
def test_ansi_quotes_reading_double_quoted_name(dialect, mode):
    # ANSI_QUOTES 讀法下雙引號是識別字：information_schema."prócesslist"
    sql = 'SELECT "\\" FROM information_schema."prócesslist" -- "'
    assert _reason(sql, dialect, mode)


# ====================================================================== 3. 讀法已知：判定不變（不擴大誤擋）

@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mariadb", ""), ("mysql", "ANSI_QUOTES")])
def test_known_reading_unchanged_string(dialect, mode):
    # 反斜線跳脫的讀法下整段是字串（伺服器照這個讀法），原本放行，現在也放行
    assert _reason("SELECT '\\' FROM information_schema.prócesslist -- '", dialect, mode) == ""


@pytest.mark.parametrize("dialect,mode", KNOWN + UNKNOWN)
@pytest.mark.parametrize("sql", [
    "SELECT * FROM information_schema.prócesslist",                 # T-037：語法樹看得到的照舊擋
    "SELECT * FROM ınformation_schema.processlist",
])
def test_visible_still_rejected(sql, dialect, mode):
    assert _reason(sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", KNOWN)
def test_known_reading_same_as_before(dialect, mode):
    # 讀法已知時新檢查完全不跑：判定和 _sys_schema_non_ascii 無關
    for sql in HIDDEN:
        before = bool(_reason(sql, dialect, mode))
        orig = sources._sys_schema_non_ascii
        try:
            sources._sys_schema_non_ascii = lambda code: "x"
            assert bool(_reason(sql, dialect, mode)) == before, sql
        finally:
            sources._sys_schema_non_ascii = orig


# ====================================================================== 4. 不誤擋：別名、一般名稱、字串與註解

@pytest.mark.parametrize("dialect,mode", UNKNOWN + KNOWN)
@pytest.mark.parametrize("sql", [
    "SELECT o.金額, '\\\\n' AS s FROM 銷售.訂單 o",                       # 一般中文名稱＋反斜線
    "SELECT '\\\\' AS x, 訂單.金額 FROM 訂單 WHERE 1 = 1 -- '",
    "SELECT '\\\\' AS x, mysqlx.名稱 FROM 訂單 mysqlx",                  # 前面黏著名稱字元：不是系統 schema
    "SELECT '\\\\' AS x, 表sys.名稱 FROM 訂單 表sys",
    "SELECT '\\\\' AS x, information_schemas.名稱 FROM 訂單 information_schemas",
    "SELECT '\\\\' AS x, t.名稱 FROM information_schema.tables t",       # 系統 schema 後面是 ASCII
    "SELECT '\\\\' AS x, 名稱 FROM 訂單 -- information_schema.表\n",      # 註解裡
    "SELECT 'a\\\\b' AS x, '王' AS y FROM information_schema.tables",   # 字串裡的中文
])
def test_not_overblocked(sql, dialect, mode):
    assert "非 ASCII" not in _reason(sql, dialect, mode)
    assert _reason(sql, dialect, mode) == ""


@pytest.mark.parametrize("dialect,mode", UNKNOWN)
@pytest.mark.parametrize("sql", [
    "SELECT sys.名稱 FROM 訂單 sys",                    # 沒有反斜線：語法樹看到的就是全部，別名 sys 照舊放行（T-037）
    "SELECT mysql.名稱 FROM 訂單 mysql",
    "SELECT 'information_schema.表' AS x FROM t",       # 沒有反斜線時字串邊界每種讀法都一樣
])
def test_alias_without_backslash_unaffected(sql, dialect, mode):
    assert _reason(sql, dialect, mode) == ""


def test_other_dialects_unaffected():
    sql = "SELECT '\\' FROM information_schema.prócesslist -- '"
    for d in ("postgresql", "sqlite", "mssql"):
        assert "sql_mode 不明" not in _reason(sql, d, None)


# ====================================================================== 5. 單元：_sys_schema_non_ascii

@pytest.mark.parametrize("code,hit", [
    ("FROM information_schema.prócesslist", "information_schema.prócesslist"),
    ("FROM INFORMATION_SCHEMA . PRÓCESSLIST", "INFORMATION_SCHEMA.PRÓCESSLIST"),
    ("FROM ınformatıon_schema.xé", "ınformatıon_schema.xé"),
    ("FROM ſyſ.名稱", "ſyſ.名稱"),
    ("FROM mysql.sys.名稱", "sys.名稱"),
    ("FROM Kysql.x", ""),                        # K 折成 k：kysql 不是系統 schema
    ("FROM information_schema.processlist", ""),
    ("FROM xmysql.名稱", ""),
    ("FROM 中mysql.名稱", ""),
    ("FROM mysql_x.名稱", ""),
    ("FROM mysql", ""),
    ("FROM mysql.", ""),
])
def test_unit(code, hit):
    assert sources._sys_schema_non_ascii(code) == hit


# ====================================================================== 6. 效能：讀法不明、反斜線＋大量非 ASCII

BIG = [
    "SELECT '\\\\' AS x, " + "o.金額 + " * 11_000 + "1 FROM 銷售.訂單 o",
    "SELECT '\\\\' AS x FROM t WHERE a IN (" + "information_schema . 名稱," * 3_000 + "1)",
    "SELECT '\\\\' AS x, " + "ſys.ſ + " * 12_000 + "1",
]


@pytest.mark.parametrize("dialect,mode", [("mysql", None), ("mariadb", "ORACLE"), (None, None)])
@pytest.mark.parametrize("sql", BIG)
def test_100k_unknown_reading_fast(sql, dialect, mode):
    t = time.perf_counter()
    _reason(sql[:100_000], dialect, mode)
    assert time.perf_counter() - t < 2.0


# ====================================================================== 7. 單一引號識別字含點：一般表，不算系統 schema

@pytest.mark.parametrize("dialect,mode", UNKNOWN)
def test_single_quoted_identifier_with_dot_not_system_schema(dialect, mode):
    # `information_schema.名稱` 在 MySQL 是目前資料庫裡名為那串字的表（T-036 同理）；方言不明時通用方言不認反引號，本來就拒絕
    if dialect is not None:
        assert _reason("SELECT `information_schema.名稱` FROM t WHERE a = '\\\\' AND b = '王'", dialect, mode) == ""
    # 分成兩個引號識別字就是系統 schema
    assert _reason("SELECT '\\' FROM `information_schema`.`名稱` -- '", dialect, mode)


@pytest.mark.parametrize("body,hit", [
    ("SELECT `information_schema.名稱` FROM t", ""),
    ("SELECT `a``information_schema.名稱` FROM t", ""),
    ("SELECT `information_schema`.`名稱` FROM t", "information_schema.名稱"),
    ("SELECT `information_schema`.名稱 FROM t", "information_schema.名稱"),
])
def test_unit_with_identifier_spans(body, hit):
    code = sources._mysql_scan(body, True, False, keep_comments=False, same_len=True)[0]
    bare = sources._mysql_scan(body, True, False, keep_comments=False, same_len=True, keep_idents=False)[0]
    assert sources._sys_schema_non_ascii(code, body, bare) == hit

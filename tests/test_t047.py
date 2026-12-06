"""T-047：T-039／T-041 驗收問題修正。

1. T39V-1：讀法不明時也檢查「反斜線不跳脫＋ANSI_QUOTES」讀法（_ALL_READINGS 加 (False, True)）
2. T39V-2：系統 schema 後接非 ASCII 名稱的檢查只在字串都有收尾的讀法執行（和 _risky_words(strict=closed) 一致）
3. T41V-2：斷詞／解析失敗時清掉例外 traceback 裡已結束 frame 的區域變數，GC 關著時也不留下方言物件與 token
4. 多一種讀法後的 100k 計時（同時有反斜線、雙引號、非 ASCII，讀法不明）
"""
import gc
import statistics
import time

import pytest
import sqlglot
from sqlglot.tokens import Token

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

UNKNOWN = [("mysql", None), ("mariadb", None), ("mysql", "ORACLE"), ("mariadb", "ORACLE,NO_BACKSLASH_ESCAPES"),
           ("mysql", "MSSQL"), ("mariadb", "DB2,NO_BACKSLASH_ESCAPES"), (None, None)]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)
    yield
    gc.enable()


def _reason(sql, dialect=None, mode=None) -> str:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL as e:
        return str(e)
    return ""


# ====================================================================== 1. T39V-1

def test_all_readings_has_nbe_ansi():
    assert set(sources._ALL_READINGS) == {(True, False), (False, False), (True, True), (False, True)}


@pytest.mark.parametrize("dialect,mode", UNKNOWN)
@pytest.mark.parametrize("sql", [
    "SELECT '\\' FROM \"mysql\".\"user\" -- '",
    "SELECT '\\' FROM \"MySQL\" . \"user\" -- '",
    "SELECT '\\' FROM information_schema.\"processlist\" -- '",
    "SELECT '\\' FROM \"performance_schema\".\"threads\" -- '",
    "SELECT '\\', \"sleep\"(5) FROM t -- '",
    "SELECT '\\' FROM \"mysql\".\"uſer\" -- '",
    "SELECT '\\' FROM \"information_schema\".\"prócesslist\" -- '",
    "SELECT a FROM t WHERE b = '\\' OR c IN (SELECT 1 FROM \"mysql\".\"user\") -- '",
])
def test_t39v1_nbe_ansi_reading_rejected(sql, dialect, mode):
    assert _reason(sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", UNKNOWN[:3])
@pytest.mark.parametrize("sql", [
    "SELECT \"名稱\" FROM 客戶 WHERE 代碼 LIKE 'A\\_%'",
    "SELECT \"amount\" FROM orders WHERE note = 'C:\\\\temp\\\\'",
    "SELECT o.\"金額\" FROM 訂單 o WHERE o.備註 = 'x\\\\'",
])
def test_t39v1_reasonable_dquote_backslash_still_accepted(sql, dialect, mode):
    assert _reason(sql, dialect, mode) == ""


# ====================================================================== 2. T39V-2

@pytest.mark.parametrize("dialect,mode", UNKNOWN[:4])
@pytest.mark.parametrize("sql", [
    "SELECT 'it\\'s', 'sys.設定' FROM t",
    "SELECT 名稱 FROM t WHERE note = 'a\\'b' AND d = '見 information_schema.資料表'",
    "SELECT 'O\\'Neil', 'mysql.使用者' FROM 客戶",
])
def test_t39v2_unclosed_reading_not_checked(sql, dialect, mode):
    assert _reason(sql, dialect, mode) == ""


@pytest.mark.parametrize("dialect,mode", UNKNOWN[:4])
@pytest.mark.parametrize("sql", [
    "SELECT '\\' FROM information_schema.prócesslist -- '",      # T-039 重現例：收尾的讀法命中，照擋
    "SELECT '\\' FROM myſql.user -- '",
    "SELECT 'it\\'s', 'x' FROM t WHERE 1 = 1 -- ' FROM information_schema.prócesslist",
])
def test_t39v2_closed_reading_still_rejected(sql, dialect, mode):
    assert _reason(sql, dialect, mode)


def test_t39v2_unclosed_reading_still_blocks_calls():
    # 沒收尾的讀法仍擋明顯會執行的寫法（T-032 T31V-4 不變）
    assert _reason("SELECT 'it\\'s', sleep(5), 'x' FROM t", "mysql", None)


# ====================================================================== 3. T41V-2

def _count(kind) -> int:
    return sum(1 for o in gc.get_objects() if isinstance(o, kind))


def test_t41v2_failure_paths_freed_by_refcount():
    fails = ["SELECT " + "a, " * 3000 + " FROM", "SELECT 1 FROM", "SELECT (", "SELECT `x a", "SELECT 'x",
             "SELECT " + "(" * 3000 + "1" + ")" * 3000]
    gc.collect()
    base_d, base_t = _count(sqlglot.Dialect), _count(Token)
    gc.disable()
    try:
        for _ in range(3):
            for sql in fails:
                for d, m in (("mysql", ""), ("mysql", None), (None, None), ("postgresql", None)):
                    assert _reason(sql, d, m)
        assert _count(sqlglot.Dialect) - base_d == 0
        assert _count(Token) - base_t < 50
    finally:
        gc.enable()


def test_t41v2_message_and_cause_kept():
    with pytest.raises(RejectedSQL) as ei:
        guard("SELECT 1 FROM", "mysql", "")
    assert str(ei.value).startswith("無法解析，拒絕執行：")
    assert isinstance(ei.value.__cause__, sqlglot.errors.ParseError)   # 例外鏈照舊，只清 frame 的區域變數


# ====================================================================== 4. 多一種讀法後的計時

SQL_BOTH = ("SELECT o.\"金額\", o.名稱 FROM 訂單 o WHERE o.備註 = 'a\\\\b' AND o.代碼 = \"x\" "
            + "AND o.金額 > 1 " * 7000)[:99_000]


@pytest.mark.parametrize("dialect,mode", [("mysql", None), ("mariadb", "ORACLE"), (None, None)])
def test_100k_four_readings_under_one_second(dialect, mode):
    assert "\\" in SQL_BOTH and '"' in SQL_BOTH and not SQL_BOTH.isascii()
    ts = []
    for _ in range(3):
        t = time.perf_counter()
        _reason(SQL_BOTH, dialect, mode)
        ts.append(time.perf_counter() - t)
    assert statistics.median(ts) < 1.0, ts

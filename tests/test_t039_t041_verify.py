"""T-039（讀法不明時系統 schema 後接非 ASCII 名稱）與 T-041（guard 不再暫停 GC、dia.tokenize 改弱參照）獨立驗收。
報告：eval/runs/2026-12-06-t039-t041-verify.md。差分：eval/tools/guard_differential_t039v.py。

1. T-039 重現例與繞過寫法（註解夾在 schema 與點之間、換行、反引號、折疊字元、組合字元、U+00A0／U+3000）都擋
2. T39V-1（xfail strict）：讀法不明時沒有檢查「NO_BACKSLASH_ESCAPES＋ANSI_QUOTES」這種讀法，
   雙引號識別字的系統表（ASCII，例如 "mysql"."user"）整段放行
3. T39V-2（xfail strict）：字串沒收尾的讀法（伺服器會語法錯誤）也套用新檢查，字串內容裡的 sys.設定 被誤擋
4. T-041：GC 壓力下（另一執行緒不停 gc.collect、門檻調低）多執行緒結果與單執行緒相同，弱參照沒有在解析途中失效
5. T-041：GC 關著時方言物件不殘留；test_t038_verify 被改的斷言原本就吞例外（記錄並補一個不吞的版本）
"""
import gc
import threading
import time

import pytest
import sqlglot

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

UNKNOWN = [("mysql", None), ("mariadb", None), ("mysql", "ORACLE"), ("mariadb", "ORACLE"), (None, None)]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)
    yield
    gc.enable()


def _reason(sql, dialect, mode) -> str:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL as e:
        return str(e)
    return ""


# ====================================================================== 1. T-039 重現與繞過

BYPASS = [
    "SELECT '\\' FROM information_schema.prócesslist -- '",
    "SELECT '\\' FROM information_schema/*x*/./*y*/prócesslist -- '",
    "SELECT '\\' FROM information_schema#c\n.prócesslist -- '",
    "SELECT '\\' FROM information_schema -- c\n . prócesslist -- '",
    "SELECT '\\' FROM `information_schema`/**/.`prócesslist` -- '",
    "SELECT '\\' FROM information_schema.pro\u0301cesslist -- '",          # 組合字元
    "SELECT '\\' FROM information_schema.processlist\u200b -- '",          # 零寬字元黏在名稱後
    "SELECT '\\' FROM information_schema.\u200bprocesslist -- '",
    "SELECT '\\' FROM information_schema.proc\u00adesslist -- '",          # 軟連字號
    "SELECT '\\' FROM information_schema.ｐｒｏｃｅｓｓｌｉｓｔ -- '",           # 全形（NFKC 後是 processlist）
    "SELECT '\\' FROM information_schema.\u3000processlist -- '",
    "SELECT '\\' FROM information_schema\u00a0.processlist -- '",
    "SELECT '\\' FROM information_schema.ProcessLİst -- '",
    "SELECT '\\' FROM ınformation_schema.prócesslist -- '",
    "SELECT '\\' FROM performance_schema.thréads -- '",
    "SELECT '\\' FROM (information_schema.prócesslist) -- '",
    'SELECT "\\" FROM information_schema.prócesslist -- "',
]


@pytest.mark.parametrize("dialect,mode", UNKNOWN)
@pytest.mark.parametrize("sql", BYPASS)
def test_t039_bypass_variants_rejected(sql, dialect, mode):
    assert _reason(sql, dialect, mode)


@pytest.mark.parametrize("sql", [
    "SELECT 名稱 FROM 客戶 WHERE 代碼 LIKE 'A\\_%'",
    "SELECT 名稱 FROM t WHERE note = '路徑 C:\\\\a' AND d = '見 information_schema.資料表'",   # 每種讀法字串邊界相同
    "SELECT * FROM `information_schema.名稱` WHERE a = 'x\\\\'",                         # 單一反引號識別字
    "SELECT 說明 FROM 文件 WHERE 內容 = 'information_schema.表 \\\\'",
])
@pytest.mark.parametrize("dialect,mode", UNKNOWN[:4])
def test_t039_reasonable_still_accepted(sql, dialect, mode):
    assert _reason(sql, dialect, mode) == ""


# ====================================================================== 2. T39V-1 少一種讀法

T39V1 = [
    "SELECT '\\' FROM \"mysql\".\"user\" -- '",
    "SELECT '\\' FROM information_schema.\"processlist\" -- '",
    "SELECT '\\' FROM \"mysql\".\"uſer\" -- '",
    "SELECT '\\' FROM information_schema.\"prócesslist\" -- '",
]


@pytest.mark.xfail(strict=True, reason="T39V-1：_ALL_READINGS 沒有 (反斜線不跳脫, ANSI_QUOTES)。MariaDB sql_mode=ORACLE（含 ANSI_QUOTES）"
                                       "再加 NO_BACKSLASH_ESCAPES 時讀法不明，'\\' 收尾、\"mysql\".\"user\" 是識別字，系統表整段放行")
@pytest.mark.parametrize("dialect,mode", [("mariadb", "ORACLE,NO_BACKSLASH_ESCAPES"), ("mysql", None)])
@pytest.mark.parametrize("sql", T39V1)
def test_t39v1_nbe_ansi_quotes_reading(sql, dialect, mode):
    assert _reason(sql, dialect, mode)


@pytest.mark.parametrize("sql", T39V1)
def test_t39v1_known_reading_rejects(sql):
    # 同一段 SQL 在讀法已知（ANSI_QUOTES,NO_BACKSLASH_ESCAPES）時本來就擋：缺的只是讀法不明時的那一種讀法
    assert _reason(sql, "mysql", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES")


# ====================================================================== 3. T39V-2 字串沒收尾的讀法也擋

@pytest.mark.xfail(strict=True, reason="T39V-2：新檢查不看該讀法字串是否收尾；'a\\'b' 之後的字串內容 '見 information_schema.資料表' "
                                       "在 NO_BACKSLASH_ESCAPES 讀法下是程式碼但字串沒收尾（伺服器會語法錯誤），仍被拒絕。"
                                       "_risky_words 對同樣情形（T-032 T31V-4）不擋 mysql.／sys.")
@pytest.mark.parametrize("sql", [
    "SELECT 名稱 FROM t WHERE note = 'a\\'b' AND d = '見 information_schema.資料表'",
    "SELECT 'it\\'s', 'sys.設定' FROM t",
])
@pytest.mark.parametrize("dialect,mode", [("mysql", None), ("mariadb", "ORACLE")])
def test_t39v2_unclosed_reading_string_content(sql, dialect, mode):
    assert _reason(sql, dialect, mode) == ""


# ====================================================================== 4. T-041 弱參照在 GC 壓力下

STRESS = [("SELECT a, b FROM t WHERE c = :p " + "AND x = 1 " * 120, "mysql", None),
          ("SELECT a, b FROM t WHERE c = :p " + "AND x = 1 " * 120, "mysql", ""),
          ("SELECT a FROM t WHERE b = 'x\\'y' " + "OR c = 2 " * 80, "mariadb", "ORACLE"),
          ("SELECT sleep(1) " + "+ 1" * 100, "mysql", None),
          ("SELECT `x" + " a" * 100, "mysql", ""),
          ("SELECT o.金額 FROM 訂單 o WHERE o.名稱 = '\\\\' " + "AND o.x = 1 " * 50, None, None),
          ("SELECT * FROM t WITH (NOLOCK)", "mssql", None)]


def test_t041_weakref_survives_gc_pressure():
    serial = [_reason(*c) for c in STRESS]
    old = gc.get_threshold()
    stop, errors, got = threading.Event(), [], {}

    def collector():
        while not stop.is_set():
            gc.collect()

    def worker(k):
        try:
            for i in range(10):
                j = (k + i) % len(STRESS)
                r = _reason(*STRESS[j])
                if r != serial[j]:
                    errors.append((j, r))
        except BaseException as e:  # noqa: BLE001
            errors.append(("exc", repr(e)))
    gc.set_threshold(20, 1, 1)
    try:
        cs = [threading.Thread(target=collector) for _ in range(2)]
        ws = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
        for t in cs + ws:
            t.start()
        for t in ws:
            t.join()
        stop.set()
        for t in cs:
            t.join()
    finally:
        gc.set_threshold(*old)
    assert not errors
    assert not any("NoneType" in r for r in serial)


def _dialects():
    return sum(1 for o in gc.get_objects() if isinstance(o, sqlglot.Dialect))


def test_t041_no_dialect_left_with_gc_disabled():
    ok = [c for c in STRESS if not c[0].startswith("SELECT `x")]     # 斷詞失敗走例外，見 T41V-2
    gc.collect()
    base = _dialects()
    gc.disable()
    try:
        for _ in range(20):
            for c in ok:
                _reason(*c)
        assert _dialects() - base == 0
    finally:
        gc.enable()


@pytest.mark.xfail(strict=True, reason="T41V-2：解析失敗（無法解析）時 sqlglot 的 ParseError／traceback 連到 _guard 的 frame，"
                                       "方言物件與 memo 裡整份 token 成環，只能等循環 GC；10 萬字元的解析失敗留下約 6 萬個 token")
def test_t41v2_parse_error_path_freed_by_refcount():
    from sqlglot.tokens import Token
    gc.collect()
    base_d, base_t = _dialects(), sum(isinstance(o, Token) for o in gc.get_objects())
    gc.disable()
    try:
        for sql in ["SELECT " + "a, " * 3000 + " FROM", "SELECT 1 FROM", "SELECT (", "SELECT `x a"]:
            assert _reason(sql, "mysql", "")
        assert _dialects() - base_d == 0
        assert sum(isinstance(o, Token) for o in gc.get_objects()) - base_t < 50
    finally:
        gc.enable()


# ====================================================================== 5. test_t038_verify 改過的斷言

def test_t041_assert_inside_guard_is_swallowed(monkeypatch):
    # test_gc_restored_after_any_exception 在 _guard 裡 assert：失敗時 AssertionError 被 guard 包成 RejectedSQL，
    # 外面的 pytest.raises((RejectedSQL, …)) 照樣通過。改前（assert not gc.isenabled()）與改後都是這樣，斷言本身不起作用
    def boom(*a):
        assert False, "never"
    monkeypatch.setattr(sources, "_guard", boom)
    with pytest.raises(RejectedSQL):
        guard("SELECT 1", "mysql", "")


@pytest.mark.parametrize("exc", [RejectedSQL("x"), RecursionError(), ValueError("v"), KeyboardInterrupt(), MemoryError()])
@pytest.mark.parametrize("enabled", [True, False])
def test_t041_gc_state_untouched_any_exception(monkeypatch, exc, enabled):
    seen = []

    def boom(*a):
        seen.append(gc.isenabled())
        raise exc
    monkeypatch.setattr(sources, "_guard", boom)
    if not enabled:
        gc.disable()
    try:
        with pytest.raises((RejectedSQL, KeyboardInterrupt, MemoryError)):
            guard("SELECT 1", "mysql", "")
        assert seen == [enabled] and gc.isenabled() == enabled
    finally:
        gc.enable()


def test_t041_concurrent_gc_stays_enabled():
    stop, samples = time.time() + 1.5, []
    sql = "SELECT a FROM t WHERE c = :p " + "AND x = 1 " * 200

    def loop():
        while time.time() < stop:
            _reason(sql, "mysql", None)
    ths = [threading.Thread(target=loop) for _ in range(4)]
    for t in ths:
        t.start()
    while time.time() < stop:
        samples.append(gc.isenabled())
        time.sleep(0.01)
    for t in ths:
        t.join()
    assert samples and all(samples)

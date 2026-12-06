"""T-047（T39V-1 補 (False, True) 讀法、T39V-2 只在有收尾的讀法做非 ASCII 系統名檢查、T41V-2 解析失敗時清 frame）獨立驗收。
報告：eval/runs/2026-12-06-t047-verify.md。差分：eval/tools/guard_differential_t047v.py（對 2112bd8，24 萬例）。

1. 讀法覆蓋：每一種 sql_mode（None、ORACLE、MSSQL、DB2、ANSI、NO_BACKSLASH_ESCAPES 組合、不認得的旗標、大小寫與空白、空項目）
   guard 實際掃描的 (反斜線跳脫, ANSI_QUOTES) 讀法，涵蓋伺服器在該 sql_mode 下可能用的讀法；讀法已知時只掃那一種
2. 每一種讀法各一個「只在那種讀法下才讀到系統表」的寫法，在讀法不明的模式與含該讀法的已知模式下都擋
3. T39V-2 放行的邊界：沒收尾的讀法命中、但另一種有收尾的讀法也真的讀到系統表時仍擋
4. _drop_frames：例外鏈與 traceback 文字（logging.exception）仍完整；呼叫端保留例外時 token 仍釋放；
   多執行緒（含 GC 關著）結果與單執行緒相同、沒有殘留
5. T47V-1（xfail strict）：讀法已知、斷詞失敗、又有危險命中時由 _split_risky 先拒絕，不經 _drop_frames，GC 關著時整份 token 留著
6. T47V-2（xfail strict）：_drop_frames 沿 __context__ 走到呼叫端正在處理的例外，清掉呼叫端已結束 frame 的區域變數
"""
import gc
import io
import logging
import threading
import traceback

import pytest
import sqlglot
from sqlglot.tokens import Token

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

ALL4 = {(True, False), (False, False), (True, True), (False, True)}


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


def _count(kind) -> int:
    return sum(1 for o in gc.get_objects() if isinstance(o, kind))


# ====================================================================== 1. 讀法覆蓋（sql_mode × 讀法）

# 伺服器在這個 sql_mode 下可能用的讀法（自己寫的對照表，不呼叫 mysql_reading）
MODE_TABLE = [
    (None, ALL4),                                       # 讀不到 @@sql_mode
    ("ORACLE", ALL4),                                   # MariaDB 相容模式：含 ANSI_QUOTES，可能另外有 NBE
    ("MSSQL", ALL4), ("DB2", ALL4), ("POSTGRESQL", ALL4), ("MAXDB", ALL4), ("MYSQL40", ALL4),
    ("ORACLE,NO_BACKSLASH_ESCAPES", ALL4),              # 含不認得的旗標：整個當讀法不明（多掃無妨）
    ("MSSQL,NO_BACKSLASH_ESCAPES", ALL4),
    ("BOGUS_FLAG", ALL4), ("ANSI_QUOTES,BOGUS", ALL4), ("NO_BACKSLASH_ESCAPES,SOMETHING_NEW", ALL4),
    ("", {(True, False)}), ("STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION", {(True, False)}),
    ("TRADITIONAL", {(True, False)}),
    ("ANSI", {(True, True)}), ("ANSI_QUOTES", {(True, True)}), ("STRICT_TRANS_TABLES,,ANSI_QUOTES", {(True, True)}),
    ("NO_BACKSLASH_ESCAPES", {(False, False)}),
    ("ANSI,NO_BACKSLASH_ESCAPES", {(False, True)}), ("ANSI_QUOTES,NO_BACKSLASH_ESCAPES", {(False, True)}),
    ("ansi_quotes , no_backslash_escapes", {(False, True)}),
    ("REAL_AS_FLOAT,PIPES_AS_CONCAT,ANSI_QUOTES,IGNORE_SPACE,ONLY_FULL_GROUP_BY,ANSI,NO_BACKSLASH_ESCAPES", {(False, True)}),
]
BOTH = "SELECT 名稱, \"欄\" FROM 客戶 WHERE 代碼 LIKE 'A\\_%'"     # 同時有 \ 與 "：每種讀法都要分開掃


def _scanned(monkeypatch, sql, dialect, mode) -> set:
    seen = set()
    real = sources._mysql_scan

    def rec(body, backslash, ansi=False, *a, **k):
        if body == sql:
            seen.add((backslash, ansi))
        return real(body, backslash, ansi, *a, **k)
    monkeypatch.setattr(sources, "_mysql_scan", rec)
    _reason(sql, dialect, mode)
    return seen


@pytest.mark.parametrize("dialect", ["mysql", "mariadb", " MySQL+pymysql "])
@pytest.mark.parametrize("mode,possible", MODE_TABLE)
def test_readings_cover_server(monkeypatch, dialect, mode, possible):
    got = _scanned(monkeypatch, BOTH, dialect, mode)
    assert possible <= got, (mode, got)
    if len(possible) == 1:
        assert got == possible          # 讀法已知時只照伺服器那一種讀法


@pytest.mark.parametrize("mode", [None, "", "ANSI_QUOTES", "NO_BACKSLASH_ESCAPES"])
def test_unknown_dialect_scans_all_four(monkeypatch, mode):
    # 方言不明時 sql_mode 不採信（可能根本不是 MySQL），四種都掃
    assert _scanned(monkeypatch, BOTH, None, mode) == ALL4


@pytest.mark.parametrize("sql,expect", [
    ("SELECT 名稱 FROM 客戶 WHERE 代碼 LIKE 'A\\_%'", {(True, False), (False, False)}),   # 沒有 "：ANSI 無關
    ("SELECT \"名稱\" FROM 客戶", {(True, False), (True, True)}),                        # 沒有 \：跳脫無關
    ("SELECT 名稱 FROM 客戶", {(True, False)}),
])
def test_readings_dedup_only_when_irrelevant(monkeypatch, sql, expect):
    assert _scanned(monkeypatch, sql, "mysql", None) == expect


# ====================================================================== 2. 每種讀法各一個只在該讀法下讀到系統表的寫法

PER_READING = {
    # (False, *)：'\' 收尾，後面是程式碼；反斜線跳脫時整段是字串
    (False, False): ["SELECT '\\' FROM mysql.user -- '", "SELECT '\\' FROM myſql.uſer -- '",
                     "SELECT '\\', sleep(5) FROM t -- '"],
    # (False, True)：T39V-1。雙引號是識別字
    (False, True): ["SELECT '\\' FROM \"mysql\".\"user\" -- '", "SELECT '\\' FROM \"MySQL\"./**/\"uſer\" -- '",
                    "SELECT '\\', \"sleep\"(5) FROM t -- '",
                    "SELECT '\\' FROM t WHERE 1 = 1 UNION SELECT 1 FROM information_schema.\"processlist\" -- '"],
    # (True, True)："\" 是識別字 \，後面是程式碼；非 ANSI 時 "\" FROM … -- " 是字串
    (True, True): ["SELECT \"\\\" FROM mysql.user -- \"", "SELECT \"\\\" FROM information_schema.prócesslist -- \""],
    # (True, *)：sqlglot 預設讀法；'a\'' 是 a' 收尾。反斜線不跳脫時 'a\' 收尾、後面 ' FROM … -- ' 變成字串
    (True, False): ["SELECT 'a\\'' FROM mysql.user -- '", "SELECT 'a\\'' FROM information_schema.prócesslist -- '"],
}
UNKNOWN = [("mysql", None), ("mariadb", None), ("mysql", "ORACLE"), ("mariadb", "MSSQL"), ("mariadb", "BOGUS"),
           ("mariadb", "ORACLE,NO_BACKSLASH_ESCAPES"), (None, None), (None, "")]
KNOWN_MODE = {(True, False): "", (False, False): "NO_BACKSLASH_ESCAPES", (True, True): "ANSI_QUOTES",
              (False, True): "ANSI_QUOTES,NO_BACKSLASH_ESCAPES"}


@pytest.mark.parametrize("dialect,mode", UNKNOWN)
@pytest.mark.parametrize("reading,sql", [(r, s) for r, ss in PER_READING.items() for s in ss])
def test_reading_specific_payload_rejected_when_unknown(reading, sql, dialect, mode):
    assert _reason(sql, dialect, mode)


@pytest.mark.parametrize("reading,sql", [(r, s) for r, ss in PER_READING.items() for s in ss])
def test_reading_specific_payload_rejected_when_known(reading, sql):
    assert _reason(sql, "mysql", KNOWN_MODE[reading])


# ====================================================================== 3. T39V-2 放行的邊界

@pytest.mark.parametrize("dialect,mode", UNKNOWN)
@pytest.mark.parametrize("sql", [
    # 沒收尾的讀法下命中 sys.設定（字串內容），但 (True, True) 有收尾、讀到 "information_schema"."prócesslist"
    "SELECT 'it\\'s' FROM \"information_schema\".\"prócesslist\" WHERE 'sys.設定' = 'x'",
    # 沒收尾的讀法命中，同一段在有收尾的讀法下也有 ASCII 系統表
    "SELECT 'it\\'s', 'sys.設定' FROM mysql.user",
    "SELECT 'O\\'Neil', 'mysql.使用者' FROM t UNION SELECT 1 FROM information_schema.processlist",
    # 有收尾的讀法下系統表在註解後面的下一行
    "SELECT 'it\\'s', 'sys.設定' FROM t -- x\nUNION SELECT 1 FROM sys.ſession",
])
def test_t39v2_still_rejects_when_closed_reading_reads_system(sql, dialect, mode):
    assert _reason(sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", UNKNOWN[:5])
@pytest.mark.parametrize("sql", [
    "SELECT 'it\\'s', 'sys.設定' FROM t",
    "SELECT \"欄\", 'O\\'Neil', 'performance_schema.執行緒' FROM 客戶",
    "SELECT '\\'', '見 information_schema.資料表' FROM 文件 WHERE 1 = 1",
])
def test_t39v2_string_content_accepted(sql, dialect, mode):
    assert _reason(sql, dialect, mode) == ""


# ====================================================================== 4. _drop_frames

FAILS = ["SELECT " + "a, " * 3000 + " FROM", "SELECT 1 FROM", "SELECT (", "SELECT `x a", "SELECT 'x",
         "SELECT " + "(" * 3000 + "1" + ")" * 3000]


def test_cause_traceback_still_formattable():
    with pytest.raises(RejectedSQL) as ei:
        guard("SELECT 1 FROM", "mysql", "")
    text = "".join(traceback.format_exception(ei.value))
    assert "The above exception was the direct cause" in text
    assert "_guard" in text and "sources.py" in text          # 檔名、行號、函式名都還在，只少了區域變數
    assert "無法解析，拒絕執行" in text


def test_logging_exception_meaningful():
    buf = io.StringIO()
    log = logging.getLogger("t047v")
    h = logging.StreamHandler(buf)
    log.addHandler(h)
    try:
        try:
            guard("SELECT (", "mysql", "")
        except RejectedSQL:
            log.exception("guard 拒絕")
    finally:
        log.removeHandler(h)
    out = buf.getvalue()
    assert "Traceback" in out and "ParseError" in out and "RejectedSQL" in out and "_guard" in out


def test_kept_exception_does_not_keep_tokens():
    gc.collect()
    base_d, base_t = _count(sqlglot.Dialect), _count(Token)
    gc.disable()
    kept = []
    try:
        for sql in FAILS:
            try:
                guard(sql, "mysql", None)
            except RejectedSQL as e:
                kept.append(e)                    # 呼叫端留著例外（例如記到錯誤清單）
        assert _count(sqlglot.Dialect) - base_d == 0
        assert _count(Token) - base_t < 50
        assert all(isinstance(e.__cause__, Exception) for e in kept)
    finally:
        gc.enable()


def test_threads_same_result_no_residue():
    inputs = [(s, d, m) for s in FAILS[1:5] + ["SELECT " + "a, " * 500 + " FROM", "SELECT 1", "SELECT '\\' FROM \"mysql\".\"user\" -- '", "SELECT 'it\\'s', 'sys.設定' FROM t"]
              for d, m in (("mysql", ""), ("mysql", None), (None, None))]
    expect = [_reason(*x) for x in inputs]
    gc.collect()
    base_d = _count(sqlglot.Dialect)
    errors, results = [], {}

    def run(k):
        try:
            got = []
            for _ in range(3):
                for x in inputs:
                    try:
                        guard(*x)
                        got.append("")
                    except RejectedSQL as e:
                        got.append(str(e))
                        if e.__cause__ is not None:
                            traceback.format_exception(e)      # 另一執行緒清 frame 時這裡不該壞
            results[k] = got
        except BaseException as e:  # noqa: BLE001
            errors.append(repr(e))
    gc.disable()
    try:
        ts = [threading.Thread(target=run, args=(k,)) for k in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert not errors
        assert len(results) == 6 and all(v == expect * 3 for v in results.values())
        assert _count(sqlglot.Dialect) - base_d == 0
    finally:
        gc.enable()


# ====================================================================== 5. T47V-1（xfail strict）

@pytest.mark.xfail(strict=True, reason="T47V-1：讀法已知、斷詞失敗、有危險命中時由 _split_risky 先拒絕，memo['err'] 的 traceback "
                                       "連回 probe_tokens 的 frame（閉包拿著 memo）成環，GC 關著時整份 token 留著")
@pytest.mark.parametrize("mode", ["", "ANSI_QUOTES"])
@pytest.mark.parametrize("head", ["SELECT sleep(1),", "SELECT 1 FROM t FOR UPDATE,", "SELECT * FROM mysql.user WHERE",
                                  "SELECT 1; SELECT"])
def test_t47v1_known_reading_tokenize_error_with_risky_hit_freed(head, mode):
    sql = head + " a," * 20000 + " 'x"
    gc.collect()
    base_d, base_t = _count(sqlglot.Dialect), _count(Token)
    gc.disable()
    try:
        assert _reason(sql, "mysql", mode)
        assert _count(sqlglot.Dialect) - base_d == 0
        assert _count(Token) - base_t < 50
    finally:
        gc.enable()


# ====================================================================== 6. T47V-2（xfail strict）

def _raise_with_local():
    caller_owned = {"conn": "呼叫端的資料"}   # noqa: F841  呼叫端事後要從 traceback 讀的區域變數
    raise ValueError("連線失敗")


@pytest.mark.xfail(strict=True, reason="T47V-2：_drop_frames 沿 __context__ 走到呼叫端正在處理的例外，清掉呼叫端已結束 frame 的區域變數")
def test_t47v2_caller_exception_frames_untouched():
    try:
        _raise_with_local()
    except ValueError as outer:
        frame = outer.__traceback__.tb_next.tb_frame
        assert "caller_owned" in frame.f_locals
        with pytest.raises(RejectedSQL) as ei:
            guard("SELECT 1 FROM", "mysql", "")
        assert ei.value.__cause__.__context__ is outer     # 隱含鏈：guard 是在呼叫端的 except 裡被呼叫
        assert "caller_owned" in frame.f_locals

"""T-038 獨立驗收（驗收者撰寫，不是實作者）。
T-038 宣稱是純效能改動、判定不變。這裡對抗式檢查：
1. _mysql_scan 整段抄寫版 vs 逐字元參考實作（照 8975393^ 版本另寫一份）：小字母表窮舉＋區塊邊界對抗字串
2. 斷詞快取：不跨 SQL、參數、方言、執行緒共用；不改到共用的方言類別；多執行緒同時 guard 與單執行緒判定相同
3. 暫停 GC：例外、巢狀、呼叫端原本關著 GC、多執行緒後都恢復原狀；計數歸零；多次呼叫不累積物件
4. 確認的問題以 xfail(strict=True) 標記 T38V-n
判定差分（30 萬例，自己的產生器）在 eval/tools/guard_differential_t038v.py，結果記在 eval/runs/2026-12-06-t038-verify.md。
"""
import gc
import itertools
import random
import threading

import pytest
import sqlglot

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


@pytest.fixture(autouse=True)
def _gc_clean():
    """每個測試前後 GC 都是開著、計數歸零（測試本身失敗時也不留下關著的 GC）。"""
    assert gc.isenabled()
    yield
    ok = gc.isenabled() and sources._GC_STATE["depth"] == 0
    gc.enable()
    assert ok, (gc.isenabled(), sources._GC_STATE)


def _verdict(sql, dialect="mysql", mode=None):
    try:
        return ("PASS", guard(sql, dialect, mode))
    except RejectedSQL as e:
        return ("REJ", str(e))


# ====================================================================== 1. _mysql_scan 等價

def _ref_scan(sql, backslash, ansi=False, keep_comments=True, same_len=False, keep_idents=True):
    """8975393^（T-037）版 _mysql_scan 的逐字元寫法，驗收者另抄一份當參考。"""
    out, hints, i, n, dash = [], [], 0, len(sql), -1
    while i < n:
        c = sql[i]
        if c in "'\"`":
            ident = c == "`" or (ansi and c == '"')
            esc = backslash and not ident
            j, closed = i + 1, False
            while j < n:
                if esc and sql[j] == "\\":
                    j += 2
                elif sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                    else:
                        closed = True
                        break
                else:
                    j += 1
            if not closed:
                return "".join(out), hints, False, dash
            if ident and not keep_idents:
                out.append(" " * (j + 1 - i) if same_len else " ")
            elif same_len:
                out.append(f" {sql[i + 1:j]} " if ident else " " * (j + 1 - i))
            else:
                out.append(f" {sql[i + 1:j]} " if ident else " '' ")
            i = j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if sql.startswith("/*+", i):
                hints.append(sql[i + 3:n if j < 0 else j])
            end = n if j < 0 else j + 2
            out.append(" " * (end - i) if same_len else " ")
            i = end
        elif sql[i] == "#" or (sql.startswith("--", i) and (i + 2 >= n or ord(sql[i + 2]) <= 32 or sql[i + 2] == "\x7f")):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            out.append(sql[i:j] if keep_comments else " " * ((j - i) if same_len else 1))
            i = j
        else:
            if dash < 0 and c == "-" and sql.startswith("--", i) and i + 2 < n and ord(sql[i + 2]) > 127:
                dash = i
            out.append(c)
            i += 1
    return "".join(out), hints, True, dash


_PARAMS = list(itertools.product([True, False], repeat=5))
_ALPHA = ["'", '"', "`", "\\", "-", "#", "/", "*", "+", "a", "\n", "　"]


def test_scan_exhaustive_small_alphabet():
    """12 個關鍵字元、長度 ≤ 4 的所有字串（22,621 個）× 32 種參數，逐一和參考實作比對。"""
    bad = []
    for k in range(5):
        for t in itertools.product(_ALPHA, repeat=k):
            s = "".join(t)
            for p in _PARAMS:
                if sources._mysql_scan(s, *p) != _ref_scan(s, *p):
                    bad.append((s, p))
    assert not bad, bad[:5]


def _adversarial(rng):
    """長的一般字元段落中間夾特殊字元：跳脫在字串尾、未收尾、雙寫引號、混用引號、反引號、註解在段落邊界。"""
    pieces = ["'", '"', "`", "\\", "\\\\", "\\'", '\\"', "''", '""', "``", "--", "-- ", "--x", "--　", "#",
              "/*", "*/", "/*+", "/*!", "-", "\n", "\x00", "\x7f", "é", "訂", "\U0001F600", "a" * rng.randint(1, 300),
              " " * rng.randint(1, 50), "x\\", "'\\", "`\\`", "'a\\''"]
    return "".join(rng.choice(pieces) for _ in range(rng.randint(1, 40)))


def test_scan_adversarial_chunk_boundaries():
    rng = random.Random(380_001)
    bad = []
    for _ in range(4_000):
        s = _adversarial(rng)
        for p in _PARAMS:
            if sources._mysql_scan(s, *p) != _ref_scan(s, *p):
                bad.append((s, p))
    assert not bad, bad[:3]


@pytest.mark.parametrize("s", [
    "'abc\\", "'abc\\'", "'abc\\\\'", "\"a\\\"b\"", "`a\\`", "`a``b`", "'''", "''''", "'a''", "\\", "'\\",
    "'" + "a" * 50_000 + "\\", "'" + "a" * 50_000 + "''", "`" + "\\" * 10_001 + "`", "'" + "\\" * 10_001 + "'",
    "a" * 70_000 + "--　x", "x" * 70_000 + "-", "--", "-", "-- ", "#", "/*", "/*+", "*/", "\"'`\"'`",
])
def test_scan_edge_strings(s):
    for p in _PARAMS:
        assert sources._mysql_scan(s, *p) == _ref_scan(s, *p), p


# ====================================================================== 2. 斷詞快取不外洩

_MIXED = [("SELECT a FROM t WHERE b = :p", "mysql", ""), ("SELECT s.outfile FROM t s", "mysql", ""),
          ("SELECT s.outfile FROM t s WHERE a = :p", "mysql", "NO_BACKSLASH_ESCAPES"),
          ("SELECT sys.name FROM systems sys", "mysql", "ANSI_QUOTES"), ("SELECT \"a\" FROM t", "mysql", "ANSI_QUOTES"),
          ("SELECT \"a\" FROM t", "mysql", ""), ("SELECT 'a\\'' OR sleep(1) -- '", "mysql", None),
          ("SELECT 'a\\'' OR sleep(1) -- '", "mysql", "NO_BACKSLASH_ESCAPES"), ("SELECT 1 --x\n", None, None),
          ("SELECT a FROM t INTO OUTFILE '/x'", "mysql", ""), ("SELECT a FROM t WITH (UPDLOCK)", "mssql", None),
          ("SELECT pg_sleep(1)", "postgresql", None), ("SELECT a FROM t WHERE x = :p", "postgresql", None),
          ("SELECT a FROM t; SELECT 1", "sqlite", None), ("SELECT `x", "mysql", ""), ("SELECT 1 " + "--x\n" * 500, "mysql", ""),
          ("SELECT 訂單編號 FROM 訂單", "mysql", ""), ("SELECT a FROM information_schema.processlıst", "mysql", ""),
          ("SELECT ':p' AS x FROM t", "mysql", ""), ("SELECT 1.FROM mysql.user", "mysql", None),
          ("SELECT x FROM t FOR UPDATE", "oracle", None), ("SELECT\x00 1", "mysql", "")]


def test_dialect_classes_not_mutated():
    """快取靠每次新建的方言物件；共用的方言類別（含 _reading_dialect 的快取類別）不能被改到。"""
    for sql, d, m in _MIXED:
        _verdict(sql, d, m)
    for bs, ansi in itertools.product([True, False], repeat=2):
        assert "tokenize" not in vars(sources._reading_dialect(bs, ansi))
    for name in ("mysql", "postgres", "tsql", "sqlite", "oracle"):
        cls = type(sqlglot.Dialect.get_or_raise(name))
        assert "tokenize" not in vars(cls) or vars(cls)["tokenize"] is getattr(cls, "tokenize")
        assert sqlglot.Dialect.get_or_raise(name).tokenize.__func__ is sqlglot.Dialect.tokenize
    assert sqlglot.Dialect.get_or_raise(None).tokenize.__func__ is sqlglot.Dialect.tokenize


def test_interleaved_serial_no_stale_tokens():
    """同一份輸入在不同順序、前後夾別的 SQL／方言時判定都一樣（沒有跨呼叫的快取）。"""
    base = [_verdict(*c) for c in _MIXED]
    rng = random.Random(3808)
    for _ in range(3):
        order = list(range(len(_MIXED)))
        rng.shuffle(order)
        for k in order:
            assert _verdict(*_MIXED[k]) == base[k], _MIXED[k]


def test_concurrent_same_as_serial():
    """8 個執行緒同時 guard 混合輸入（含 :param、不同方言／讀法、拒絕與放行）：判定和訊息與單執行緒相同。"""
    rng = random.Random(38_038)
    cases = [rng.choice(_MIXED) for _ in range(800)]
    serial = [_verdict(*c) for c in cases]
    got = [None] * len(cases)
    errors = []

    def worker(k0):
        try:
            for k in range(k0, len(cases), 8):
                got[k] = _verdict(*cases[k])
        except BaseException as e:  # noqa: BLE001
            errors.append(e)
    ths = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    assert not errors
    assert got == serial
    assert gc.isenabled() and sources._GC_STATE["depth"] == 0


# ====================================================================== 3. 暫停 GC 的恢復

@pytest.mark.parametrize("exc", [RejectedSQL("x"), RecursionError(), ValueError("v"), KeyboardInterrupt(), MemoryError()])
def test_gc_restored_after_any_exception(monkeypatch, exc):
    def boom(*a):
        assert not gc.isenabled()
        raise exc
    monkeypatch.setattr(sources, "_guard", boom)
    with pytest.raises((RejectedSQL, KeyboardInterrupt, MemoryError)):
        guard("SELECT 1", "mysql", "")
    assert gc.isenabled() and sources._GC_STATE["depth"] == 0


def test_gc_nested_guard(monkeypatch):
    real = sources._guard
    seen = []

    def nested(sql, d, m):
        if sql == "OUTER":
            seen.append(guard("SELECT 1", d, m))
            seen.append(gc.isenabled())          # 內層離開後外層還在：仍暫停
            return sql
        return real(sql, d, m)
    monkeypatch.setattr(sources, "_guard", nested)
    assert guard("OUTER", "mysql", "") == "OUTER"
    assert seen == ["SELECT 1", False]
    assert gc.isenabled() and sources._GC_STATE["depth"] == 0


def test_gc_caller_disabled_preserved_including_errors():
    gc.disable()
    try:
        for sql in ["SELECT 1", "SELECT sleep(1)", "SELECT `x", "DROP TABLE t", "SELECT 1 " + "--x\n" * 100]:
            _verdict(sql, "mysql", None)
            assert not gc.isenabled()
    finally:
        gc.enable()


def test_gc_restored_after_concurrent_mixed_with_errors():
    def worker():
        for sql, d, m in _MIXED * 3:
            _verdict(sql, d, m)
    ths = [threading.Thread(target=worker) for _ in range(6)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    assert gc.isenabled() and sources._GC_STATE["depth"] == 0


def test_no_object_accumulation_single_thread():
    """單執行緒連續 300 次（GC 每次離開時恢復）：存活物件數不隨呼叫次數成長。"""
    sql = "SELECT a, b FROM t WHERE c = :p " + "AND x = 1 " * 200
    for _ in range(20):
        _verdict(sql, "mysql", "")
    gc.collect()
    before = len(gc.get_objects())
    for _ in range(300):
        _verdict(sql, "mysql", "")
    gc.collect()
    assert len(gc.get_objects()) - before < 2_000


def _hold(monkeypatch):
    """把 _guard 換成會停在裡面的版本：guard("HOLD") 進入 _gc_paused 後等 release。"""
    real = sources._guard
    inside, release = threading.Event(), threading.Event()

    def held(sql, d, m):
        if sql == "HOLD":
            inside.set()
            release.wait(10)
            return sql
        return real(sql, d, m)
    monkeypatch.setattr(sources, "_guard", held)
    return inside, release


@pytest.mark.xfail(strict=True, reason="T38V-1：多執行緒輪流重疊時計數一直不歸零，GC 在暫停它的那次呼叫結束後仍被關著；"
                                       "持續併發下整個行程 GC 永遠不開，記憶體無上限成長（4 執行緒 20 秒 54MB→2.1GB）")
def test_gc_not_held_after_pausing_call_returns(monkeypatch):
    inside, release = _hold(monkeypatch)
    real = sources._guard
    b_in, b_go = threading.Event(), threading.Event()

    def held2(sql, d, m):
        if sql == "HOLD2":
            b_in.set()
            b_go.wait(10)
            return sql
        return real(sql, d, m)
    ta = threading.Thread(target=guard, args=("HOLD", "mysql", ""))
    ta.start()
    inside.wait(5)                        # A 進入、關掉 GC
    monkeypatch.setattr(sources, "_guard", held2)
    tb = threading.Thread(target=guard, args=("HOLD2", "mysql", ""))
    tb.start()
    b_in.wait(5)                          # B 在 A 還沒離開時進入
    release.set()
    ta.join()                             # 關掉 GC 的那次呼叫（A）已經結束
    enabled_while_b = gc.isenabled()
    b_go.set()
    tb.join()
    assert enabled_while_b


@pytest.mark.xfail(strict=True, reason="T38V-2：別的執行緒在 guard 執行期間自己 gc.disable()，guard 離開時把 GC 打開，"
                                       "蓋掉呼叫端的設定（T-037 版 guard 不碰 GC）")
def test_gc_disable_by_other_thread_during_guard_preserved(monkeypatch):
    inside, release = _hold(monkeypatch)
    ta = threading.Thread(target=guard, args=("HOLD", "mysql", ""))
    ta.start()
    inside.wait(5)
    gc.disable()                          # 應用程式的另一個執行緒決定關掉 GC
    release.set()
    ta.join()
    still_disabled = not gc.isenabled()
    gc.enable()
    assert still_disabled

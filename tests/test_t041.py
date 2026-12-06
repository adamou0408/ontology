"""T-041：guard 不再暫停 GC（T38V-1、T38V-2）。
T-038 在 guard 期間用全行程計數暫停循環 GC；server 的 worker thread 請求重疊時計數不歸零，GC 一直關著，
4 執行緒 20 秒 RSS 54MB→2.1GB。改成 guard 完全不碰 GC，並且不讓 guard 自己產生循環（dia.tokenize 用弱參照），
方言物件與整份 token 在 guard 結束時由參照計數立即釋放。
1. 併發下 guard 不改 GC 狀態（開著維持開著、關著維持關著）
2. 其他執行緒在 guard 期間設定的 GC 狀態不被覆蓋（含兩次 guard 互相重疊的 T38V-1 形狀）
3. GC 關著時大量呼叫：方言物件、token 不累積；留給 GC 的循環物件每次呼叫有上限
"""
import gc
import threading
import time
import weakref

import pytest
import sqlglot
from sqlglot import exp
from sqlglot.tokens import Token

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

MID = "SELECT a, b FROM t WHERE c = :p " + "AND x = 1 " * 200
CASES = [(MID, "mysql", ""), (MID, "mysql", None), (MID, None, None), (MID, "postgresql", None),
         ("SELECT sleep(1) " + "+ 1" * 300, "mysql", None),          # 語法樹檢查拒絕
         ("SELECT 1 " + "--x\n" * 300, "mysql", ""),                 # 掃描拒絕
         ("SELECT `x" + " a" * 300, "mysql", ""),                    # 斷詞失敗
         ("SELECT 'a\\' OR sleep(1) -- '", "mysql", None),           # 讀法不明
         ("SELECT 1; SELECT 2", "mssql", None)]


@pytest.fixture(autouse=True)
def _gc_on(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)
    assert gc.isenabled()
    yield
    ok = gc.isenabled()
    gc.enable()
    assert ok


def _run(sql, d, m):
    try:
        return guard(sql, d, m)
    except RejectedSQL as e:
        return e


# ====================================================================== 1. guard 不改 GC 狀態

@pytest.mark.parametrize("enabled", [True, False])
def test_gc_state_inside_guard_is_callers(monkeypatch, enabled):
    real, seen = sources._guard, []

    def spy(sql, d, m):
        seen.append(gc.isenabled())
        return real(sql, d, m)
    monkeypatch.setattr(sources, "_guard", spy)
    if not enabled:
        gc.disable()
    try:
        for sql, d, m in CASES:
            _run(sql, d, m)
            assert gc.isenabled() is enabled
    finally:
        gc.enable()
    assert seen == [enabled] * len(CASES)


def test_concurrent_guards_never_change_gc_state():
    """4 執行緒連續 guard；主執行緒取樣 GC 狀態：開著時一直開著，主執行緒關掉後一直關著，再打開後又一直開著。"""
    stop, errors, calls = threading.Event(), [], [0]

    def worker(k):
        i = k
        try:
            while not stop.is_set():
                _run(*CASES[i % len(CASES)])
                i += 1
                calls[0] += 1
        except BaseException as e:  # noqa: BLE001
            errors.append(e)
    ths = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
    for t in ths:
        t.start()
    phases = []
    try:
        for want in (True, False, True):
            (gc.enable if want else gc.disable)()
            end, samples = time.monotonic() + 0.7, []
            while time.monotonic() < end:
                samples.append(gc.isenabled())
                time.sleep(0.001)
            phases.append((want, set(samples)))
    finally:
        stop.set()
        for t in ths:
            t.join()
        gc.enable()
    assert not errors
    assert calls[0] > 8
    assert phases == [(True, {True}), (False, {False}), (True, {True})]


# ====================================================================== 2. 別的執行緒設定的 GC 狀態不被覆蓋

def _holding(monkeypatch, names):
    """把 _guard 換成停在裡面的版本：guard(名稱) 進入後設 inside[名稱]，等 release[名稱]。"""
    real = sources._guard
    inside = {n: threading.Event() for n in names}
    release = {n: threading.Event() for n in names}

    def held(sql, d, m):
        if sql in inside:
            inside[sql].set()
            release[sql].wait(10)
            return sql
        return real(sql, d, m)
    monkeypatch.setattr(sources, "_guard", held)
    return inside, release


@pytest.mark.parametrize("before, set_to", [(True, False), (False, True), (True, True), (False, False)])
def test_other_thread_gc_setting_preserved(monkeypatch, before, set_to):
    inside, release = _holding(monkeypatch, ["HOLD"])
    (gc.enable if before else gc.disable)()
    try:
        ta = threading.Thread(target=guard, args=("HOLD", "mysql", ""))
        ta.start()
        assert inside["HOLD"].wait(5)
        (gc.enable if set_to else gc.disable)()      # 應用程式的另一個執行緒在 guard 期間改 GC
        release["HOLD"].set()
        ta.join()
        after = gc.isenabled()
    finally:
        gc.enable()
    assert after is set_to


@pytest.mark.parametrize("before", [True, False])
def test_overlapping_guards_leave_gc_alone(monkeypatch, before):
    """T38V-1 的形狀：A 進入、B 進入、A 離開、B 離開；每一步 GC 都是呼叫端原本的狀態。"""
    inside, release = _holding(monkeypatch, ["A", "B"])
    (gc.enable if before else gc.disable)()
    seen = []
    try:
        ta = threading.Thread(target=guard, args=("A", "mysql", ""))
        tb = threading.Thread(target=guard, args=("B", "mysql", ""))
        ta.start()
        assert inside["A"].wait(5)
        seen.append(gc.isenabled())
        tb.start()
        assert inside["B"].wait(5)
        seen.append(gc.isenabled())
        release["A"].set()
        ta.join()
        seen.append(gc.isenabled())
        release["B"].set()
        tb.join()
        seen.append(gc.isenabled())
    finally:
        gc.enable()
    assert seen == [before] * 4


# ====================================================================== 3. 不累積

def test_dialect_and_tokens_freed_by_refcount(monkeypatch):
    """GC 關著時 guard 的方言物件（連同 dia.tokenize 與斷詞快取）在呼叫結束時就釋放，token 不留在記憶體。
    斷詞失敗的例外會帶著 traceback 形成循環（交給 GC），這裡不算。T-038 版每次呼叫留下整份 token。"""
    real = sqlglot.Dialect.get_or_raise.__func__
    refs = []

    def tracking(cls, d):
        dia = real(cls, d)
        refs.append(weakref.ref(dia))
        return dia
    monkeypatch.setattr(sqlglot.Dialect, "get_or_raise", classmethod(tracking))
    ok_cases = [c for c in CASES if not c[0].startswith("SELECT `x")]
    gc.collect()
    gc.disable()
    try:
        for _ in range(10):
            for sql, d, m in ok_cases:
                _run(sql, d, m)
        alive_dia = sum(r() is not None for r in refs)
        alive_tok = sum(isinstance(o, Token) for o in gc.get_objects())
    finally:
        gc.enable()
    assert refs
    assert alive_dia == 0
    assert alive_tok < 50          # 10 × 8 次呼叫、每次上千個 token；T-038 版這裡是幾萬


def test_cyclic_garbage_per_call_bounded():
    """GC 關著時每次呼叫留給 GC 的循環物件有上限：只剩 sqlglot 語法樹的 parent 循環（約等於節點數），
    不再連帶整份 token。"""
    gc.collect()
    root = sqlglot.parse_one(MID.replace(":p", "NULL"), read="mysql")
    nodes = sum(1 for _ in root.walk())
    del root
    gc.collect()
    gc.disable()
    try:
        base = sum(isinstance(o, exp.Expression) for o in gc.get_objects())   # 別的測試留下、仍在用的語法樹
        for _ in range(20):
            _run(MID, "mysql", "")
        exprs = sum(isinstance(o, exp.Expression) for o in gc.get_objects()) - base
        freed = gc.collect()
    finally:
        gc.enable()
    assert exprs <= 20 * nodes + 10
    assert freed < 20 * nodes * 2      # 目前約 1.6 倍（節點與它的 args dict）；T-038 版約 3.2 倍


def test_no_growth_after_many_concurrent_calls():
    """4 執行緒各 60 次之後，gc.collect 前後存活物件數與開始前相差有上限。"""
    for c in CASES:
        _run(*c)
    gc.collect()
    before = len(gc.get_objects())

    def worker(k):
        for i in range(60):
            _run(*CASES[(k + i) % len(CASES)])
    ths = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    gc.collect()
    assert len(gc.get_objects()) - before < 2_000

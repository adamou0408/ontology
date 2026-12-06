"""T-084 低風險收尾（T71V-1～4、INFO、T78V-3）。"""
import os
import pickle
import subprocess
import sys
import time
from pathlib import Path

import pytest

from semantic_mcp import analysis
from semantic_mcp.sources import RejectedSQL

ROOT = Path(__file__).resolve().parent.parent


def test_t71v1_t058_verify_times_wall():
    """t058 驗收的計時要量到工作程序：用 wall（monotonic），不用只算本執行緒 CPU 的 thread_time。"""
    src = (ROOT / "tests" / "test_t058_verify.py").read_text()
    assert "thread_time" not in src
    assert "time.monotonic()" in src


def test_t71v2_ready_send_failure_exits_quietly():
    """工作程序送 ready 時對端已關：靜靜 _exit(0)，stderr 沒有 traceback。"""
    r, w = os.pipe()          # 工作程序 → 主行程；先關讀端，送 ready 會 BrokenPipe
    r2, w2 = os.pipe()        # 主行程 → 工作程序（保持開著）
    os.close(r)
    code = ("import sys; sys.path[:] = %r; from semantic_mcp.analysis import _worker_main; _worker_main(%d, %d)"
            % (sys.path, r2, w))
    p = subprocess.run([sys.executable, "-c", code], pass_fds=(r2, w), capture_output=True, text=True, timeout=60)
    os.close(w2)
    assert p.returncode == 0
    assert p.stderr == ""


def test_t71v3_deploy_comment_says_subprocess():
    src = (ROOT / "src" / "semantic_mcp" / "deploy.py").read_text()
    line = [x for x in src.splitlines() if "analysis.start()" in x][0]
    assert "forkserver" not in line and "subprocess" in line


@pytest.fixture
def worker_mode(monkeypatch):
    analysis.set_inprocess(False)
    monkeypatch.delenv("SEMANTIC_ANALYZE_INPROCESS", raising=False)
    monkeypatch.setattr(analysis, "_pool", analysis._Pool())
    yield
    analysis.set_inprocess(None)


def test_t71v4_total_wall_default_is_timeout_plus_5(monkeypatch):
    monkeypatch.delenv("SEMANTIC_ANALYZE_TOTAL_S", raising=False)
    monkeypatch.setenv("SEMANTIC_ANALYZE_TIMEOUT_S", "3")
    assert analysis.total_wall_s() == 8.0
    monkeypatch.setenv("SEMANTIC_ANALYZE_TOTAL_S", "1.5")
    assert analysis.total_wall_s() == 1.5


def test_t71v4_wait_for_idle_worker_bounded(worker_mode, monkeypatch):
    """工作程序都在忙：等待計入總 wall 上限，超過就拒絕（fail closed）。"""
    monkeypatch.setenv("SEMANTIC_ANALYZE_TOTAL_S", "0.4")
    analysis._pool.count = analysis._workers()
    t = time.monotonic()
    with pytest.raises(RejectedSQL):
        analysis.call("guard", "SELECT 1", None, None)
    assert time.monotonic() - t < 3


def test_t71v4_slow_startup_counts_toward_total(worker_mode, monkeypatch):
    """開程序很慢：啟動時間也計入總上限，超過就拒絕。"""
    monkeypatch.setenv("SEMANTIC_ANALYZE_TOTAL_S", "0.3")

    class Slow:
        def __init__(self):
            time.sleep(0.8)

        def kill(self):
            pass
    monkeypatch.setattr(analysis, "_Worker", Slow)
    with pytest.raises(RejectedSQL):
        analysis.call("guard", "SELECT 1", None, None)


def test_info_inprocess_warning(monkeypatch):
    monkeypatch.delenv("SEMANTIC_ANALYZE_INPROCESS", raising=False)
    assert analysis.inprocess_warning() is None
    monkeypatch.setenv("SEMANTIC_ANALYZE_INPROCESS", "1")
    w = analysis.inprocess_warning()
    assert w and "SEMANTIC_ANALYZE_INPROCESS" in w
    deploy = (ROOT / "src" / "semantic_mcp" / "deploy.py").read_text()
    assert "inprocess_warning()" in deploy


def test_t78v3_cache_hit_loads_outside_lock():
    from semantic_mcp import compute_cache as cc
    cache = cc.ComputeCache()
    tok = cc.set_caller(("u",))
    try:
        k = cache.key("p", "2026-12-01", {"a": 1})
        assert k is not None
        assert cache.get_or_compute(k, lambda: {"v": 1}) == {"v": 1}
        held = []
        real = pickle.loads

        def spy(b, *a, **kw):
            held.append(cache._lock.locked())
            return real(b, *a, **kw)
        cc.pickle.loads = spy
        try:
            assert cache.get_or_compute(k, lambda: {"v": 2}) == {"v": 1}
        finally:
            cc.pickle.loads = real
        assert held == [False]
    finally:
        cc.reset_caller(tok)

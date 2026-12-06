"""T-054：T-047 驗收問題。
1. T47V-1：讀法已知、斷詞失敗、又有危險命中時（_split_risky 吞掉斷詞例外直接拒絕），GC 關著也不殘留方言物件與 token
2. T47V-2：在呼叫端的 except 裡呼叫 guard，呼叫端例外的 traceback 與已結束 frame 的區域變數不動（兩條拒絕路徑都看）
3. T47V-3：server 啟動時凍結 heap（deploy.freeze_startup_heap），guard 本身不碰 GC 狀態；計時用的 frozen_heap fixture 一定解凍
"""
import gc

import pytest
import sqlglot
from sqlglot.tokens import Token

from semantic_mcp import deploy
from semantic_mcp.sources import RejectedSQL, guard


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _count(kind) -> int:
    return sum(1 for o in gc.get_objects() if isinstance(o, kind))


def _reason(sql, dialect=None, mode=None) -> str:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL as e:
        return str(e)
    return ""


# ====================================================================== 1. T47V-1

@pytest.mark.parametrize("mode", ["", "NO_BACKSLASH_ESCAPES", "ANSI"])
@pytest.mark.parametrize("head,word", [("SELECT sleep(1),", "sleep"), ("SELECT benchmark(1, 1),", "benchmark"),
                                       ("SELECT 1 FROM t LOCK IN SHARE MODE,", "")])
def test_split_risky_swallowed_tokenize_error_freed(head, word, mode):
    sql = head + " a," * 30000 + " 'x"
    gc.collect()
    base_d, base_t = _count(sqlglot.Dialect), _count(Token)
    gc.disable()
    try:
        msg = _reason(sql, "mysql", mode)
        assert msg and word in msg
        assert _count(sqlglot.Dialect) - base_d == 0
        assert _count(Token) - base_t < 50
    finally:
        gc.enable()


def test_parse_failure_path_still_has_chain_and_frees():
    """guard 的 except 路徑（_drop_frames 不 forget）：from e 的鏈與 traceback 文字照舊，GC 關著也不殘留。"""
    import traceback
    gc.collect()
    base_d = _count(sqlglot.Dialect)
    gc.disable()
    try:
        with pytest.raises(RejectedSQL) as ei:
            guard("SELECT 1 FROM", "mysql", "")
        text = "".join(traceback.format_exception(ei.value))
        assert "direct cause" in text and "_guard" in text
        del ei
        assert _count(sqlglot.Dialect) - base_d == 0
    finally:
        gc.enable()


# ====================================================================== 2. T47V-2

def _raise_with_local():
    caller_owned = {"conn": "呼叫端的資料"}   # noqa: F841
    raise ValueError("連線失敗")


@pytest.mark.parametrize("sql,mode", [("SELECT 1 FROM", ""),                          # guard 的 except（解析失敗）
                                      ("SELECT sleep(1), a, 'x", ""),                  # _split_risky 吞掉斷詞例外
                                      ("SELECT (" * 3000 + "1" + ")" * 3000, None)])   # 巢狀太深或解析失敗
def test_caller_exception_untouched(sql, mode):
    try:
        _raise_with_local()
    except ValueError as outer:
        tb = outer.__traceback__
        frame = tb.tb_next.tb_frame
        assert _reason(sql, "mysql", mode)
        assert outer.__traceback__ is tb
        assert "caller_owned" in frame.f_locals


# ====================================================================== 3. T47V-3

def test_freeze_startup_heap(monkeypatch):
    assert gc.get_freeze_count() == 0
    try:
        deploy.freeze_startup_heap()
        assert gc.get_freeze_count() > 0
        assert gc.isenabled()
    finally:
        gc.unfreeze()


@pytest.mark.parametrize("http", [False, True])
def test_serve_freezes_once_before_running(monkeypatch, http):
    events = []

    class _Srv:
        def run(self, *_a):
            events.append("run")
    monkeypatch.setattr(deploy, "prepare", lambda h: (type("T", (), {"package": "p"})(), None,
                                                       type("A", (), {"path": "a"})(), type("U", (), {"users": []})()))
    monkeypatch.setattr(deploy, "build_stdio_server", lambda *a: _Srv())
    monkeypatch.setattr(deploy, "build_http_app", lambda *a: object())
    monkeypatch.setattr(deploy, "host_warning", lambda h: "")
    monkeypatch.setattr(deploy, "freeze_startup_heap", lambda: events.append("freeze"))
    import sys
    import types
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(run=lambda *a, **k: events.append("run")))
    assert deploy.serve(http) == 0
    assert events == ["freeze", "run"]


def test_guard_does_not_touch_freeze_state():
    before = gc.get_freeze_count()
    _reason("SELECT sleep(1)," + " a," * 1000 + " 'x", "mysql", "")
    _reason("SELECT 1 FROM", "mysql", "")
    assert gc.get_freeze_count() == before
    assert gc.isenabled()


def test_frozen_heap_fixture_restores(request):
    """t042 的 frozen_heap：測試失敗時也一定解凍。"""
    import test_t042
    gen = test_t042.frozen_heap.__wrapped__() if hasattr(test_t042.frozen_heap, "__wrapped__") else None
    if gen is None:
        pytest.skip("pytest 版本不提供 fixture 原函式")
    next(gen)
    assert gc.get_freeze_count() > 0
    with pytest.raises(AssertionError):
        gen.throw(AssertionError("模擬計時失敗"))
    assert gc.get_freeze_count() == 0

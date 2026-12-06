"""測試一律是開發環境：用語意檔裡的 dev_url，允許 mock 的 superuser 帳號（T-010 R-04／R-06：兩者正式環境預設關閉）。
在匯入時設定，子行程（MCP stdio server）也會繼承。要測正式環境行為的測試用 monkeypatch 改回 0。"""
import gc
import inspect
import os
import re

import pytest

os.environ.setdefault("SEMANTIC_ALLOW_DEV_URL", "1")
os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")

# ---- 計時測試用的 frozen_heap（T-057／T54V-1）
_CLOCK = re.compile(r"\b(perf_counter|thread_time|process_time|monotonic)\b")


@pytest.fixture
def frozen_heap():
    """量之前把行程裡既有的物件凍結（gc.freeze），老年代回收不掃它們，耗時不隨前面跑過多少測試而變；量完一定解凍（T-054 T47V-3）。
    可選 fixture：測試可以直接要它；用到時鐘的測試由下面的 hook 自動套上（不改測試本身的斷言與門檻）。"""
    gc.collect()
    gc.freeze()
    try:
        yield
    finally:
        gc.unfreeze()


def _src(fn) -> str:
    try:
        return inspect.getsource(fn)
    except (OSError, TypeError):
        return ""


def pytest_collection_modifyitems(items):
    """原始碼用到時鐘（或呼叫同檔裡用到時鐘的 helper）的測試，自動套 frozen_heap。"""
    helpers: dict = {}   # module -> 用到時鐘的 module 層函式名稱
    for item in items:
        fn = getattr(item, "function", None)
        mod = getattr(item, "module", None)
        if fn is None or mod is None:
            continue
        if mod not in helpers:
            helpers[mod] = {n for n, f in vars(mod).items()
                            if inspect.isfunction(f) and f.__module__ == mod.__name__
                            and not n.startswith("test_") and _CLOCK.search(_src(f))}
        src = _src(fn)
        if _CLOCK.search(src) or any(re.search(rf"\b{re.escape(n)}\(", src) for n in helpers[mod]):
            item.add_marker(pytest.mark.usefixtures("frozen_heap"))

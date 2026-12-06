"""T-078：T-066／T-067 驗收問題修正。

T66V-1：Store 與快取世代成對取得；世代不符時不讀也不寫快取。
T66V-3：位元組上限（SEMANTIC_COMPUTE_CACHE_MAX_BYTES）與單筆上限（SEMANTIC_COMPUTE_CACHE_MAX_ENTRY_BYTES），以序列化大小計。
T67V-2：approve 的效能健檢在「磁碟沒被改過」比對之前跑（另見 test_t066_t067_verify）。
"""
import pickle

import pytest

from semantic_mcp import Store, compute_cache
from semantic_mcp.compute_cache import ComputeCache
from test_t066 import TODAY, Env


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    for k in ("SEMANTIC_COMPUTE_CACHE_TTL_S", "SEMANTIC_COMPUTE_CACHE_MAX", "SEMANTIC_COMPUTE_CACHE_MAX_BYTES",
              "SEMANTIC_COMPUTE_CACHE_MAX_ENTRY_BYTES"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SEMANTIC_RATE_LIMIT_PER_MIN", "0")


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture
def who():
    tok = compute_cache.set_caller(("http", "ana", ("x",)))
    yield
    compute_cache.reset_caller(tok)


def _out(n: int, tag: int = 0) -> dict:
    return {"columns": ["k", "v"], "rows": [[f"K{j:06d}", float(j + tag)] for j in range(n)], "warnings": []}


def _size(o: dict) -> int:
    return len(pickle.dumps(o, protocol=pickle.HIGHEST_PROTOCOL))


# ---------------------------------------------------------------- T66V-1

def test_pair_is_store_and_generation_of_same_swap():
    c = ComputeCache()
    c.clear(bound="s1")
    assert c.pair() == ("s1", 1)
    c.clear(bound="s2")
    assert c.pair() == ("s2", 2)


def test_stale_generation_neither_reads_nor_writes(who):
    c = ComputeCache()
    c.clear(bound="old")
    k = c.key("s", TODAY, {"metric": "m"})
    _, gen = c.pair()
    assert c.get_or_compute(k, lambda: {"v": 1}, generation=gen) == {"v": 1}
    c.clear(bound="new")
    assert c.get_or_compute(k, lambda: {"v": 2}) == {"v": 2}                   # 新世代：新算一次並存
    assert c.get_or_compute(k, lambda: {"v": 3}, generation=gen) == {"v": 3}   # 舊世代的呼叫：不讀新世代的值
    assert c.get_or_compute(k, lambda: {"v": 4}) == {"v": 2}                   # 也沒有把舊世代結果寫進去
    assert len(c) == 1


def test_tools_store_setter_keeps_pair_consistent(env, tmp_path):
    new = Store(env.root)
    env.tools.store = new
    assert env.tools.compute_cache.pair() == (new, env.tools.compute_cache.generation)
    assert env.tools.store is new


def test_cache_still_hits_without_swap(env):
    a = env.call("ana", group_by=["cat"])
    b = env.call("ana", group_by=["cat"])
    assert a == b and env.tools.compute_cache.hits == 1


# ---------------------------------------------------------------- T66V-3

def test_entry_over_single_limit_not_cached(who, monkeypatch):
    monkeypatch.setenv("SEMANTIC_COMPUTE_CACHE_MAX_ENTRY_BYTES", "1000")
    c = ComputeCache()
    big, small = _out(200), _out(2)
    assert _size(big) > 1000 > _size(small)
    assert c.get_or_compute(c.key("s", TODAY, {"a": 1}), lambda: big) == big
    assert c.get_or_compute(c.key("s", TODAY, {"a": 2}), lambda: small) == small
    assert len(c) == 1 and c.bytes == _size(small)


def test_default_single_limit_is_1mb(who):
    c = ComputeCache()
    big = _out(60_000)
    assert _size(big) > 1024 * 1024
    c.get_or_compute(c.key("s", TODAY, {"a": 1}), lambda: big)
    assert len(c) == 0 and c.bytes == 0


def test_total_bytes_bounded_lru_evicts_oldest(who, monkeypatch):
    one = _size(_out(100, 0))
    monkeypatch.setenv("SEMANTIC_COMPUTE_CACHE_MAX_BYTES", str(one * 3 + one // 2))
    c = ComputeCache()
    keys = [c.key("s", TODAY, {"i": i}) for i in range(5)]
    for i, k in enumerate(keys):
        c.get_or_compute(k, lambda i=i: _out(100, i))
    assert len(c) == 3 and c.bytes <= one * 3 + one // 2
    calls = []
    assert c.get_or_compute(keys[4], lambda: calls.append(1) or _out(100, 9)) == _out(100, 4)   # 最新的還在
    assert not calls
    assert c.get_or_compute(keys[0], lambda: _out(100, 7)) == _out(100, 7)                      # 最舊的被丟了


def test_bytes_accounting_on_clear_and_ttl(who, monkeypatch):
    t = [0.0]
    c = ComputeCache(clock=lambda: t[0])
    k = c.key("s", TODAY, {"a": 1})
    c.get_or_compute(k, lambda: _out(10))
    assert c.bytes == _size(_out(10))
    t[0] = 10_000.0
    c.get_or_compute(k, lambda: _out(10, 1))         # 過期：舊的扣掉、新的加上
    assert c.bytes == _size(_out(10, 1)) and len(c) == 1
    c.clear()
    assert c.bytes == 0 and len(c) == 0


def test_hit_returns_fresh_copy(who):
    c = ComputeCache()
    k = c.key("s", TODAY, {"a": 1})
    first = c.get_or_compute(k, lambda: _out(3))
    first["rows"].clear()
    hit = c.get_or_compute(k, lambda: {"x": 0})
    assert hit == _out(3)
    hit["rows"].clear()
    assert c.get_or_compute(k, lambda: {"x": 0}) == _out(3)


def test_unpicklable_result_not_cached(who):
    c = ComputeCache()
    k = c.key("s", TODAY, {"a": 1})
    out = {"rows": [], "f": lambda: 0}
    assert c.get_or_compute(k, lambda: out) is out
    assert len(c) == 0

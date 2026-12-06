"""T-066：compute 結果快取（行程內記憶體 LRU＋TTL；只快取 compute）。

安全優先：不同身分、不同權限摘要不共用；語意一換（核可、停用、還原、重新載入）就清；基準日不同不共用。
用 test_t022 的小資料（SQLite）：amount 讀機密欄位 price，business 受最小分組規則（D-070）遮罩。
"""
import json
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from semantic_mcp import Store, compute_cache
from semantic_mcp.audit import AuditLog
from semantic_mcp.auth import AuthTable, ToolHook, hash_token
from semantic_mcp.compute import Computer
from semantic_mcp.compute_cache import ComputeCache
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools
from test_t012_verify import _auth
from test_t022 import _store

TODAY = "2026-12-01"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.delenv("SEMANTIC_COMPUTE_CACHE_TTL_S", raising=False)
    monkeypatch.delenv("SEMANTIC_COMPUTE_CACHE_MAX", raising=False)
    monkeypatch.setenv("SEMANTIC_RATE_LIMIT_PER_MIN", "0")


USERS = [
    {"name": "biz", "token_sha256": hash_token("t-biz"), "role": "business", "read": ["*"]},
    {"name": "biz2", "token_sha256": hash_token("t-biz2"), "role": "business", "read": ["*"]},
    {"name": "ana", "token_sha256": hash_token("t-ana"), "role": "analyst", "read": ["*"]},
    {"name": "stew", "token_sha256": hash_token("t-stew"), "role": "steward", "read": ["*"]},
    {"name": "bot", "token_sha256": hash_token("t-bot"), "tools": ["compute"], "read": ["*"]},
]


class Env:
    def __init__(self, tmp_path: Path, users=None):
        self.root = _store(tmp_path)
        self.db = tmp_path / "r.db"
        self.auth = _auth(tmp_path / "auth.yaml", users or USERS)
        self.tools = Tools(Store(self.root), "s", today=TODAY)
        self.gov = Governance(self.root, "s", user=None, tools=self.tools)
        self.audit = AuditLog(tmp_path / "audit.jsonl")
        self.table = AuthTable.load(self.auth)
        self.hook = ToolHook("s", self.audit, self.table, self.gov)
        self.who = None
        self.hook.identity = lambda: self.who
        tools = self.tools

        def compute(metric, period=None, group_by=None, filters=None, order=None, top=None, ratio_to=None,
                    compare=None, fill_zero=False, limit=1000, via=None):
            return tools.compute(metric, period, group_by, filters, order, top, ratio_to, compare, fill_zero, limit,
                                 via)
        self.compute_fn = self.hook(compute)

    def call(self, who: str, metric="amount", **kw) -> dict:
        self.who = who
        return self.compute_fn(metric, **kw)

    def set_price(self, p: float) -> None:
        con = sqlite3.connect(self.db)
        con.execute("update ln set price = ?", (p,))
        con.commit()
        con.close()

    def audit_rows(self) -> list[dict]:
        return [json.loads(x) for x in self.audit.path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def _nocache(env: Env, restricted: bool, **kw) -> dict:
    return Computer(env.tools.store, "s", TODAY, restricted=restricted).compute("amount", **kw)


# ====================================================================== 命中與回應完全相同

def test_second_call_hits_and_is_identical(env):
    a = env.call("ana", group_by=["cat"])
    assert "error" not in a and a["rows"] == [["A", 60.0], ["B", 10.0]]
    env.set_price(1000)                                    # 資料變了：命中時仍回原結果（證明沒有重算）
    b = env.call("ana", group_by=["cat"])
    assert b == a
    assert env.tools.compute_cache.hits == 1 and env.tools.compute_cache.misses == 1
    log = env.audit_rows()
    assert [r.get("cache") for r in log] == [None, "hit"]
    assert log[1]["status"] == "ok" and log[1]["user"] == "ana" and log[1]["rows"] == 2


def test_hit_identical_with_masking_and_warnings(env):
    a = env.call("biz", group_by=["cat"])                  # business：最小分組遮罩（D-070）＋warnings＋applied
    assert a.get("small_groups_masked") and a.get("warnings") and a.get("applied") is not None
    assert a == _nocache(env, True, group_by=["cat"])
    b = env.call("biz", group_by=["cat"])
    assert b == a and env.tools.compute_cache.hits == 1


def test_returned_copy_cannot_poison_cache(env):
    a = env.call("ana", group_by=["cat"])
    a["rows"][0][1] = -1
    a["applied"].append("x")
    b = env.call("ana", group_by=["cat"])
    assert b["rows"] == [["A", 60.0], ["B", 10.0]] and "x" not in b["applied"]


def test_errors_not_cached(env):
    for _ in range(2):
        out = env.call("ana", metric="no_such_metric")
        assert "error" in out
    assert env.tools.compute_cache.hits == 0 and len(env.tools.compute_cache) == 0


# ====================================================================== 不同身分不共用

def test_business_does_not_get_analyst_result_and_vice_versa(env):
    ana = env.call("ana", group_by=["cat"])
    biz = env.call("biz", group_by=["cat"])
    assert biz != ana and biz == _nocache(env, True, group_by=["cat"])
    assert env.tools.compute_cache.hits == 0
    ana2 = env.call("ana", group_by=["cat"])
    assert ana2 == ana and ana2 == _nocache(env, False, group_by=["cat"])


def test_fine_grain_denial_not_bypassed_via_cache(env):
    ok = env.call("ana", group_by=["ono"])                 # analyst 可依單號分組
    assert "error" not in ok
    denied = env.call("biz", group_by=["ono"])             # business 不行（D-065），不能拿到 analyst 的快取
    assert "error" in denied and denied.get("fine_grained")


@pytest.mark.parametrize("a, b", [("biz", "biz2"), ("ana", "stew"), ("biz", "bot"), ("ana", "bot")])
def test_different_identities_never_share(env, a, b):
    env.call(a, group_by=["cat"])
    env.call(b, group_by=["cat"])
    assert env.tools.compute_cache.hits == 0 and env.tools.compute_cache.misses == 2


def test_permission_change_does_not_share(tmp_path):
    e = Env(tmp_path)
    e.call("biz", group_by=["cat"])
    users = [dict(u) for u in USERS]
    users[0]["role"] = "analyst"                           # 同一個名字，權限改了（授權檔自動重新載入）
    _auth(e.auth, users)
    e.table.refresh()
    out = e.call("biz", group_by=["cat"])
    assert e.tools.compute_cache.hits == 0 and out == _nocache(e, False, group_by=["cat"])


def test_no_identity_context_no_cache(env):
    t = env.tools
    t.compute("amount", group_by=["cat"])
    t.compute("amount", group_by=["cat"])
    assert t.compute_cache.hits == 0 and t.compute_cache.misses == 0 and len(t.compute_cache) == 0


def test_stdio_caches_per_user(tmp_path):
    r = _store(tmp_path)
    tools = Tools(Store(r), "s", today=TODAY)
    gov = Governance(r, "s", user="dev", tools=tools)
    h = ToolHook("s", None, None, gov)

    def compute(metric, group_by=None):
        return tools.compute(metric, group_by=group_by)
    f = h(compute)
    assert f("amount", ["cat"]) == f("amount", ["cat"])
    assert tools.compute_cache.hits == 1
    gov.user = "other"
    f("amount", ["cat"])
    assert tools.compute_cache.hits == 1


# ====================================================================== 失效：語意換了、TTL、基準日

def test_reload_clears(env):
    env.call("ana", group_by=["cat"])
    env.set_price(1000)
    env.gov.reload()                                       # 核可／停用／刪除／還原生效後都走 reload
    out = env.call("ana", group_by=["cat"])
    assert out["rows"] == [["A", 6000.0], ["B", 1000.0]] and env.tools.compute_cache.hits == 0


def test_store_replaced_clears(env):
    env.call("ana", group_by=["cat"])
    env.set_price(1000)
    env.tools.store = Store(env.root)
    assert len(env.tools.compute_cache) == 0
    assert env.call("ana", group_by=["cat"])["rows"][0][1] == 6000.0


def test_semantic_change_on_disk_clears(env):
    """別的行程改了語意（例如核可）：下一次呼叫前 gov.refresh 重新載入 → 不命中，用的是新定義。"""
    env.call("ana")
    p = env.root / "s/metrics/amount.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("l.qty * l.price AS value", "l.qty AS value"),
                 encoding="utf-8")
    env.gov.refresh()
    out = env.call("ana")
    assert out["rows"] == [[7.0]] and env.tools.compute_cache.hits == 0


def test_approve_event_clears(env, monkeypatch):
    """approve 主流程生效後呼叫 reload（Tools.store 被換掉）就清；這裡直接驗 reload 是唯一入口。"""
    import inspect
    src = inspect.getsource(Governance.approve) + inspect.getsource(Governance._change)
    assert "self.reload()" in src
    env.call("ana")
    gen = env.tools.compute_cache.generation
    env.gov.reload()
    assert env.tools.compute_cache.generation == gen + 1 and len(env.tools.compute_cache) == 0


def test_ttl_expiry(env):
    now = [1000.0]
    env.tools.compute_cache.clock = lambda: now[0]
    env.call("ana")
    now[0] += 299
    env.call("ana")
    assert env.tools.compute_cache.hits == 1
    now[0] += 2                                            # 距寫入 301 秒 > 300
    env.call("ana")
    assert env.tools.compute_cache.hits == 1 and env.tools.compute_cache.misses == 2


def test_ttl_zero_disables(env, monkeypatch):
    monkeypatch.setenv("SEMANTIC_COMPUTE_CACHE_TTL_S", "0")
    env.call("ana")
    env.call("ana")
    assert env.tools.compute_cache.hits == 0 and len(env.tools.compute_cache) == 0


def test_today_change_misses(env):
    env.call("ana")
    env.tools._today = "2026-12-02"                        # SEMANTIC_TODAY 不同
    env.call("ana")
    assert env.tools.compute_cache.hits == 0


def test_system_date_rollover_misses(env, monkeypatch):
    import semantic_mcp.server as srv
    env.tools._today = None                                # 沒設 SEMANTIC_TODAY：每次取系統日期

    class D:
        d = "2026-12-01"

        @classmethod
        def today(cls):
            from datetime import date
            return date.fromisoformat(cls.d)
    monkeypatch.setattr(srv, "date", D)
    env.call("ana")
    env.call("ana")
    assert env.tools.compute_cache.hits == 1
    D.d = "2026-12-02"                                     # 過午夜
    env.call("ana")
    assert env.tools.compute_cache.hits == 1 and env.tools.compute_cache.misses == 2


def test_args_differ_misses(env):
    env.call("ana", group_by=["cat"])
    env.call("ana", group_by=["cat"], limit=10)
    env.call("ana", group_by=["cat"], filters={"cat": "A"})
    assert env.tools.compute_cache.hits == 0


# ====================================================================== 併發與上限

def test_concurrent_same_key_computes_once():
    c = ComputeCache()
    calls = []
    gate = threading.Event()

    def fn():
        calls.append(1)
        gate.wait(5)
        return {"v": 1}
    out = []

    def worker():
        tok = compute_cache.set_caller(("t", "u"))
        try:
            out.append(c.get_or_compute(c.key("s", TODAY, {"m": 1}), fn))
        finally:
            compute_cache.reset_caller(tok)
    ts = [threading.Thread(target=worker) for _ in range(8)]
    for t in ts:
        t.start()
    time.sleep(0.2)
    gate.set()
    for t in ts:
        t.join(10)
    assert len(calls) == 1 and out == [{"v": 1}] * 8 and c.hits == 7


def test_concurrent_through_tools_consistent(env):
    res, errs = [], []

    def worker():
        try:
            res.append(env.call("ana", group_by=["cat"]))
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    ts = [threading.Thread(target=worker) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    assert not errs and len(res) == 8 and all(r == res[0] for r in res)


def test_clear_during_compute_not_stored():
    c = ComputeCache()
    tok = compute_cache.set_caller(("t", "u"))
    try:
        k = c.key("s", TODAY, {"m": 1})

        def fn():
            c.clear()                                      # 計算途中語意換了
            return {"v": "old"}
        c.get_or_compute(k, fn)
        assert len(c) == 0
    finally:
        compute_cache.reset_caller(tok)


def test_max_entries_lru(env, monkeypatch):
    monkeypatch.setenv("SEMANTIC_COMPUTE_CACHE_MAX", "2")
    env.call("ana", limit=1)
    env.call("ana", limit=2)
    env.call("ana", limit=1)                               # 1 變成最近用過
    env.call("ana", limit=3)                               # 擠掉 2
    assert len(env.tools.compute_cache) == 2
    h = env.tools.compute_cache.hits
    env.call("ana", limit=1)
    assert env.tools.compute_cache.hits == h + 1
    env.call("ana", limit=2)
    assert env.tools.compute_cache.hits == h + 1


def test_before_hit_failure_falls_back():
    c = ComputeCache()
    tok = compute_cache.set_caller(("t", "u"))
    try:
        k = c.key("s", TODAY, {"m": 1})
        n = []

        def fn():
            n.append(1)
            return {"v": len(n)}
        c.get_or_compute(k, fn)

        def bad():
            raise RuntimeError("privilege guard fail closed")
        assert c.get_or_compute(k, fn, before_hit=bad) == {"v": 2}
    finally:
        compute_cache.reset_caller(tok)


def test_privilege_guard_checked_on_hit(env, monkeypatch):
    import semantic_mcp.server as srv
    env.call("ana")
    monkeypatch.setattr(srv, "_privileges_ok", lambda: (_ for _ in ()).throw(RuntimeError("bad")))
    env.call("ana")
    assert env.tools.compute_cache.hits == 1                # 命中計數照記，但改走一般路徑
    assert [r.get("cache") for r in env.audit_rows()] == [None, None]


def test_query_not_cached(env):
    env.who = "ana"
    t = env.tools
    t.query("SELECT 1 AS x")
    t.query("SELECT 1 AS x")
    assert len(t.compute_cache) == 0

"""compute 結果快取（T-066）：行程內記憶體 LRU＋TTL，只快取已核可指標的受控計算，不快取 query（自由 SQL）。

安全優先：寧可不命中，也不讓不同身分共用結果。
- 只在經過 auth.ToolHook 的呼叫才啟用（ToolHook 設定呼叫者摘要 caller）；沒有身分脈絡（直接呼叫 Tools）一律不快取。
- key＝(語意世代, 語意包, 呼叫者摘要, 細粒度限制旗標, 基準日 today, 參數的正規化 JSON, 環境變數指紋)：
  呼叫者摘要是授權設定檔裡這個使用者的整筆設定（名稱、role、tools 白名單、read／propose／approve、到期日），
  所以不同人、同一人權限改了都不共用；細粒度限制（D-065）與最小分組規則（D-070）跟著 restricted 旗標分開。
- 語意 Store 一換（核可、停用、刪除、還原、別的行程改了語意後的重新載入）就整包清掉，世代加一；
  計算途中世代變了，結果不寫進快取。
  呼叫端要把「Store 與世代」成對取得（pair()，T66V-1），世代傳給 get_or_compute：
  取得之後 Store 被換掉（核可剛好在中間生效），這次就不讀也不寫快取，舊定義的結果不會寫進新世代。
- 只存成功的結果（沒有 error），存的是序列化（pickle）後的位元組，命中時還原成新物件，呼叫端改回應不會改到快取。
- 記憶體上限同時看筆數與位元組（T66V-3）：大小以序列化後的長度計；單筆超過單筆上限就不快取；
  總量超過位元組上限時從最久沒用的開始丟。
- 只在記憶體，不寫硬碟。
環境變數：SEMANTIC_COMPUTE_CACHE_TTL_S（預設 300 秒；0＝關閉）、SEMANTIC_COMPUTE_CACHE_MAX（預設 1000 筆）、
SEMANTIC_COMPUTE_CACHE_MAX_BYTES（預設 64 MB）、SEMANTIC_COMPUTE_CACHE_MAX_ENTRY_BYTES（預設 1 MB，超過不快取）。
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import os
import pickle
import threading
import time
from collections import OrderedDict
from typing import Any, Callable

DEFAULT_TTL_S = 300
DEFAULT_MAX = 1000
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_ENTRY_BYTES = 1024 * 1024
WAIT_S = 120.0     # 同 key 有人在算時最多等多久；等不到就自己算

# ToolHook 在呼叫期間設定：呼叫者摘要（可雜湊的 tuple）；None＝沒有身分脈絡，不快取
_CALLER: contextvars.ContextVar[tuple | None] = contextvars.ContextVar("semantic_cache_caller", default=None)
# ToolHook 在呼叫期間設定一個 dict；命中時寫入 {"hit": True}，稽核紀錄標 cache: hit
_MARK: contextvars.ContextVar[dict | None] = contextvars.ContextVar("semantic_cache_mark", default=None)


def ttl_s() -> float:
    try:
        return max(0.0, float(os.environ.get("SEMANTIC_COMPUTE_CACHE_TTL_S", DEFAULT_TTL_S)))
    except ValueError:
        return float(DEFAULT_TTL_S)


def max_entries() -> int:
    try:
        return max(0, int(os.environ.get("SEMANTIC_COMPUTE_CACHE_MAX", DEFAULT_MAX)))
    except ValueError:
        return DEFAULT_MAX


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        return default


def max_bytes() -> int:
    return _int_env("SEMANTIC_COMPUTE_CACHE_MAX_BYTES", DEFAULT_MAX_BYTES)


def max_entry_bytes() -> int:
    return _int_env("SEMANTIC_COMPUTE_CACHE_MAX_ENTRY_BYTES", DEFAULT_MAX_ENTRY_BYTES)


def set_caller(summary: tuple | None):
    return _CALLER.set(summary)


def reset_caller(tok) -> None:
    _CALLER.reset(tok)


def caller() -> tuple | None:
    return _CALLER.get()


def set_mark(d: dict | None):
    return _MARK.set(d)


def reset_mark(tok) -> None:
    _MARK.reset(tok)


def _env_fingerprint() -> str:
    """整個環境變數的指紋：連線字串、遮罩設定等改了就不共用（只在同一行程內改環境變數時才會變，通常是測試）。"""
    h = hashlib.sha256()
    for k, v in sorted(os.environ.items()):
        h.update(k.encode("utf-8", "surrogatepass") + b"\0" + v.encode("utf-8", "surrogatepass") + b"\0")
    return h.hexdigest()


def norm_args(args: dict) -> str | None:
    """參數正規化成 JSON 字串（鍵排序）；含不能 JSON 化的值回 None（不快取）。拼法不同就不共用（寧可不命中）。"""
    try:
        return json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return None


class ComputeCache:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._data: OrderedDict[tuple, tuple[float, bytes]] = OrderedDict()
        self._inflight: dict[tuple, threading.Event] = {}
        self.generation = 0
        self.bytes = 0          # 目前存的序列化位元組總數
        self._bound: Any = None  # 和世代成對的物件（Tools 的 Store；T66V-1）
        self.hits = 0
        self.misses = 0

    def clear(self, bound: Any = None) -> None:
        """語意換了：整包清掉，世代加一（之前開始、還在算的結果不會寫進來）。
        bound：換上的新 Store，和新世代在同一把鎖內一起記下，pair() 一次取出（T66V-1）。"""
        with self._lock:
            self.generation += 1
            self._data.clear()
            self.bytes = 0
            self._bound = bound

    def pair(self) -> tuple[Any, int]:
        """(clear 時記下的 Store, 當時的世代)：一定是同一次換 Store 的那一對。"""
        with self._lock:
            return self._bound, self.generation

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def key(self, package: str, today: str, args: dict) -> tuple | None:
        who = caller()
        if who is None or ttl_s() <= 0 or max_entries() <= 0:
            return None
        a = norm_args(args)
        if a is None:
            return None
        from .auth import fine_grain_restricted
        return (package, who, bool(fine_grain_restricted()), today, a, _env_fingerprint())

    def _get(self, k: tuple, gen: int) -> dict | None:
        ent = self._data.get((gen,) + k)
        if ent is None:
            return None
        at, val = ent
        if self.clock() - at >= ttl_s():
            del self._data[(gen,) + k]
            self.bytes -= len(val)
            return None
        self._data.move_to_end((gen,) + k)
        return val

    def get_or_compute(self, k: tuple | None, fn: Callable[[], dict], before_hit: Callable[[], bool] | None = None,
                       generation: int | None = None) -> dict:
        """k 為 None：不快取，直接算。before_hit 回 False 時不用快取（例如連線權限檢查沒過），改走一般路徑。
        generation：呼叫端和 Store 一起取得的世代（pair()）；和目前世代不同＝Store 已換掉，不讀也不寫快取（T66V-1）。"""
        if k is None:
            return fn()
        owner = False
        hit_bytes = None
        while True:
            with self._lock:
                gen = self.generation
                if generation is not None and generation != gen:
                    hit = None
                    break
                val = self._get(k, gen)
                if val is not None:
                    self.hits += 1
                    hit_bytes = val          # 鎖內只取位元組，鎖外 loads（T78V-3）
                    break
                ev = self._inflight.get((gen,) + k)
                if ev is None:
                    ev = self._inflight[(gen,) + k] = threading.Event()
                    owner = True
                    self.misses += 1
                    hit = None
                    break
            if not ev.wait(WAIT_S):        # 有人在算同一個 key：等它算完再查一次
                return fn()
        if hit_bytes is not None:
            hit = pickle.loads(hit_bytes)
        if not owner and hit is None:      # Store 已換掉（世代不符）：直接算，不碰快取
            return fn()
        if hit is not None:
            if before_hit is not None:
                try:
                    ok = before_hit()
                except Exception:  # noqa: BLE001 — 檢查失敗就當沒命中，讓一般路徑回錯誤
                    ok = False
                if not ok:
                    return fn()
            m = _MARK.get()
            if m is not None:
                m["hit"] = True
            return hit
        try:
            out = fn()
            if isinstance(out, dict) and not out.get("error") and "error" not in out:
                try:
                    stored = pickle.dumps(out, protocol=pickle.HIGHEST_PROTOCOL)
                except Exception:  # noqa: BLE001 — 不能序列化就不快取
                    stored = None
                if stored is not None and len(stored) <= min(max_entry_bytes(), max_bytes()):
                    with self._lock:
                        if self.generation == gen:
                            old = self._data.pop((gen,) + k, None)
                            if old is not None:
                                self.bytes -= len(old[1])
                            self._data[(gen,) + k] = (self.clock(), stored)
                            self.bytes += len(stored)
                            cap, cap_b = max_entries(), max_bytes()
                            while self._data and (len(self._data) > cap or self.bytes > cap_b):
                                _, (_, v) = self._data.popitem(last=False)
                                self.bytes -= len(v)
            return out
        finally:
            with self._lock:
                self._inflight.pop((gen,) + k, None)
            ev.set()


def user_summary(u: Any) -> tuple:
    """授權設定檔裡一個使用者的整筆設定（frozen dataclass 的欄位）；權限一改摘要就不同。"""
    from dataclasses import astuple, is_dataclass
    if u is None:
        return ("(none)",)
    if is_dataclass(u):
        return ("user",) + tuple(repr(x) for x in astuple(u))
    return ("user", repr(u))

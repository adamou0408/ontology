"""SQL 分析的共用入口（T-071，D-136）。

會用 sqlglot 或自寫掃描分析 SQL 的步驟（guard、query 放行後的 tables_in_sql／rule_warnings、遮罩的名稱層級、
sql_uses_param、compute／fanout／deploy 解析指標 SQL）都經過這裡，在獨立的工作行程裡跑：
- 每次請求的分析總時間有上限（SEMANTIC_ANALYZE_TIMEOUT_S，預設 3 秒；server 的每個工具呼叫是一次請求，
  沒有請求範圍時每次呼叫各算一次）。逾時就殺掉那個工作行程（下一次呼叫再補一個），回「查詢太複雜，無法在時限內檢查，
  拒絕執行」（AnalysisTimeout，是 RejectedSQL：fail closed）。
- 跨行程只傳字串與小結果（判定、訊息、表名清單、遮罩欄位置），不傳 sqlglot 物件。語意物件的 SQL 要在本行程用語法樹時
  （compute 改寫指標 SQL），先在工作行程裡「試解析」一次，時限內解析得完才在本行程解析（parse_one；同一段只試一次）。
- 工作行程是獨立的直譯器（subprocess，不從多執行緒的 server 行程 fork；只有一條執行緒的行程才直接 fork，
  例如命令列）：啟動時載入 sqlglot 與各方言、
  gc.collect()＋gc.freeze()（T-054），分析本身不碰 GC。被殺之後在背景補一個，下一個請求不必等它啟動。
- SEMANTIC_ANALYZE_INPROCESS=1（或 set_inprocess(True)，單元測試用）時在呼叫端的行程直接執行，沒有時限；
  上線預設一定是工作行程。

另有單一 token 長度上限（guard 前，SEMANTIC_MAX_TOKEN_CHARS 預設 4,000；字串常數另設 SEMANTIC_MAX_STRING_CHARS，
預設不另限，只受整段長度上限）。
"""
from __future__ import annotations

import atexit
import gc
import importlib
import os
import pickle
import re
import sys
import threading
import time
from contextlib import contextmanager

from .sources import RejectedSQL

TIMEOUT_S = 3.0
WAIT_S = 30.0                 # 等空閒工作行程最多幾秒（不算進分析時限）
MAX_TOKEN_CHARS = 4_000
TOO_COMPLEX = "查詢太複雜，無法在時限內檢查，拒絕執行；請簡化查詢"

# 工作行程能執行的分析（名稱 → 模組:函式）。這些函式（與它們呼叫的 helper，見 PARSE_ALLOWED）只在工作行程
# （或 in-process 模式）裡執行；tests/test_t071.py 靜態檢查 sqlglot 的 parse／tokenize 只出現在這些函式與本模組裡。
TASKS = {
    "guard": "semantic_mcp.analysis:_guard_task",
    "masked_columns": "semantic_mcp.masking:_masked_columns_local",
    "sql_table_hits": "semantic_mcp.sqltables:_sql_table_hits",
    "norm_contains": "semantic_mcp.sqltables:_norm_contains",
    "sql_uses_param": "semantic_mcp.store:_sql_uses_param_local",
    "vet_parse": "semantic_mcp.analysis:_vet_parse",
    "probe": "semantic_mcp.analysis:_probe",
}
# 可以呼叫 sqlglot.parse／parse_one／tokenize 的函式（模組 → 最外層函式名；巢狀函式跟著外層）
PARSE_ALLOWED = {
    "sources": {"_guard_local", "_guard", "_unseen_risky", "_split_risky", "_plain_chain",
                "_ansi_reading_ambiguous"},   # T-069：只由 _guard 呼叫（工作程序內）
    "masking": {"_masked_columns_local"},
    "sqltables": {"_sql_table_hits"},
    "store": {"_sql_uses_param_local"},
}

class AnalysisTimeout(RejectedSQL):
    """分析超過時限（工作行程已被殺掉）：當成拒絕。"""


class AnalysisFailed(RejectedSQL):
    """工作行程意外結束（記憶體不足等）：當成拒絕。"""


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, default))
    except ValueError:
        return default
    return v if v > 0 else default


def timeout_s() -> float:
    """每次請求的分析總時限（秒）。"""
    return _env_float("SEMANTIC_ANALYZE_TIMEOUT_S", TIMEOUT_S)


def total_wall_s() -> float:
    """一次 call 的總 wall 上限（等空閒工作行程＋啟動／補行程＋分析）；預設 時限＋5 秒（SEMANTIC_ANALYZE_TOTAL_S）。"""
    return _env_float("SEMANTIC_ANALYZE_TOTAL_S", timeout_s() + 5.0)


def inprocess_warning() -> str | None:
    """上線不該用 SEMANTIC_ANALYZE_INPROCESS=1（沒有時限）；設了就回警告文字。"""
    if os.environ.get("SEMANTIC_ANALYZE_INPROCESS") == "1":
        return "警告：SEMANTIC_ANALYZE_INPROCESS=1：SQL 分析在 server 行程內執行、沒有時限（T-071）；只供開發測試，上線請拿掉。"
    return None


def _workers() -> int:
    return max(1, int(_env_float("SEMANTIC_ANALYZE_WORKERS", min(4, os.cpu_count() or 1))))


_IN_WORKER = False
_INPROCESS_OVERRIDE: bool | None = None


def set_inprocess(on: bool | None) -> None:
    """單元測試用：True＝在呼叫端行程直接執行（不設時限）；None＝看 SEMANTIC_ANALYZE_INPROCESS。"""
    global _INPROCESS_OVERRIDE
    _INPROCESS_OVERRIDE = on


def inprocess() -> bool:
    if _IN_WORKER:
        return True
    if _INPROCESS_OVERRIDE is not None:
        return _INPROCESS_OVERRIDE
    return os.environ.get("SEMANTIC_ANALYZE_INPROCESS") == "1"


# ------------------------------------------------------------ 每次請求的時間預算

_local = threading.local()


@contextmanager
def request():
    """一次請求（server 的一次工具呼叫）：裡面所有分析共用一份時限。巢狀時以最外層為準。"""
    if getattr(_local, "left", None) is not None:
        yield
        return
    _local.left = timeout_s()
    try:
        yield
    finally:
        _local.left = None


def _budget() -> float:
    left = getattr(_local, "left", None)
    return timeout_s() if left is None else left


def _spend(dt: float) -> None:
    if getattr(_local, "left", None) is not None:
        _local.left = max(0.0, _local.left - dt)


# ------------------------------------------------------------ 工作行程

def _resolve(task: str):
    mod, name = TASKS[task].split(":")
    return getattr(importlib.import_module(mod), name)


_BOOT = ("import json, sys; sys.path[:] = json.loads(sys.argv[1]); "
         "from semantic_mcp.analysis import _worker_main; _worker_main(int(sys.argv[2]), int(sys.argv[3]))")


def _die_with_parent() -> None:
    """主行程結束（包括被 kill -9）時工作行程跟著結束，不留下空轉的行程：背景執行緒每秒看一次父行程還在不在。
    （不用 PR_SET_PDEATHSIG：它跟的是開行程的那條執行緒，背景補行程的執行緒結束就會誤殺。）"""
    parent = os.getppid()

    def watch():
        while True:
            time.sleep(1)
            if os.getppid() != parent:
                os._exit(0)
    threading.Thread(target=watch, daemon=True, name="parent-watch").start()


def _worker_main(rfd: int, wfd: int) -> None:
    """工作行程（獨立的直譯器，不 fork 多執行緒的 server 行程）：載入分析模組與 sqlglot 方言、凍結 heap，
    然後一次處理一個請求：(task, args, env) → ("ok", 結果) 或 ("exc", 例外)。"""
    import signal
    from multiprocessing.connection import Connection
    global _IN_WORKER
    _die_with_parent()
    signal.signal(signal.SIGINT, signal.SIG_IGN)     # Ctrl-C 由主行程處理
    _IN_WORKER = True
    rx, tx = Connection(rfd, writable=False), Connection(wfd, readable=False)
    for t in TASKS:
        _resolve(t)
    import sqlglot
    for d in _DIALECTS:
        sqlglot.parse_one("SELECT a FROM t WHERE b = 1", read=d)
    gc.collect()
    gc.freeze()          # 啟動時的物件（sqlglot、方言、語意模組）不再被老年代回收掃（T-054）；分析本身不碰 GC
    try:
        tx.send_bytes(pickle.dumps(("ready", os.getpid())))
    except (BrokenPipeError, OSError):      # 主行程已走（或放棄這個工作行程）：靜靜結束，不印 traceback（T71V-2）
        os._exit(0)
    while True:
        try:
            task, args, env = rx.recv()
        except (EOFError, OSError):
            return
        for k in [k for k in os.environ if k.startswith("SEMANTIC_") and k not in env]:
            del os.environ[k]
        os.environ.update(env)
        try:
            out = ("ok", _resolve(task)(*args))
        except BaseException as e:  # noqa: BLE001  例外原樣帶回（帶不回就帶型別與訊息）
            out = ("exc", e)
        try:
            data = pickle.dumps(out)
            pickle.loads(data)          # 主行程解得回來才送（例外類別的建構參數不合時改送型別與訊息）
        except Exception as e:  # noqa: BLE001
            data = pickle.dumps(("err", type(out[1] if out[0] == "exc" else e).__name__,
                                 str(out[1] if out[0] == "exc" else e)))
        tx.send_bytes(data)


_DIALECTS = ["postgres", "mysql", "sqlite", "tsql", "oracle", "trino", "athena", "duckdb", None]
START_S = 60.0          # 工作行程啟動（載入 sqlglot）最多等幾秒


class _Forked:
    """fork 出來的工作行程（介面同 subprocess.Popen 用到的 kill／wait）。"""

    def __init__(self, r1: int, w1: int, r2: int, w2: int):
        pid = os.fork()
        if pid == 0:                    # 子行程：只跑工作迴圈，結束時直接 _exit（不跑呼叫端的 atexit、不 flush 它的緩衝）
            code = 0
            try:
                os.close(w1)
                os.close(r2)
                _worker_main(r1, w2)
            except BaseException:  # noqa: BLE001
                code = 1
            finally:
                os._exit(code)
        self.pid = pid

    def kill(self) -> None:
        import signal
        try:
            os.kill(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def wait(self, timeout=None) -> None:
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass


class _Worker:
    def __init__(self):
        import json
        import subprocess
        from multiprocessing.connection import Connection
        r1, w1 = os.pipe()     # 主行程 → 工作行程
        r2, w2 = os.pipe()     # 工作行程 → 主行程
        try:
            if hasattr(os, "fork") and threading.active_count() == 1:
                # 只有一條執行緒（命令列、測試的子行程第一次呼叫）：fork 安全，省掉新直譯器重新載入模組的 1 秒左右
                self.proc = _Forked(r1, w1, r2, w2)
            else:          # 多執行緒（server）：不 fork，開新的直譯器
                self.proc = subprocess.Popen([sys.executable, "-c", _BOOT, json.dumps(sys.path), str(r1), str(w2)],
                                             pass_fds=(r1, w2), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                             close_fds=True)
        except BaseException:
            for fd in (r1, w1, r2, w2):
                os.close(fd)
            raise
        os.close(r1)
        os.close(w2)
        self.tx, self.rx = Connection(w1, readable=False), Connection(r2, writable=False)
        try:
            if not self.rx.poll(START_S):
                raise RuntimeError("SQL 檢查的工作行程沒有在時限內啟動")
            self.rx.recv_bytes()
        except BaseException:
            self.kill()
            raise

    def kill(self) -> None:
        try:
            self.proc.kill()
            self.proc.wait(5)
        except Exception:  # noqa: BLE001
            pass
        for c in (self.tx, self.rx):
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


class _Pool:
    def __init__(self):
        self.cv = threading.Condition()
        self.idle: list[_Worker] = []
        self.count = 0           # 存在（閒置＋使用中＋啟動中）的工作行程數
        self.starting = 0
        self.kills = 0

    def acquire(self, deadline: float | None = None) -> _Worker:
        end = time.monotonic() + WAIT_S
        if deadline is not None:
            end = min(end, deadline)
        with self.cv:
            # 沒有閒置的：有一個正在啟動（例如被殺後在背景補）就等它，否則還沒滿額才自己開一個
            while not self.idle and (self.count >= _workers() or self.starting):
                left = end - time.monotonic()
                if left <= 0:
                    raise RejectedSQL("SQL 檢查的工作行程都在忙，請稍後再試")
                self.cv.wait(left)
            if self.idle:
                return self.idle.pop()
            self.count += 1
            self.starting += 1
        try:
            return _Worker()
        except BaseException:
            with self.cv:
                self.count -= 1
                self.cv.notify_all()
            raise
        finally:
            with self.cv:
                self.starting -= 1
                self.cv.notify_all()

    def release(self, w: _Worker, ok: bool) -> None:
        if ok:
            with self.cv:
                self.idle.append(w)
                self.cv.notify()
            return
        w.kill()
        with self.cv:
            self.count -= 1
            self.kills += 1
            self.cv.notify_all()
        threading.Thread(target=self.refill, daemon=True, name="semantic-analyze-refill").start()

    def refill(self) -> None:
        """補一個工作行程（被殺之後在背景補，下一個請求不必等它啟動）。"""
        with self.cv:
            if self.count >= _workers():
                return
            self.count += 1
            self.starting += 1
        w = None
        try:
            w = _Worker()
        except Exception:  # noqa: BLE001  補不起來：下一個請求自己再開
            pass
        with self.cv:
            self.starting -= 1
            if w is None:
                self.count -= 1
            else:
                self.idle.append(w)
            self.cv.notify_all()

    def shutdown(self) -> None:
        with self.cv:
            ws, self.idle = self.idle, []
            self.count -= len(ws)
        for w in ws:
            w.kill()


_pool = _Pool()
atexit.register(_pool.shutdown)


def start(wait: bool = False) -> None:
    """server 啟動時呼叫：在背景開好工作行程（每個要載入 sqlglot 與方言，約 1–2 秒 CPU），之後的請求不必等。
    還在啟動時來的請求等它們（不算進分析時限）。wait：等全部開好才回傳。"""
    if inprocess():
        return
    ts = [threading.Thread(target=_pool.refill, daemon=True, name="semantic-analyze-start") for _ in range(_workers())]
    for t in ts:
        t.start()
    if wait:
        for t in ts:
            t.join()


def shutdown() -> None:
    _pool.shutdown()


def stats() -> dict:
    return {"workers": _pool.count, "idle": len(_pool.idle), "killed": _pool.kills}


def call(task: str, *args):
    """在工作行程裡執行 TASKS[task](*args)，回傳結果（或原樣丟出它的例外）。
    超過這次請求剩下的時限就殺掉工作行程、丟 AnalysisTimeout。"""
    if inprocess():
        return _resolve(task)(*args)
    left = _budget()
    if left <= 0:
        raise AnalysisTimeout(TOO_COMPLEX)
    env = {k: v for k, v in os.environ.items() if k.startswith("SEMANTIC_")}
    deadline = time.monotonic() + total_wall_s()        # 等工作行程＋啟動＋分析的總 wall 上限（T71V-4）
    w = _pool.acquire(deadline)
    if time.monotonic() >= deadline:                     # 等到或開好時已超過總上限：不分析，fail closed
        _pool.release(w, True)
        raise RejectedSQL("SQL 檢查的工作行程都在忙，請稍後再試")
    t0 = time.monotonic()
    ok = False
    try:
        try:
            w.tx.send((task, args, env))
            if not w.rx.poll(min(left, max(0.0, deadline - t0))):
                raise AnalysisTimeout(TOO_COMPLEX)
            out = pickle.loads(w.rx.recv_bytes())
        except (EOFError, OSError, pickle.UnpicklingError) as e:
            raise AnalysisFailed(f"SQL 檢查的工作行程意外結束（{type(e).__name__}），拒絕執行") from None
        ok = True
    finally:
        _spend(time.monotonic() - t0)
        _pool.release(w, ok)
    if out[0] == "ok":
        return out[1]
    if out[0] == "exc":
        raise out[1]
    raise RejectedSQL(f"SQL 檢查失敗（{out[1]}）：{out[2]}")


# ------------------------------------------------------------ 工作行程裡的分析

_STRING_TYPES = ("STRING", "NATIONAL_STRING", "RAW_STRING", "BYTE_STRING", "HEX_STRING", "BIT_STRING",
                 "HEREDOC_STRING", "UNICODE_STRING")


def _limit(name: str, default: int) -> int:
    try:
        v = int(os.environ.get(name, default))
    except ValueError:
        return default
    return v if v > 0 else default


def max_token_chars() -> int:
    """單一 token（識別字、數字、關鍵字…）最多幾個字元（SEMANTIC_MAX_TOKEN_CHARS，預設 4,000）。"""
    return _limit("SEMANTIC_MAX_TOKEN_CHARS", MAX_TOKEN_CHARS)


def max_string_chars() -> int:
    """單一字串常數最多幾個字元（SEMANTIC_MAX_STRING_CHARS；預設不另限，等於整段上限）。"""
    from .sources import max_sql_chars
    return _limit("SEMANTIC_MAX_STRING_CHARS", max_sql_chars())


def _long_token(sql: str, dialect: str | None) -> str:
    """斷詞（照 sqlglot 對這個方言的預設讀法）後超過長度上限的第一個 token；斷詞失敗交給 guard。"""
    import sqlglot

    from .sources import _PARAM, parse_dialect
    cap, scap = max_token_chars(), max_string_chars()
    if len(sql) <= min(cap, scap):
        return ""
    # 先便宜地篩：超長的 token 只可能是一段沒有空白的字，或引號／括號包起來的識別字（字串常數有另設上限時也看引號）
    quotes = "\"`[" + ("'$" if len(sql) > scap else "")
    if not re.search(r"\S{%d}" % (cap + 1), sql) and not any(q in sql for q in quotes):
        return ""
    try:
        toks = sqlglot.tokenize(_PARAM.sub("NULL", sql), read=parse_dialect(dialect))
    except Exception:  # noqa: BLE001
        return ""
    for t in toks:
        string = t.token_type.name in _STRING_TYPES
        n = len(t.text)
        if n > (scap if string else cap):
            kind = "字串常數" if string else "詞（識別字、數字或關鍵字）"
            lim = scap if string else cap
            env = "SEMANTIC_MAX_STRING_CHARS" if string else "SEMANTIC_MAX_TOKEN_CHARS"
            return f"第 {t.line} 行有一個 {n:,} 字元的{kind}，超過上限 {lim:,}（{env}），拒絕執行"
    return ""


def _guard_task(sql: str, dialect: str | None, sql_mode: str | None) -> str:
    from .sources import _guard_local, max_sql_chars
    if len(sql) <= max_sql_chars() and (msg := _long_token(sql, dialect)):
        raise RejectedSQL(msg)
    return _guard_local(sql, dialect, sql_mode)


def _vet_parse(sql: str, read) -> bool:
    """試解析一次（結果丟掉）：時限內解析得完回 True；解析錯誤也算「解析得完」（呼叫端自己解析時會得到同一個錯誤）。"""
    import sqlglot
    try:
        sqlglot.parse_one(sql, read=read)
    except Exception:  # noqa: BLE001
        pass
    return True


def _probe(what: str = "") -> dict:
    """診斷與測試：工作行程的 pid、GC 凍結數、是否在工作行程裡。"""
    if what == "sleep":
        time.sleep(60)
    if what == "spin":
        while True:
            pass
    return {"pid": os.getpid(), "frozen": gc.get_freeze_count(), "in_worker": _IN_WORKER,
            "gc_enabled": gc.isenabled(), "env": {k: v for k, v in os.environ.items() if k.startswith("SEMANTIC_")}}


# ------------------------------------------------------------ 指標 SQL：試解析後在本行程解析

_vetted: set[tuple[str, str | None]] = set()
_VETTED_MAX = 4096


def parse_one(sql: str, read=None):
    """sqlglot.parse_one(sql, read=read)，但先在工作行程裡確認時限內解析得完（同一段只確認一次）；
    超過時限丟 AnalysisTimeout。給要在本行程用語法樹的地方（compute、fanout、deploy；指標 SQL 已通過治理）。"""
    import sqlglot
    key = (sql, read if isinstance(read, str) or read is None else repr(read))
    if not inprocess() and key not in _vetted:
        call("vet_parse", sql, read)
        if len(_vetted) >= _VETTED_MAX:
            _vetted.clear()
        _vetted.add(key)
    return sqlglot.parse_one(sql, read=read)

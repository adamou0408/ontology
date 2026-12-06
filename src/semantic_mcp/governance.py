"""P2 建置與治理工具（T-006；architecture 3.9、3.11、5；D-015）。

AI 只經 MCP 就能新增、修改、停用、刪除語意；人經 MCP 核可。所有寫入都：
1. 先用元模型驗證（Store 以 overrides 載入「套用變更後」的語意，比對新增的錯誤＋SQL 實際執行），通過才寫檔；
2. 一律成為待核可：新物件存成 draft；改「已生效」（approved／deprecated）的物件時，變更另存
   `<語意目錄>/.drafts/<語意包>/<id>.yaml`，現行版本在核可前照常生效；
3. 記錄在 `<語意目錄>/.history/<語意包>/<id>.jsonl`（版本號、時間、身分、動作、完整內容），可 revert。

核可（approve）先跑驗收題，有題目從對變錯就拒絕並列出；語意包 package.yaml 的 approvals_required
決定要幾個不同身分；同一人核可同一版兩次無效。

身分只從環境變數 SEMANTIC_USER 讀（stdio 一人一個 server 行程；之後換公司登入，D-016）；
沒有身分時拒絕所有寫入，讀取類工具照常可用。

驗收題「分數」不需要作答 agent：每一題檢查 (a) uses 都解析得到且已核可（停用的沿 replaced_by 找替代品）、
(b) uses 的參照閉包裡沒有驗證錯誤、(c) 套用在 uses 上的規則（有 sql_any 的）標準答案 gold 都有含、
(d) 原本套用且 gold 含有的規則沒有消失、(e) gold 可執行且有結果。這是「語意與標準答案是否一致」的判定。
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import inspect
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

try:                                   # POSIX：跨行程的檔案鎖；沒有 fcntl（Windows）就只有行程內的鎖
    import fcntl
except ImportError:                    # pragma: no cover
    fcntl = None

from .check import check_sql, draft_rule_problems, perf_warnings
from .matching import FEEDBACK_DIR
from .meta import REGISTRY, Semantic
from .sources import (clean, columns as physical_columns, compute_url_for, may_execute, quote, run, safe_error,
                      sample_sql, url_for)
from .derived import unapproved_terms
from .store import (SNAPSHOT_MODE_MISSING, Problem, Store, norm_sql, pick_package, pick_source,
                    snapshot_mode_problems, source_dialect)

HISTORY = ".history"
DRAFTS = ".drafts"
EFFECTIVE = ("approved", "deprecated")       # 已生效（或曾生效）的狀態：改它要另存草稿
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_\-]*")    # 語意包名稱與 id；一律 fullmatch（不用 $，結尾換行也擋）
NO_USER = "沒有身分，拒絕寫入：請在啟動 MCP server 的環境設定 SEMANTIC_USER（之後改用公司登入）"
PROFILE_SAMPLE = 10_000
LOCK_FILE = ".lock"
MAX_PAYLOAD_ENV = "SEMANTIC_MAX_PAYLOAD_BYTES"
DEFAULT_MAX_PAYLOAD = 65_536
GIT_COMMIT_ENV = "SEMANTIC_GIT_COMMIT"
STRUCTURAL_KINDS = frozenset({"source", "table", "field", "semantic_type", "codeset", "relation", "document"})
EMPTY_EVAL = "驗收題是空的，不能核可"
RATIO_DENOMINATOR = "denominator"   # aggregate: ratio 的分母欄（慣例；D-037 之後改衍生比率）
APPROVE_EVAL_ENV = "SEMANTIC_APPROVE_EVAL"   # all：核可時跑全部驗收題；預設只跑受影響的（T-020）
UNTESTED = "沒有任何驗收題用到 {id}（含參照閉包），這次核可沒有回歸保護；建議先補一題驗收題"
log = logging.getLogger("semantic_mcp.governance")


def valid_name(x: Any) -> bool:
    return isinstance(x, str) and _ID.fullmatch(x) is not None


def norm_user(user: str | None) -> str | None:
    """身分正規化：NFKC、去掉零寬等格式字元（Cf）、去頭尾空白、不分大小寫（Alice 與 alice 是同一人；T12V-06）。"""
    u = "".join(c for c in unicodedata.normalize("NFKC", user or "") if unicodedata.category(c) != "Cf")
    u = u.strip().casefold()
    return u or None


def _fresh(method):
    """每個工具呼叫前，語意目錄在磁碟上變了（別的行程寫入、手動編輯）就重新載入。"""
    @functools.wraps(method)
    def wrapper(self, *a, **kw):
        self.refresh()
        return method(self, *a, **kw)
    return wrapper


def _writer(arg: str):
    """寫入工具：先看磁碟，再拿語意包的鎖（R-11），鎖內再看一次磁碟後才執行。
    arg 是決定語意包的參數：「package」（propose）或「id」（其他寫入工具，用 id 所在的語意包）。"""
    def deco(method):
        sig = inspect.signature(method)

        @functools.wraps(method)
        def wrapper(self, *a, **kw):
            if (d := self._denied()):          # 沒有身分：不拿鎖、不碰任何檔案
                return d
            self.refresh()
            try:
                args = sig.bind(self, *a, **kw).arguments
            except TypeError:
                return method(self, *a, **kw)
            pkg = (args.get("package") or self.package) if arg == "package" else self._pkg_of(args.get(arg))
            if not valid_name(pkg) or not (self.root / pkg).is_dir():   # 不存在的語意包：不在磁碟上留下鎖檔
                pkg = self.package
            with self._locked(pkg):
                if self.authorize is not None:   # HTTP：鎖內、refresh 後用解析出的語意包再檢查一次權限（V-03）
                    now = (args.get("package") or self.package) if arg == "package" else self._pkg_of(args.get(arg))
                    if (d := self.authorize(method.__name__, now)):
                        return d
                return method(self, *a, **kw)
        return wrapper
    return deco


def _hash(content: dict | None) -> str | None:
    if content is None:
        return None
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def dump(obj: Semantic) -> dict:
    """物件 → 寫進 YAML 的內容（省略預設值，但 id、name、status 一定寫）。"""
    d = obj.model_dump(mode="json", exclude_defaults=True)
    return {"id": obj.id, "name": obj.name, "status": obj.status, **{k: v for k, v in d.items()
                                                                     if k not in ("id", "name", "status")}}


def _atomic_write(path: Path, text: str):
    """原子寫入：寫到同目錄的暫存檔、fsync、os.replace；當機也不會留下寫一半的檔案。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    _fsync_dir(path.parent)


def _fsync_dir(d: Path):
    with contextlib.suppress(OSError):          # 有些檔案系統不支援對目錄 fsync
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write_yaml(path: Path, data: dict):
    _atomic_write(path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False))


def max_payload() -> int:
    try:
        return max(1, int(os.environ.get(MAX_PAYLOAD_ENV, DEFAULT_MAX_PAYLOAD)))
    except ValueError:
        return DEFAULT_MAX_PAYLOAD


def _too_big(what: str, data: Any) -> dict | None:
    """propose／update 的內容太大就拒絕（R-22）。"""
    try:
        n = len(json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"))
    except (TypeError, ValueError) as e:
        return {"error": f"{what} 不是可序列化的內容：{e}"}
    limit = max_payload()
    if n > limit:
        return {"error": f"{what} 太大（{n} bytes，上限 {limit} bytes，環境變數 {MAX_PAYLOAD_ENV}）；"
                         "語意物件應該精簡，長文請放在文件（document）裡引用", "too_large": True}
    return None


# ---------------------------------------------------------------- 每個語意包一把鎖（R-11）

class _PkgLock:
    def __init__(self, path: Path):
        self.path = path
        self.rlock = threading.RLock()     # 同一行程的執行緒之間（SDK 用 worker thread 跑同步工具）
        self.depth = 0                     # 可重入：同一執行緒巢狀呼叫只拿一次檔案鎖
        self.fh = None


_LOCKS: dict[str, _PkgLock] = {}
_LOCKS_GUARD = threading.Lock()


@contextlib.contextmanager
def package_lock(root: Path, package: str):
    """語意包的獨佔鎖：行程內 threading.RLock＋跨行程 fcntl.flock（<語意目錄>/<語意包>/.lock）。
    讀取—驗證—寫入、版本號「讀最大值再加一」、approve 的整段都在鎖裡。"""
    root = Path(root)
    pdir = root / package
    if not valid_name(package):
        raise ValueError(f"不合法的語意包名稱：{package!r}")
    path = pdir / LOCK_FILE if pdir.is_dir() else root / f"{LOCK_FILE}-{package}"
    key = os.path.abspath(path)
    with _LOCKS_GUARD:
        lk = _LOCKS.setdefault(key, _PkgLock(path))
    with lk.rlock:
        if lk.depth == 0:
            fh = open(path, "a+")  # noqa: SIM115
            if fcntl is not None:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                except BaseException:
                    fh.close()
                    raise
            lk.fh = fh
        lk.depth += 1
        try:
            yield
        finally:
            lk.depth -= 1
            if lk.depth == 0 and lk.fh is not None:
                with contextlib.suppress(OSError):
                    if fcntl is not None:
                        fcntl.flock(lk.fh.fileno(), fcntl.LOCK_UN)
                lk.fh.close()
                lk.fh = None


# ---------------------------------------------------------------- 自動 git commit（R-18）

def _git(cwd: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=30, env=env)


def git_commit(root: Path, package: str, message: str, user: str | None) -> bool:
    """SEMANTIC_GIT_COMMIT=1 時，把語意包目錄與它的 .history、.drafts 提交到語意目錄所在的 git repo。
    任何失敗只記 log，不影響工具結果；回傳是否真的提交了。"""
    if os.environ.get(GIT_COMMIT_ENV, "0") != "1":
        return False
    try:
        root = Path(root)
        top = _git(root, "rev-parse", "--show-toplevel")
        if top.returncode != 0:
            log.warning("%s=1 但 %s 不在 git repo 裡，略過自動提交：%s", GIT_COMMIT_ENV, root, top.stderr.strip())
            return False
        paths = []
        for p in (root / package, root / HISTORY / package, root / DRAFTS / package):
            rel = os.path.relpath(p, root)
            if p.exists() or _git(root, "ls-files", "--", rel).stdout.strip():
                paths.append(rel)
        if not paths:
            return False
        excl = [f":(exclude,glob)**/{LOCK_FILE}", ":(exclude,glob)**/*.tmp"]
        add = _git(root, "add", "-A", "-f", "--", *paths, *excl)
        if add.returncode != 0:
            log.warning("自動提交 git add 失敗：%s", add.stderr.strip())
            return False
        changed = _git(root, "diff", "--cached", "--name-only", "--relative", "-z", "--", *paths).stdout
        files = [f for f in changed.split("\0") if f]
        if not files:
            return False                               # 沒有變更
        env = dict(os.environ)
        if _git(root, "config", "user.email").returncode != 0:
            env.setdefault("GIT_COMMITTER_NAME", "semantic-mcp")
            env.setdefault("GIT_COMMITTER_EMAIL", "semantic-mcp@localhost")
        who = user or "semantic-mcp"
        res = _git(root, "commit", "-q", "-m", message, f"--author={who} <{who}@semantic-mcp>", "--", *files,
                   env=env)
        if res.returncode != 0:
            log.warning("自動提交 git commit 失敗：%s", (res.stderr or res.stdout).strip())
            return False
        return True
    except Exception as e:  # noqa: BLE001  備份失敗不能讓工具失敗
        log.warning("自動提交失敗：%s", e)
        return False


def _value(v: Any) -> Any:
    from .server import jsonable
    return jsonable(v)


class Governance:
    """建置與治理工具的邏輯；每個方法回傳 JSON 可序列化的 dict。錯誤以 {"error": ...} 回傳，不丟例外。"""

    def __init__(self, root: Path | str, package: str | None = None, user: str | None = None,
                 eval_file: Path | str | None = None, tools=None, store: Store | None = None):
        """package 沒給時：tools 的語意包 > 環境變數 SEMANTIC_PACKAGE > 唯一的語意包（多個時丟 ValueError）。"""
        self.root = Path(root)
        self._user = norm_user(user)
        self.eval_file = Path(eval_file) if eval_file else self.root.parent / "eval" / "questions.yaml"
        self.tools = tools                    # server.Tools：寫入後同步換成新的 Store
        self.store = store or (tools.store if tools is not None else Store(self.root))
        self.package = pick_package(self.store, package or (tools.package if tools is not None else None))
        self._fp = self._fingerprint()

    authorize = None  # 寫入權限掛勾（auth.ToolHook.authorize_write）：(工具, 語意包) → 拒絕的 dict 或 None
    identity = None   # 身分掛勾（T-010b）：有設時每次呼叫取「目前連線」的身分（HTTP 模式來自 token），不用 SEMANTIC_USER

    @property
    def user(self) -> str | None:
        return norm_user(self.identity()) if self.identity is not None else self._user

    @user.setter
    def user(self, value: str | None):
        self._user = norm_user(value)

    @classmethod
    def from_env(cls, tools=None) -> "Governance":
        root = tools.store.root if tools is not None else Path(os.environ.get("SEMANTIC_ROOT", "semantics"))
        return cls(root, None, os.environ.get("SEMANTIC_USER"),
                   os.environ.get("SEMANTIC_EVAL") or None, tools=tools)

    _SKIP_DIRS = frozenset({HISTORY, DRAFTS, ".git", FEEDBACK_DIR})   # FEEDBACK_DIR：context 的未命中紀錄（T-009）

    def _fingerprint(self) -> str:
        """語意目錄的指紋：每個檔案的路徑、修改時間（ns）、大小。
        不掃 .history、.drafts、.git 與鎖檔（R-16）：Store 不讀它們（待核可與歷史每次都直接讀磁碟），
        掃了只會讓指紋隨歷史變長而變慢、並讓別的行程每次寫歷史都觸發不必要的重新載入。"""
        h = hashlib.sha256()
        if not self.root.is_dir():
            return h.hexdigest()
        top = str(self.root)
        entries = []
        for dirpath, dirnames, filenames in os.walk(top):
            if dirpath == top:
                dirnames[:] = [d for d in dirnames if d not in self._SKIP_DIRS]
            for name in filenames:
                if name == LOCK_FILE or name.startswith(LOCK_FILE + "-") or name.endswith(".tmp"):
                    continue
                f = os.path.join(dirpath, name)
                try:
                    st = os.stat(f)
                except OSError:
                    continue
                entries.append(f"{os.path.relpath(f, top)}|{st.st_mtime_ns}|{st.st_size}")
        for e in sorted(entries):
            h.update(e.encode() + b"\n")
        return h.hexdigest()

    def reload(self):
        self.store = Store(self.root)
        self._fp = self._fingerprint()
        if self.tools is not None:
            self.tools.store = self.store

    def refresh(self):
        """磁碟上的語意變了才重新載入（server 每個工具呼叫前都會叫）。"""
        if self._fingerprint() != self._fp:
            self.reload()

    # ------------------------------------------------------------ 路徑與紀錄

    def _full(self, id: str) -> str | None:
        """id → 全名：現有物件、待核可草稿或歷史紀錄裡找得到的（已刪除的物件也能 revert）。"""
        if not isinstance(id, str) or not id:
            return None
        cand = id if "." in id else f"{self.package}.{id}"
        pkg, _, oid = cand.partition(".")
        if not (valid_name(pkg) and valid_name(oid)):   # 先驗名稱，才拼路徑（防路徑穿越）
            return None
        full = self.store.resolve(id, self.package) or (id if id in self.store.objects else None)
        if full:
            return full
        if (self.root / HISTORY / pkg / f"{oid}.jsonl").exists() or (self.root / DRAFTS / pkg / f"{oid}.yaml").exists():
            return cand
        return None

    def _split(self, full: str) -> tuple[str, str]:
        pkg, _, oid = full.partition(".")
        if not (valid_name(pkg) and valid_name(oid)):
            raise ValueError(f"不合法的語意名稱：{full!r}")
        return pkg, oid

    def _rel(self, full: str, kind: str) -> str:
        if full in self.store.files:
            return self.store.files[full].relative_to(self.root).as_posix()
        pkg, oid = self._split(full)
        return f"{pkg}/{REGISTRY[kind].folder}/{oid}.yaml"

    def _hist_path(self, full: str) -> Path:
        pkg, oid = self._split(full)
        return self.root / HISTORY / pkg / f"{oid}.jsonl"

    def _draft_path(self, full: str) -> Path:
        pkg, oid = self._split(full)
        return self.root / DRAFTS / pkg / f"{oid}.yaml"

    def _history(self, full: str) -> list[dict]:
        p = self._hist_path(full)
        if not p.exists():
            return []
        return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def _last_version(self, full: str) -> int:
        return max((e.get("version", 0) for e in self._history(full)), default=0)

    def _record(self, full: str, action: str, content: dict | None, kind: str, **extra) -> int:
        """記一筆會改變內容的寫入；回傳新版本號。
        物件第一次經 MCP 修改時（之前手寫、沒有紀錄），先記一筆 baseline 保存原本的內容，才能還原回去。"""
        if full in self.store.objects and not any("content" in e for e in self._history(full)):
            self._append(full, {"version": self._last_version(full) + 1, "at": _now(), "by": self.user,
                                "action": "baseline",
                                "kind": self.store.objects[full].kind, "content": dump(self.store.objects[full])})
        version = self._last_version(full) + 1
        self._append(full, {"version": version, "at": _now(), "by": self.user, "action": action, "kind": kind,
                            **extra, "content": content})
        return version

    def _append(self, full: str, entry: dict):
        p = self._hist_path(full)
        p.parent.mkdir(parents=True, exist_ok=True)
        new = not p.exists()
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())      # .history 是唯一的核可稽核紀錄（R-18）
        if new:
            _fsync_dir(p.parent)

    # ------------------------------------------------------------ 鎖與提交

    def _pkg_of(self, id: Any, package: str | None = None) -> str:
        """這次寫入要鎖哪個語意包：id 全名所在的語意包；決定不了就用 package 或這個 server 的語意包。"""
        if isinstance(id, str) and id:
            full = self._full(id)
            if full:
                return full.partition(".")[0]
            if "." in id and valid_name(id.partition(".")[0]):
                return id.partition(".")[0]
        return package if valid_name(package) else self.package

    @contextlib.contextmanager
    def _locked(self, package: str):
        """拿到語意包的鎖後再看一次磁碟（等鎖期間別的行程可能已寫入）。"""
        with package_lock(self.root, package):
            self.refresh()
            yield

    def _commit(self, full: str, action: str, version: int | None = None):
        pkg = full.partition(".")[0]
        msg = f"semantic: {action} {full}" + (f" v{version}" if version else "") + f" by {self.user or '?'}"
        git_commit(self.root, pkg, msg, self.user)

    def _pending(self, full: str) -> dict | None:
        """待核可的變更：.drafts 裡的另存草稿，或狀態仍是 draft 的物件本身。"""
        dp = self._draft_path(full)
        if dp.exists():
            return yaml.safe_load(dp.read_text(encoding="utf-8"))
        obj = self.store.objects.get(full)
        if obj is not None and obj.status == "draft":
            return {"action": "propose", "kind": obj.kind, "version": self._last_version(full),
                    "final_status": "approved", "content": dump(obj), "live": True}
        return None

    def _approvals(self, full: str, version: int) -> list[str]:
        """這一版已核可的身分（版本一變，之前的核可就不算）。"""
        out = []
        for e in self._history(full):
            if e.get("action") == "approve" and not e.get("effective") and e.get("version") == version:
                who = norm_user(e.get("by"))
                if who and who not in out:
                    out.append(who)
        return out

    def _authors(self, full: str) -> list[str]:
        """待核可變更的作者：上次生效以來寫過內容（propose／update／deprecate／delete／revert）的身分。"""
        out: list[str] = []
        for e in self._history(full):
            act = e.get("action")
            if act == "approve":
                if e.get("effective"):
                    out = []
                continue
            if act == "baseline":
                continue
            who = norm_user(e.get("by"))
            if who and who not in out:
                out.append(who)
        return out

    def _last_at(self, full: str) -> str | None:
        hist = self._history(full)
        return hist[-1].get("at") if hist else None

    def _denied(self) -> dict | None:
        return {"error": NO_USER, "denied": True} if not self.user else None

    # ------------------------------------------------------------ 驗證

    def _try(self, overrides: dict[str, dict | None], focus: set[str]) -> tuple[Store, list[str]]:
        """套用變更後重新載入；回傳 (試算的 Store, 新增的錯誤)。focus 的 SQL 會實際執行。"""
        cand = Store(self.root, overrides)
        before = {str(p) for p in self.store.errors()}
        new = [str(p) for p in cand.errors() if str(p) not in before]
        # snapshot_mode 的宣告錯誤（載入時只是 warning）：存檔的物件本身有就擋下，不等到 compute 才失敗（T43V-5）
        for f in sorted(focus & set(cand.objects)):
            for m in snapshot_mode_problems(cand.objects[f], cand.dialect_of(f)):
                if m.startswith(SNAPSHOT_MODE_MISSING):   # 沒宣告：不給單一建議，列三種模式與判斷問題（D-122）
                    from .compute import snapshot_suggestion
                    m += "。" + snapshot_suggestion(cand, f)["why"]
                new.append(f"{f}：{m}")
        if not new:
            new += [str(p) for p in check_sql(cand, only=focus & set(cand.objects))]
        return cand, new

    def _with_meta(self, out: dict, store: Store | None = None, full: str | None = None) -> dict:
        s = store or self.store
        if full and full in s.objects:
            out["gaps"] = [p.message for p in s.gaps() if p.where == full]
            out["warnings"] = [p.message for p in s.warnings() if p.where == full or p.where == self._where(s, full)]
            # 草稿規則＋草稿指標一起先檢查 sql_any（T-017）：提醒，不擋寫入
            out["warnings"] += [p.message if p.where == full else str(p) for p in draft_rule_problems(s, only={full})]
        return out

    @staticmethod
    def _where(store: Store, full: str) -> str:
        return store.files[full].relative_to(store.root).as_posix() if full in store.files else full

    # ------------------------------------------------------------ propose / update / deprecate / delete

    @_writer("package")
    def propose(self, kind: str, id: str, data: dict, package: str | None = None, source: str = "conversation") -> dict:
        if (d := self._denied()):
            return d
        if (big := _too_big("data", data)):
            return big
        package = self.package if package is None else package
        if kind not in REGISTRY:
            return {"error": f"不認得的種類 {kind}；可用：{'、'.join(sorted(REGISTRY))}"}
        if package not in self.store.packages:
            return {"error": f"沒有語意包 {package}；有的：{'、'.join(sorted(self.store.packages))}"}
        if not valid_name(package):
            return {"error": "語意包名稱不合法"}
        if not valid_name(id):
            return {"error": "id 只能用英數字、底線、連字號，且不得含「.」，開頭要是英文字母"}
        full = f"{package}.{id}"
        rel = f"{package}/{REGISTRY[kind].folder}/{id}.yaml"
        if full in self.store.objects or (self.root / rel).exists() or self._draft_path(full).exists():
            return {"error": f"{full} 已存在；要修改請用 update"}
        data = dict(data or {})
        if data.get("id", id) != id:
            return {"error": "data 裡的 id 和參數 id 不同"}
        note = []
        if data.get("status", "draft") != "draft":
            note.append(f"status 一律存成 draft（你給的是 {data['status']}）；要生效請 approve")
        data.update(id=id, status="draft")
        if kind == "document":
            self._fill_doc_hash(package, data)
        if kind == "question" and not data.get("source"):   # 省略 source：語意包只看得到一個 Source 時寫明它（T-081-4）
            with contextlib.suppress(ValueError):
                data["source"] = pick_source(self.store, package)
        data["provenance"] = [*(data.get("provenance") or []), {"source": source, "by": self.user, "at": _now()}]
        cand, errors = self._try({rel: data}, {full})
        if errors:
            return {"ok": False, "id": full, "errors": errors, "note": "驗證沒過，沒有寫入任何檔案"}
        content = dump(cand.objects[full])
        _write_yaml(self.root / rel, content)
        version = self._record(full, "propose", content, kind, target="live")
        self.reload()
        return self._with_meta({"ok": True, "id": full, "version": version, "status": "draft",
                                "note": "已存成草稿，待核可（approve）後才生效", **({"notes": note} if note else {})},
                               full=full)

    def _change(self, full: str, action: str, content: dict | None, *, final_status: str | None = None,
                extra: dict | None = None) -> dict:
        """寫入一個變更：物件仍是 draft（或不存在）就直接改檔；已生效就另存 .drafts，等核可。"""
        live = self.store.objects.get(full)
        kind = (content or {}).get("kind") or (live.kind if live else None)
        content = {k: v for k, v in (content or {}).items() if k != "kind"} if content is not None else None
        rel = self._rel(full, kind)
        # 已生效的物件、以及任何停用（D-024 修正：停用一律要核可），變更都另存 .drafts
        effective = live is not None and (live.status in EFFECTIVE or action == "deprecate")
        if content is not None:  # 寫進檔案的狀態；核可後的狀態另記在 final_status
            content["status"] = "deprecated" if action == "deprecate" else "draft"
        cand, errors = self._try({rel: content}, {full})
        if errors:
            return {"ok": False, "id": full, "errors": errors, "note": "驗證沒過，沒有寫入任何檔案"}
        if content is not None:
            content = dump(cand.objects[full])
        if effective:
            prev = self._pending(full) if self._draft_path(full).exists() else None
            fs = final_status or (prev or {}).get("final_status") or (live.status if live.status in EFFECTIVE
                                                                       else "approved")
            base = (prev or {}).get("base_hash") if prev else _hash(dump(live))
            version = self._record(full, action, content, kind, target="draft", final_status=fs, **(extra or {}))
            _write_yaml(self._draft_path(full), {"action": action, "kind": kind, "version": version, "final_status": fs,
                                                 "base_hash": base, "by": self.user, "at": _now(),
                                                 "content": content})
            self.reload()
            return {"ok": True, "id": full, "version": version, "target": "draft", "pending_action": action,
                    "note": f"{full} 已生效，變更另存草稿；核可前現行版本照常生效"}
        if content is None:
            (self.root / rel).unlink(missing_ok=True)
        else:
            _write_yaml(self.root / rel, content)
        version = self._record(full, action, content, kind, target="live", **(extra or {}))
        self.reload()
        if action in ("delete", "revert"):     # 直接生效的刪除／還原（R-18）
            self._commit(full, action, version)
        return self._with_meta({"ok": True, "id": full, "version": version, "target": "live",
                                "status": content["status"] if content else "deleted"}, full=full)

    @_writer("id")
    def update(self, id: str, patch: dict) -> dict:
        if (d := self._denied()):
            return d
        if (big := _too_big("patch", patch)):
            return big
        full = self._full(id)
        if not full or full not in self.store.objects:
            return {"error": f"沒有這個語意物件：{id}"}
        patch = dict(patch or {})
        bad = sorted(set(patch) & {"id", "kind", "status"})
        if bad:
            return {"error": f"不能用 update 改 {'、'.join(bad)}：id 不可改；狀態只能經 approve／deprecate 改"}
        live = self.store.objects[full]
        rec = self._pending(full) if self._draft_path(full).exists() else None
        base = dict(rec["content"]) if rec and rec.get("content") else dump(live)
        for k, v in patch.items():
            if v is None:
                base.pop(k, None)
            else:
                base[k] = v
        if live.kind == "document" and "sha256" not in patch and ("path" in patch or not base.get("sha256")):
            base.pop("sha256", None)          # 換了檔案或沒有雜湊：依檔案重算（T-012）
            self._fill_doc_hash(self._split(full)[0], base)
        return self._change(full, "update", {**base, "kind": live.kind})

    def _fill_doc_hash(self, package: str, data: dict) -> None:
        """文件沒給 sha256 時依 path 指到的檔案（語意包的 docs/ 裡）算出來；檔案不在就留空，交給驗證回報。"""
        from .documents import sha256
        from .store import ASSET_FOLDER
        rel = data.get("path")
        if data.get("sha256") or not isinstance(rel, str) or not rel or not valid_name(package):
            return
        pdir = (self.root / package).resolve()
        p = (pdir / rel).resolve()
        if p.is_relative_to(pdir / ASSET_FOLDER) and p.is_file():
            data["sha256"] = sha256(p)

    @_writer("id")
    def deprecate(self, id: str, replaced_by: str) -> dict:
        if (d := self._denied()):
            return d
        full = self._full(id)
        if not full or full not in self.store.objects:
            return {"error": f"沒有這個語意物件：{id}"}
        if not (replaced_by or "").strip():
            return {"error": "停用要指定 replaced_by（替代的物件）"}
        live = self.store.objects[full]
        content = {**dump(live), "replaced_by": replaced_by, "kind": live.kind}
        return self._change(full, "deprecate", content, final_status="deprecated")

    @_writer("id")
    def delete(self, id: str) -> dict:
        if (d := self._denied()):
            return d
        full = self._full(id)
        if not full or full not in self.store.objects:
            return {"error": f"沒有這個語意物件：{id}"}
        ok, users = self.store.can_delete(full)
        if not ok:
            return {"ok": False, "id": full, "error": "還有物件引用它，不能刪除；可先改指到替代品，或改用 deprecate",
                    "impact": self._impact_list(full)}
        return self._change(full, "delete", None, final_status="deleted")

    def _impact_list(self, full: str) -> list[dict]:
        return [{"id": u, "via": p, "kind": self.store.objects[u].kind, "status": self.store.objects[u].status}
                for u, p in self.store.impact(full, transitive=True)]

    @_fresh
    def impact(self, id: str) -> dict:
        full = self._full(id)
        if not full or full not in self.store.objects:
            return {"error": f"沒有這個語意物件：{id}"}
        ok, _ = self.store.can_delete(full)
        return {"id": full, "impact": self._impact_list(full), "can_delete": ok,
                "questions": self._questions_touching(self.store, full)}

    # ------------------------------------------------------------ 驗收題（不需作答 agent）

    def _file_data(self) -> dict:
        """題目檔最上層（沒有題目檔回 {}；讀不了丟例外，由呼叫端回報）。"""
        if not self.eval_file.exists():
            return {}
        from .evaluation import load
        return load(self.eval_file) or {}

    def _package_questions(self, status: str = "approved", file_qs: list[dict] | None = None) -> list[dict]:
        """看得到的語意包裡、指定狀態的驗收題（T-081-4）；題號和題目檔撞的不算（題目檔為準，DQ-I4）。"""
        from .evaluation import id_collisions, package_questions
        qs = package_questions(self.store, self.store.visible(self.package), status)
        clash = {f for f, _ in id_collisions(self.store, file_qs if file_qs is not None
                                             else list(self._file_data().get("questions") or []))}
        return [q for q in qs if q["id"] not in clash]

    @staticmethod
    def _qdata(q: dict, data: dict) -> dict:
        """解析一題 Source 用的題目檔最上層：語意包題不套用題目檔的 package／source。"""
        return {} if q.get("origin") == "package" else data

    def _questions(self) -> list[dict]:
        """核可關卡與分數用的題目＝題目檔題 ∪ 可見語意包中已核可的題（DQ-I2）。"""
        fq = list(self._file_data().get("questions") or [])
        return [*fq, *self._package_questions(file_qs=fq)]

    def _eval_package(self, store: Store) -> str:
        """驗收題在哪個語意包解析 uses：題目檔的 package，沒寫就用這個 server 的語意包。"""
        from .evaluation import load
        try:
            pkg = (load(self.eval_file) or {}).get("package") if self.eval_file.exists() else None
        except Exception:  # noqa: BLE001  讀不了的題目檔在 _eval_unavailable 回報
            pkg = None
        return pkg if pkg in store.packages else self.package

    def _effective_uses(self, store: Store, q: dict) -> tuple[list[str], list[str]]:
        objs, reasons = [], []
        pkg = q.get("package") if q.get("package") in store.packages else self._eval_package(store)
        for u in q.get("uses") or []:
            full = store.resolve(u, pkg)
            if not full:
                reasons.append(f"uses 指到不存在的語意「{u}」")
                continue
            seen = {full}
            while store.objects[full].status == "deprecated" and store.objects[full].replaced_by:
                nxt = store.resolve(store.objects[full].replaced_by, store.package_of(full))
                if not nxt or nxt in seen:
                    break
                seen.add(nxt)
                full = nxt
            if store.objects[full].status != "approved":
                reasons.append(f"用到的 {full} 是 {store.objects[full].status}")
            objs.append(full)
        return objs, reasons

    def _questions_touching(self, store: Store, full: str, rules: bool = False) -> list[str]:
        """uses 的參照閉包含 full 的題目；rules=True（full 是規則）時，用到受它約束的物件的題目也算
        （與 _affected_questions 的重跑範圍一致，T-021 T20V-4）。"""
        out = []
        for q in self._questions():
            objs, _ = self._effective_uses(store, q)
            objs = [o for o in objs if o in store.objects]
            if any(full in store.closure(o) for o in objs) or \
                    (rules and any(full in store.rules_for(o) for o in objs)):
                out.append(q.get("id", "?"))
        return out

    def _affected_questions(self, cand: Store, full: str, kind: str) -> set[str] | None:
        """核可 full 會影響的驗收題（T-020）：核可前或核可後，題目 uses 的參照閉包含 full、
        或用到受 full（規則）約束的物件、或題目本身在 full（Source）上執行。
        SEMANTIC_APPROVE_EVAL=all 時回傳 None（全部重跑）。"""
        if os.environ.get(APPROVE_EVAL_ENV, "").strip().lower() == "all":
            return None
        from .evaluation import question_target
        try:
            data = self._file_data()
        except Exception:  # noqa: BLE001  讀不了的題目檔：全部重跑（由 score 回報）
            return None
        out: set[str] = set()
        for q in self._questions():
            qid = q.get("id", "?")
            for st in (self.store, cand):
                objs, _ = self._effective_uses(st, q)
                objs = [o for o in objs if o in st.objects]
                if any(full in st.closure(o) for o in objs):
                    out.add(qid)
                elif kind == "rule" and any(full in st.rules_for(o) for o in objs):
                    out.add(qid)
                elif kind == "source":
                    try:
                        if question_target(st, self._qdata(q, data), q, self.package)[1] == full:
                            out.add(qid)
                    except ValueError:
                        out.add(qid)      # 決定不了 Source：保守起見重跑
        return out

    def score(self, store: Store, *, sql_problems: list[Problem] | None = None, baseline: dict | None = None,
              gold_cache: dict | None = None, only: set[str] | None = None) -> dict[str, dict]:
        """每一題：語意與標準答案是否一致。回傳 {題號: {ok, reasons, rules}}。only：只算這些題號（None＝全部）。"""
        questions = [q for q in self._questions() if only is None or q.get("id", "?") in only]
        if not questions:
            return {}
        from .evaluation import question_target, question_url, rows
        data = self._file_data()
        gold_cache = {} if gold_cache is None else gold_cache
        file_to_full = {self._where(store, f): f for f in store.files}
        bad = {file_to_full.get(p.where, p.where) for p in [*store.errors(), *(sql_problems or [])]}
        out: dict[str, dict] = {}
        for q in questions:
            qid = q.get("id", "?")
            objs, reasons = self._effective_uses(store, q)
            closure: set[str] = set()
            for o in objs:
                closure |= set(store.closure(o))
            reasons += [f"{x} 有驗證錯誤" for x in sorted(closure & bad)]
            applied = set()          # 直接寫在 uses 的規則不算「套用」：題目可能正是在問規則的反面（Q19）
            for o in objs:
                applied |= set(store.rules_for(o))
            applied = {r for r in applied if store.objects[r].sql_any}
            try:                       # gold 跑在哪種資料庫：規則比對依方言掃描（T-021）
                gd = source_dialect(store.objects.get(question_target(store, self._qdata(q, data), q, self.package)[1]))
            except Exception:  # noqa: BLE001  判斷不了：兩種解讀都要成立（norm_sql 的 fail closed）
                gd = None
            g = norm_sql(q.get("gold") or "", gd)
            # D-071 延伸到 gold（T-024）：gold（去註解後）沒碰規則約束的表時不要求它的條件（例：分母在另一個 Source）
            applied_sql = {r for r in applied if store.sql_binds_rule(q.get("gold") or "", gd, r)}
            satisfied = {r for r in applied if any(norm_sql(f, gd) in g for f in store.objects[r].sql_any)}
            reasons += [f"套用規則 {r}，但標準答案沒有它的條件（{' 或 '.join(store.objects[r].sql_any)}）"
                        for r in sorted(applied_sql - satisfied)]
            if baseline and qid in baseline:
                reasons += [f"不再套用規則 {r}（標準答案需要它）" for r in sorted(set(baseline[qid]["rules"]) - applied)]
            try:                       # 每題在自己的 Source 上跑（T-012：題目可覆蓋 source／package）
                url, url_error = question_url(store, self._qdata(q, data), q, self.package), None
            except (RuntimeError, ValueError) as e:
                url, url_error = None, str(e)
            if url_error:
                reasons.append(url_error)
            else:
                key = (url, qid)
                if key not in gold_cache:
                    try:   # 這裡只需要知道 gold「有沒有結果」：只取第一列（R-08，不把整個結果拉回來）
                        gold_cache[key] = rows(url, q["gold"], cap=1, strict=False)
                    except Exception as e:  # noqa: BLE001
                        gold_cache[key] = f"gold SQL 錯誤：{safe_error(e)}"
                res = gold_cache[key]
                if isinstance(res, str):
                    reasons.append(res)
                elif not res or all(v is None for v in res[0]):
                    reasons.append("gold 沒有結果")
            out[qid] = {"ok": not reasons, "reasons": reasons, "rules": sorted(satisfied)}
        return out

    @_fresh
    def evaluate(self) -> dict:
        """用目前語意跑驗收題：gold 檢查（check_questions）＋語意與標準答案的一致性分數。"""
        from .evaluation import check_question_list, check_questions, collision_message, package_questions
        cache: dict = {}     # gold 只查一次：check_questions 查過的結果給 score 用（R-08）
        expect_bad: dict = {}   # T-044：gold 與 expect 不符的題目判紅
        try:
            file_qs = list(self._file_data().get("questions") or [])
            pkg_qs = self._package_questions(file_qs=file_qs)      # T-081-4：核可的語意包題一起算分
            drafts = package_questions(self.store, self.store.visible(self.package), "draft")
            if not self.eval_file.exists() and not pkg_qs and not drafts:
                return {"error": f"找不到驗收題 {self.eval_file}"}
            problems, n_file = ([], 0) if not self.eval_file.exists() else \
                check_questions(self.store, self.eval_file, self.package, gold_cache=cache, failing=expect_bad)
            problems += check_question_list(self.store, {}, pkg_qs, self.package, gold_cache=cache,
                                            failing=expect_bad)
        except Exception as e:  # noqa: BLE001
            return {"error": f"驗收題無法執行：{safe_error(e)}"}
        n = n_file + len(pkg_qs)
        file_ids = {str(q.get("id")) for q in file_qs if isinstance(q, dict)}
        draft_questions = []        # DQ-R6：草稿題只預覽，不算分；SQL 走受限連線＋query 遮罩
        for q in drafts:
            res = self._restricted_check(self.store, q)
            if (oid := q["id"].split(".", 1)[1]) in file_ids:
                res = {**res, "would_pass": False, "reasons": [collision_message(oid), *res["reasons"]]}
            draft_questions.append({"id": q["id"], **res})
        sc = self.score(self.store, gold_cache=cache)
        for qid, msgs in expect_bad.items():
            if qid in sc:
                sc[qid]["reasons"] = [*sc[qid]["reasons"], *msgs]
                sc[qid]["ok"] = False
        # T-081-7A：有作答呼叫（compute）的題目，實際執行並與 gold 比對（GC-R1、R5、R6）
        from .evaluation import compute_check
        data = self._file_data()
        questions = self._questions()
        today = os.environ.get("SEMANTIC_TODAY") or None
        for q in questions:
            qid = q.get("id", "?")
            if q.get("compute") is None or qid not in sc:
                continue
            if self._effective_uses(self.store, q)[1]:   # uses 有草稿／不存在：score 已列原因，只列一次
                continue
            msgs = [m for m in compute_check(self.store, self._qdata(q, data), q, self.package, cache, today)
                    if m not in sc[qid]["reasons"]]
            if msgs:
                sc[qid]["reasons"] = [*sc[qid]["reasons"], *msgs]
                sc[qid]["ok"] = False
        ok = sum(1 for r in sc.values() if r["ok"])
        mine = {f for f in self.store.objects if self.package is None or self.store.package_of(f) == self.package}
        perf = {"perf_warnings": w} if (w := self._perf(self.store, mine)) else {}   # T-067：只提示
        return {**perf, "questions": n, "sources": {"file": n_file, "package": len(pkg_qs)},
                "gold_ok": not problems, "gold_problems": [str(p) for p in problems],
                "score": f"{ok}/{len(sc)}", "passed": ok,
                "compute_checked": f"{sum(1 for q in questions if q.get('compute') is not None)}/{n}",
                "failing": [{"id": k, "reasons": v["reasons"]} for k, v in sc.items() if not v["ok"]],
                "draft_questions": draft_questions}

    def _restricted_check(self, store: Store, q: dict) -> dict:
        """未核可題目的 gold／naive 走 query 同一條路（url_for 受限連線、guard、遮罩；DQ-R6）。"""
        from .evaluation import draft_question_check, norm, question_target
        from .server import MAX_QUERY_ROWS, Tools
        try:
            pkg, src = question_target(store, {}, q, self.package)
        except ValueError as e:
            return {"gold_ok": False, "would_pass": False, "reasons": [str(e)]}
        tools = Tools(store, pkg, os.environ.get("SEMANTIC_TODAY") or None)

        def run_sql(sql: str):
            out = tools.query(sql, limit=MAX_QUERY_ROWS, source=src)
            if out.get("error"):
                return f"{str(out['error']).removeprefix('SQL 錯誤：')}（未核可的題目走受限連線，與 query 相同）"
            if out.get("truncated") or out.get("rows_omitted"):
                return f"結果超過 query 的列數或大小上限（{MAX_QUERY_ROWS} 列），請把題目的 SQL 先彙總"
            return [tuple(norm(v) for v in r) for r in out["rows"]]
        return draft_question_check(q, run_sql)

    def _question_gate(self, cand: Store, full: str) -> list[str]:
        """核可一題語意包題前確認它本身可信（DQ-R3、R4）：題號不撞題目檔、uses 解析得到、
        gold 有結果、有鑑別力、expect 相符。回傳拒絕原因（空＝通過）。"""
        from .evaluation import collision_message, question_dict
        try:
            file_ids = {str(q.get("id")) for q in self._file_data().get("questions") or [] if isinstance(q, dict)}
        except Exception as e:  # noqa: BLE001
            return [f"驗收題檔讀不了：{str(e).splitlines()[0]}"]
        oid = self._split(full)[1]
        if oid in file_ids:
            return [collision_message(oid)]
        q = question_dict(cand, full)
        bad = [f"uses 指到不存在的語意「{u}」" for u in q["uses"] if not cand.resolve(u, q["package"])]
        return bad + self._restricted_check(cand, q)["reasons"]

    @staticmethod
    def _perf(store: Store, only: set[str]) -> list[str]:
        """執行計畫健檢（T-067）的警告；健檢本身出錯也只回一行說明，不影響呼叫端。"""
        try:
            return perf_warnings(store, only)
        except Exception as e:  # noqa: BLE001
            return [f"效能健檢沒跑完：{safe_error(e)}"]

    # ------------------------------------------------------------ approve / pending

    @_fresh
    def _eval_unavailable(self, approving: str | None = None) -> str | None:
        """驗收題跑不了的原因（沒有題目檔、沒有題目、Source 還沒核可、資料庫連不上）；跑得了回傳 None。核可時一律 fail closed。
        還沒核可的 Source 不連線（may_execute；T-019，與 query／compute 一致），正在核可的那一個（approving）除外。"""
        try:
            data = self._file_data()
        except Exception as e:  # noqa: BLE001
            return f"驗收題檔讀不了：{str(e).splitlines()[0]}"
        file_qs = list(data.get("questions") or [])
        pkg_qs = self._package_questions(file_qs=file_qs)    # DQ-R7：題目檔不存在但有核可的語意包題也照常跑
        if not file_qs and not pkg_qs:
            if not self.eval_file.exists():
                return f"找不到驗收題 {self.eval_file}，不能核可（核可前必須先跑驗收題）"
            return EMPTY_EVAL
        from .evaluation import question_target
        srcs: list[str] = []
        for q in [*file_qs, *pkg_qs]:
            try:
                _, src = question_target(self.store, self._qdata(q, data), q, self.package)
            except ValueError as e:
                return f"驗收題 {q.get('id', '?')} 的 Source 無法決定，不能核可：{e}"
            if src not in srcs:
                srcs.append(src)
        for src in srcs:
            obj = self.store.objects[src]
            if not may_execute(obj) and src != approving:
                return f"驗收題的 Source {src} 狀態是 {obj.status}，還沒核可，不連線；請先核可這個 Source"
            try:
                run(compute_url_for(obj, self.store.root.parent), "SELECT 1")   # 驗收走 compute 連線（D-069）
            except Exception as e:  # noqa: BLE001
                return f"驗收題的資料庫（{src}）連不上，不能核可：{safe_error(e)}"
        return None

    def _no_questions(self) -> bool:
        """沒有題目檔，或題目檔讀得了但沒有題目（空白目錄起步時）。"""
        try:
            fq = list(self._file_data().get("questions") or [])
        except Exception:  # noqa: BLE001
            return False
        return not fq and not self._package_questions(file_qs=fq)   # 核可的語意包題也算（DQ-R7）

    @staticmethod
    def _sql_value(store: Store, full: str):
        """指標：依 aggregate 彙總 value_column；概念：列數。回傳數字，或錯誤字串。
        彙總在資料庫裡算（SELECT agg(欄) FROM (<sql>) q），只取回一列（R-08：不把明細整個拉回 server）。"""
        obj = store.objects[full]
        src = store.resolve(obj.source, store.package_of(full)) if getattr(obj, "source", None) else None
        if not src or not obj.sql:
            return "沒有 SQL 或 Source"
        if not may_execute(store.objects[src]):
            return f"Source {src} 還沒核可，不執行（T-015 I-11）"
        try:
            url = compute_url_for(store.objects[src], store.root.parent)   # 與 compute 同一條路（D-069）
            body = clean(obj.sql)
            expr = "COUNT(*)"
            if obj.kind == "metric":
                cols, _ = run(url, f"SELECT * FROM (\n{body}\n) q WHERE 1 = 0", limit=0)
                col = next((c for c in cols if c.lower() == obj.value_column.lower()), None)
                if obj.aggregate == "ratio":   # T-012：比率比較「分子和 ÷ 分母和」，不是 SUM(分子)
                    den = next((c for c in cols if c.lower() == RATIO_DENOMINATOR), None)
                    if col is None or den is None:
                        return f"比率指標的 sql 要輸出 {obj.value_column}（分子）與 {RATIO_DENOMINATOR}（分母）欄"
                    n, d = quote(url, col), quote(url, den)
                    expr = f"SUM({n}) * 1.0 / NULLIF(SUM({d}), 0)"
                elif col is not None:
                    c = quote(url, col)
                    expr = {"count": f"COUNT({c})", "count_distinct": f"COUNT(DISTINCT {c})",
                            "avg": f"AVG({c})"}.get(obj.aggregate, f"SUM({c})")
            _, rs = run(url, f"SELECT {expr} FROM (\n{body}\n) q", limit=1)
        except Exception as e:  # noqa: BLE001
            return f"SQL 錯誤：{safe_error(e)}"
        v = rs[0][0] if rs else None
        if v is None:
            return None if obj.kind == "metric" and obj.aggregate == "avg" else 0
        return v if isinstance(v, int) and not isinstance(v, bool) else float(v)

    def _result_change(self, full: str, cand: Store) -> dict | None:
        """被驗收題用到的指標／概念，SQL 結果在核可前後不同 → 回傳前後數字。"""
        if full not in self.store.objects or full not in cand.objects:
            return None
        old, new = self.store.objects[full], cand.objects[full]
        if old.kind not in ("metric", "concept") or not getattr(new, "sql", ""):
            return None
        if norm_sql(old.sql or "") == norm_sql(new.sql or "") or not self._questions_touching(self.store, full):
            return None
        from .evaluation import same
        a, b = self._sql_value(self.store, full), self._sql_value(cand, full)
        if a == b or (isinstance(a, (int, float)) and isinstance(b, (int, float)) and same(a, b)):
            return None
        how = {"metric": (f"SUM({old.value_column}) ÷ SUM({RATIO_DENOMINATOR})" if old.aggregate == "ratio"
                          else f"{old.aggregate}({old.value_column})"), "concept": "列數"}[old.kind]
        return {"measure": how, "before": a, "after": b, "questions": self._questions_touching(self.store, full)}

    def _on_disk(self, full: str, kind: str | None) -> tuple:
        """待核可變更在磁碟上的樣子（草稿檔與現行檔的原始位元組）；核可前後比對，確認驗收期間沒被改過。"""
        def read(p: Path):
            try:
                return p.read_bytes()
            except OSError:
                return None
        target = self.root / self._rel(full, kind) if kind in REGISTRY else None
        return read(self._draft_path(full)), read(target) if target else None

    @_writer("id")
    def approve(self, id: str, accept_change: bool = False, expected_version: int | None = None) -> dict:
        """expected_version（T-022 N-7）：核可人審過的版本；待核可的草稿已是別的版本（審完之後又被 update）就拒絕。"""
        if (d := self._denied()):
            return d
        full = self._full(id)
        if not full:
            return {"error": f"沒有這個語意物件：{id}"}
        rec = self._pending(full)
        if rec is None:
            return {"error": f"{full} 沒有待核可的變更"}
        seen = self._on_disk(full, rec.get("kind"))
        version = rec.get("version", 0)
        if expected_version is not None and not isinstance(expected_version, bool):
            try:
                want = int(expected_version)
            except (TypeError, ValueError):
                return {"ok": False, "id": full, "error": f"expected_version 要是整數（pending() 的 version），收到 {expected_version!r}"}
            if want != version:
                return {"ok": False, "id": full, "stale": True, "version": version,
                        "error": f"待核可的是第 {version} 版，不是你審過的第 {want} 版（之後又被修改過）；"
                                 "請用 pending()／history() 重看內容再核可"}
        elif isinstance(expected_version, bool):
            return {"ok": False, "id": full, "error": "expected_version 要是整數（pending() 的 version）"}
        prior = self._approvals(full, version)
        if self.user in prior:
            return {"ok": False, "id": full, "error": f"{self.user} 已核可過這一版（第 {version} 版）；同一人核可兩次無效，需要另一個身分"}
        pkg_meta = self.store.packages.get(self._split(full)[0])
        if pkg_meta is not None and pkg_meta.approvers is not None and self.user not in pkg_meta.approvers:
            return {"ok": False, "id": full, "denied": True,
                    "error": f"{self.user} 不在語意包 {self._split(full)[0]} 的核可人名單（package.yaml 的 approvers）"}
        if not rec.get("live") and "base_hash" in rec:   # compare-and-swap：草稿要建在目前生效的版本上
            live = self.store.objects.get(full)
            if rec["base_hash"] != (_hash(dump(live)) if live else None):
                return {"ok": False, "id": full, "stale": True,
                        "error": "已有新版本生效，這份草稿是建在舊版本上；請重新 update 後再核可"}
        kind = rec["kind"]
        if kind == "metric" and rec.get("final_status", "approved") == "approved" and \
                (bad := unapproved_terms(self.store, full, rec.get("content") or {})):
            # DM-R10（T-081-3A）：衍生指標核可前，所有項的指標都要已核可
            return {"ok": False, "id": full, "unapproved_terms": bad,
                    "error": f"衍生指標 {full} 的項還有指標沒核可：{'；'.join(bad)}；請先核可這些指標"}
        if (why := self._eval_unavailable(full)):
            # 起步（T-012）：還沒有任何驗收題時，「新的」結構類物件（Source、表、欄位、型別、代碼表、關聯、文件）可以先核可，
            # 標 untested；指標、概念、規則、函式仍要有驗收題（fail closed）。
            # 已生效物件的修改（例如換掉 Source 的 dev_url）一律要跑驗收題：題目檔路徑打錯不能變成後門（T12V-05）
            live = self.store.objects.get(full)
            is_new = live is None or live.status not in EFFECTIVE
            # 第一題語意包題（T-081-4）同理：沒有任何題目時也能核可，它自己的關卡見 _question_gate
            if not ((kind in STRUCTURAL_KINDS or kind == "question") and is_new and self._no_questions()):
                return {"ok": False, "id": full, "error": why}
        rel = self._rel(full, kind)
        final = rec.get("final_status", "approved")
        content = None if rec.get("content") is None or final == "deleted" else {**rec["content"], "status": final}
        if content is None and full in self.store.objects:
            ok, _ = self.store.can_delete(full)
            if not ok:
                return {"ok": False, "id": full, "error": "還有物件引用它，不能刪除", "impact": self._impact_list(full)}
        cand, errors = self._try({rel: content}, {full})
        if errors:
            return {"ok": False, "id": full, "errors": errors, "note": "核可後的語意驗證沒過，拒絕核可"}
        if kind == "question" and content is not None and final == "approved" and \
                (bad := self._question_gate(cand, full)):      # DQ-R3、R4（T-081-4）
            return {"ok": False, "id": full, "reasons": bad, "error": f"驗收題 {full} 不能核可：{'；'.join(bad)}"}
        # 驗收題：有題目從對變錯就拒絕
        focus = {full} if kind != "source" else set(cand.objects)
        cache: dict = {}
        scope = self._affected_questions(cand, full, kind)   # T-020：預設只重跑受影響的題目
        before = self.score(self.store, sql_problems=check_sql(self.store, only=focus & set(self.store.objects)),
                            gold_cache=cache, only=scope)
        after = self.score(cand, sql_problems=check_sql(cand, only=focus & set(cand.objects)), baseline=before,
                           gold_cache=cache, only=scope)
        broken = [{"id": q, "reasons": after[q]["reasons"]} for q in before
                  if before[q]["ok"] and q in after and not after[q]["ok"]]
        n_before = sum(r["ok"] for r in before.values())
        n_after = sum(r["ok"] for r in after.values())
        evaluation = {"before": f"{n_before}/{len(before)}", "after": f"{n_after}/{len(after)}",
                      "affected": self._questions_touching(cand if content is not None else self.store, full,
                                                           rules=kind == "rule"),
                      "scope": "all" if scope is None else "affected",
                      "rerun": sorted(before)}
        untested = {} if evaluation["affected"] or kind == "question" else \
            {"untested": True, "warning": UNTESTED.format(id=full)}
        evaluation.update(untested)
        if (untested and content is not None and kind == "metric" and pkg_meta is not None and pkg_meta.require_eval):
            return {"ok": False, "id": full, "untested": True, "evaluation": evaluation,
                    "error": f"語意包 {self._split(full)[0]} 設了 require_eval: true，沒有驗收題用到 {full} 的指標不得核可；"
                             "請先在驗收題檔補一題用到它的題目"}
        if broken:
            return {"ok": False, "id": full, "error": f"驗收題退步（{evaluation['before']} → {evaluation['after']}），拒絕核可",
                    "broken": broken, "evaluation": evaluation}
        if content is not None and (change := self._result_change(full, cand)):
            evaluation["result_change"] = change
            if not accept_change:
                return {"ok": False, "id": full, "needs_ack": True, "evaluation": evaluation,
                        "error": f"{full} 的 SQL 結果會改變（{change['measure']}：{change['before']} → {change['after']}），"
                                 f"驗收題 {'、'.join(change['questions'])} 用到它；確認是要改口徑，請用 approve(id, accept_change=true)"}
        # 執行計畫健檢（T-067）：只提示，不影響核可結果。放在「磁碟沒被改過」比對之前（T67V-2）：
        # 健檢最長約 35 秒，比對之後到寫檔之間只留微秒級空窗
        perf = {"perf_warnings": w} if content is not None and (w := self._perf(cand, {full})) else {}
        if self._on_disk(full, kind) != seen:   # 驗收期間草稿或現行版本被改了（例如沒走鎖的手動編輯）：不寫
            return {"ok": False, "id": full, "stale": True,
                    "error": "驗收期間這份待核可的變更（或現行版本）被改過了，拒絕核可；請重新 pending 確認內容後再核可"}
        if self.user in self._authors(full):     # T-012：作者不可核可自己的提案，不論 approvals_required
            return {"ok": False, "id": full, "denied": True, "evaluation": evaluation,
                    "error": f"{self.user} 寫過這份待核可的變更（驗收已跑完，結果見 evaluation），"
                             "作者不可核可自己的提案；請另一個身分核可"}
        approvals = [*prior, self.user]
        required = self.store.packages[self._split(full)[0]].approvals_required
        if len(approvals) < required:
            self._append(full, {"version": version, "at": _now(), "by": self.user, "action": "approve",
                                "effective": False, "approvals": approvals, "evaluation": evaluation,
                                **({"accepted_change": True} if "result_change" in evaluation else {})})
            return {"ok": True, "id": full, "effective": False, "approvals": f"{len(approvals)}/{required}",
                    "approved_by": approvals, "evaluation": evaluation, **untested, **perf,
                    "note": f"已核可 {len(approvals)}/{required}；{self._split(full)[0]} 需要另一個不同身分核可才生效"}
        target = self.root / rel
        if content is None:
            target.unlink(missing_ok=True)
        else:
            _write_yaml(target, dump(cand.objects[full]))
        self._draft_path(full).unlink(missing_ok=True)
        new_version = self._record(full, "approve", dump(cand.objects[full]) if content is not None else None, kind,
                                   effective=True, of_version=version, approvals=approvals, evaluation=evaluation,
                                   **({"accepted_change": True} if "result_change" in evaluation else {}))
        self.reload()
        self._commit(full, "approve", new_version)
        return {"ok": True, "id": full, "effective": True, "version": new_version, "status": final,
                "approvals": f"{len(approvals)}/{required}", "approved_by": approvals, "evaluation": evaluation,
                **untested, **perf}

    def _pending_ids(self) -> list[str]:
        out = []
        d = self.root / DRAFTS
        if d.is_dir():
            for f in sorted(d.glob("*/*.yaml")):
                out.append(f"{f.parent.name}.{f.stem}")
        for full, obj in self.store.objects.items():
            if obj.status == "draft" and full not in out:
                out.append(full)
        vis = set(self.store.visible(self.package))      # 只列看得到的語意包（V-02）
        return [f for f in out if f.partition(".")[0] in vis]

    def pending_count(self) -> int:
        try:
            self.refresh()
            return len(self._pending_ids())
        except Exception:  # noqa: BLE001  附註失敗不該讓工具本身失敗
            return 0

    @_fresh
    def pending(self) -> dict:
        items = []
        for full in self._pending_ids():
            rec = self._pending(full)
            if rec is None:
                continue
            required = self.store.packages.get(self._split(full)[0])
            approvals = self._approvals(full, rec.get("version", 0))
            authors = self._authors(full)      # T-020：上次生效以來寫過的身分（作者不可核可自己的提案）
            items.append({"id": full, "kind": rec["kind"], "action": rec["action"], "version": rec.get("version", 0),
                          "becomes": rec.get("final_status", "approved"),
                          "by": rec.get("by") or (authors[-1] if authors else None), "authors": authors,
                          "at": rec.get("at") or self._last_at(full),
                          "approved_by": approvals, "approvals_required": required.approvals_required if required else 1,
                          "name": (rec.get("content") or {}).get("name") or getattr(self.store.objects.get(full), "name", "")})
        return {"count": len(items), "items": items}

    # ------------------------------------------------------------ history / revert

    @_fresh
    def history(self, id: str) -> dict:
        full = self._full(id)
        if not full:
            return {"error": f"沒有這個語意物件：{id}"}
        entries = self._history(full)
        from .auth import fine_grain_restricted
        if fine_grain_restricted():   # 受 D-065 限制的身分：核可時 compute 連線算的前後值不給看（T-024 T23V-3）
            entries = [_strip_result_values(e) for e in entries]
        obj = self.store.objects.get(full)
        return {"id": full, "status": obj.status if obj else "deleted", "pending": self._pending(full) is not None,
                "entries": entries}

    @_writer("id")
    def revert(self, id: str, version: int) -> dict:
        if (d := self._denied()):
            return d
        full = self._full(id)
        if not full:
            return {"error": f"沒有這個語意物件：{id}"}
        hits = [e for e in self._history(full) if e.get("version") == int(version) and "content" in e]
        if not hits:
            return {"error": f"{full} 沒有第 {version} 版；用 history 看有哪些版本"}
        e = hits[-1]
        if e["content"] is None:
            return {"error": f"第 {version} 版是刪除，沒有內容可還原；要刪除請用 delete"}
        content = dict(e["content"])
        old = content.get("status", "approved")
        final = old if old in EFFECTIVE else "approved"
        return self._change(full, "revert", {**content, "kind": e["kind"]}, final_status=final,
                            extra={"reverted_to": int(version)})

    # ------------------------------------------------------------ profile

    @_fresh
    def profile(self, source: str | None, table: str, columns: list[str] | None = None,
                sample: int = PROFILE_SAMPLE) -> dict:
        """欄位統計（唯讀，最多取 sample 列）：非空比例、相異值數、前 20 常見值、最小最大、樣本 5 筆。"""
        from .server import Tools
        tools = Tools(self.store, self.package)
        try:
            src, url = tools._source_url(source)
        except RuntimeError as e:
            return {"error": str(e)}
        if src is None:
            return {"error": url}
        sem_table = None
        t_full = self.store.resolve(table, self.package)
        if t_full and self.store.objects[t_full].kind == "table":
            sem_table = t_full
            physical_name = self.store.objects[t_full].physical
        else:
            physical_name = table
        try:
            physical = physical_columns(url)
        except Exception as e:  # noqa: BLE001
            return {"error": f"讀不到資料庫結構：{safe_error(e)}"}
        cols_all = physical.get(physical_name.lower())
        if cols_all is None:
            return {"error": f"資料庫裡沒有表「{table}」"}
        if physical_name.lower() in getattr(physical, "clash", ()):   # T-055 T49V-3：不猜是哪一張，也不混在一起取樣
            return {"error": f"資料庫裡有多張只差大小寫的表「{physical_name}」，profile 分不出是哪一張；請改用 query 指定"}
        names = {c.lower(): c for c, _ in cols_all}
        if columns:
            missing = [c for c in columns if c.lower() not in names]
            if missing:
                return {"error": f"表 {physical_name} 沒有欄位：{'、'.join(missing)}"}
            pick = [names[c.lower()] for c in columns]
        else:
            pick = [c for c, _ in cols_all]
        sample = max(1, min(int(sample), 100_000))
        physical_name = physical.real.get(physical_name.lower(), physical_name)   # 加引號要用實際大小寫
        sql = sample_sql(url, physical_name, pick, sample)
        try:
            _, rs = run(url, sql)
        except Exception as e:  # noqa: BLE001
            return {"error": f"SQL 錯誤：{safe_error(e)}"}
        # 機密／個資欄位不回傳值（R-03，D-034；依表 T-049）。physical_name 是資料庫裡的實際表名（上面取樣用的那張），
        # 依實際名稱（等同加引號）對宣告，不再依未加引號的寫法轉小寫（T-055 T49V-3）
        sensitive = tools.sensitive_columns(src, physical_name)
        fields = {}
        if sem_table is None:
            sem_table = next((f for f, t in self.store.of_kind("table").items()
                              if t.physical.lower() == physical_name.lower()
                              and self.store.resolve(t.source, self.store.package_of(f)) == src), None)
        if sem_table:
            for ff, fo in self.store.of_kind("field").items():
                if self.store.resolve(fo.table, self.store.package_of(ff)) == sem_table:
                    fields[fo.column.lower()] = (ff, fo.meaning)
        types = dict(cols_all)
        n = len(rs)
        out_cols = []
        for i, c in enumerate(pick):
            vals = [r[i] for r in rs]
            nn = [v for v in vals if v is not None]
            blank = sum(1 for v in nn if isinstance(v, str) and not v.strip())
            cnt = Counter(_value(v) for v in nn)
            try:
                lo, hi = (min(nn), max(nn)) if nn else (None, None)
            except TypeError:
                lo, hi = min(map(str, nn)), max(map(str, nn))
            samples = []
            for v in nn:
                jv = _value(v)
                if jv not in samples:
                    samples.append(jv)
                if len(samples) == 5:
                    break
            col = {"column": c, "data_type": types.get(c), "non_null_ratio": round(len(nn) / n, 4) if n else None,
                   "blank": blank, "distinct": len(cnt),
                   "top": [{"value": v, "count": k} for v, k in cnt.most_common(20)],
                   "min": _value(lo), "max": _value(hi), "samples": samples}
            if c.lower() in fields:
                col["field"], col["meaning"] = fields[c.lower()]
            if c.lower() in sensitive:
                col.update({"top": [], "min": None, "max": None, "samples": [], "masked": True,
                            "note": "機密／個資欄位：不回傳實際值，只給筆數統計"})
            out_cols.append(col)
        return {"source": src, "table": physical_name, "semantic_table": sem_table, "sampled_rows": n,
                "sample_limit": sample, "sampled": n >= sample, "columns": out_cols,
                "note": "統計只來自抽樣（LIMIT）；只是線索，推斷出的代碼意思要寫成 draft 並請人核可"}

    # ------------------------------------------------------------ 文件（T-005 建議介面）

    def _doc(self, id: str) -> str | None:
        full = self.store.resolve(id, self.package)     # 只在可見範圍解析（V-01：不後備到所有語意包）
        return full if full and self.store.objects[full].kind == "document" else None

    @_fresh
    def list_documents(self, package: str | None = None) -> dict:
        from .documents import sha256
        from .meta import iter_content_hashes
        vis = self.store.visible(package or self.package)
        out = []
        for full, obj in self.store.of_kind("document").items():
            if self.store.package_of(full) not in vis:
                continue
            _, recorded, rel = next(iter_content_hashes(obj))
            path = self.store.asset_path(full, rel)
            d = {"id": full, "name": obj.name, "path": obj.path, "version": obj.version, "owner": obj.owner,
                 "status": obj.status, "cited_by": [u for u, _ in self.store.impact(full)]}
            if path and path.is_file():
                d["changed"] = bool(recorded) and recorded != sha256(path)
                try:
                    d["sections"] = len(self.store.sections(full))
                except Exception as e:  # noqa: BLE001
                    d["error"] = str(e)
            else:
                d["error"] = f"找不到檔案 {rel}"
            out.append(d)
        return {"documents": out}

    @_fresh
    def read_document(self, id: str, section: str | None = None) -> dict:
        from .collectors import cited_sections
        from .documents import find_section
        full = self._doc(id)
        if not full:
            vis = self.store.visible(self.package)
            docs = "、".join(d for d in self.store.of_kind("document") if self.store.package_of(d) in vis) or "（無）"
            return {"error": f"沒有這份文件：{id}；有的：{docs}"}
        try:
            secs = self.store.sections(full)
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}
        cited = cited_sections(self.store, full)
        if section is None:
            return {"id": full, "name": self.store.objects[full].name,
                    "sections": [{"id": s.id, "title": s.title, "cited_by": cited.get(s.id, [])} for s in secs]}
        s = find_section(secs, section)
        if s is None:
            return {"error": f"{full} 沒有段落「{section}」", "sections": [x.id for x in secs]}
        return {"document": full, "id": s.id, "title": s.title, "text": s.text, "cited_by": cited.get(s.id, [])}

    @_fresh
    def collect(self, doc_id: str) -> dict:
        from .collectors import collect
        try:
            return collect(self.store, "document", doc_id, pkg=self.package)
        except (KeyError, FileNotFoundError, ValueError) as e:
            return {"error": str(e).strip("'\"")}


def _strip_result_values(entry: dict) -> dict:
    """history 項目去掉 evaluation.result_change 的 before／after（compute 連線算出的值；草稿可能從未生效），
    保留 measure 與 questions，並註明已移除（T-024 T23V-3）。"""
    ev = entry.get("evaluation")
    if not isinstance(ev, dict) or not isinstance(ev.get("result_change"), dict):
        return entry
    rc = {k: v for k, v in ev["result_change"].items() if k not in ("before", "after")}
    rc["values_hidden"] = "你的角色看不到核可時算出的前後值（T-024）"
    return {**entry, "evaluation": {**ev, "result_change": rc}}

"""身分、角色與每包權限（T-010b；上線審查 R-01、R-02；D-029；T-012 角色分流 D-038、token 到期）。

HTTP 模式：每個請求要帶 `Authorization: Bearer <token>`；token 對到 SEMANTIC_AUTH_FILE 裡的一位使用者，
身分（寫入、核可記錄的 by）來自 token，不讀 SEMANTIC_USER。設定檔（YAML；只存 token 的 sha256，不存明文）：

  users:
    - name: alice
      token_sha256: 3b5d…（64 個十六進位字）
      role: analyst             # business／analyst／steward（可省略：省略且沒寫 tools 時可用全部工具，相容舊設定）
      tools: [search, get]      # 可省略；有寫就只能用這些工具（優先於 role）
      expires: YYYY-MM-DD       # 可省略；過了這天（當天結束）token 失效，回 401；也可寫到時間 YYYY-MM-DDTHH:MM:SS+08:00
      read: [core, sales]       # 可用讀取工具的語意包；server 主語意包（SEMANTIC_PACKAGE）要在裡面才能用任何工具
      propose: [sales]          # propose／update／deprecate／delete
      approve: [core]           # approve／revert
  （清單裡寫 "*" 代表全部語意包）

角色（D-038）：工具白名單與每包權限兩者都要通過才能用。
  business  不含自由 SQL（query）、profile、evaluate 與治理寫入工具；fanout 一定要給 target（T-018：拿掉 evaluate）
  analyst   全部讀取工具（含 query、profile、evaluate、collect）＋propose、update（只產生草稿，範圍看 propose 清單）；
            永遠不能 approve／revert／deprecate／delete，授權檔寫了 approve 也不行（載入時寫 config_warning；T-081-1）
  steward   全部工具（寫入仍看 propose／approve 的語意包清單）
T-022：不能用 query 的身分（business、沒有 query 的 tools 白名單）對讀到機密欄位的指標不能依細粒度維度 compute（D-065，
compute.py）；gaps 的未命中問句只給 analyst／steward；每個 token 每分鐘最多 SEMANTIC_RATE_LIMIT_PER_MIN 次（預設 120）。

設定檔改了會自動重新載入（依檔案的修改時間與大小）；新檔案有錯（YAML、欄位）時沿用上一版，在 stderr 警告並寫一筆
稽核紀錄（status config_error）。檔案被刪除、改名或讀不到時 fail closed：所有 token 都無效（T-018，T12V-03）；
`users: []`（空清單）也一樣全部停用並寫 config_error（T-021 V3-10）。
名稱一律正規化（NFKC、去掉零寬等格式字元、去頭尾空白、不分大小寫），正規化後重複就拒絕載入。

發 token：`python -m semantic_mcp token <name>`，印出 token（交給本人）與要貼進設定檔的 token_sha256。
stdio 模式不檢查權限（單人開發用），身分照舊來自 SEMANTIC_USER；兩種模式都寫稽核紀錄。
"""
from __future__ import annotations

import contextvars
import functools
import hashlib
import hmac
import inspect
import os
import re
import secrets
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

import yaml

PROPOSE_TOOLS = frozenset({"propose", "update", "deprecate", "delete"})
APPROVE_TOOLS = frozenset({"approve", "revert"})
WRITE_TOOLS = PROPOSE_TOOLS | APPROVE_TOOLS
RIGHTS = ("read", "propose", "approve")
ROLES = ("business", "analyst", "steward")
BUSINESS_EXCLUDED = frozenset({"query", "profile", "evaluate"}) | WRITE_TOOLS   # 其餘工具（含 compute）都可用
ANALYST_EXCLUDED = APPROVE_TOOLS | {"deprecate", "delete"}   # T-081-1：analyst 可 propose／update（草稿）
# analyst 被擋的工具在拒絕訊息後補的建議（T-081-1）
ANALYST_HINT = {"approve": "核可", "revert": "核可", "deprecate": "停用", "delete": "刪除"}
GAPS_QUESTION_ROLES = ("analyst", "steward")   # gaps 的未命中問句原文只給這兩個角色（T-022 N-5）
RATE_LIMIT_PER_MIN = 120                      # 每個 token 每分鐘最多幾次工具呼叫（SEMANTIC_RATE_LIMIT_PER_MIN；T-022 N-9）
FIELDS = frozenset({"name", "token_sha256", "role", "tools", "expires", *RIGHTS})
_SHA = re.compile(r"[0-9a-f]{64}")


class AuthConfigError(ValueError):
    pass


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> tuple[str, str]:
    """新 token 與它的 sha256。"""
    tok = secrets.token_urlsafe(32)
    return tok, hash_token(tok)


def strip_format_chars(s: str) -> str:
    """去掉 Unicode 格式字元（類別 Cf：零寬空白、零寬連接字、BOM、方向控制…）；它們看不見，卻會變成另一個身分（T12V-06）。"""
    return "".join(c for c in s if unicodedata.category(c) != "Cf")


def norm_name(name: str) -> str:
    """和治理身分（governance.norm_user）同一套正規化：NFKC、去格式字元、去頭尾空白、不分大小寫（V-06）。"""
    return strip_format_chars(unicodedata.normalize("NFKC", name)).strip().casefold()


def _expiry(v: Any, where: str) -> date | datetime | None:
    if v is None:
        return None
    if isinstance(v, (date, datetime)):
        return v
    if isinstance(v, str):
        s = v.strip()
        try:
            return datetime.fromisoformat(s) if ("T" in s or " " in s) else date.fromisoformat(s)
        except ValueError:
            pass
    raise AuthConfigError(f"{where} 的 expires 要是日期（YYYY-MM-DD）或時間（YYYY-MM-DDTHH:MM:SS+08:00）")


@dataclass(frozen=True)
class User:
    name: str
    token_sha256: str
    read: tuple[str, ...] = ()
    propose: tuple[str, ...] = ()
    approve: tuple[str, ...] = ()
    role: str | None = None
    tools: tuple[str, ...] | None = None
    expires: date | datetime | None = None

    def can(self, right: str, package: str | None) -> bool:
        pkgs = getattr(self, right)
        return "*" in pkgs or (package is not None and package in pkgs)

    def allows(self, tool: str) -> bool:
        """工具白名單：tools 優先，其次 role；兩者都沒寫＝全部工具（相容舊設定）。"""
        if self.role == "analyst" and tool in ANALYST_EXCLUDED:   # T-081-1b（D-190）：AP-R3 優先於 tools
            return False
        if self.tools is not None:
            return tool in self.tools
        if self.role == "business":
            return tool not in BUSINESS_EXCLUDED
        if self.role == "analyst":
            return tool not in ANALYST_EXCLUDED
        return True

    def expired(self, now: datetime | None = None) -> bool:
        if self.expires is None:
            return False
        now = now or datetime.now().astimezone()
        if isinstance(self.expires, datetime):
            exp = self.expires if self.expires.tzinfo else self.expires.astimezone()
            return now >= exp
        return now.date() > self.expires          # 只寫日期：當天結束前都有效


class AuthFileUnreadable(AuthConfigError):
    """授權設定檔不存在或讀不到（刪除、改名、權限）：fail closed（T12V-03）。"""


class AuthEmpty(AuthConfigError):
    """users: 是空清單：設定錯誤，但不沿用上一版，全部 token 停用並寫稽核 config_error（T-021 V3-10）。"""


def _parse(p: Path) -> list[User]:
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise AuthFileUnreadable(f"讀不到授權設定檔 {p}：{e}") from e
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise AuthConfigError(f"讀不到授權設定檔 {p}（不是合法的 YAML）：{e}") from e
    items = raw.get("users") if isinstance(raw, dict) else None
    # 空清單、users:（null）、整份空白或只剩註解：意圖都是「全部撤銷」→ fail closed（T-021 V3-10、T-022 T21V-7）
    if (isinstance(items, list) and not items) or raw is None or (isinstance(raw, dict) and "users" in raw
                                                                  and items is None):
        raise AuthEmpty(f"授權設定檔 {p} 沒有任何使用者（users 是空的或整份空白）")
    if not isinstance(items, list):
        raise AuthConfigError(f"授權設定檔 {p} 要有 users: 清單")
    users, names, hashes = [], set(), set()
    for i, it in enumerate(items):
        where = f"{p} users[{i}]"
        if not isinstance(it, dict):
            raise AuthConfigError(f"{where} 要是 mapping")
        extra = set(it) - FIELDS
        if extra:
            raise AuthConfigError(f"{where} 有不認得的欄位：{'、'.join(sorted(extra))}")
        name = it.get("name")
        if not isinstance(name, str) or not name.strip():
            raise AuthConfigError(f"{where} 缺 name")
        name = norm_name(name)
        sha = str(it.get("token_sha256") or "").strip().lower()
        if not _SHA.fullmatch(sha):
            raise AuthConfigError(f"{where}（{name}）的 token_sha256 要是 64 個十六進位字（用 `python -m semantic_mcp token {name}` 產生）")
        if name in names:
            raise AuthConfigError(f"{where} 名稱重複（不分大小寫與頭尾空白）：{name}")
        if sha in hashes:
            raise AuthConfigError(f"{where}（{name}）的 token 和別人重複")
        rights = {}
        for r in RIGHTS:
            v = it.get(r) or []
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise AuthConfigError(f"{where}（{name}）的 {r} 要是語意包名稱清單")
            rights[r] = tuple(v)
        role = it.get("role")
        if role is not None and role not in ROLES:
            raise AuthConfigError(f"{where}（{name}）的 role 要是 {'／'.join(ROLES)}")
        tools = it.get("tools")
        if tools is not None:
            if not isinstance(tools, list) or not all(isinstance(x, str) for x in tools):
                raise AuthConfigError(f"{where}（{name}）的 tools 要是工具名稱清單")
            tools = tuple(tools)
        names.add(name)
        hashes.add(sha)
        users.append(User(name, sha, **rights, role=role, tools=tools, expires=_expiry(it.get("expires"), where)))
    return users


class AuthTable:
    """使用者表。從檔案載入時記住路徑：每次查詢前看檔案的修改時間與大小，變了就重新載入（撤銷、改權限不用重啟）。
    on_config_error：新檔案有錯、沿用上一版或停權時呼叫（ToolHook 接到稽核紀錄）。"""

    def __init__(self, users: list[User], path: Path | None = None, stamp: tuple | None = None):
        self.path = path
        self._stamp = stamp
        self._lock = threading.Lock()
        self.on_config_error: Callable[[str], None] | None = None
        self.on_config_warning: Callable[[str], None] | None = None
        self._version = 0          # 目前使用中的使用者表版本；設定警告每個版本只報一次（T-081-1）
        self._warned = -1
        self._set(users)

    def _set(self, users: list[User]):
        self.by_name = {u.name: u for u in users}
        self.users = list(users)
        self._version += 1

    def warnings(self) -> list[str]:
        """載入成功但設定可疑的地方：role analyst 又寫了 approve（analyst 永遠不能核可，T-081-1 AP-R3）。"""
        out = [f"{u.name} 的 role 是 analyst，但寫了 approve: {list(u.approve)}；analyst 不能核可，這個設定不會生效"
               "（要核可請改成 role: steward）"
               for u in self.users if u.role == "analyst" and u.tools is None and u.approve]
        for u in self.users:   # T-081-1b：tools 白名單列了 analyst 不能用的工具
            bad = [t for t in (u.tools or ()) if u.role == "analyst" and t in ANALYST_EXCLUDED]
            if bad:
                out.append(f"{u.name} 的 role 是 analyst，但 tools 白名單列了 {bad}；analyst 不能核可或刪除，"
                           "這個設定不會生效（要核可請改成 role: steward）")
        return out

    def report_warnings(self) -> None:
        """目前版本的設定警告：stderr＋on_config_warning（稽核 config_warning）；同一版本只報一次。"""
        if self._warned == self._version:
            return
        self._warned = self._version
        for w in self.warnings():
            print(f"授權設定檔警告：{w}", file=sys.stderr)
            if self.on_config_warning is not None:
                try:
                    self.on_config_warning(w)
                except Exception:  # noqa: BLE001 — 稽核寫不了也不影響驗證
                    pass

    @staticmethod
    def _stat(p: Path) -> tuple | None:
        try:
            st = os.stat(p)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    @classmethod
    def load(cls, path: Path | str) -> "AuthTable":
        p = Path(path)
        stamp = cls._stat(p)
        return cls(_parse(p), p, stamp)

    def _report(self, msg: str) -> None:
        print(msg, file=sys.stderr)
        if self.on_config_error is not None:
            try:
                self.on_config_error(msg)
            except Exception:  # noqa: BLE001 — 稽核寫不了也不影響驗證
                pass

    def refresh(self) -> None:
        """檔案變了就重新載入。
        - 檔案不存在或讀不到（刪除、改名、權限）：fail closed，所有 token 無效，直到檔案回來（T12V-03）
        - 檔案讀得到但內容有錯：沿用目前的表（不讓打錯字把所有人擋在外面，D-044），stderr 警告並寫稽核"""
        if self.path is None:
            return
        stamp = self._stat(self.path)
        if stamp == self._stamp:
            return
        with self._lock:
            if stamp == self._stamp:
                return
            self._stamp = stamp
            try:
                users = _parse(self.path)
            except AuthFileUnreadable as e:
                self._set([])
                self._report(f"授權設定檔不見或讀不到，全部 token 停用（fail closed）：{e}")
                return
            except AuthEmpty as e:   # users: [] 是設定錯誤，但意圖多半是「全部撤銷」：全部停用（T-021 V3-10）
                self._set([])
                self._report(f"授權設定檔設定錯誤，全部 token 停用（fail closed）：{e}")
                return
            except AuthConfigError as e:
                self._report(f"授權設定檔改過但有錯，沿用上一版：{e}")
                return
            self._set(users)
            self.report_warnings()

    def lookup(self, name: str | None) -> User | None:
        self.refresh()
        return self.by_name.get(norm_name(name)) if name else None

    def verify(self, token: str | None) -> User | None:
        """token → 使用者；逐一以 constant-time 比對雜湊，不提早結束。過期的 token 視同無效（401）。"""
        if not token:
            return None
        self.refresh()
        h = hash_token(token)
        found = None
        for u in self.users:
            if hmac.compare_digest(u.token_sha256, h):
                found = u
        if found is not None and found.expired():
            return None
        return found


class TableTokenVerifier:
    """mcp SDK 的 TokenVerifier：token 表比對成功回 AccessToken（client_id、subject＝使用者名稱）。"""

    def __init__(self, table: AuthTable):
        self.table = table

    async def verify_token(self, token: str):
        from mcp.server.auth.provider import AccessToken
        u = self.table.verify(token)
        if u is None:
            return None
        return AccessToken(token=hash_token(token), client_id=u.name, subject=u.name, scopes=[])


def current_user_name() -> str | None:
    """目前 HTTP 請求的使用者（SDK 把驗證後的 token 放在 contextvar，會跟到工具執行緒）。"""
    from mcp.server.auth.middleware.auth_context import get_access_token
    t = get_access_token()
    return t.client_id if t is not None else None


def _denied(msg: str) -> dict:
    return {"error": msg, "denied": True}


# 目前工具呼叫的身分是否受 D-065 細粒度限制（不能用 query 的身分，例如 business）；ToolHook 在呼叫期間設定
_FINE_RESTRICTED: contextvars.ContextVar[bool] = contextvars.ContextVar("semantic_fine_restricted", default=False)


def fine_grain_restricted() -> bool:
    """compute 用：True＝這次呼叫的身分不能依細粒度維度看讀到機密欄位的指標（D-065）。stdio 一律 False。"""
    return _FINE_RESTRICTED.get()


def rate_limit_per_min() -> int:
    try:
        return max(0, int(os.environ.get("SEMANTIC_RATE_LIMIT_PER_MIN", RATE_LIMIT_PER_MIN)))
    except ValueError:
        return RATE_LIMIT_PER_MIN


class RateLimiter:
    """每個身分（token）每 60 秒最多 n 次（滑動視窗）；n＝0 不限制（T-022 N-9）。"""

    def __init__(self, per_min: int | None = None, clock: Callable[[], float] = time.monotonic):
        self.per_min = per_min
        self.clock = clock
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, who: str) -> bool:
        n = rate_limit_per_min() if self.per_min is None else self.per_min
        if n <= 0:
            return True
        now = self.clock()
        with self._lock:
            hits = [t for t in self._hits.get(who, []) if now - t < 60]
            ok = len(hits) < n
            if ok:
                hits.append(now)
            self._hits[who] = hits
        return ok


# 這些參數指到的物件所在的語意包也要有讀取權限（V-01；T12V-04 加 compute／list_dimensions 的 metric、ratio_to，
# fanout 的 fn、target）
ID_ARGS = ("id", "doc_id", "metric", "ratio_to", "fn", "target", "input_type")
# describe_source／profile 的 table、source（T-021 V3-04）：可能是語意物件 id，也可能是實體表名（可帶 schema，例如
# public.coptd）；前綴是已知的語意包時才檢查讀取權，不然當成實體名稱（屬於主語意包的 Source）
NAME_ARGS = ("table", "source")


class ToolHook:
    """包住每個 MCP 工具（server.build_server 的 hook）：取身分 → 檢查角色與每包權限 → 執行 → 寫稽核紀錄。
    table 為 None（stdio）時不檢查權限，身分用 gov.user（SEMANTIC_USER）。"""

    def __init__(self, package: str, audit=None, table: AuthTable | None = None, gov=None):
        self.package = package
        self.audit = audit
        self.table = table
        self.gov = gov
        self.limiter = RateLimiter()
        if table is not None and gov is not None:
            gov.authorize = self.authorize_write    # 寫入工具在語意包的鎖內、refresh 後再檢查一次（V-03）
        if table is not None and audit is not None:
            table.on_config_error = self._config_error   # 授權檔壞掉／不見也寫稽核（T12V-03）
            table.on_config_warning = self._config_warning   # 載入成功但設定可疑（T-081-1）
        if table is not None:
            table.report_warnings()

    def identity(self) -> str | None:
        if self.table is not None:
            return current_user_name()
        return self.gov.user if self.gov is not None else None

    def _package_of(self, id: Any) -> str:
        full = None
        if isinstance(id, str) and "=" in id:          # get 的「代碼表=代碼」
            id = id.split("=", 1)[0]
        if self.gov is not None and isinstance(id, str):
            try:
                full = self.gov._full(id)
            except Exception:   # noqa: BLE001 — 解析失敗就用下面的推定
                full = None
        if not full:
            full = id if isinstance(id, str) and "." in id else f"{self.package}.{id}"
        return full.partition(".")[0]

    def _user(self, user_name: str | None) -> tuple[User | None, dict | None]:
        u = self.table.lookup(user_name) if self.table is not None else None
        if u is None:
            return None, _denied("沒有通過驗證的身分")
        if u.expired():
            return None, _denied(f"{u.name} 的 token 已過期（expires {u.expires}）")
        return u, None

    def check(self, tool: str, args: dict, user_name: str | None) -> dict | None:
        """沒有權限回 {"error", "denied": True}；可以就回 None。"""
        if self.table is None:
            return None
        u, bad = self._user(user_name)
        if bad:
            return bad
        if not u.allows(tool):
            how = "tools 白名單" if u.tools is not None else f"角色 {u.role}"
            hint = (f"（analyst 不能{ANALYST_HINT[tool]}，請找 steward）"
                    if u.tools is None and u.role == "analyst" and tool in ANALYST_HINT else "")
            return _denied(f"{u.name} 的{how}不含工具 {tool}{hint}")
        if not self.limiter.allow(u.name):
            return {**_denied(f"{u.name} 呼叫太頻繁：每分鐘最多 {rate_limit_per_min()} 次（SEMANTIC_RATE_LIMIT_PER_MIN），"
                              "請稍後再試"), "rate_limited": True}
        if tool == "fanout" and u.tools is None and u.role == "business" and not args.get("target"):
            return _denied(f"{u.name}（角色 business）用 fanout 要指定 target，不能無目標全展開")
        if not u.can("read", self.package):
            return _denied(f"{u.name} 沒有語意包 {self.package} 的讀取權限")
        if self.gov is not None:
            self.gov.refresh()                     # 用最新的 Store 決定 id 屬於哪個語意包（V-03）
        if tool in PROPOSE_TOOLS:
            pkg = (args.get("package") or self.package) if tool == "propose" else self._package_of(args.get("id"))
            if not u.can("propose", pkg):
                return _denied(f"{u.name} 沒有在語意包 {pkg} 提案（{tool}）的權限；"
                               f"請 steward 在授權檔 propose 加上 {pkg}")
            return None
        if tool in APPROVE_TOOLS:
            pkg = self._package_of(args.get("id"))
            if not u.can("approve", pkg):
                return _denied(f"{u.name} 沒有語意包 {pkg} 的核可權限（{tool}）")
            return None
        if isinstance(args.get("package"), str) and args["package"] and not u.can("read", args["package"]):
            return _denied(f"{u.name} 沒有語意包 {args['package']} 的讀取權限")
        for k in ID_ARGS:
            v = args.get(k)
            if isinstance(v, str) and v:
                pkg = self._package_of(v)
                if not u.can("read", pkg):
                    return _denied(f"{u.name} 沒有語意包 {pkg} 的讀取權限")
        known = set(getattr(getattr(self.gov, "store", None), "packages", None) or ())
        for k in NAME_ARGS:
            v = args.get(k)
            if isinstance(v, str) and v:
                pkg = self._package_of(v)
                if (not known or pkg in known) and not u.can("read", pkg):
                    return _denied(f"{u.name} 沒有語意包 {pkg} 的讀取權限（{tool} 的 {k}）")
        return None

    def authorize_write(self, tool: str, package: str) -> dict | None:
        """Governance 的寫入工具在鎖內呼叫：用 refresh 後解析出的語意包再檢查一次（V-03）。"""
        if self.table is None:
            return None
        u, bad = self._user(self.identity())
        if bad:
            return bad
        right = "approve" if tool in APPROVE_TOOLS else "propose"
        if not u.can(right, package):
            return _denied(f"{u.name} 沒有語意包 {package} 的{'核可' if right == 'approve' else '提案'}權限（{tool}）")
        return None

    def _filter(self, tool: str, out: Any, user_name: str | None) -> Any:
        """清單只留使用者讀得到的語意包（V-02）。"""
        if self.table is None or not isinstance(out, dict):
            return out
        u = self.table.lookup(user_name)
        if u is None:
            return out
        if tool == "pending" and isinstance(out.get("items"), list):
            items = [i for i in out["items"] if u.can("read", str(i.get("id", "")).partition(".")[0])]
            out = {**out, "items": items, "count": len(items)}
        elif tool == "describe_source" and isinstance(out.get("tables"), list):
            # 共用 Source 時，別的語意包定義的表不列出（主包的讀取權不代表 imports 包的讀取權，D-054；T-021 V3-04）
            ts = [t for t in out["tables"] if not isinstance(t, dict) or "." not in str(t.get("table", ""))
                  or u.can("read", str(t["table"]).partition(".")[0])]
            out = {**out, "tables": ts}
        elif tool == "gaps" and isinstance(out.get("gaps"), list):
            gs = [g for g in out["gaps"] if u.can("read", str(g.get("where", "")).partition(".")[0])]
            out = {**out, "gaps": gs, "count": len(gs)}
            if "unmatched_questions" in out:
                if u.role in GAPS_QUESTION_ROLES and u.tools is None:   # 問句原文只給 analyst／steward（T-022 N-5）
                    qs = [q for q in out["unmatched_questions"]
                          if not isinstance(q, dict) or u.can("read", str(q.get("package") or ""))]
                    out = {**out, "unmatched_questions": qs}
                else:
                    out = {k: v for k, v in out.items() if k != "unmatched_questions"}
        return out

    def __call__(self, fn: Callable) -> Callable:
        sig = inspect.signature(fn)
        name = fn.__name__

        @functools.wraps(fn)
        def wrapper(*a, **kw):
            t0 = time.perf_counter()
            try:
                bound = sig.bind(*a, **kw)
                bound.apply_defaults()
                args = dict(bound.arguments)
            except TypeError:
                args = dict(kw)
            user = self.identity()
            out = self.check(name, args, user)
            status = "denied" if out is not None else "ok"
            mark: dict = {}
            if out is None:
                from . import compute_cache
                tok = _FINE_RESTRICTED.set(self._restricted(user))
                ctok = compute_cache.set_caller(self._cache_caller(user))   # T-066：快取 key 的身分摘要
                mtok = compute_cache.set_mark(mark)
                try:
                    out = fn(*a, **kw)
                except Exception as e:
                    self._log(user, name, args, "exception", None, t0, repr(e))
                    raise
                finally:
                    compute_cache.reset_mark(mtok)
                    compute_cache.reset_caller(ctok)
                    _FINE_RESTRICTED.reset(tok)
                out = self._filter(name, out, user)
                if isinstance(out, dict) and (out.get("error") or out.get("ok") is False or out.get("errors")):
                    status = "denied" if out.get("denied") else "error"     # V-04：驗證沒過也記成 error
            err = None
            if isinstance(out, dict):
                err = out.get("error") or ("; ".join(map(str, out["errors"]))[:500] if out.get("errors") else None)
            self._log(user, name, args, status, out, t0, err, cache="hit" if mark.get("hit") else None)
            return out
        return wrapper

    def _cache_caller(self, user_name: str | None) -> tuple:
        """T-066：compute 快取 key 的身分摘要。HTTP：授權設定檔裡這個使用者的整筆設定（名稱、role、tools、
        read／propose／approve、到期日）；stdio：SEMANTIC_USER（stdio 不分權限，一個行程一個人）。"""
        from .compute_cache import user_summary
        if self.table is None:
            return ("stdio", user_name)
        return ("http", user_name, user_summary(self.table.lookup(user_name)))

    def _restricted(self, user_name: str | None) -> bool:
        """D-065：HTTP 模式下不能用 query（自由 SQL）的身分（business、沒有 query 的 tools 白名單）受細粒度限制。"""
        if self.table is None:
            return False
        u = self.table.lookup(user_name)
        return u is None or not u.allows("query")

    def _config_error(self, msg: str) -> None:
        self.audit.write(user=None, tool="(auth)", args={"file": str(self.table.path)}, status="config_error",
                         rows=None, ms=0.0, error=msg[:500])

    def _config_warning(self, msg: str) -> None:
        self.audit.write(user=None, tool="(auth)", args={"file": str(self.table.path)}, status="config_warning",
                         rows=None, ms=0.0, error=msg[:500])

    def _log(self, user, tool, args, status, out, t0, error, cache: str | None = None):
        if self.audit is None:
            return
        from .audit import row_count
        extra = {"cache": cache} if cache else {}
        self.audit.write(user=user, tool=tool, args=args, status=status, rows=row_count(out),
                         ms=(time.perf_counter() - t0) * 1000, error=error, **extra)


class AuthFailureLog:
    """ASGI 中介層：401（沒帶、帶錯、已撤銷或過期的 token）寫進稽核紀錄：時間、來源 IP、方法、路徑；不記 token（V-05）。"""

    def __init__(self, app, audit):
        self.app = app
        self.audit = audit

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or self.audit is None:
            return await self.app(scope, receive, send)
        t0 = time.perf_counter()

        async def send_wrapper(msg):
            if msg.get("type") == "http.response.start" and msg.get("status") == 401:
                client = scope.get("client") or (None, None)
                self.audit.write(user=None, tool="(http)", status="unauthenticated", rows=None,
                                 ms=(time.perf_counter() - t0) * 1000, error="401：沒帶 token 或 token 無效／過期",
                                 args={"client": client[0], "method": scope.get("method"), "path": scope.get("path")})
            await send(msg)

        await self.app(scope, receive, send_wrapper)

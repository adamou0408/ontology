"""身分與每包權限（T-010b；上線審查 R-01、R-02；D-029）。

HTTP 模式：每個請求要帶 `Authorization: Bearer <token>`；token 對到 SEMANTIC_AUTH_FILE 裡的一位使用者，
身分（寫入、核可記錄的 by）來自 token，不讀 SEMANTIC_USER。設定檔（YAML；只存 token 的 sha256，不存明文）：

  users:
    - name: alice
      token_sha256: 3b5d…（64 個十六進位字）
      read: [core, sales]       # 可用讀取工具的語意包；server 主語意包（SEMANTIC_PACKAGE）要在裡面才能用任何工具
      propose: [sales]          # propose／update／deprecate／delete
      approve: [core]           # approve／revert
  （清單裡寫 "*" 代表全部語意包）

發 token：`python -m semantic_mcp token <name>`，印出 token（交給本人）與要貼進設定檔的 token_sha256。
stdio 模式不檢查權限（單人開發用），身分照舊來自 SEMANTIC_USER；兩種模式都寫稽核紀錄。
"""
from __future__ import annotations

import functools
import hashlib
import hmac
import inspect
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yaml

PROPOSE_TOOLS = frozenset({"propose", "update", "deprecate", "delete"})
APPROVE_TOOLS = frozenset({"approve", "revert"})
RIGHTS = ("read", "propose", "approve")
_SHA = re.compile(r"[0-9a-f]{64}")


class AuthConfigError(ValueError):
    pass


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> tuple[str, str]:
    """新 token 與它的 sha256。"""
    tok = secrets.token_urlsafe(32)
    return tok, hash_token(tok)


@dataclass(frozen=True)
class User:
    name: str
    token_sha256: str
    read: tuple[str, ...] = ()
    propose: tuple[str, ...] = ()
    approve: tuple[str, ...] = ()

    def can(self, right: str, package: str | None) -> bool:
        pkgs = getattr(self, right)
        return "*" in pkgs or (package is not None and package in pkgs)


class AuthTable:
    def __init__(self, users: list[User]):
        self.users = list(users)
        self.by_name = {u.name: u for u in self.users}

    @classmethod
    def load(cls, path: Path | str) -> "AuthTable":
        p = Path(path)
        try:
            raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as e:
            raise AuthConfigError(f"讀不到授權設定檔 {p}：{e}") from e
        items = raw.get("users") if isinstance(raw, dict) else None
        if not isinstance(items, list) or not items:
            raise AuthConfigError(f"授權設定檔 {p} 要有 users: 清單")
        users, names, hashes = [], set(), set()
        for i, it in enumerate(items):
            where = f"{p} users[{i}]"
            if not isinstance(it, dict):
                raise AuthConfigError(f"{where} 要是 mapping")
            extra = set(it) - {"name", "token_sha256", *RIGHTS}
            if extra:
                raise AuthConfigError(f"{where} 有不認得的欄位：{'、'.join(sorted(extra))}")
            name = it.get("name")
            if not isinstance(name, str) or not name.strip():
                raise AuthConfigError(f"{where} 缺 name")
            sha = str(it.get("token_sha256") or "").strip().lower()
            if not _SHA.fullmatch(sha):
                raise AuthConfigError(f"{where}（{name}）的 token_sha256 要是 64 個十六進位字（用 `python -m semantic_mcp token {name}` 產生）")
            if name in names:
                raise AuthConfigError(f"{where} 名稱重複：{name}")
            if sha in hashes:
                raise AuthConfigError(f"{where}（{name}）的 token 和別人重複")
            rights = {}
            for r in RIGHTS:
                v = it.get(r) or []
                if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                    raise AuthConfigError(f"{where}（{name}）的 {r} 要是語意包名稱清單")
                rights[r] = tuple(v)
            names.add(name)
            hashes.add(sha)
            users.append(User(name.strip(), sha, **rights))
        return cls(users)

    def verify(self, token: str | None) -> User | None:
        """token → 使用者；逐一以 constant-time 比對雜湊，不提早結束。"""
        if not token:
            return None
        h = hash_token(token)
        found = None
        for u in self.users:
            if hmac.compare_digest(u.token_sha256, h):
                found = u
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


class ToolHook:
    """包住每個 MCP 工具（server.build_server 的 hook）：取身分 → 檢查每包權限 → 執行 → 寫稽核紀錄。
    table 為 None（stdio）時不檢查權限，身分用 gov.user（SEMANTIC_USER）。"""

    def __init__(self, package: str, audit=None, table: AuthTable | None = None, gov=None):
        self.package = package
        self.audit = audit
        self.table = table
        self.gov = gov

    def identity(self) -> str | None:
        if self.table is not None:
            return current_user_name()
        return self.gov.user if self.gov is not None else None

    def _package_of(self, id: Any) -> str:
        full = None
        if self.gov is not None and isinstance(id, str):
            try:
                full = self.gov._full(id)
            except Exception:   # noqa: BLE001 — 解析失敗就用下面的推定
                full = None
        if not full:
            full = id if isinstance(id, str) and "." in id else f"{self.package}.{id}"
        return full.partition(".")[0]

    def check(self, tool: str, args: dict, user_name: str | None) -> dict | None:
        """沒有權限回 {"error", "denied": True}；可以就回 None。"""
        if self.table is None:
            return None
        u = self.table.by_name.get(user_name or "")
        if u is None:
            return _denied("沒有通過驗證的身分")
        if not u.can("read", self.package):
            return _denied(f"{u.name} 沒有語意包 {self.package} 的讀取權限")
        if tool in PROPOSE_TOOLS:
            pkg = (args.get("package") or self.package) if tool == "propose" else self._package_of(args.get("id"))
            if not u.can("propose", pkg):
                return _denied(f"{u.name} 沒有在語意包 {pkg} 提案（{tool}）的權限")
        elif tool in APPROVE_TOOLS:
            pkg = self._package_of(args.get("id"))
            if not u.can("approve", pkg):
                return _denied(f"{u.name} 沒有語意包 {pkg} 的核可權限（{tool}）")
        elif isinstance(args.get("package"), str) and args["package"] and not u.can("read", args["package"]):
            return _denied(f"{u.name} 沒有語意包 {args['package']} 的讀取權限")
        return None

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
            if out is None:
                try:
                    out = fn(*a, **kw)
                except Exception as e:
                    self._log(user, name, args, "exception", None, t0, repr(e))
                    raise
                if isinstance(out, dict) and out.get("error"):
                    status = "denied" if out.get("denied") else "error"
            self._log(user, name, args, status, out, t0, out.get("error") if isinstance(out, dict) else None)
            return out
        return wrapper

    def _log(self, user, tool, args, status, out, t0, error):
        if self.audit is None:
            return
        from .audit import row_count
        self.audit.write(user=user, tool=tool, args=args, status=status, rows=row_count(out),
                         ms=(time.perf_counter() - t0) * 1000, error=error)

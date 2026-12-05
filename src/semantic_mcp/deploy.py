"""啟動入口（T-010b；上線審查 R-01、R-10、R-15；D-029）。

  serve                         stdio（單人開發；身分來自 SEMANTIC_USER，不檢查權限）
  serve --http [--host H] [--port P]
                                streamable-HTTP（正式部署）：每個請求要帶 Bearer token（SEMANTIC_AUTH_FILE），
                                身分與每包權限來自 token；路徑 /mcp

兩種模式啟動前都檢查：語意包要存在（SEMANTIC_PACKAGE 不明確或不存在就拒絕）、語意不能有錯誤、
稽核紀錄寫得進去、每個已核可 Source 在正式環境有連線環境變數且資料庫帳號不是 superuser（T-010c）、
正式環境的資料庫帳號讀不到語意裡標成 confidential／pii 的欄位（T-019；SEMANTIC_ALLOW_SENSITIVE_READ=1 明確放行）；
不通過就印出原因並以結束碼 2 結束，不帶病上線。
"""
from __future__ import annotations

import os
import sys

EXIT_CONFIG = 2
MAX_LISTED = 20


class StartupError(Exception):
    pass


def prepare(http: bool = False):
    """讀環境變數、做啟動檢查；回傳 (tools, gov, audit, table)。不通過丟 StartupError。"""
    from .audit import AuditLog, default_path
    from .auth import AuthConfigError, AuthTable
    from .governance import Governance
    from .server import Tools

    try:
        tools = Tools.from_env()
    except ValueError as e:
        raise StartupError(str(e)) from e
    errs = tools.store.errors()
    if errs:
        listed = "\n".join(f"  {p}" for p in errs[:MAX_LISTED])
        more = f"\n  …另外 {len(errs) - MAX_LISTED} 個" if len(errs) > MAX_LISTED else ""
        raise StartupError(f"語意有 {len(errs)} 個錯誤，修好再啟動（python -m semantic_mcp check）：\n{listed}{more}")
    from .server import check_roles
    bad = check_roles(tools)              # 正式環境缺連線設定、資料庫帳號權限太大 → 不啟動（T-010c R-04、R-06）
    if bad:
        raise StartupError("Source 檢查沒通過：\n" + "\n".join(f"  {b}" for b in bad))
    bad = check_sensitive_reads(tools)    # 正式環境：資料庫帳號讀得到機密欄位 → 不啟動（T-019）
    if bad:
        raise StartupError("資料庫權限檢查沒通過（docs/deploy.md 1.1）：\n" + "\n".join(f"  {b}" for b in bad))
    gov = Governance.from_env(tools)
    audit = AuditLog(default_path(tools.store.root))
    try:
        audit.check_writable()
    except OSError as e:
        raise StartupError(f"稽核紀錄寫不進去（{audit.path}；SEMANTIC_AUDIT_LOG）：{e}") from e
    table = None
    if http:
        path = os.environ.get("SEMANTIC_AUTH_FILE")
        if not path:
            raise StartupError("HTTP 模式要設定 SEMANTIC_AUTH_FILE（使用者與 token 雜湊；見 docs/deploy.md）")
        try:
            table = AuthTable.load(path)
        except AuthConfigError as e:
            raise StartupError(str(e)) from e
        known = set(tools.store.packages)
        for u in table.users:
            unknown = sorted({p for r in ("read", "propose", "approve") for p in getattr(u, r)} - known - {"*"})
            if unknown:
                print(f"提醒：{u.name} 的權限提到不存在的語意包：{'、'.join(unknown)}", file=sys.stderr)
        from .check import auth_tool_warnings, server_tool_names
        for w in auth_tool_warnings(table, server_tool_names(tools, gov)):   # T-020
            print(f"提醒：{w}", file=sys.stderr)
        if not any(u.can("read", tools.package) for u in table.users):
            print(f"提醒：授權設定檔裡沒有人能讀語意包 {tools.package}", file=sys.stderr)
    return tools, gov, audit, table


def sensitive_fields(store, source_full: str) -> list[tuple[str, str, str]]:
    """Source 底下 confidential／pii 欄位：[(實體表, 實體欄, 欄位全名)]。"""
    from .compute import MASKED_SENSITIVITY
    out = []
    for ffull, f in sorted(store.of_kind("field").items()):
        if f.sensitivity not in MASKED_SENSITIVITY:
            continue
        t = store.resolve(f.table, store.package_of(ffull)) if f.table else None
        if not t or t not in store.objects:
            continue
        tobj = store.objects[t]
        if store.resolve(tobj.source, store.package_of(t)) == source_full:
            out.append((tobj.physical or tobj.id, f.column, ffull))
    return out


def check_sensitive_reads(tools) -> list[str]:
    """正式環境（SEMANTIC_ALLOW_DEV_URL 不是 1）啟動檢查（T-019）：每個已核可 Source 的資料庫帳號，
    對語意裡標成 confidential／pii 的欄位不可有 SELECT 權（真正的防線在資料庫，應用層遮罩只是縱深防禦，D-034）。
    回傳不能啟動的原因。SEMANTIC_ALLOW_SENSITIVE_READ=1 時只在 stderr 警告；資料庫沒有欄位權限（SQLite）或連不上只警告。"""
    from .sources import dev_mode, readable_columns, safe_error, url_for
    from .store import visible_sources
    if dev_mode():
        return []
    allow = os.environ.get("SEMANTIC_ALLOW_SENSITIVE_READ", "0") == "1"
    bad = []
    for full in visible_sources(tools.store, tools.package):
        src = tools.store.objects[full]
        if src.status != "approved":
            continue
        fields = sensitive_fields(tools.store, full)
        if not fields:
            continue
        try:
            url = url_for(src, tools.store.root.parent)
            readable = readable_columns(url, [(t, c) for t, c, _ in fields])
        except Exception as e:  # noqa: BLE001  沒設連線已由 check_roles 擋下；連不上只警告
            print(f"警告：Source {full} 現在連不上，沒有檢查機密欄位的資料庫權限（{safe_error(e)}）", file=sys.stderr)
            continue
        if readable is None:
            print(f"警告：Source {full} 的資料庫沒有欄位權限（例如 SQLite），機密／個資欄位只靠應用層遮罩；"
                  "正式環境請用 PostgreSQL 並 REVOKE（docs/deploy.md 1.1）", file=sys.stderr)
            continue
        got = {(t.lower(), c.lower()) for t, c in readable}
        hit = [f"{t}.{c}（{ff}）" for t, c, ff in fields if (t.lower(), c.lower()) in got]
        # 資料庫裡找不到的表或欄（大小寫、schema 對不上）：無法確認讀不到，當成失敗（fail closed，T-021 V3-03）
        unknown = {(t.lower(), c.lower()) for t, c in getattr(readable, "unresolved", [])}
        hit += [f"{t}.{c}（{ff}，資料庫裡找不到這個表或欄，無法確認權限）" for t, c, ff in fields
                if (t.lower(), c.lower()) in unknown]
        if not hit:
            continue
        listed = "、".join(hit)
        if allow:
            print(f"警告：Source {full} 的資料庫帳號讀得到機密／個資欄位 {listed}；"
                  "SEMANTIC_ALLOW_SENSITIVE_READ=1 已明確放行，只剩應用層遮罩", file=sys.stderr)
            continue
        bad.append(f"{full}：資料庫帳號讀得到（或無法確認讀不到）機密／個資欄位 {listed}；請對這個角色 REVOKE 這些欄位的 SELECT"
                   "（docs/deploy.md 1.1），確定要放行請設 SEMANTIC_ALLOW_SENSITIVE_READ=1")
    return bad


def build_http_app(tools, gov, audit, table, host: str = "127.0.0.1"):
    """streamable-HTTP 的 Starlette app（路徑 /mcp）；沒帶或帶錯 token 回 401。"""
    from mcp.server.auth.settings import AuthSettings

    from .auth import AuthFailureLog, TableTokenVerifier, ToolHook, current_user_name
    from .server import build_server

    gov.identity = current_user_name          # 寫入與核可的身分改從 token 來
    hook = ToolHook(tools.package, audit, table, gov)
    # issuer_url 只是 SDK 的必填欄位；這裡不提供 OAuth 授權端點，token 由 `semantic_mcp token` 發
    auth = AuthSettings(issuer_url="http://localhost", resource_server_url=None)
    server = build_server(tools, gov, hook=hook, token_verifier=TableTokenVerifier(table), auth=auth)
    return AuthFailureLog(server.streamable_http_app(host=host), audit)   # 401 也寫稽核紀錄（V-05）


def build_stdio_server(tools, gov, audit):
    from .auth import ToolHook
    from .server import build_server
    return build_server(tools, gov, hook=ToolHook(tools.package, audit, None, gov))


def serve(http: bool = False, host: str = "127.0.0.1", port: int = 8000) -> int:
    import logging
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)   # 資料庫完整錯誤只進伺服器日誌（stderr），不回給用戶端
    try:
        tools, gov, audit, table = prepare(http)
    except StartupError as e:
        print(f"無法啟動：{e}", file=sys.stderr)
        return EXIT_CONFIG
    print(f"semantic-mcp：語意包 {tools.package}，稽核紀錄 {audit.path}"
          + (f"，HTTP http://{host}:{port}/mcp，{len(table.users)} 位使用者" if http else "，stdio"), file=sys.stderr)
    if not http:
        build_stdio_server(tools, gov, audit).run("stdio")
        return 0
    import uvicorn
    uvicorn.run(build_http_app(tools, gov, audit, table, host), host=host, port=port, log_level="warning")
    return 0

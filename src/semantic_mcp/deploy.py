"""啟動入口（T-010b；上線審查 R-01、R-10、R-15；D-029）。

  serve                         stdio（單人開發；身分來自 SEMANTIC_USER，不檢查權限）
  serve --http [--host H] [--port P]
                                streamable-HTTP（正式部署）：每個請求要帶 Bearer token（SEMANTIC_AUTH_FILE），
                                身分與每包權限來自 token；路徑 /mcp

兩種模式啟動前都檢查：語意包要存在（SEMANTIC_PACKAGE 不明確或不存在就拒絕）、語意不能有錯誤、
稽核紀錄寫得進去、每個已核可 Source 在正式環境有連線環境變數且資料庫帳號不是 superuser（T-010c）；不通過就印出原因並以結束碼 2 結束，不帶病上線。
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

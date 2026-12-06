"""啟動入口（T-010b；上線審查 R-01、R-10、R-15；D-029）。

  serve                         stdio（單人開發；身分來自 SEMANTIC_USER，不檢查權限）
  serve --http [--host H] [--port P]
                                streamable-HTTP（正式部署）：每個請求要帶 Bearer token（SEMANTIC_AUTH_FILE），
                                身分與每包權限來自 token；路徑 /mcp

兩種模式啟動前都檢查：語意包要存在（SEMANTIC_PACKAGE 不明確或不存在就拒絕）、語意不能有錯誤、
稽核紀錄寫得進去、每個已核可 Source 在正式環境有連線環境變數且資料庫帳號不是 superuser（T-010c）、
正式環境的資料庫帳號讀不到語意裡標成 confidential／pii 的欄位（T-019；SEMANTIC_ALLOW_SENSITIVE_READ=1 明確放行），
正式環境的 SQLite Source（沒有欄位權限）不能有已生效的 confidential／pii 欄位（D-199；同一個變數明確放行），
Source 另設 compute_url_env 時 compute 角色讀得到已核可指標用到的機密欄位（D-065，兩者分開驗）；
不通過就印出原因並以結束碼 2 結束，不帶病上線。
啟動後受限連線的機密欄位權限在連線重建時與每 SEMANTIC_PRIV_RECHECK_MIN 分鐘重查（T-022 N-4，sources._PrivGuard）。
HTTP 另有 /healthz（不需 token，只回 {"status": "ok"}）與每 token 每分鐘呼叫上限（SEMANTIC_RATE_LIMIT_PER_MIN）。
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
    register_guards(tools)                # 啟動後持續檢查（T-022 N-4）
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
        for u in table.users:            # 沒有 role 也沒有 tools＝全部工具（舊設定相容），多半是漏寫（T-022 N-8）
            if u.role is None and u.tools is None:
                print(f"提醒：{u.name} 沒有寫 role（也沒寫 tools），目前可用全部工具；一般使用者請寫 role: business",
                      file=sys.stderr)
        if not any(u.can("read", tools.package) for u in table.users):
            print(f"提醒：授權設定檔裡沒有人能讀語意包 {tools.package}", file=sys.stderr)
    return tools, gov, audit, table


def sensitive_fields(store, source_full: str) -> list[tuple[str, str, str]]:
    """Source 底下已生效（approved／deprecated）的 confidential／pii 欄位：[(實體表, 實體欄, 欄位全名)]。
    權限檢查只排除草稿：草稿（可能欄名打錯）不讓整個 Source fail closed（T-024 T22V-7）；停用欄位的資料庫欄位
    仍在、仍機密，照樣檢查（T24V-5）；停用欄位的資料庫欄已刪除時只警告（項目帶 deprecated，T25V-2）。
    遮罩另外保守含草稿。"""
    from .compute import MASKED_SENSITIVITY
    from .sources import SensitiveField
    out = []
    for ffull, f in sorted(store.of_kind("field").items()):
        if f.sensitivity not in MASKED_SENSITIVITY or f.status == "draft":
            continue
        t = store.resolve(f.table, store.package_of(ffull)) if f.table else None
        if not t or t not in store.objects:
            continue
        tobj = store.objects[t]
        if store.resolve(tobj.source, store.package_of(t)) == source_full:
            out.append(SensitiveField(tobj.physical or tobj.id, f.column, ffull, f.status == "deprecated"))
    return out


def metric_sensitive_fields(store, package: str, source_full: str) -> list[tuple[str, str, str]]:
    """已核可、看得到的指標 SQL 用到的這個 Source 的機密／個資欄位（依實體欄名比對；D-065 compute 角色要讀得到）。"""
    from . import analysis
    from .sources import parse_dialect
    fields = sensitive_fields(store, source_full)
    if not fields:
        return []
    from .compute import physical_key, reads_columns
    used: set[tuple] = set()
    vis = set(store.visible(package))
    dialect = parse_dialect(store.objects[source_full].dialect or None)
    for mfull, m in store.of_kind("metric").items():
        if m.status != "approved" or store.package_of(mfull) not in vis or not m.sql:
            continue
        if store.resolve(m.source, store.package_of(mfull)) != source_full:
            continue
        try:
            tree = analysis.parse_one(m.sql.strip().rstrip(";"), read=dialect)   # 先在工作行程試解析（T-071）
        except Exception:  # noqa: BLE001  解析不了的指標由 check 報錯，這裡略過
            continue
        # 寫出欄名，或 `別名.*`／整列參照（to_jsonb(別名)）讀到整張表（T-024 T22V-8）
        used |= {f for f in fields if reads_columns(tree, {f[1].lower()}, {physical_key(f[0])})}
    return [f for f in fields if f in used]


def _is_sqlite(url: str) -> bool:
    """連線字串是 SQLite（sqlite://、sqlite+驅動://）；只看字串，不連線。"""
    return url.split(":", 1)[0].partition("+")[0].lower() == "sqlite"


def check_sensitive_reads(tools) -> list[str]:
    """正式環境（SEMANTIC_ALLOW_DEV_URL 不是 1）啟動檢查（T-019；D-058 依 D-065 改版），兩個角色分開驗：
    1. 受限角色（url_env；query／fanout／profile 用）對語意裡標成 confidential／pii 的欄位不可有 SELECT 權
       （真正的防線在資料庫，應用層遮罩只是縱深防禦，D-034）；SEMANTIC_ALLOW_SENSITIVE_READ=1 時只警告。
    2. Source 寫了 compute_url_env 時，compute 角色要讀得到已核可指標用到的機密欄位（讀不到 compute 會失敗）；
       沒寫 compute_url_env 而指標用到受限角色讀不到的機密欄位時只警告（那些指標的 compute 會失敗）。
    3. SQLite（沒有欄位權限）有已生效的機密／個資欄位 → 不能啟動（D-199）；SEMANTIC_ALLOW_SENSITIVE_READ=1 時只警告。
    回傳不能啟動的原因。其他不支援欄位權限檢查的方言或連不上只警告。開發模式略過，並在 stderr 寫明。"""
    from .sources import compute_url_for, dev_mode, safe_error, sensitive_problems, unreadable_columns, url_for
    from .store import visible_sources
    if dev_mode():
        print("警告：開發模式（SEMANTIC_ALLOW_DEV_URL=1）：略過機密／個資欄位的資料庫權限檢查（D-058），"
              "啟動後也不重查；正式環境不可設", file=sys.stderr)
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
            hit = sensitive_problems(url, fields)
        except Exception as e:  # noqa: BLE001  沒設連線已由 check_roles 擋下；連不上只警告
            print(f"警告：Source {full} 現在連不上，沒有檢查機密欄位的資料庫權限（{safe_error(e)}）；"
                  "第一次查詢前會再檢查", file=sys.stderr)
            continue
        if hit is None and _is_sqlite(url):   # SQLite 沒有欄位權限，正式模式拒絕（D-199）
            listed = "、".join(f"{t}.{c}（{ff}）" for t, c, ff in fields)
            if allow:
                print(f"警告：Source {full} 是 SQLite（沒有欄位權限），語意宣告了機密／個資欄位 {listed}；"
                      "SEMANTIC_ALLOW_SENSITIVE_READ=1 已明確放行，只剩應用層遮罩（遮罩只遮輸出值，"
                      "放在條件裡仍可推論，D-198）", file=sys.stderr)
            else:
                bad.append(f"{full}：SQLite 沒有欄位權限，語意宣告了機密／個資欄位 {listed}，正式模式拒絕啟動"
                           "（遮罩只遮輸出值，放在條件、分組、排序裡仍可推論；D-199）；請改用 PostgreSQL 並設欄位級權限"
                           "（docs/deploy.md 1.1），確定要放行請設 SEMANTIC_ALLOW_SENSITIVE_READ=1")
            continue
        if hit is None:
            print(f"警告：Source {full} 的資料庫沒有欄位權限（或不支援檢查），機密／個資欄位只靠應用層遮罩；"
                  "正式環境請用 PostgreSQL 並 REVOKE（docs/deploy.md 1.1）", file=sys.stderr)
            continue
        if hit:
            listed = "、".join(hit)
            if allow:
                print(f"警告：Source {full} 的資料庫帳號讀得到機密／個資欄位 {listed}；"
                      "SEMANTIC_ALLOW_SENSITIVE_READ=1 已明確放行，只剩應用層遮罩", file=sys.stderr)
            else:
                bad.append(f"{full}：資料庫帳號讀得到（或無法確認讀不到）機密／個資欄位 {listed}；請對這個角色 REVOKE 這些欄位的 "
                           "SELECT（docs/deploy.md 1.1），確定要放行請設 SEMANTIC_ALLOW_SENSITIVE_READ=1")
        # 2. compute 角色（D-065）
        need = metric_sensitive_fields(tools.store, tools.package, full)
        if not need:
            continue
        curl = compute_url_for(src, tools.store.root.parent)
        if curl == url:
            if not hit:
                names = "、".join(f"{t}.{c}" for t, c, _ in need)
                print(f"警告：Source {full} 的已核可指標用到機密欄位 {names}，受限角色讀不到，這些指標的 compute 會失敗；"
                      "請設 compute_url_env 指向可讀這些欄位的角色（D-065，docs/deploy.md 1.2）", file=sys.stderr)
            continue
        try:
            miss = unreadable_columns(curl, need)
        except Exception as e:  # noqa: BLE001
            print(f"警告：Source {full} 的 compute 角色現在連不上（{safe_error(e)}）", file=sys.stderr)
            continue
        if miss:
            bad.append(f"{full}：compute 角色（{src.compute_url_env}）讀不到已核可指標用到的機密欄位 {'、'.join(miss)}；"
                       "請授權這些欄位的 SELECT 給 compute 角色（docs/deploy.md 1.2）")
    return bad


def register_guards(tools) -> None:
    """正式模式：每個已核可 Source 的受限連線登記持續檢查（連線重建、每 N 分鐘；T-022 N-4）。
    欄位清單每次檢查時重算（之後核可的 sensitivity 也會納入）。開發模式不登記。"""
    from .sources import dev_mode, register_privilege_guard, url_for
    from .store import visible_sources
    if dev_mode():
        return
    for full in visible_sources(tools.store, tools.package):
        src = tools.store.objects[full]
        if src.status != "approved":
            continue
        try:
            url = url_for(src, tools.store.root.parent)
        except RuntimeError:
            continue
        register_privilege_guard(url, lambda full=full: sensitive_fields(tools.store, full), f"Source {full}")


LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def host_warning(host: str) -> str | None:
    """綁非本機位址（例如 0.0.0.0）時的警告（T-022 N-6）：server 只講 HTTP，token 會明文傳輸，SDK 也不檢查 Host。"""
    if host in LOCAL_HOSTS:
        return None
    return (f"警告：HTTP 綁在 {host}（不只本機）。這個 server 只講 HTTP，token 會明文傳輸，SDK 也不檢查 Host 標頭；"
            "正式環境請綁 127.0.0.1，前面放 TLS 反向代理，並用防火牆擋住這個 port（docs/deploy.md 第 3 節）")


class HealthCheck:
    """ASGI 中介層：GET／HEAD /healthz 不需 token，只回 {"status": "ok"}（不碰資料庫、不洩露設定；T-022 N-9）。"""

    PATHS = ("/healthz",)

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("path") in self.PATHS:
            ok = scope.get("method") in ("GET", "HEAD")
            body = b'{"status":"ok"}' if ok else b'{"error":"method not allowed"}'
            await send({"type": "http.response.start", "status": 200 if ok else 405,
                        "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body if scope.get("method") != "HEAD" else b""})
            return
        await self.app(scope, receive, send)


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
    return HealthCheck(AuthFailureLog(server.streamable_http_app(host=host), audit))   # 401 也寫稽核紀錄（V-05）


def build_stdio_server(tools, gov, audit):
    from .auth import ToolHook
    from .server import build_server
    return build_server(tools, gov, hook=ToolHook(tools.package, audit, None, gov))


def freeze_startup_heap() -> None:
    """載入語意包、建好 server 後呼叫一次（只在啟動時；guard 內不碰 GC，T-041）：把啟動時的長期物件移到 GC 永久代，
    之後的老年代回收不再掃它們。guard 一次配置 10 萬級 token 會觸發老年代回收，回收耗時和 heap 大小成正比，
    不凍結時 heap 越大 guard 越慢（T-054 T47V-3，數字見 docs/performance.md）。"""
    import gc
    gc.collect()
    gc.freeze()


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
    if http and (w := host_warning(host)):
        print(w, file=sys.stderr)
    from . import analysis
    if w := analysis.inprocess_warning():
        print(w, file=sys.stderr)
    analysis.start()     # SQL 分析的工作行程（T-071）：subprocess 獨立直譯器，各自載入 sqlglot 並 gc.freeze
    if not http:
        server = build_stdio_server(tools, gov, audit)
        freeze_startup_heap()
        server.run("stdio")
        return 0
    import uvicorn
    app = build_http_app(tools, gov, audit, table, host)
    freeze_startup_heap()
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0

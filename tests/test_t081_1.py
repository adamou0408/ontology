"""T-081-1：analyst 角色可以提案（docs/specs/T-081-1-analyst-propose.md，AP-S1～S7、AP-I1～I5）。

所有寫入都在 tmp_path（SQLite 小語意，語意包 core 代替規格例子的 finance）；不連 PostgreSQL。"""
import json
import threading
import time

import pytest

from semantic_mcp.audit import AuditLog
from semantic_mcp.auth import AuthTable, ToolHook, User, hash_token
from test_governance import NEW_CONCEPT, setup
from test_http_auth import free_port
from test_store import write
from test_t012_verify import _auth, hcall

SUF = "t0811"   # 測試身分的唯一字尾（T-079：不和其他同時跑的 session 撞名）
A1, A2, A3, STW, LIM = (f"analyst1{SUF}", f"analyst2{SUF}", f"analyst3{SUF}", f"steward{SUF}", f"lim{SUF}")
TOK = {A1: "tok-a1-t0811", A2: "tok-a2-t0811", A3: "tok-a3-t0811", STW: "tok-stw-t0811", LIM: "tok-lim-t0811"}
USERS = [
    {"name": A1, "token_sha256": hash_token(TOK[A1]), "role": "analyst", "read": ["core"], "propose": ["core"]},
    {"name": A2, "token_sha256": hash_token(TOK[A2]), "role": "analyst", "read": ["core"], "propose": []},
    # analyst 又寫了 approve（設定錯誤，AP-S4）
    {"name": A3, "token_sha256": hash_token(TOK[A3]), "role": "analyst", "read": ["core"], "propose": ["core"],
     "approve": ["core"]},
    {"name": STW, "token_sha256": hash_token(TOK[STW]), "role": "steward", "read": ["core"], "propose": ["core"],
     "approve": ["core"]},
    {"name": LIM, "token_sha256": hash_token(TOK[LIM]), "role": "analyst", "tools": ["search", "get"],
     "read": ["core"], "propose": ["core"]},
]


# ---------------------------------------------------------------- 核心：角色白名單（AP-I1、AP-I4）

def test_analyst_role_allows_propose_update_but_never_approve_revert_deprecate_delete():
    ana = User("a", "0" * 64, role="analyst")
    assert ana.allows("propose") and ana.allows("update")
    for t in ("approve", "revert", "deprecate", "delete"):
        assert not ana.allows(t), t
    for t in ("search", "get", "query", "profile", "evaluate", "compute"):
        assert ana.allows(t), t


def test_tools_allowlist_still_wins_over_analyst_role():           # AP-I4／AP-S6（單元）
    lim = User("l", "0" * 64, role="analyst", tools=("search", "get"), propose=("core",))
    assert not lim.allows("propose") and not lim.allows("update") and lim.allows("get")


def _hook(tmp_path, users=USERS, audit=None):
    p = _auth(tmp_path / f"auth-{SUF}.yaml", users)
    return ToolHook("core", audit, AuthTable.load(p), None), p


def test_hook_analyst_propose_scope_follows_propose_list(tmp_path):   # AP-I2
    hook, _ = _hook(tmp_path)
    assert hook.check("propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT}, A1) is None
    assert hook.check("update", {"id": "intake", "patch": {}}, A1) is None
    out = hook.check("propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT}, A2)
    assert out == {"error": f"{A2} 沒有在語意包 core 提案（propose）的權限；請 steward 在授權檔 propose 加上 core",
                   "denied": True}
    assert hook.check("update", {"id": "intake", "patch": {}}, A2)["denied"] is True
    out = hook.check("propose", {"kind": "concept", "id": "vip", "package": "sales", "data": NEW_CONCEPT}, A1)
    assert out["denied"] is True and "sales" in out["error"]


def test_hook_analyst_denied_messages_suggest_steward(tmp_path):       # 介面契約：approve／delete 訊息
    hook, _ = _hook(tmp_path)
    out = hook.check("approve", {"id": "intake"}, A3)
    assert out == {"error": f"{A3} 的角色 analyst不含工具 approve（analyst 不能核可，請找 steward）", "denied": True}
    for tool in ("revert", "deprecate", "delete"):
        out = hook.check(tool, {"id": "big_order"}, A3)
        assert out["denied"] is True and out["error"].startswith(f"{A3} 的角色 analyst不含工具 {tool}（")
        assert "請找 steward" in out["error"], out


def test_tools_allowlist_denied_message_unchanged(tmp_path):           # AP-I4：tools 白名單的結果與修改前相同
    hook, _ = _hook(tmp_path)
    assert hook.check("propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT}, LIM) == {
        "error": f"{LIM} 的tools 白名單不含工具 propose", "denied": True}


# ---------------------------------------------------------------- AP-S4：analyst＋approve 的載入警告

def test_analyst_with_approve_loads_with_config_warning_once(tmp_path, capsys):
    audit = AuditLog(tmp_path / f"audit-{SUF}" / "audit.jsonl")
    hook, p = _hook(tmp_path, audit=audit)
    assert hook.table.lookup(A3) is not None                       # 載入成功
    err = capsys.readouterr().err
    assert A3 in err and "approve" in err and A1 not in err
    recs = [json.loads(x) for x in audit.path.read_text(encoding="utf-8").splitlines()]
    warns = [r for r in recs if r["status"] == "config_warning"]
    assert len(warns) == 1 and A3 in warns[0]["error"] and warns[0]["tool"] == "(auth)"
    # 同一個檔案版本只寫一次
    for _ in range(3):
        hook.table.refresh()
        hook.check("search", {"text": "x"}, A1)
    recs = [json.loads(x) for x in audit.path.read_text(encoding="utf-8").splitlines()]
    assert len([r for r in recs if r["status"] == "config_warning"]) == 1
    assert hook.check("approve", {"id": "intake"}, A3)["denied"] is True
    assert hook.check("revert", {"id": "intake", "version": 1}, A3)["denied"] is True
    # 檔案改過（新版本仍有問題）：再寫一次；改好之後不再寫
    _auth(p, [*USERS, {"name": f"x{SUF}", "token_sha256": hash_token("tok-x-t0811"), "role": "business"}])
    hook.table.refresh()
    _auth(p, [u for u in USERS if u["name"] != A3])
    hook.table.refresh()
    recs = [json.loads(x) for x in audit.path.read_text(encoding="utf-8").splitlines()]
    assert len([r for r in recs if r["status"] == "config_warning"]) == 2


def test_no_warning_for_steward_or_analyst_without_approve(tmp_path, capsys):
    audit = AuditLog(tmp_path / f"audit-{SUF}" / "audit.jsonl")
    _hook(tmp_path, [u for u in USERS if u["name"] != A3], audit=audit)
    assert "config_warning" not in (audit.path.read_text(encoding="utf-8") if audit.path.exists() else "")
    assert "approve" not in capsys.readouterr().err


# ---------------------------------------------------------------- HTTP（AP-S1～S3、S5～S7）

@pytest.fixture
def ana_server(tmp_path, monkeypatch):
    import uvicorn

    from semantic_mcp.deploy import build_http_app, prepare
    root = setup(tmp_path)
    write(root, "core/package.yaml", {"approvals_required": 1})
    auth = _auth(tmp_path / f"auth-{SUF}.yaml", USERS)
    monkeypatch.setenv("SEMANTIC_ROOT", str(root))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "core")
    monkeypatch.setenv("SEMANTIC_AUTH_FILE", str(auth))
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / f"audit-{SUF}" / "audit.jsonl"))
    monkeypatch.delenv("SEMANTIC_EVAL", raising=False)
    tools, g, audit, table = prepare(http=True)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(build_http_app(tools, g, audit, table), host="127.0.0.1", port=port,
                                           log_level="warning", lifespan="on"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield {"url": f"http://127.0.0.1:{port}/mcp", "root": root, "audit": tmp_path / f"audit-{SUF}" / "audit.jsonl"}
    server.should_exit = True
    th.join(10)


def test_ap_s1_s3_s5_s6_s7_over_http(ana_server):
    url, root = ana_server["url"], ana_server["root"]
    # AP-S1：analyst1 propose 一個 concept → draft，歷史 by=analyst1
    out = hcall(url, TOK[A1], "propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT})
    assert out.get("ok") is True and out.get("status") == "draft", out
    h = hcall(url, TOK[A1], "history", {"id": "vip"})
    assert [e["by"] for e in h["entries"]] == [A1], h
    # AP-S3：propose 清單空的 analyst2 → denied、提示找 steward，檔案沒寫
    out = hcall(url, TOK[A2], "propose", {"kind": "concept", "id": "vip2", "data": NEW_CONCEPT})
    assert out == {"error": f"{A2} 沒有在語意包 core 提案（propose）的權限；請 steward 在授權檔 propose 加上 core",
                   "denied": True}
    assert not (root / "core/concepts/vip2.yaml").exists()
    # AP-S6：只有 tools 白名單 → denied
    out = hcall(url, TOK[LIM], "propose", {"kind": "concept", "id": "vip3", "data": NEW_CONCEPT})
    assert out.get("denied") is True and "tools 白名單" in out["error"]
    # AP-S5：approve、revert、deprecate、delete 全部 denied（含另有 approve 清單的 analyst3），檔案不變
    before = {p: p.read_text(encoding="utf-8") for p in root.rglob("*.yaml")}
    for tok in (TOK[A1], TOK[A3]):
        for tool, args in (("approve", {"id": "vip"}), ("revert", {"id": "intake", "version": 1}),
                           ("deprecate", {"id": "big_order", "replaced_by": "intake"}), ("delete", {"id": "vip"})):
            out = hcall(url, tok, tool, args)
            assert out.get("denied") is True and "請找 steward" in out["error"], (tool, out)
    assert {p: p.read_text(encoding="utf-8") for p in root.rglob("*.yaml")} == before
    # AP-S7／AP-I5：作者在 authors、steward（非作者）核可照現有關卡
    pend = hcall(url, TOK[STW], "pending", {})
    item = next(i for i in pend["items"] if i["id"] == "core.vip")
    assert A1 in item["authors"]
    out = hcall(url, TOK[STW], "approve", {"id": "vip"})
    assert out.get("effective") or out.get("ok"), out
    assert hcall(url, TOK[A1], "get", {"id": "vip"}).get("status") == "approved"
    # 稽核：寫入的 user＝token 名稱
    recs = [json.loads(x) for x in ana_server["audit"].read_text(encoding="utf-8").splitlines()]
    assert any(r.get("user") == A1 and r["tool"] == "propose" and r["status"] == "ok" for r in recs)
    assert any(r.get("user") == A3 and r["tool"] == "approve" and r["status"] == "denied" for r in recs)


def test_ap_s2_update_approved_metric_keeps_current_version(ana_server):
    url = ana_server["url"]
    before = hcall(url, TOK[A1], "compute", {"metric": "intake"})
    assert "rows" in before, before
    out = hcall(url, TOK[A1], "update", {"id": "intake", "patch": {
        "sql": "SELECT d, amt * 2 AS value FROM orders WHERE ok = 'Y'"}})
    assert out.get("ok") is True and out.get("target") == "draft", out
    after = hcall(url, TOK[A1], "compute", {"metric": "intake"})
    assert after["rows"] == before["rows"]
    pend = hcall(url, TOK[STW], "pending", {})
    assert A1 in next(i for i in pend["items"] if i["id"] == "core.intake")["authors"]

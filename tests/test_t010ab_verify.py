"""T-010a／T-010b 獨立驗收（對抗測試）：HTTP token、每包權限、身分、稽核、併發、payload、過期草稿、啟動檢查、git 自動提交。

通過的測試是回歸防護；`xfail(strict=True)` 是驗收時找到、還沒修的問題（修好後 xfail 會變 XPASS → 失敗，提醒拿掉標記）。
所有寫入都在 tmp_path；不碰 semantics/ 與共用 PG。"""
import json
import os
import subprocess
import threading
from pathlib import Path

import anyio
import httpx2
import pytest
import yaml

from semantic_mcp.auth import AuthConfigError, AuthTable, ToolHook, hash_token
from semantic_mcp.documents import sha256
from test_governance import NEW_CONCEPT, setup
from test_http_auth import (TOKENS, audit_lines, auth_file, call, free_port, http_server,  # noqa: F401  fixture
                            post_initialize, run_serve)
from test_store import write

ROOT = Path(__file__).resolve().parent.parent
SECRET = "SALES-SECRET-TEXT-9f3"


def add_sales_secrets(root: Path):
    """sales 語意包（core server 的 reader 沒有 sales 讀取權限）放一個機密概念與一份機密文件。"""
    write(root, "sales/concepts/secret_deal.yaml", {"name": "機密折扣", "definition": f"{SECRET} 關係企業 37% 折扣"})
    doc = root / "sales/docs/secret.md"
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text(f"# 機密\n\n## §1 折扣\n\n{SECRET} 內部折扣表\n", encoding="utf-8")
    write(root, "sales/documents/secret.yaml", {"name": "機密折扣表", "path": "docs/secret.md", "status": "approved",
                                                "sha256": sha256(doc)})


def leaks(out) -> bool:
    s = json.dumps(out, ensure_ascii=False)
    return SECRET in s or "secret_deal" in s or "sales.secret" in s


def mcp_post(url: str, headers: dict, body: dict) -> httpx2.Response:
    h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", **headers}
    return httpx2.post(url, json=body, headers=h, timeout=30)


# ---------------------------------------------------------------- token 與標頭

def test_auth_header_variants(http_server):
    url, tok = http_server["url"], TOKENS["reader"]
    assert post_initialize(url, tok).status_code == 200
    ok_scheme = [f"bearer {tok}", f"BEARER {tok}"]                 # RFC 7235：scheme 不分大小寫
    bad = [f"Bearer {tok.upper()}", f"Bearer  {tok}", f"Basic {tok}", tok, f"Bearer {hash_token(tok)}",
           f"Bearer {tok}x", f"Bearer {tok[:-1]}"]
    for v in ok_scheme:
        assert mcp_post(url, {"Authorization": v}, INIT).status_code == 200, v
    for v in bad:
        assert mcp_post(url, {"Authorization": v}, INIT).status_code == 401, v
    assert mcp_post(url, {"X-Authorization": f"Bearer {tok}"}, INIT).status_code == 401
    assert httpx2.post(url + f"?access_token={tok}", json=INIT,
                       headers={"Accept": "application/json, text/event-stream"}, timeout=30).status_code == 401
    # 預設綁 127.0.0.1：非本機 Host 標頭被 SDK 擋下（DNS rebinding）
    assert mcp_post(url, {"Authorization": f"Bearer {tok}", "Host": "evil.example"}, INIT).status_code == 421


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}


def test_session_cannot_be_reused_with_another_token(http_server):
    url = http_server["url"]
    r = post_initialize(url, TOKENS["alice"])
    sid = r.headers["mcp-session-id"]
    hdr = {"mcp-session-id": sid, "mcp-protocol-version": "2025-06-18"}
    mcp_post(url, {**hdr, "Authorization": f"Bearer {TOKENS['alice']}"},
             {"jsonrpc": "2.0", "method": "notifications/initialized"})
    body = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "pending", "arguments": {}}}
    assert mcp_post(url, {**hdr, "Authorization": f"Bearer {TOKENS['alice']}"}, body).status_code == 200
    assert mcp_post(url, {**hdr, "Authorization": f"Bearer {TOKENS['reader']}"}, body).status_code == 404
    assert mcp_post(url, hdr, body).status_code == 401


def test_request_body_over_4mb_rejected(http_server):
    body = {**INIT, "params": {**INIT["params"], "clientInfo": {"name": "x" * 5_000_000, "version": "0"}}}
    assert mcp_post(http_server["url"], {"Authorization": f"Bearer {TOKENS['reader']}"}, body).status_code == 413


# ---------------------------------------------------------------- 每包權限：寫入

def test_cross_package_writes_and_approvals_denied(http_server):
    url, root = http_server["url"], http_server["root"]
    add_sales_secrets(root)
    before = (root / "sales/concepts/secret_deal.yaml").read_text(encoding="utf-8")
    for who, tool, args in [
        ("carol", "propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT, "package": "sales"}),
        ("carol", "update", {"id": "sales.secret_deal", "patch": {"definition": "pwn"}}),
        ("carol", "delete", {"id": "sales.secret_deal"}),
        ("carol", "deprecate", {"id": "sales.secret_deal", "replaced_by": "core.intake"}),
        ("alice", "approve", {"id": "sales.secret_deal"}),
        ("alice", "revert", {"id": "sales.secret_deal", "version": 1}),
        ("alice", "approve", {"id": "CORE.intake"}),                     # 大小寫變體不會對到別的語意包
        ("bob", "propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT}),   # 只能核可，不能提案
    ]:
        out = call(url, who, tool, args)
        assert out.get("denied") is True, (who, tool, out)
    assert (root / "sales/concepts/secret_deal.yaml").read_text(encoding="utf-8") == before
    assert not (root / "sales/concepts/vip.yaml").exists() and not (root / "core/concepts/vip.yaml").exists()


def test_two_person_rule_resets_when_draft_changes(http_server):
    url = http_server["url"]
    assert call(url, "carol", "propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT})["ok"]
    assert call(url, "alice", "approve", {"id": "vip"})["approvals"] == "1/2"
    assert call(url, "alice", "approve", {"id": "core.vip"})["ok"] is False          # 全名也算同一人
    # 提案人在 alice 核可後偷改內容 → 版本變了，alice 的核可不再算
    assert call(url, "carol", "update", {"id": "vip", "patch": {"definition": "偷改"}})["ok"]
    r = call(url, "bob", "approve", {"id": "vip"})
    assert r["ok"] and r["effective"] is False and r["approved_by"] == ["bob"], r


def test_stale_draft_approve_refused(http_server):
    url, root = http_server["url"], http_server["root"]
    assert call(url, "alice", "update", {"id": "intake", "patch": {"definition": "新口徑"}})["target"] == "draft"
    p = root / "core/metrics/intake.yaml"
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    d["description"] = "現行版本在草稿之後被改了"
    p.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    r = call(url, "bob", "approve", {"id": "intake"})
    assert r["ok"] is False and r.get("stale") is True, r


def test_concurrent_http_writers_get_unique_versions(http_server):
    url = http_server["url"]
    assert call(url, "carol", "propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT})["ok"]
    res = {}

    def go(i):
        res[i] = call(url, "carol" if i % 2 else "alice", "update", {"id": "vip", "patch": {"definition": f"d{i}"}})
    ths = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    assert all(r.get("ok") for r in res.values()), res
    vs = [e["version"] for e in call(url, "reader", "history", {"id": "vip"})["entries"]]
    assert len(vs) == len(set(vs)) == 7


# ---------------------------------------------------------------- 每包權限：讀取（找到的問題）

@pytest.mark.parametrize("tool,args", [
    ("get", {"id": "sales.secret_deal"}),
    ("get", {"id": "sales.secret_deal", "detail": "full"}),
    ("history", {"id": "sales.secret_deal"}),
    ("impact", {"id": "sales.secret_deal"}),
    ("read_document", {"id": "sales.secret", "section": "§1"}),
])
@pytest.mark.xfail(strict=True, reason="V-01：讀取工具用全名 id 可讀沒有權限的語意包（只檢查 package 參數；Tools.get 的全名後備不看可見範圍）")
def test_read_by_full_id_respects_package_permission(http_server, tool, args):
    add_sales_secrets(http_server["root"])
    out = call(http_server["url"], "reader", tool, args)
    assert out.get("denied") is True or not leaks(out), out


@pytest.mark.parametrize("tool,args", [
    ("search", {"text": "機密折扣", "package": "sales"}),
    ("list_documents", {"package": "sales"}),
    ("query", {"sql": "SELECT 1", "source": "sales.db"}),
    ("describe_source", {"source": "sales.db"}),
    ("profile", {"table": "orders", "source": "sales.db"}),
    ("context", {"question": "機密折扣是多少"}),
    ("list_functions", {}),
    ("evaluate", {}),
])
def test_read_tools_with_package_or_scoped_lookup_do_not_leak(http_server, tool, args):
    add_sales_secrets(http_server["root"])
    out = call(http_server["url"], "reader", tool, args)
    s = json.dumps(out, ensure_ascii=False)
    assert out.get("denied") is True or (SECRET not in s and "sales.secret" not in s), out


@pytest.mark.parametrize("tool,args", [("pending", {}), ("gaps", {}), ("read_document", {"id": "nosuch"}),
                                       ("collect", {"doc_id": "nosuch"})])
@pytest.mark.xfail(strict=True, reason="V-02：pending／gaps 列出所有語意包；read_document／collect 的錯誤訊息列出所有文件")
def test_listings_do_not_expose_other_packages(http_server, tool, args):
    add_sales_secrets(http_server["root"])
    out = call(http_server["url"], "reader", tool, args)
    assert not leaks(out), out


# ---------------------------------------------------------------- 稽核紀錄

def test_audit_has_every_call_and_no_secrets(http_server):
    url, log = http_server["url"], http_server["audit"]
    calls = [("reader", "search", {"text": "接單"}), ("reader", "propose", {"kind": "concept", "id": "v", "data": NEW_CONCEPT}),
             ("carol", "approve", {"id": "intake"}), ("reader", "get", {"id": "nosuch"}),
             ("carol", "propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT}),
             ("reader", "query", {"sql": "DELETE FROM orders"})]
    for who, tool, args in calls:
        call(url, who, tool, args)
    post_initialize(url, "wrong-token")
    lines = audit_lines(log)
    assert [(r["user"], r["tool"]) for r in lines] == [(w, t) for w, t, _ in calls]
    assert [r["status"] for r in lines] == ["ok", "denied", "denied", "error", "ok", "error"]
    text = log.read_text(encoding="utf-8")
    for tok in TOKENS.values():
        assert tok not in text and hash_token(tok) not in text


@pytest.mark.xfail(strict=True, reason="V-04：驗證沒過的 propose／update／approve 回 {ok: false, errors: [...]}（沒有 error 鍵），稽核記成 ok")
def test_audit_status_for_rejected_validation(http_server):
    url, log = http_server["url"], http_server["audit"]
    out = call(url, "carol", "propose", {"kind": "concept", "id": "bad", "data": {**NEW_CONCEPT, "uses": ["nosuch"]}})
    assert out.get("ok") is False
    assert audit_lines(log)[-1]["status"] != "ok"


@pytest.mark.xfail(strict=True, reason="V-05：401（沒帶或錯的 token）不寫稽核也不寫 log（uvicorn log_level=warning），無法偵測外洩或撤銷 token 的使用")
def test_failed_auth_is_recorded(http_server):
    post_initialize(http_server["url"], "stolen-or-revoked-token")
    log = http_server["audit"]
    assert log.exists() and any(r.get("status") in ("unauthenticated", "denied") for r in audit_lines(log))


# ---------------------------------------------------------------- 權限檢查與實際寫入的語意包要一致

@pytest.mark.xfail(strict=True, reason="V-03：ToolHook 用 refresh 前的 Store 決定 id 所在的語意包；別的行程新增同名物件後，"
                                       "短 id 被檢查成 A 包、實際寫到 B 包")
def test_permission_check_uses_fresh_store(tmp_path, monkeypatch):
    from semantic_mcp.deploy import prepare
    from semantic_mcp.server import build_server
    root = setup(tmp_path)          # sales imports core；core.intake 存在
    p = tmp_path / "auth.yaml"
    p.write_text(yaml.safe_dump({"users": [{"name": "carlos", "token_sha256": hash_token("t-carlos"),
                                            "read": ["sales"], "propose": ["core"]}]}), encoding="utf-8")
    monkeypatch.setenv("SEMANTIC_ROOT", str(root))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "sales")
    monkeypatch.setenv("SEMANTIC_AUTH_FILE", str(p))
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / "a.jsonl"))
    tools, gov, audit, table = prepare(http=True)
    gov.identity = lambda: "carlos"
    hook = ToolHook(tools.package, audit, table, gov)
    hook.identity = lambda: "carlos"
    server = build_server(tools, gov, hook=hook)
    # 另一個行程（例如 sales 的 server）新增 sales.intake 草稿；本行程還沒 refresh
    write(root, "sales/metrics/intake.yaml", {"name": "業務接單", "source": "db"})
    before = (root / "sales/metrics/intake.yaml").read_text(encoding="utf-8")
    anyio.run(server.call_tool, "update", {"id": "intake", "patch": {"definition": "carlos 改的"}})
    # carlos 沒有 sales 的提案權限：sales.intake 不可以被改
    assert (root / "sales/metrics/intake.yaml").read_text(encoding="utf-8") == before


# ---------------------------------------------------------------- 授權設定檔與啟動檢查

@pytest.mark.xfail(strict=True, reason="V-06：名稱只在儲存時 strip、比對重複時沒 strip（也沒 casefold，但治理身分會 casefold）；"
                                       "'alice' 與 'alice ' 兩筆都載入，by_name 被後者覆蓋 → 前者的 token 拿到後者的權限")
def test_auth_names_must_be_unique_after_normalization(tmp_path):
    p = tmp_path / "a.yaml"
    p.write_text(yaml.safe_dump({"users": [
        {"name": "alice", "token_sha256": hash_token("t1"), "read": ["core"]},
        {"name": "alice ", "token_sha256": hash_token("t2"), "read": ["*"], "approve": ["*"]}]}), encoding="utf-8")
    with pytest.raises(AuthConfigError):
        AuthTable.load(p)


@pytest.mark.parametrize("content,needle", [
    ({"users": []}, "users"),
    ({"users": [{"name": "a", "token_sha256": "a" * 64, "read": "core"}]}, "清單"),
    ({"users": [{"name": "a", "token_sha256": "a" * 64, "admin": True}]}, "不認得"),
    ({"users": [{"token_sha256": "a" * 64}]}, "缺 name"),
    ("users: [", "讀不到"),
])
def test_startup_refuses_bad_auth_file(tmp_path, content, needle):
    root = setup(tmp_path)
    p = tmp_path / "auth.yaml"
    p.write_text(content if isinstance(content, str) else yaml.safe_dump(content), encoding="utf-8")
    r = run_serve({"SEMANTIC_ROOT": str(root), "SEMANTIC_PACKAGE": "core", "SEMANTIC_AUTH_FILE": str(p),
                   "SEMANTIC_AUDIT_LOG": str(tmp_path / "a.jsonl")}, "--http", "--port", str(free_port()))
    assert r.returncode == 2 and needle in r.stderr, r.stderr


def test_startup_refuses_unwritable_audit_and_ambiguous_package(tmp_path):
    root = setup(tmp_path)
    (tmp_path / "adir").mkdir()
    base = {"SEMANTIC_ROOT": str(root), "SEMANTIC_PACKAGE": "core", "SEMANTIC_AUTH_FILE": str(auth_file(tmp_path))}
    r = run_serve({**base, "SEMANTIC_AUDIT_LOG": str(tmp_path / "adir")}, "--http", "--port", str(free_port()))
    assert r.returncode == 2 and "稽核紀錄寫不進去" in r.stderr
    r = run_serve({**base, "SEMANTIC_PACKAGE": "", "SEMANTIC_AUDIT_LOG": str(tmp_path / "a.jsonl")},
                  "--http", "--port", str(free_port()))
    assert r.returncode == 2 and "多個語意包" in r.stderr


# ---------------------------------------------------------------- git 自動提交

def test_git_commit_author_is_token_identity_and_leaves_other_staged_files(tmp_path, monkeypatch):
    from semantic_mcp.governance import Governance
    root = setup(tmp_path)
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, capture_output=True, text=True)  # noqa: E731
    git("init", "-q")
    git("add", "-A")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    (tmp_path / "unrelated.txt").write_text("x", encoding="utf-8")
    git("add", "unrelated.txt")
    monkeypatch.setenv("SEMANTIC_GIT_COMMIT", "1")
    ev = tmp_path / "eval" / "questions.yaml"
    a, b = Governance(root, "core", "alice", ev), Governance(root, "core", "bob", ev)
    b.identity = lambda: "Bob"                      # HTTP 模式：身分來自 token
    assert a.propose("concept", "vip", NEW_CONCEPT)["ok"]
    assert a.approve("vip")["approvals"] == "1/2"
    assert b.approve("vip")["effective"]
    log = git("log", "-1", "--format=%an|%s").stdout.strip()
    assert log.startswith("bob|semantic: approve core.vip")
    assert "A  unrelated.txt" in git("status", "--short").stdout           # 使用者自己暫存的檔案沒被一起提交
    assert not [f for f in git("ls-files").stdout.split() if f.endswith(".lock") or ".audit" in f]


# ---------------------------------------------------------------- 文件

@pytest.mark.xfail(strict=True, reason="V-07：docs/deploy.md 的環境變數表沒有 SEMANTIC_GIT_COMMIT（R-18 備份開關）、"
                                       "SEMANTIC_MAX_PAYLOAD_BYTES（R-22）、SEMANTIC_EVAL")
def test_deploy_doc_lists_all_env_vars():
    doc = (ROOT / "docs/deploy.md").read_text(encoding="utf-8")
    for v in ("SEMANTIC_GIT_COMMIT", "SEMANTIC_MAX_PAYLOAD_BYTES", "SEMANTIC_EVAL"):
        assert v in doc, v

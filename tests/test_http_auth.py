"""T-010b：streamable-HTTP + bearer token、身分來自 token、每包權限、稽核紀錄、啟動檢查（R-01/R-02/R-10/R-15）。

真的起一個 HTTP server（uvicorn，背景執行緒），用 mcp SDK 的 streamable-HTTP client 呼叫。"""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import anyio
import httpx2
import pytest
import yaml

from semantic_mcp.audit import clip
from semantic_mcp.auth import AuthConfigError, AuthTable, hash_token
from test_governance import NEW_CONCEPT, setup
from test_store import write

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"

TOKENS = {"reader": "tok-reader-1", "carol": "tok-carol-proposer", "alice": "tok-alice-both", "bob": "tok-bob-approver",
          "outsider": "tok-outsider"}
RIGHTS = {
    "reader": {"read": ["core"]},
    "carol": {"read": ["core"], "propose": ["core"]},
    "alice": {"read": ["core"], "propose": ["core"], "approve": ["core"]},
    "bob": {"read": ["*"], "approve": ["core"]},
    "outsider": {"read": ["sales"], "propose": ["sales"]},
}


def auth_file(tmp_path: Path) -> Path:
    users = [{"name": n, "token_sha256": hash_token(TOKENS[n]), **RIGHTS[n]} for n in TOKENS]
    p = tmp_path / "auth.yaml"
    p.write_text(yaml.safe_dump({"users": users}), encoding="utf-8")
    return p


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def http_server(tmp_path, monkeypatch):
    import uvicorn

    from semantic_mcp.deploy import build_http_app, prepare
    root = setup(tmp_path)
    monkeypatch.setenv("SEMANTIC_ROOT", str(root))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "core")
    monkeypatch.setenv("SEMANTIC_USER", "mallory")          # HTTP 模式不可採用
    monkeypatch.setenv("SEMANTIC_AUTH_FILE", str(auth_file(tmp_path)))
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / "audit" / "audit.jsonl"))
    monkeypatch.delenv("SEMANTIC_EVAL", raising=False)
    tools, gov, audit, table = prepare(http=True)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(build_http_app(tools, gov, audit, table), host="127.0.0.1", port=port,
                                           log_level="warning", lifespan="on"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield {"url": f"http://127.0.0.1:{port}/mcp", "root": root, "audit": tmp_path / "audit" / "audit.jsonl"}
    server.should_exit = True
    th.join(10)


def call(url: str, user: str | None, name: str, args: dict) -> dict:
    from mcp.client.client import Client
    from mcp.client.streamable_http import streamable_http_client

    async def go():
        headers = {"Authorization": f"Bearer {TOKENS[user]}"} if user else {}
        async with httpx2.AsyncClient(headers=headers, timeout=60) as hc:
            async with Client(streamable_http_client(url, http_client=hc)) as c:
                res = await c.call_tool(name, args)
                data = res.structured_content
                if data is None or not isinstance(data, dict) or ("error" not in data and "pending_count" not in data):
                    data = json.loads(res.content[0].text)
                return data
    return anyio.run(go)


def post_initialize(url: str, token: str | None) -> httpx2.Response:
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx2.post(url, json=body, headers=headers, timeout=30)


def audit_lines(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


# ---------------------------------------------------------------- HTTP

def test_no_or_bad_token_is_401(http_server):
    url = http_server["url"]
    assert post_initialize(url, None).status_code == 401
    assert post_initialize(url, "not-a-token").status_code == 401
    assert post_initialize(url, TOKENS["reader"]).status_code == 200
    with pytest.raises(Exception):
        call(url, None, "search", {"text": "接單"})


def test_permissions_and_identity_from_token(http_server):
    url, root = http_server["url"], http_server["root"]
    # 讀取：reader 可以；只對 sales 有權限的 outsider 連 core server 什麼都不能用
    assert "candidates" in call(url, "reader", "search", {"text": "接單"})
    out = call(url, "outsider", "search", {"text": "接單"})
    assert out.get("denied") is True and "讀取權限" in out["error"]
    # reader 不能提案
    out = call(url, "reader", "propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT})
    assert out.get("denied") is True and "提案" in out["error"]
    assert not (root / "core/concepts/vip.yaml").exists()
    # carol 可提案，但不能核可（自己的也不行）
    out = call(url, "carol", "propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT})
    assert out.get("ok"), out
    out = call(url, "carol", "approve", {"id": "vip"})
    assert out.get("denied") is True and "核可權限" in out["error"]
    out = call(url, "carol", "revert", {"id": "vip", "version": 1})
    assert out.get("denied") is True
    # core 要兩個不同 token 核可；同一 token 兩次無效
    r1 = call(url, "alice", "approve", {"id": "vip"})
    assert r1.get("ok") and r1["approvals"] == "1/2", r1
    r2 = call(url, "alice", "approve", {"id": "vip"})
    assert r2.get("ok") is False and "兩次無效" in r2["error"]
    r3 = call(url, "bob", "approve", {"id": "vip"})
    assert r3.get("ok") and r3["effective"] and r3["approved_by"] == ["alice", "bob"], r3
    # 歷史裡的身分來自 token，不是 SEMANTIC_USER=mallory
    hist = call(url, "reader", "history", {"id": "vip"})
    assert "mallory" not in json.dumps(hist, ensure_ascii=False)
    assert [(e["action"], e["by"]) for e in hist["entries"]][:1] == [("propose", "carol")]
    assert {e["by"] for e in hist["entries"] if e["action"] == "approve"} == {"alice", "bob"}


def test_audit_lines_written(http_server):
    url, log = http_server["url"], http_server["audit"]
    long_sql = "SELECT 1 /*" + "x" * 5000 + "*/"
    call(url, "reader", "query", {"sql": long_sql})
    call(url, "reader", "query", {"sql": "SELECT amt FROM orders"})
    call(url, "reader", "propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT})
    lines = audit_lines(log)
    assert len(lines) == 3
    for rec in lines:
        assert {"ts", "user", "tool", "args", "status", "rows", "ms"} <= set(rec)
        assert rec["user"] == "reader"
    assert len(lines[0]["args"]["sql"]) < 2100 and "截斷" in lines[0]["args"]["sql"]
    assert lines[1]["tool"] == "query" and lines[1]["status"] == "ok" and lines[1]["rows"] == 3
    assert lines[2]["tool"] == "propose" and lines[2]["status"] == "denied"


# ---------------------------------------------------------------- 啟動檢查（R-15）

def run_serve(env_extra: dict, *args) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(SRC), **env_extra}
    return subprocess.run([sys.executable, "-m", "semantic_mcp", "serve", *args], env=env, capture_output=True,
                          text=True, timeout=60, stdin=subprocess.DEVNULL)


def test_startup_refuses_unknown_package(tmp_path):
    root = setup(tmp_path)
    p = run_serve({"SEMANTIC_ROOT": str(root), "SEMANTIC_PACKAGE": "nosuch",
                   "SEMANTIC_AUDIT_LOG": str(tmp_path / "a.jsonl"), "SEMANTIC_AUTH_FILE": str(auth_file(tmp_path))},
                  "--http", "--port", str(free_port()))
    assert p.returncode == 2 and "沒有語意包 nosuch" in p.stderr


def test_startup_refuses_semantic_errors(tmp_path):
    root = setup(tmp_path)
    write(root, "core/metrics/broken.yaml", {"name": "壞掉", "status": "approved", "nonsense_field": 1})
    p = run_serve({"SEMANTIC_ROOT": str(root), "SEMANTIC_PACKAGE": "core", "SEMANTIC_AUDIT_LOG": str(tmp_path / "a.jsonl")})
    assert p.returncode == 2 and "語意有" in p.stderr and "錯誤" in p.stderr


def test_http_requires_auth_file(tmp_path):
    root = setup(tmp_path)
    env = {"SEMANTIC_ROOT": str(root), "SEMANTIC_PACKAGE": "core", "SEMANTIC_AUDIT_LOG": str(tmp_path / "a.jsonl"),
           "SEMANTIC_AUTH_FILE": ""}
    p = run_serve(env, "--http", "--port", str(free_port()))
    assert p.returncode == 2 and "SEMANTIC_AUTH_FILE" in p.stderr


# ---------------------------------------------------------------- 單元

def test_auth_file_validation(tmp_path):
    p = tmp_path / "a.yaml"
    p.write_text(yaml.safe_dump({"users": [{"name": "a", "token_sha256": "abc"}]}), encoding="utf-8")
    with pytest.raises(AuthConfigError, match="64"):
        AuthTable.load(p)
    h = hash_token("t")
    p.write_text(yaml.safe_dump({"users": [{"name": "a", "token_sha256": h}, {"name": "b", "token_sha256": h}]}),
                 encoding="utf-8")
    with pytest.raises(AuthConfigError, match="重複"):
        AuthTable.load(p)
    p.write_text(yaml.safe_dump({"users": [{"name": "a", "token_sha256": h, "read": ["core"]}]}), encoding="utf-8")
    t = AuthTable.load(p)
    assert t.verify("t").name == "a" and t.verify("x") is None and t.verify("") is None


def test_token_cli_prints_matching_hash():
    out = subprocess.run([sys.executable, "-m", "semantic_mcp", "token", "dave"], env={**os.environ, "PYTHONPATH": str(SRC)},
                         capture_output=True, text=True, timeout=30).stdout.splitlines()
    tok = out[1].strip()
    sha = next(x.split(":", 1)[1].strip() for x in out if "token_sha256" in x)
    assert hash_token(tok) == sha and len(tok) >= 40


def test_clip_truncates_nested_strings():
    c = clip({"sql": "x" * 3000, "data": {"a": ["y" * 2500, 1]}})
    assert len(c["sql"]) < 2100 and len(c["data"]["a"][0]) < 2600 and c["data"]["a"][1] == 1


def test_stdio_hook_logs_with_semantic_user(tmp_path, monkeypatch):
    from semantic_mcp.deploy import build_stdio_server, prepare
    root = setup(tmp_path)
    monkeypatch.setenv("SEMANTIC_ROOT", str(root))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "core")
    monkeypatch.setenv("SEMANTIC_USER", "alice")
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / "s.jsonl"))
    tools, gov, audit, table = prepare(http=False)
    server = build_stdio_server(tools, gov, audit)
    anyio.run(server.call_tool, "propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT})
    rec = audit_lines(tmp_path / "s.jsonl")[-1]
    assert rec["user"] == "alice" and rec["tool"] == "propose" and rec["status"] == "ok"

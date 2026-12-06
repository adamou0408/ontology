"""T-073 對話式上手引導：guide(topic?) 依身分回下一步、範例問題從看得到的語意包產生且算得出、進度記住、不洩漏其他語意包。"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest
import yaml

from semantic_mcp import auth, onboarding
from semantic_mcp.auth import AuthTable, ToolHook, User
from semantic_mcp.server import Tools, build_server, compact_json
from semantic_mcp.store import Store

ROOT = Path(__file__).resolve().parents[1]
TODAY = "2026-12-01"
PACKS = {"core": ROOT / "semantics", "clinic": ROOT / "examples/clinic/semantics",
         "factory": ROOT / "examples/factory/semantics", "saas": ROOT / "examples/saas/semantics",
         "insurance": ROOT / "examples/insurance/semantics"}


@pytest.fixture(autouse=True)
def _onb_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ONBOARDING_DIR", str(tmp_path / "onb"))
    monkeypatch.delenv("SEMANTIC_GUIDE_ROLE", raising=False)


def _users():
    return [User("biz", "0" * 64, read=("*",), role="business"),
            User("ana", "1" * 64, read=("*",), role="analyst"),
            User("stew", "2" * 64, read=("*",), propose=("*",), approve=("*",), role="steward")]


def _rig(root, users, monkeypatch, package=None):
    """HTTP 模式的身分與權限（ToolHook＋AuthTable），身分由 monkeypatch 的 current_user_name 決定。"""
    tools = Tools(Store(root), package, TODAY)
    table = AuthTable(users)
    hook = ToolHook(tools.package, None, table, None)
    who = {"name": None}
    monkeypatch.setattr(auth, "current_user_name", lambda: who["name"])
    registered = {"search", "get", "context", "describe_source", "query", "list_functions", "gaps", "compute",
                  "list_dimensions", "guide", "fanout", "profile", "propose", "update", "deprecate", "delete",
                  "impact", "approve", "pending", "history", "revert", "evaluate", "list_documents",
                  "read_document", "collect"}

    def guide(topic: str | None = None) -> dict:
        return onboarding.guide(tools, onboarding.caller_from(hook, None, registered), topic)

    def compute(metric, period=None, group_by=None, compare=None) -> dict:
        return tools.compute(metric, period, group_by, None, None, None, None, compare)

    return tools, who, hook(guide), hook(compute)


def _skip_if_down(tools):
    from semantic_mcp.store import visible_sources
    from semantic_mcp.sources import engine, url_for
    for full in visible_sources(tools.store, tools.package):
        try:
            engine(url_for(tools.store.objects[full], tools.store.root.parent))
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"Source {full} 連不上：{e}")


def test_three_roles_walk_all_topics(monkeypatch):
    tools, who, guide, compute = _rig(PACKS["core"], _users(), monkeypatch)
    _skip_if_down(tools)
    expect = {"biz": ["start", "ask", "read_answer"],
              "ana": ["start", "ask", "read_answer", "explore", "gaps", "propose"],
              "stew": ["start", "ask", "read_answer", "explore", "gaps", "propose", "approve"]}
    starts = {}
    for name, topics in expect.items():
        who["name"] = name
        seen = []
        out = guide()
        while out.get("topic"):
            assert "error" not in out, out
            seen.append(out["topic"])
            assert out["next_topic"] == (topics[len(seen)] if len(seen) < len(topics) else None)
            if len(seen) == 1:
                starts[name] = out
            out = guide()
        assert seen == topics
        assert out["next_topic"] is None and "都帶過" in out["message"]
    # 依權限不同：能做的事、角色
    assert starts["biz"]["role"] == "business" and starts["ana"]["role"] == "analyst"
    assert starts["stew"]["role"] == "steward"
    assert not any("query" in r for r in starts["biz"]["can_do"])
    assert any("query" in r for r in starts["ana"]["can_do"]) and not any("approve" in r for r in starts["ana"]["can_do"])
    assert any("approve" in r for r in starts["stew"]["can_do"])
    # 範例問題：3 題、每題都在該身分下實際算得出值
    for name, st in starts.items():
        who["name"] = name
        assert len(st["try_asking"]) == 3 and len(st["examples"]) == 3
        for e in st["examples"]:
            r = compute(**e["compute"])
            assert "error" not in r and r["rows"], (name, e, r)
            assert e["compute"]["metric"].startswith("core.")


def test_role_gate_and_no_data_in_output(monkeypatch):
    tools, who, guide, _ = _rig(PACKS["core"], _users(), monkeypatch)
    _skip_if_down(tools)
    who["name"] = "biz"
    out = guide("explore")
    assert out["available"] is False and out["next_topic"] == "start"
    assert guide("approve")["available"] is False
    assert "error" in guide("nonsense")
    who["name"] = "stew"
    for t in onboarding.ORDER:
        o = guide(t)
        s = compact_json(o)
        assert '"rows"' not in s and '"value"' not in s and '"sql"' not in s, t   # 只回說明，不回資料
    rd = guide("read_answer")
    assert rd["first_line_preview"].startswith("【出處】指標：")
    assert any(x["line"].startswith("【出處】") for x in rd["how_to_read"]) and "未經核可" in rd["free_query_note"]


def test_progress_saved_without_questions(monkeypatch, tmp_path):
    tools, who, guide, _ = _rig(PACKS["core"], _users(), monkeypatch)
    _skip_if_down(tools)
    who["name"] = "ana"
    first = guide()
    assert first["topic"] == "start" and first["progress"]["saved"]
    assert guide()["topic"] == "ask"
    # 新的 server 行程（新 Tools）接著上次的進度
    tools2, who2, guide2, _ = _rig(PACKS["core"], _users(), monkeypatch)
    who2["name"] = "ana"
    assert guide2()["topic"] == "read_answer"
    files = list((tmp_path / "onb").iterdir())
    assert [f.name for f in files] == ["ana.json"]
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert set(data) == {"user", "done", "updated"} and data["done"] == ["start", "ask", "read_answer"]
    raw = files[0].read_text(encoding="utf-8")
    for q in first["try_asking"]:
        assert q not in raw
    # 匿名（沒有身分）不寫檔
    assert onboarding.save_progress(tools.store, None, ["start"]) is False


def test_no_leak_of_other_packages(tmp_path, monkeypatch):
    """主包 clinic 引用 core；只能讀 clinic 的人在 guide 裡看不到 core 的任何東西。"""
    root = tmp_path / "sem"
    shutil.copytree(PACKS["clinic"] / "clinic", root / "clinic")
    shutil.copytree(PACKS["core"] / "core", root / "core")
    py = root / "clinic" / "package.yaml"
    meta = yaml.safe_load(py.read_text(encoding="utf-8"))
    meta["imports"] = ["core"]
    py.write_text(yaml.safe_dump(meta, allow_unicode=True), encoding="utf-8")
    users = [User("only", "3" * 64, read=("clinic",), role="analyst"),
             User("both", "4" * 64, read=("clinic", "core"), role="analyst")]
    tools, who, guide, _ = _rig(root, users, monkeypatch, package="clinic")
    who["name"] = "only"
    outs = [guide(t) for t in ("start", "ask", "read_answer", "explore", "gaps", "propose")]
    s = compact_json(outs)
    assert "core" not in s and "公司共通語意" not in s
    assert [p["package"] for p in outs[0]["packages"]] == ["clinic"]
    assert all(e["compute"]["metric"].startswith("clinic.") for e in outs[0]["examples"])
    who["name"] = "both"
    assert [p["package"] for p in guide("start")["packages"]] == ["clinic", "core"]   # 有權限才列出


@pytest.mark.parametrize("pack", list(PACKS))
def test_examples_for_each_package(pack, monkeypatch):
    """五個語意包各自產生 3 題範例，全部來自該包的指標、在 business 身分下算得出（不綁行業）。"""
    tools, who, guide, compute = _rig(PACKS[pack], _users(), monkeypatch)
    _skip_if_down(tools)
    who["name"] = "biz"
    st = guide("start")
    assert len(st["examples"]) == 3, st["examples"]
    for e in st["examples"]:
        assert e["package"] == pack and e["compute"]["metric"].startswith(pack + ".")
        r = compute(**e["compute"])
        assert "error" not in r and r["rows"], (e, r)
        name = tools.store.objects[e["compute"]["metric"]].name
        assert name in e["question"]


def test_stdio_tool_prompt_and_instructions(tmp_path):
    """真的 MCP stdio：工具清單有 guide、instructions 提到 guide、prompts 有 onboarding；SEMANTIC_GUIDE_ROLE 示範角色。"""
    import anyio
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    env = {**os.environ, "SEMANTIC_ROOT": str(PACKS["clinic"]), "SEMANTIC_TODAY": TODAY, "SEMANTIC_USER": "newbie",
           "SEMANTIC_GUIDE_ROLE": "business", "SEMANTIC_ONBOARDING_DIR": str(tmp_path / "onb"),
           "SEMANTIC_AUDIT_LOG": str(tmp_path / "audit.jsonl"), "PYTHONPATH": str(ROOT / "src")}

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "semantic_mcp", "serve"], env=env)
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            init = await s.initialize()
            names = {t.name for t in (await s.list_tools()).tools}
            prompts = (await s.list_prompts()).prompts
            p = await s.get_prompt("onboarding")
            res = await s.call_tool("guide", {})
            return init.instructions, names, prompts, p, json.loads(res.content[0].text)

    instr, names, prompts, p, out = anyio.run(go)
    assert "guide" in names and "guide()" in instr
    assert [x.name for x in prompts] == ["onboarding"] and "guide()" in p.messages[0].content.text
    assert out["topic"] == "start" and out["role"] == "business" and out.get("demo_role") is True
    assert out["next_topic"] == "ask" and len(out["try_asking"]) == 3
    assert (tmp_path / "onb" / "newbie.json").exists()

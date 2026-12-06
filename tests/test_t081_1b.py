"""T-081-1b：analyst 即使有 tools 白名單也不能 approve／revert／deprecate／delete（D-190、AP-R3 優先於 AP-R4）。"""
import json

from semantic_mcp.audit import AuditLog
from semantic_mcp.auth import AuthTable, ToolHook, User, hash_token
from test_t012_verify import _auth

SUF = "t0811b"
BLOCKED = ("approve", "revert", "deprecate", "delete")


def test_analyst_with_tools_whitelist_cannot_use_blocked_tools():
    ana = User("a", "0" * 64, role="analyst", tools=("propose", "update", *BLOCKED, "search"))
    for t in BLOCKED:
        assert not ana.allows(t), t
    assert ana.allows("propose") and ana.allows("update") and ana.allows("search")
    assert not ana.allows("get")                     # 白名單沒列的仍然不行


def test_other_roles_whitelist_unchanged():
    for role in ("steward", "business", None):
        u = User("s", "0" * 64, role=role, tools=("approve", "delete"))
        assert u.allows("approve") and u.allows("delete") and not u.allows("search"), role


def _users():
    return [
        {"name": f"wl{SUF}", "token_sha256": hash_token("x"), "role": "analyst",
         "tools": ["propose", "approve", "delete"], "read": ["core"], "propose": ["core"], "approve": ["core"]},
        {"name": f"ok{SUF}", "token_sha256": hash_token("y"), "role": "analyst",
         "tools": ["search", "propose"], "read": ["core"], "propose": ["core"]},
    ]


def test_hook_denies_and_config_warning_once(tmp_path, capsys):
    audit = AuditLog(tmp_path / f"audit-{SUF}" / "audit.jsonl")
    p = _auth(tmp_path / f"auth-{SUF}.yaml", _users())
    table = AuthTable.load(p)
    hook = ToolHook("core", audit, table, None)
    table.on_config_warning = hook._config_warning
    table.report_warnings()
    for _ in range(3):
        table.refresh()
        table.report_warnings()
    for t in BLOCKED:
        out = hook.check(t, {"id": "intake"}, f"wl{SUF}")
        assert out and out["denied"] is True, t
    recs = [json.loads(x) for x in audit.path.read_text(encoding="utf-8").splitlines()]
    warns = [r for r in recs if r["status"] == "config_warning"]
    assert len(warns) == 1 and f"wl{SUF}" in warns[0]["error"] and f"ok{SUF}" not in warns[0]["error"]
    assert f"wl{SUF}" in capsys.readouterr().err

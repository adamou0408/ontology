"""T-006 獨立驗收：對建置與治理工具的對抗測試。所有寫入只發生在 tmp_path 的語意目錄。

標 xfail(strict=True) 的是驗收時找到的真實缺陷，修好後要拿掉標記。
"""
import json
from pathlib import Path

import anyio
import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools, build_server
from test_governance import NEW_CONCEPT, gov, setup, snapshot
from test_store import write


@pytest.fixture
def root(tmp_path):
    r = setup(tmp_path)
    assert Store(r).errors() == []
    return r


def outside_files(tmp_path: Path, root: Path) -> set[str]:
    return {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*")
            if p.is_file() and not p.is_relative_to(root)}


def server_for(g: Governance):
    tools = Tools(g.store)
    g.tools = tools
    server = build_server(tools, g)

    def call(name, args):
        res = anyio.run(server.call_tool, name, args)
        data = res.structured_content
        if data is None or "pending_count" not in data:
            data = json.loads(res.content[0].text)
        return data
    return call


# ---------------------------------------------------------------- 身分

@pytest.mark.parametrize("user", [None, "", "   ", "\t\n"])
def test_blank_identity_refuses_every_write(root, user):
    g = gov(root, user=user)
    before = snapshot(root)
    for res in (g.propose("concept", "vip", NEW_CONCEPT), g.update("intake", {"description": "x"}),
                g.deprecate("big_order", "intake"), g.delete("all_orders"), g.approve("big_order"),
                g.revert("intake", 1)):
        assert res.get("denied") is True
    assert snapshot(root) == before


def test_whitespace_variant_is_same_approver(root):
    gov(root, "alice").update("intake", {"definition": "新口徑"})
    assert gov(root, " alice ").approve("intake")["approvals"] == "1/2"
    r = gov(root, "alice\t").approve("intake")
    assert r["ok"] is False and "兩次無效" in r["error"]
    assert Store(root).objects["core.intake"].definition == "已確認訂單的金額"


@pytest.mark.xfail(reason="身分比對區分大小寫：Alice 與 alice 算兩個不同核可者，core 一人即可湊滿 2/2", strict=True)
def test_case_variant_is_same_approver(root):
    gov(root, "alice").update("intake", {"definition": "新口徑"})
    gov(root, "alice").approve("intake")
    r = gov(root, "ALICE").approve("intake")
    assert r["ok"] is False
    assert Store(root).objects["core.intake"].definition == "已確認訂單的金額"


def test_approval_on_old_version_does_not_count(root):
    alice, bob = gov(root, "alice"), gov(root, "bob")
    alice.update("intake", {"definition": "v1"})
    alice.approve("intake")
    bob.update("intake", {"definition": "v2"})                # 新版本
    r = alice.approve("intake")                               # alice 對新版本核可：只算 1 票
    assert r["ok"] and r["effective"] is False and r["approved_by"] == ["alice"]
    assert Store(root).objects["core.intake"].definition == "已確認訂單的金額"
    r = bob.approve("intake")
    assert r["effective"] and Store(root).objects["core.intake"].definition == "v2"


def test_package_approvals_required_three(root):
    write(root, "sales/package.yaml", {"imports": ["core"], "approvals_required": 3})
    write(root, "sales/metrics/margin.yaml", {"name": "毛利", "source": "db", "definition": "售價減成本", "not_": ["營收"],
                                              "sql": "SELECT amt AS value FROM orders WHERE ok = 'Y'",
                                              "examples": [{"question": "q", "correct": "c"}]})
    assert gov(root, "a").approve("sales.margin")["approvals"] == "1/3"
    assert gov(root, "a").approve("sales.margin")["ok"] is False
    assert gov(root, "b").approve("sales.margin")["approvals"] == "2/3"
    assert Store(root).objects["sales.margin"].status == "draft"
    assert gov(root, "c").approve("sales.margin")["effective"] is True


# ---------------------------------------------------------------- 退步攔截

def test_delete_metric_used_by_question_is_blocked_at_approve(root):
    write(root, "core/metrics/intake2.yaml", {**yaml.safe_load((root / "core/metrics/intake.yaml").read_text("utf-8")),
                                              "id": "intake2", "aliases": []})
    g = gov(root)
    g.reload()
    r = g.delete("intake")                      # 沒有語意物件引用 intake，但驗收題 T01 用到
    assert r["ok"] and r["target"] == "draft"
    r = g.approve("intake")
    assert r["ok"] is False and [b["id"] for b in r["broken"]] == ["T01"]
    assert "core.intake" in Store(root).objects


def test_deprecate_to_draft_replacement_is_blocked(root):
    g = gov(root)
    assert g.propose("metric", "intake_new", {"name": "新接單", "source": "db", "definition": "x", "not_": ["y"],
                                              "sql": "SELECT d, amt AS value FROM orders WHERE ok = 'Y'",
                                              "examples": [{"question": "q", "correct": "c"}]})["ok"]
    assert g.deprecate("intake", "intake_new")["target"] == "draft"
    r = g.approve("intake")
    assert r["ok"] is False and "T01" in [b["id"] for b in r["broken"]]


def test_rule_applies_to_change_is_blocked(root):
    g = gov(root)
    assert g.update("confirmed", {"applies_to": ["customers"]})["ok"]
    r = g.approve("confirmed")
    assert r["ok"] is False and "T01" in [b["id"] for b in r["broken"]]
    assert Store(root).objects["core.confirmed"].applies_to == ["orders"]


def test_rule_sql_any_weakened_is_blocked(root):
    g = gov(root)
    assert g.update("confirmed", {"sql_any": ["1=1"]})["ok"]
    assert g.approve("confirmed")["ok"] is False


@pytest.mark.xfail(reason="驗收試算不比對指標 SQL 與 gold：把指標 SQL 改成 amt*0 仍 2/2 通過核可並生效", strict=True)
def test_metric_sql_regression_is_blocked(root):
    alice, bob = gov(root, "alice"), gov(root, "bob")
    assert alice.update("intake", {"sql": "SELECT d, amt * 0 AS value FROM orders WHERE ok = 'Y'"})["ok"]
    alice.approve("intake")
    r = bob.approve("intake")
    assert r["ok"] is False


@pytest.mark.xfail(reason="找不到驗收題檔時 approve 照樣通過（0/0→0/0），應拒絕或至少要求驗收題存在", strict=True)
def test_missing_eval_file_does_not_fail_open(root):
    g = Governance(root, user="alice", eval_file=root.parent / "no_such_eval.yaml")
    g.update("confirmed", {"applies_to": ["customers"]})
    assert g.approve("confirmed")["ok"] is False


# ---------------------------------------------------------------- propose / update 的輸入

@pytest.mark.parametrize("pid", ["../vip", "a/b", "/abs", ".", "..", ".history", "core.vip", "", "1vip", "vip x"])
def test_propose_rejects_bad_ids(root, tmp_path, pid):
    before, out = snapshot(root), outside_files(tmp_path, root)
    r = gov(root).propose("concept", pid, NEW_CONCEPT)
    assert "error" in r and r.get("ok") is not True
    assert snapshot(root) == before and outside_files(tmp_path, root) == out


@pytest.mark.xfail(reason="id 正規表示式用 re.match＋$，結尾換行可通過：寫出檔名含換行的 vip\\n.yaml 與 history", strict=True)
def test_propose_rejects_trailing_newline_id(root):
    r = gov(root).propose("concept", "vip\n", NEW_CONCEPT)
    assert r.get("ok") is not True
    assert not any("\n" in p.name for p in root.rglob("*"))


@pytest.mark.parametrize("pkg", ["../core", ".history", ".drafts", "/tmp", "nope", ""])
def test_propose_rejects_bad_packages(root, tmp_path, pkg):
    before, out = snapshot(root), outside_files(tmp_path, root)
    assert "error" in gov(root).propose("concept", "vip", NEW_CONCEPT, package=pkg)
    assert snapshot(root) == before and outside_files(tmp_path, root) == out


def test_propose_rejects_mismatches_and_existing(root):
    g = gov(root)
    before = snapshot(root)
    assert g.propose("concept", "vip", {**NEW_CONCEPT, "id": "other"})["error"]
    assert g.propose("concept", "vip", {**NEW_CONCEPT, "kind": "rule"})["ok"] is False
    assert g.propose("bogus", "vip", NEW_CONCEPT)["error"]
    assert g.propose("concept", "intake", NEW_CONCEPT)["error"]          # 另一種類同名
    assert g.propose("concept", "vip", {**NEW_CONCEPT, "definition": ["not", "a", "string"]})["ok"] is False
    assert snapshot(root) == before


def test_propose_in_other_package_does_not_touch_core(root):
    g = gov(root)
    r = g.propose("concept", "vip", NEW_CONCEPT, package="sales")
    assert r["ok"] and r["id"] == "sales.vip" and (root / "sales/concepts/vip.yaml").exists()
    assert not (root / "core/concepts/vip.yaml").exists()


def test_update_rejects_identity_fields_and_unknown_fields(root):
    g = gov(root)
    before = snapshot(root)
    for patch in ({"id": "x"}, {"kind": "rule"}, {"status": "approved"}, {"colour": "red"},
                  {"source": "no_such_source"}, {"name": ""}):
        r = g.update("intake", patch)
        assert r.get("ok") is not True, patch
    assert g.update("no_such", {"definition": "x"})["error"]
    assert g.update("../core/metrics/intake", {"definition": "x"})["error"]
    assert snapshot(root) == before


def test_update_approved_live_server_keeps_old_until_approved(root):
    g = gov(root, "alice")
    call = server_for(g)
    assert call("update", {"id": "intake", "patch": {"definition": "新口徑"}})["ok"]
    assert call("get", {"id": "intake"})["definition"] == "已確認訂單的金額"
    assert "已確認訂單的金額" in call("context", {"question": "接單金額"})["markdown"]
    call("approve", {"id": "intake"})
    assert call("get", {"id": "intake"})["definition"] == "已確認訂單的金額"     # 1/2 仍未生效
    bob = Governance(root, user="bob", eval_file=g.eval_file)
    assert bob.approve("intake")["effective"]


# ---------------------------------------------------------------- 多個 server 行程（一人一個 stdio）

@pytest.mark.xfail(reason="各 server 行程的 Store 只在自己寫入後才 reload：bob 行程核可生效後，alice 行程的 update 以過期內容為底，"
                          "再核可就默默把 bob 核可的變更蓋回去（lost update）", strict=True)
def test_stale_process_does_not_revert_others_approved_change(root):
    alice, bob = gov(root, "alice"), gov(root, "bob")          # 兩個長駐行程
    alice.update("intake", {"definition": "新口徑"})
    alice.approve("intake")
    assert bob.approve("intake")["effective"]
    alice.update("intake", {"description": "補說明"})            # alice 行程的 Store 還是舊的
    rec = yaml.safe_load((root / ".drafts/core/intake.yaml").read_text(encoding="utf-8"))
    assert rec["content"]["definition"] == "新口徑"


# ---------------------------------------------------------------- delete / deprecate

def test_delete_referenced_and_deprecate_wrong_kind(root):
    g = gov(root)
    before = snapshot(root)
    r = g.delete("confirmed_no_such")
    assert r["error"]
    r = g.delete("date_ymd")
    assert r["ok"] is False and r["impact"]
    r = g.deprecate("intake", "orders")                            # 不同種類
    assert r["ok"] is False
    assert g.deprecate("intake", "")["error"] and g.deprecate("intake", "  ")["error"]
    assert g.deprecate("intake", "intake")["ok"] is False          # 指向自己
    assert g.deprecate("intake", "no_such_metric")["ok"] is False
    assert snapshot(root) == before


# ---------------------------------------------------------------- history / revert

def test_revert_bad_versions(root):
    g = gov(root)
    g.update("intake", {"description": "x"})
    before = snapshot(root)
    for v in (0, -1, 999):
        assert g.revert("intake", v)["error"]
    assert g.revert("no_such", 1)["error"]
    assert snapshot(root) == before


def test_revert_records_entry_and_needs_reapproval(root):
    alice, bob = gov(root, "alice"), gov(root, "bob")
    alice.update("intake", {"definition": "改過"})
    alice.approve("intake")
    bob.approve("intake")
    r = alice.revert("intake", 1)
    assert r["ok"] and r["target"] == "draft"
    assert Store(root).objects["core.intake"].definition == "改過"
    assert alice.history("intake")["entries"][-1]["action"] == "revert"
    assert "core.intake" in [i["id"] for i in alice.pending()["items"]]


@pytest.mark.xfail(reason="手寫的 draft 物件先被部分核可（history 檔已存在）後第一次經 MCP 修改，不會記 baseline，原始內容無法還原",
                   strict=True)
def test_baseline_kept_when_partial_approval_came_first(root):
    p = root / "core/metrics/intake.yaml"
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    d["status"] = "draft"
    p.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
    g = gov(root)
    g.reload()
    assert g.approve("intake")["approvals"] == "1/2"
    g.update("intake", {"definition": "改過"})
    assert "baseline" in [e["action"] for e in g.history("intake")["entries"]]


@pytest.mark.xfail(reason="_full 對找不到的 id 直接拿來拼路徑：history('core.../../../outside/x') 讀到語意目錄外的 .jsonl", strict=True)
def test_history_cannot_read_outside_root(root, tmp_path):
    g = gov(root)
    g.propose("concept", "vip", NEW_CONCEPT)                      # 讓 .history/core 存在
    secret = tmp_path / "outside" / "secret.jsonl"
    secret.parent.mkdir()
    secret.write_text(json.dumps({"version": 1, "kind": "concept", "content": {"token": "S3CRET"}}) + "\n")
    r = g.history("core.../../../outside/secret")
    assert "S3CRET" not in json.dumps(r, ensure_ascii=False)


@pytest.mark.xfail(reason="revert 路徑穿越的 id 會丟 KeyError（不是 {error}），經 MCP 時回應沒有 pending_count", strict=True)
def test_revert_traversal_id_returns_error(root, tmp_path):
    g = gov(root)
    g.propose("concept", "vip", NEW_CONCEPT)
    secret = tmp_path / "outside" / "secret.jsonl"
    secret.parent.mkdir()
    secret.write_text(json.dumps({"version": 1, "kind": "concept", "content": {"name": "x"}}) + "\n")
    out = outside_files(tmp_path, root)
    r = g.revert("core.../../../outside/secret", 1)
    assert "error" in r and outside_files(tmp_path, root) == out


# ---------------------------------------------------------------- profile / documents

def test_profile_injection_and_limits(root):
    g = gov(root)
    for table in ('orders" ; DROP TABLE cust; --', "orders; drop table cust", "sqlite_master", "../orders", ""):
        assert "error" in g.profile(None, table), table
    assert "error" in g.profile(None, "orders", ['ok" FROM cust; --'])
    assert "error" in g.profile("no_such_source", "orders")
    r = g.profile(None, "orders", sample=-10)
    assert r["sample_limit"] == 1 and r["sampled_rows"] == 1
    assert g.profile(None, "orders", sample=10**12)["sample_limit"] == 100_000
    assert gov(root).profile(None, "cust")["sampled_rows"] == 2       # 表還在（唯讀）


def test_document_path_traversal(root, tmp_path):
    g = gov(root)
    before = snapshot(root)
    for path in ("../../../../etc/passwd", "/etc/passwd", "docs/../../core/package.yaml"):
        r = g.propose("document", "leak", {"name": "外洩", "path": path})
        assert r.get("ok") is not True, path
    assert snapshot(root) == before
    for did in ("../../etc/passwd", "core.../../x", "intake"):
        assert "error" in g.read_document(did)
        assert "error" in g.collect(did)
    assert g.list_documents()["documents"] == []


# ---------------------------------------------------------------- pending_count

def test_pending_count_on_error_responses(root):
    call = server_for(gov(root, user=None))
    for name, args in (("propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT}),
                       ("update", {"id": "no_such", "patch": {}}), ("approve", {"id": "intake"}),
                       ("delete", {"id": "orders"}), ("revert", {"id": "intake", "version": 5}),
                       ("history", {"id": "no_such"}), ("impact", {"id": "no_such"}),
                       ("read_document", {"id": "no_such"}), ("collect", {"doc_id": "no_such"}),
                       ("profile", {"table": "no_such"}), ("get", {"id": "no_such"}), ("pending", {}),
                       ("evaluate", {})):
        out = call(name, args)
        assert out["pending_count"] == 2, (name, out)          # big_order＋sales.margin 兩份草稿

"""P2 建置與治理工具（T-006）：所有寫入只發生在 tmp_path 的語意目錄。"""
import json
from pathlib import Path

import anyio
import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools, build_server
from test_server import sem
from test_store import write

ROOT = Path(__file__).resolve().parent.parent

QUESTIONS = {
    "context": "測試", "source": "db",
    "questions": [
        {"id": "T01", "uses": ["intake"], "question": "已確認訂單金額？",
         "gold": "SELECT SUM(amt) FROM orders WHERE ok = 'Y'", "naive": "SELECT SUM(amt) FROM orders"},
        {"id": "T02", "uses": ["ctype"], "question": "關係企業有幾家？",
         "gold": "SELECT COUNT(*) FROM cust WHERE typ = '3'", "naive": "SELECT COUNT(*) FROM cust"},
    ],
}


def setup(tmp_path: Path) -> Path:
    root = sem(tmp_path)
    write(root, "core/package.yaml", {"approvals_required": 2})
    write(tmp_path, "eval/questions.yaml", QUESTIONS)
    return root


def gov(root: Path, user: str | None = "alice") -> Governance:
    return Governance(root, "core", user=user, eval_file=root.parent / "eval" / "questions.yaml")


def as_user(g: Governance, user: str | None) -> Governance:
    return Governance(g.root, "core", user=user, eval_file=g.eval_file)


def snapshot(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8") for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != ".lock"}  # 每包的鎖檔（R-11）不算內容


NEW_CONCEPT = {"name": "重要客戶", "source": "db", "definition": "下過已確認訂單的客戶", "not_": ["所有客戶"],
               "sql": "SELECT DISTINCT cust FROM orders WHERE ok = 'Y'", "uses": ["orders"],
               "examples": [{"question": "C1 是嗎", "correct": "是"}]}


@pytest.fixture
def root(tmp_path):
    r = setup(tmp_path)
    assert Store(r).errors() == []
    return r


# ---------------------------------------------------------------- 身分

def test_no_identity_rejects_every_write(root):
    g = gov(root, user=None)
    before = snapshot(root)
    for res in (g.propose("concept", "vip", NEW_CONCEPT), g.update("intake", {"description": "x"}),
                g.deprecate("big_order", "intake"), g.delete("big_order"), g.approve("big_order"),
                g.revert("intake", 1)):
        assert res.get("denied") is True and "SEMANTIC_USER" in res["error"]
    assert snapshot(root) == before
    assert "count" in g.pending() and g.evaluate()["score"]      # 讀取類照常可用


def test_identity_from_env(root, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ROOT", str(root))
    monkeypatch.setenv("SEMANTIC_USER", "carol")
    monkeypatch.setenv("SEMANTIC_PACKAGE", "core")
    assert Governance.from_env().user == "carol"
    monkeypatch.setenv("SEMANTIC_USER", "  ")
    assert Governance.from_env().user is None


# ---------------------------------------------------------------- propose

def test_propose_validation_failure_writes_nothing(root):
    g = gov(root)
    before = snapshot(root)
    bad_ref = g.propose("concept", "vip", {**NEW_CONCEPT, "uses": ["no_such_table"]})
    assert bad_ref["ok"] is False and any("no_such_table" in e for e in bad_ref["errors"])
    bad_field = g.propose("concept", "vip2", {**NEW_CONCEPT, "colour": "red"})
    assert bad_field["ok"] is False
    clash = g.propose("concept", "vip3", {**NEW_CONCEPT, "aliases": ["業績"]})      # 和 intake 的同義詞撞名
    assert clash["ok"] is False and any("業績" in e for e in clash["errors"])
    bad_sql = g.propose("concept", "vip4", {**NEW_CONCEPT, "sql": "SELECT nope FROM orders WHERE ok = 'Y'"})
    assert bad_sql["ok"] is False and any("無法執行" in e for e in bad_sql["errors"])
    uncovered = g.propose("concept", "vip5", {**NEW_CONCEPT, "sql": "SELECT DISTINCT cust FROM orders"})
    assert uncovered["ok"] is False and any("confirmed" in e for e in uncovered["errors"])   # 規則覆蓋
    assert g.propose("metric", "intake", {"name": "x", "source": "db"})["error"].endswith("已存在；要修改請用 update")
    assert snapshot(root) == before
    assert not (root / ".history").exists()


def test_propose_writes_draft_with_provenance_and_history(root):
    g = gov(root)
    res = g.propose("concept", "vip", {**NEW_CONCEPT, "status": "approved"})
    assert res["ok"] and res["status"] == "draft" and res["version"] == 1 and res["notes"]
    data = yaml.safe_load((root / "core/concepts/vip.yaml").read_text(encoding="utf-8"))
    assert data["status"] == "draft"
    prov = data["provenance"][-1]
    assert prov["by"] == "alice" and prov["source"] == "conversation" and prov["at"]
    assert g.store.objects["core.vip"].status == "draft"
    h = g.history("vip")["entries"]
    assert [e["action"] for e in h] == ["propose"] and h[0]["by"] == "alice" and h[0]["content"]["name"] == "重要客戶"
    assert "core.vip" in [i["id"] for i in g.pending()["items"]]
    assert Store(root).errors() == []        # .history 不會被當成語意包載入


# ---------------------------------------------------------------- update

def test_update_approved_creates_draft_and_keeps_current_version(root):
    g = gov(root)
    live_before = (root / "core/metrics/intake.yaml").read_text(encoding="utf-8")
    res = g.update("intake", {"definition": "新口徑"})
    assert res["ok"] and res["target"] == "draft"
    assert (root / "core/metrics/intake.yaml").read_text(encoding="utf-8") == live_before
    assert (root / ".drafts/core/intake.yaml").exists()
    fresh = Store(root)
    assert fresh.objects["core.intake"].definition == "已確認訂單的金額" and fresh.objects["core.intake"].status == "approved"
    t = Tools(fresh, "core")
    assert "已確認訂單的金額" in t.context("接單金額")["markdown"]
    item = next(i for i in g.pending()["items"] if i["id"] == "core.intake")
    assert item["action"] == "update" and item["becomes"] == "approved"
    g.update("intake", {"description": "第二次改"})          # 改的是草稿，不是現行版本
    rec = yaml.safe_load((root / ".drafts/core/intake.yaml").read_text(encoding="utf-8"))
    assert rec["content"]["definition"] == "新口徑" and rec["content"]["description"] == "第二次改"


def test_update_rejects_invalid_patch_and_status(root):
    g = gov(root)
    before = snapshot(root)
    assert g.update("intake", {"status": "draft"})["error"]
    bad = g.update("intake", {"time_field": "nope"})
    assert bad["ok"] is False and snapshot(root) == before


def test_update_draft_edits_in_place(root):
    g = gov(root)
    res = g.update("big_order", {"definition": "金額大於 80 的訂單"})
    assert res["ok"] and res["target"] == "live"
    assert Store(root).objects["core.big_order"].definition == "金額大於 80 的訂單"


# ---------------------------------------------------------------- approve

def test_core_needs_two_identities_and_same_person_twice_is_void(root):
    alice, bob, carol = gov(root, "alice"), gov(root, "bob"), gov(root, "carol")
    carol.update("intake", {"definition": "新口徑"})
    mine = carol.approve("intake")                    # 作者不可核可自己的提案（T-012）
    assert mine["ok"] is False and mine["denied"] and "作者" in mine["error"] and "evaluation" in mine
    r1 = alice.approve("intake")
    assert r1["ok"] and r1["effective"] is False and r1["approvals"] == "1/2"
    assert Store(root).objects["core.intake"].definition == "已確認訂單的金額"
    r2 = as_user(alice, "alice").approve("intake")
    assert r2["ok"] is False and "兩次無效" in r2["error"]
    r3 = bob.approve("intake")
    assert r3["ok"] and r3["effective"] and r3["approved_by"] == ["alice", "bob"]
    s = Store(root)
    assert s.objects["core.intake"].definition == "新口徑" and s.objects["core.intake"].status == "approved"
    assert not (root / ".drafts/core/intake.yaml").exists()
    assert bob.pending()["count"] == bob.pending_count() == len(bob.pending()["items"])
    assert "core.intake" not in [i["id"] for i in bob.pending()["items"]]


def test_new_version_resets_approvals(root):
    alice, bob, carol = gov(root, "alice"), gov(root, "bob"), gov(root, "carol")
    carol.update("intake", {"definition": "v1"})
    alice.approve("intake")
    carol.update("intake", {"definition": "v2"})       # 改了內容 → 之前的核可不算
    r = bob.approve("intake")
    assert r["effective"] is False and r["approved_by"] == ["bob"]


def test_one_approval_package(root):
    write(root, "sales/metrics/margin.yaml", {"name": "毛利", "aliases": ["業績"], "source": "db",
                                              "definition": "售價減成本", "not_": ["營收"],
                                              "sql": "SELECT amt AS value FROM orders WHERE ok = 'Y'",
                                              "examples": [{"question": "q", "correct": "c"}]})
    g = gov(root)
    r = g.approve("sales.margin")
    assert r["ok"] and r["effective"] and r["approvals"] == "1/1"
    assert Store(root).objects["sales.margin"].status == "approved"


def test_approve_refuses_gaps(root):
    g, b = gov(root), gov(root, "bob")
    r = g.approve("big_order")                     # 草稿還缺定義等
    assert r["ok"] is False and any("還是空的" in e for e in r["errors"])
    assert Store(root).objects["core.big_order"].status == "draft"
    assert b.approve("big_order")["ok"] is False


def test_regression_blocks_approval_new_rule(root):
    """新規則套到訂單表，但標準答案沒有它的條件：T01 從對變錯，拒絕核可。"""
    g = gov(root)
    p = root / "core/metrics/intake.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    data["sql"] = "SELECT d, amt AS value FROM orders WHERE ok = 'Y' AND memo = ''"   # 指標 SQL 已含新條件
    write(root, "core/metrics/intake.yaml", data)
    g.reload()
    assert g.evaluate()["score"] == "2/2"
    res = g.propose("rule", "no_memo", {"name": "排除有備註的單", "statement": "memo 空白才算", "applies_to": ["orders"],
                                        "sql_any": ["memo = ''"]})
    assert res["ok"]
    r = g.approve("no_memo")
    assert r["ok"] is False and "退步" in r["error"]
    assert [b["id"] for b in r["broken"]] == ["T01"] and "no_memo" in r["broken"][0]["reasons"][0]
    assert Store(root).objects["core.no_memo"].status == "draft"
    assert not [e for e in g.history("no_memo")["entries"] if e["action"] == "approve"]


def test_approve_rejects_rule_not_covered_by_sql(root):
    """新規則套到訂單表，但指標 SQL 沒有它的條件：核可後語意驗證不過，拒絕。"""
    g = gov(root)
    g.propose("rule", "no_memo", {"name": "排除有備註的單", "statement": "memo 空白才算", "applies_to": ["orders"],
                                  "sql_any": ["memo = ''"]})
    r = g.approve("no_memo")
    assert r["ok"] is False and any("core.no_memo" in e for e in r["errors"])


def test_regression_blocks_approval_lost_rule(root):
    """停用標準答案需要的規則（換成另一條）：T01 不再套用 confirmed，拒絕核可。"""
    g = gov(root)
    write(root, "core/rules/other.yaml", {"name": "別的規則", "statement": "x", "applies_to": ["ctype"], "status": "approved"})
    g.reload()
    res = g.deprecate("confirmed", "other")
    assert res["ok"] and res["target"] == "draft"
    r = g.approve("confirmed")
    assert r["ok"] is False and "T01" in [b["id"] for b in r["broken"]]
    assert any("不再套用規則 core.confirmed" in x for x in r["broken"][0]["reasons"])


def test_approve_without_regression_reports_evaluation(root):
    g = gov(root)
    g.update("intake", {"description": "補說明"})
    r = gov(root, "bob").approve("intake")
    # T-020：預設只重跑受影響的題目（intake 只被 T01 用到）
    assert r["ok"] and r["evaluation"]["before"] == r["evaluation"]["after"] == "1/1"
    assert r["evaluation"]["scope"] == "affected" and r["evaluation"]["rerun"] == ["T01"]
    assert "T01" in r["evaluation"]["affected"]


# ---------------------------------------------------------------- delete / deprecate / impact

def test_delete_referenced_is_refused_with_impact(root):
    g = gov(root)
    before = snapshot(root)
    r = g.delete("orders")
    assert r["ok"] is False and {"core.intake", "core.order_date"} <= {x["id"] for x in r["impact"]}
    assert snapshot(root) == before


def test_delete_unreferenced_draft_and_approved(root):
    g = gov(root)
    r = g.delete("big_order")
    assert r["ok"] and r["target"] == "live" and not (root / "core/concepts/big_order.yaml").exists()
    assert g.history("core.big_order")["status"] == "deleted"
    # 已核可、沒人引用的：要核可後才刪
    r = g.delete("all_orders")
    assert r["ok"] and r["target"] == "draft" and (root / "core/functions/all_orders.yaml").exists()
    assert gov(root, "carol").approve("all_orders")["effective"] is False
    assert gov(root, "bob").approve("all_orders")["effective"] is True
    assert "core.all_orders" not in Store(root).objects


def test_deprecate_needs_approval_then_takes_effect(root):
    g = gov(root)
    write(root, "core/functions/all_orders2.yaml", {"name": "全部訂單 2", "source": "db",
                                                     "params": [{"name": "dates", "type": "date_ymd"}],
                                                     "outputs": [{"column": "cust", "type": "cust_id"}],
                                                     "sql": "SELECT cust FROM orders WHERE d IN :dates", "status": "approved"})
    g.reload()
    assert g.deprecate("all_orders", "all_orders2")["target"] == "draft"
    assert Store(root).objects["core.all_orders"].status == "approved"
    gov(root, "carol").approve("all_orders")
    gov(root, "bob").approve("all_orders")
    o = Store(root).objects["core.all_orders"]
    assert o.status == "deprecated" and o.replaced_by == "all_orders2"


def test_impact_lists_transitive_and_questions(root):
    r = gov(root).impact("orders")
    ids = {x["id"] for x in r["impact"]}
    assert "core.intake" in ids and "core.relation" not in ids and r["can_delete"] is False
    assert "T01" in r["questions"]
    assert gov(root).impact("nope")["error"]


# ---------------------------------------------------------------- history / revert

def test_history_and_revert(root):
    alice, bob, carol = gov(root, "alice"), gov(root, "bob"), gov(root, "carol")
    carol.update("intake", {"definition": "壞掉的口徑"})
    alice.approve("intake")
    bob.approve("intake")
    h = alice.history("intake")["entries"]
    assert [e["action"] for e in h] == ["baseline", "update", "approve", "approve"]
    assert [e["version"] for e in h] == [1, 2, 2, 3]
    assert h[0]["content"]["definition"] == "已確認訂單的金額"          # 手寫的原始內容也留下來
    assert h[-1]["effective"] and h[-1]["content"]["definition"] == "壞掉的口徑" and h[-1]["by"] == "bob"
    assert Store(root).objects["core.intake"].definition == "壞掉的口徑"
    r = carol.revert("intake", 1)
    assert r["ok"] and r["target"] == "draft"
    assert Store(root).objects["core.intake"].definition == "壞掉的口徑"       # 還原也要重新核可
    last = alice.history("intake")["entries"][-1]
    assert last["action"] == "revert" and last["reverted_to"] == 1 and last["by"] == "carol"
    alice.approve("intake")
    bob.approve("intake")
    s = Store(root)
    assert s.objects["core.intake"].definition == "已確認訂單的金額" and s.objects["core.intake"].status == "approved"
    assert alice.revert("intake", 999)["error"]


def test_revert_deleted_object_comes_back_as_draft(root):
    g = gov(root)
    g.propose("concept", "vip", NEW_CONCEPT)
    g.delete("vip")
    assert "core.vip" not in Store(root).objects
    r = g.revert("core.vip", 1)
    assert r["ok"] and Store(root).objects["core.vip"].status == "draft"
    assert [e["action"] for e in g.history("core.vip")["entries"]] == ["propose", "delete", "revert"]


# ---------------------------------------------------------------- profile / evaluate / documents

def test_profile_sqlite(root):
    r = gov(root).profile(None, "orders")
    assert r["semantic_table"] == "core.orders" and r["sampled_rows"] == 3
    cols = {c["column"]: c for c in r["columns"]}
    assert cols["ok"]["distinct"] == 2 and cols["ok"]["top"][0] == {"value": "Y", "count": 2}
    assert cols["amt"]["min"] == 30 and cols["amt"]["max"] == 100 and cols["memo"]["blank"] == 3
    assert cols["ok"]["field"] == "core.order_ok" and cols["d"]["non_null_ratio"] == 1.0
    one = gov(root).profile(None, "orders", ["cust"], sample=2)
    assert [c["column"] for c in one["columns"]] == ["cust"] and one["sampled"] is True
    assert gov(root).profile(None, "orders; drop table cust")["error"]
    assert gov(root).profile(None, "orders", ["x\" FROM cust --"])["error"]


def test_evaluate_reports_score(root):
    r = gov(root).evaluate()
    assert r["questions"] == 2 and r["gold_ok"] and r["score"] == "2/2"


def test_document_tools_on_real_semantics():
    g = Governance(ROOT / "semantics", user=None)
    docs = g.list_documents()["documents"]
    sop = next(d for d in docs if d["id"] == "core.collection_sop")
    assert sop["sections"] > 3 and sop["changed"] is False and sop["cited_by"]
    toc = g.read_document("collection_sop")
    assert any(s["id"] == "§2.1" and s["cited_by"] for s in toc["sections"])
    sec = g.read_document("collection_sop", "2.1")
    assert sec["id"] == "§2.1" and sec["text"]
    assert "sections" in g.read_document("collection_sop", "§99")
    c = g.collect("collection_sop")
    assert c["collector"] == "document" and any(u["section"] == "§5" for u in c["uncited"])
    assert g.collect("nope")["error"]


def test_real_core_evaluates_clean():
    r = Governance(ROOT / "semantics").evaluate()
    assert r["gold_ok"] and r["passed"] == r["questions"], r["failing"]


# ---------------------------------------------------------------- MCP 包裝

def test_server_registers_governance_tools_with_pending_count(root):
    g = gov(root)
    tools = Tools(g.store, "core")
    g.tools = tools
    server = build_server(tools, g)
    names = {t.name for t in anyio.run(server.list_tools)}
    assert {"profile", "propose", "update", "deprecate", "delete", "impact", "approve", "pending", "history", "revert",
            "list_documents", "read_document", "collect", "evaluate", "search", "context"} <= names

    def call(name, args):
        res = anyio.run(server.call_tool, name, args)
        data = res.structured_content
        if data is None or "pending_count" not in data:
            data = json.loads(res.content[0].text)
        return data

    n0 = call("search", {"text": "接單"})["pending_count"]
    out = call("propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT})
    assert out["ok"] and out["pending_count"] == n0 + 1
    assert any(c["id"] == "core.vip" for c in call("search", {"text": "重要客戶"})["candidates"])  # 讀工具看到新 Store


# ---------------------------------------------------------------- 驗收修正（T-006 修正）

def test_stale_draft_is_refused_at_approve(root):
    """草稿建在舊版本上：生效版本後來被改了，這份草稿核可時要被拒絕（compare-and-swap）。"""
    alice, bob, carol = gov(root, "alice"), gov(root, "bob"), gov(root, "carol")
    alice.update("intake", {"definition": "甲"})
    alice.approve("intake")
    bob.approve("intake")                                    # 甲 生效
    carol.update("intake", {"description": "丙的說明"})       # 草稿建在 甲 上
    p = root / "core/metrics/intake.yaml"                    # 有人繞過草稿直接改了生效版本
    d = yaml.safe_load(p.read_text(encoding="utf-8"))
    d["definition"] = "乙"
    write(root, "core/metrics/intake.yaml", d)
    r = alice.approve("intake")
    assert r["ok"] is False and r["stale"] and "重新 update" in r["error"]
    assert Store(root).objects["core.intake"].definition == "乙"


def test_other_process_write_is_seen_by_read_tools(root):
    g = gov(root, "alice")
    tools = Tools(g.store, "core")
    g.tools = tools
    server = build_server(tools, g)
    gov(root, "bob").propose("concept", "vip", NEW_CONCEPT)  # 另一個行程寫入
    res = anyio.run(server.call_tool, "search", {"text": "重要客戶"})
    data = res.structured_content or json.loads(res.content[0].text)
    assert any(c["id"] == "core.vip" for c in data["candidates"]) and data["pending_count"] >= 1


def test_metric_result_change_needs_explicit_ack(root):
    alice, bob, carol = gov(root, "alice"), gov(root, "bob"), gov(root, "carol")
    carol.update("intake", {"sql": "SELECT d, amt * 2 AS value FROM orders WHERE ok = 'Y'"})
    r = alice.approve("intake")
    assert r["ok"] is False and r["needs_ack"]
    ch = r["evaluation"]["result_change"]
    assert ch["before"] == 130 and ch["after"] == 260 and ch["questions"] == ["T01"]
    assert alice.approve("intake", accept_change=True)["approvals"] == "1/2"
    r = bob.approve("intake", accept_change=True)
    assert r["effective"] and alice.history("intake")["entries"][-1]["accepted_change"] is True


def test_deprecate_draft_object_needs_approval(root):
    g = gov(root)
    g.propose("concept", "vip", NEW_CONCEPT)
    g.propose("concept", "vip2", {**NEW_CONCEPT, "name": "重要客戶二"})
    r = g.deprecate("vip", "vip2")
    assert r["ok"] and r["target"] == "draft"
    assert Store(root).objects["core.vip"].status == "draft"
    item = next(i for i in g.pending()["items"] if i["id"] == "core.vip")
    assert item["action"] == "deprecate" and item["becomes"] == "deprecated"


def test_unreachable_eval_db_fails_closed(root, tmp_path):
    write(root, "core/sources/nodb.yaml", {"name": "壞庫", "type": "database", "dialect": "sqlite",
                                           "dev_url": f"sqlite:///{tmp_path}/missing/none.db", "status": "approved"})
    write(tmp_path, "eval/questions.yaml", {**QUESTIONS, "source": "nodb"})
    g = gov(root)
    g.update("intake", {"description": "x"})
    r = g.approve("intake")
    assert r["ok"] is False and "連不上" in r["error"]

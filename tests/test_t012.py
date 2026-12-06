"""T-012：治理與指標修正（基準日 :as_of、比率核可比較、revenue 時間欄、角色分流、核可人、token 到期），
以及併入的驗收題多 Source、空白起步核可結構類物件、文件 sha256 自動補。所有寫入都在 tmp_path。"""
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
import sqlglot
import yaml
from sqlglot import exp

from semantic_mcp import Store
from semantic_mcp.auth import AuthConfigError, AuthTable, ToolHook, User, hash_token
from semantic_mcp.check import date_literal_warnings
from semantic_mcp.documents import sha256
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools
from semantic_mcp.sources import as_of_date, run, url_for
from test_governance import NEW_CONCEPT, QUESTIONS, gov, setup
from test_store import write

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def root(tmp_path):
    return setup(tmp_path)


def _url(root: Path) -> str:
    s = Store(root)
    return url_for(s.objects["core.db"], s.root.parent)


# ---------------------------------------------------------------- 基準日 :as_of

def test_as_of_is_bound_automatically_from_semantic_today(root, monkeypatch):
    url = _url(root)
    monkeypatch.setenv("SEMANTIC_TODAY", "2026-12-01")
    assert run(url, "SELECT :as_of")[1] == [("2026-12-01",)]
    assert run(url, "SELECT :as_of", {"as_of": "2027-01-02"})[1] == [("2027-01-02",)]   # 明確給的優先
    assert run(url, "SELECT ':as_of'")[1] == [(":as_of",)]                              # 字串常數不是參數
    monkeypatch.delenv("SEMANTIC_TODAY")
    assert as_of_date() == date.today()
    monkeypatch.setenv("SEMANTIC_TODAY", "12/01")
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        as_of_date()


def test_query_binds_as_of_with_tools_today(root, monkeypatch):
    monkeypatch.setenv("SEMANTIC_TODAY", "2030-01-01")          # Tools 的 today 優先
    t = Tools(Store(root), "core", today="2026-12-01")
    r = t.query("SELECT COUNT(*) AS n FROM orders WHERE d < replace(:as_of, '-', '')")
    assert "error" not in r, r
    assert r["rows"] == [[3]]
    assert t.query("SELECT :as_of AS d")["rows"] == [["2026-12-01"]]


def test_metric_with_as_of_passes_check_eval_and_approve(root):
    g = gov(root, "carol")
    assert g.update("intake", {"sql": "SELECT d, amt AS value FROM orders WHERE ok = 'Y' AND d < replace(:as_of, '-', '')"})["ok"]
    assert gov(root, "alice").approve("intake")["approvals"] == "1/2"       # 驗收、比較前後都綁得到 :as_of
    r = gov(root, "bob").approve("intake")
    assert r["effective"], r
    assert gov(root).evaluate()["score"] == "2/2"


def test_check_warns_on_hardcoded_date_literals(root):
    write(root, "core/concepts/late.yaml", {"name": "逾期單", "source": "db", "definition": "x",
                                            "sql": "SELECT doc FROM orders WHERE DATE '2026-12-01' > d"})
    ws = date_literal_warnings(Store(root))
    assert len(ws) == 1 and "core.late" in ws[0] and ":as_of" in ws[0]


def test_core_semantics_use_as_of_not_hardcoded_today():
    s = Store(ROOT / "semantics")
    assert date_literal_warnings(s) == []
    for full in ("core.overdue_ar", "core.ar_aging"):
        assert ":as_of" in s.objects[full].sql and "2026-12-01" not in s.objects[full].sql
    assert s.objects["core.overdue_ar"].additivity == s.objects["core.ar_balance"].additivity == "snapshot"


# ---------------------------------------------------------------- 比率 → 衍生指標、revenue 時間欄

def test_revenue_union_branches_output_same_columns():
    s = Store(ROOT / "semantics")
    m = s.objects["core.revenue"]
    tree = sqlglot.parse_one(m.sql, read="postgres")
    branches = [tree.left, tree.right] if isinstance(tree, exp.Union) else [tree]
    names = [b.named_selects for b in branches]
    assert len(names) == 2 and names[0] == names[1] == ["doc_date", "customer_id", "value"]
    out = {o.column: o for o in m.outputs}
    assert out["doc_date"].type == "date_ymd"
    tf = s.resolve(m.time_field, "core")
    assert s.resolve(s.objects[tf].semantic_type, "core") == "core.date_ymd"      # time_field 的語意型別＝時間欄的型別


def test_collection_rate_is_a_derived_ratio_of_two_metrics():
    s = Store(ROOT / "semantics")
    for full in ("core.ar_settled_amount", "core.ar_billed_amount"):
        assert s.objects[full].status == "approved" and s.objects[full].aggregate == "sum"
    rate = s.objects["core.ar_collection_rate"]
    assert "ratio_to=ar_billed_amount" in rate.definition and "ar_settled_amount" in rate.uses


# ---------------------------------------------------------------- 角色分流（D-038）

def _u(**kw) -> User:
    return User("u", "0" * 64, read=("core",), **kw)


def test_role_tool_allowlists():
    biz, ana, stw, old = _u(role="business"), _u(role="analyst"), _u(role="steward"), _u()
    for t in ("search", "get", "context", "compute", "fanout", "pending", "describe_source"):
        assert biz.allows(t) and ana.allows(t) and stw.allows(t)
    for t in ("query", "profile", "propose", "update", "approve", "revert", "delete", "deprecate"):
        assert not biz.allows(t)
    assert ana.allows("query") and ana.allows("profile") and ana.allows("evaluate")
    assert ana.allows("propose") and ana.allows("update")                        # T-081-1：analyst 可以提案（草稿）
    assert not any(ana.allows(t) for t in ("approve", "revert", "deprecate", "delete"))
    assert all(stw.allows(t) for t in ("query", "propose", "approve"))
    assert all(old.allows(t) for t in ("query", "propose", "approve"))       # 沒寫 role／tools：相容舊設定
    only = _u(role="steward", tools=("context", "compute"))
    assert only.allows("compute") and not only.allows("query")                # tools 優先於 role


def _table(tmp_path, users: list[dict]) -> Path:
    p = tmp_path / "auth.yaml"
    p.write_text(yaml.safe_dump({"users": users}, allow_unicode=True), encoding="utf-8")
    return p


def test_hook_enforces_roles_and_business_fanout_needs_target(tmp_path):
    p = _table(tmp_path, [
        {"name": "amy", "token_sha256": hash_token("t-amy"), "role": "business", "read": ["core"], "propose": ["core"]},
        {"name": "ann", "token_sha256": hash_token("t-ann"), "role": "analyst", "read": ["core"]},
    ])
    hook = ToolHook("core", None, AuthTable.load(p), None)
    assert hook.check("query", {"sql": "SELECT 1"}, "amy")["denied"]
    assert "role" in hook.check("query", {}, "amy")["error"] or "角色" in hook.check("query", {}, "amy")["error"]
    assert hook.check("propose", {"kind": "concept", "id": "x", "data": {}}, "amy")["denied"]   # 有 propose 權限也不行
    assert hook.check("fanout", {"fn": "f", "inputs": {}}, "amy")["denied"]
    assert hook.check("fanout", {"fn": "f", "inputs": {}, "target": "g"}, "amy") is None
    assert hook.check("compute", {"metric": "revenue"}, "amy") is None
    assert hook.check("query", {"sql": "SELECT 1"}, "ann") is None
    assert hook.check("fanout", {"fn": "f", "inputs": {}}, "ann") is None
    assert hook.check("update", {"id": "x", "patch": {}}, "ann")["denied"]


def test_auth_file_rejects_bad_role_tools_and_expires(tmp_path):
    base = {"name": "a", "token_sha256": "a" * 64}
    for extra, needle in [({"role": "admin"}, "role"), ({"tools": "query"}, "tools"), ({"expires": "明年"}, "expires")]:
        with pytest.raises(AuthConfigError, match=needle):
            AuthTable.load(_table(tmp_path, [{**base, **extra}]))


# ---------------------------------------------------------------- token 到期與自動重新載入

def test_expired_token_is_401_and_denied(tmp_path):
    past, future = (date.today() - timedelta(days=1)).isoformat(), (date.today() + timedelta(days=1)).isoformat()
    p = _table(tmp_path, [
        {"name": "old", "token_sha256": hash_token("t-old"), "read": ["core"], "expires": past},
        {"name": "today", "token_sha256": hash_token("t-today"), "read": ["core"], "expires": date.today().isoformat()},
        {"name": "new", "token_sha256": hash_token("t-new"), "read": ["core"], "expires": future},
        {"name": "hour", "token_sha256": hash_token("t-hour"), "read": ["core"],
         "expires": (datetime.now().astimezone() - timedelta(hours=1)).isoformat()},
    ])
    t = AuthTable.load(p)
    assert t.verify("t-old") is None and t.verify("t-hour") is None
    assert t.verify("t-today").name == "today" and t.verify("t-new").name == "new"   # 只寫日期：當天結束前有效
    hook = ToolHook("core", None, t, None)
    assert "過期" in hook.check("search", {"text": "x"}, "old")["error"]               # 已開的 session 也擋
    assert hook.check("search", {"text": "x"}, "new") is None


def test_auth_file_reloads_on_change_and_keeps_last_good(tmp_path, capsys):
    p = _table(tmp_path, [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["core"]}])
    t = AuthTable.load(p)
    assert t.verify("t-a").name == "a" and t.verify("t-b") is None
    time.sleep(0.01)
    _table(tmp_path, [{"name": "b", "token_sha256": hash_token("t-b"), "read": ["core"]}])
    os.utime(p, ns=(time.time_ns(), time.time_ns() + 10_000_000))
    assert t.verify("t-a") is None and t.verify("t-b").name == "b"         # 撤銷 a、新增 b，不用重啟
    p.write_text("users: [", encoding="utf-8")                              # 打錯字：沿用上一版
    os.utime(p, ns=(time.time_ns(), time.time_ns() + 20_000_000))
    assert t.verify("t-b").name == "b" and "沿用上一版" in capsys.readouterr().err
    assert t.lookup(" B ").name == "b"                                     # 名稱正規化


# ---------------------------------------------------------------- 核可人、作者不可自核、require_eval

def test_author_cannot_approve_own_proposal_even_with_one_approval(root):
    write(root, "core/package.yaml", {"approvals_required": 1})
    a = gov(root, "alice")
    assert a.propose("concept", "vip", NEW_CONCEPT)["ok"]
    r = a.approve("vip")
    assert r["ok"] is False and r["denied"] and "作者" in r["error"]
    assert gov(root, " ALICE ").approve("vip")["ok"] is False             # 名稱變體也是作者
    gov(root, "carol").update("vip", {"description": "carol 補的"})       # 共同作者也不能核可
    assert gov(root, "carol").approve("vip")["ok"] is False
    assert gov(root, "bob").approve("vip")["effective"]
    # 生效後重新起算：alice 可以核可 bob 的下一次修改
    gov(root, "bob").update("vip", {"description": "bob 改的"})
    assert gov(root, "alice").approve("vip")["effective"]


def test_package_approvers_list(root):
    write(root, "core/package.yaml", {"approvals_required": 1, "approvers": ["Bob"]})
    gov(root, "carol").update("intake", {"description": "x"})
    r = gov(root, "alice").approve("intake")
    assert r["ok"] is False and r["denied"] and "核可人名單" in r["error"]
    assert gov(root, "bob").approve("intake")["effective"]                 # 名單也正規化（Bob＝bob）
    write(root, "core/package.yaml", {"approvers": "bob"})
    assert any("approvers" in p.message for p in Store(root).errors())


def test_require_eval_blocks_untested_metric(root):
    write(root, "core/package.yaml", {"approvals_required": 1, "require_eval": True})
    m = {"name": "全部訂單金額", "source": "db", "definition": "含未確認", "not_": ["營收"], "aggregate": "sum",
         "sql": "SELECT d, amt AS value FROM orders", "examples": [{"question": "q", "correct": "c"}]}
    assert gov(root, "carol").propose("metric", "all_amt", m)["ok"]
    r = gov(root, "bob").approve("all_amt")
    assert r["ok"] is False and r["untested"] and "require_eval" in r["error"]
    gov(root, "carol").update("intake", {"description": "有題目用到"})
    assert gov(root, "bob").approve("intake")["effective"]                  # 有驗收題覆蓋的照常


def test_ratio_result_change_compares_sum_over_sum(root):
    gov(root, "carol").update("intake", {"aggregate": "ratio",
                                         "sql": "SELECT d, amt AS value, amt * 2 AS denominator FROM orders WHERE ok = 'Y'"})
    gov(root, "alice").approve("intake", accept_change=True)
    assert gov(root, "bob").approve("intake", accept_change=True)["effective"]
    gov(root, "carol").update("intake", {"sql": "SELECT d, amt AS value, amt * 4 AS denominator FROM orders WHERE ok = 'Y'"})
    r = gov(root, "alice").approve("intake")
    ch = r["evaluation"]["result_change"]                                   # SUM(numerator) 沒變，比率變了
    assert ch["before"] == pytest.approx(0.5) and ch["after"] == pytest.approx(0.25) and "SUM(denominator)" in ch["measure"]


# ---------------------------------------------------------------- 驗收題：每題自己的 Source、空題目

def _two_sources(root: Path):
    db = Store(root).objects["core.db"].dev_url
    write(root, "core/sources/db2.yaml", {"name": "ERP 副本", "type": "database", "dialect": "sqlite", "dev_url": db,
                                          "status": "approved"})


def test_per_question_source_and_question_without_source_errors_alone(root, tmp_path):
    _two_sources(root)
    qs = {**QUESTIONS}
    qs.pop("source")
    qs["questions"] = [{**QUESTIONS["questions"][0], "source": "db"}, {**QUESTIONS["questions"][1]}]
    write(tmp_path, "eval/questions.yaml", qs)
    ev = gov(root).evaluate()
    assert ev["questions"] == 2 and ev["passed"] == 1, ev
    assert [p for p in ev["gold_problems"] if p.startswith("T02") and "多個 Source" in p]
    assert not [p for p in ev["gold_problems"] if p.startswith("T01")]
    gov(root, "carol").update("intake", {"description": "x"})
    r = gov(root, "bob").approve("intake")                                    # 核可：fail closed，說明是哪一題
    assert r["ok"] is False and "T02" in r["error"]
    qs["questions"][1]["source"] = "db2"
    write(tmp_path, "eval/questions.yaml", qs)
    assert gov(root).evaluate()["passed"] == 2
    assert gov(root, "bob").approve("intake")["approvals"] == "1/2"


def test_empty_questions_with_several_sources_is_zero_not_error(root, tmp_path):
    _two_sources(root)
    write(tmp_path, "eval/questions.yaml", {"questions": []})
    ev = gov(root).evaluate()
    assert "error" not in ev and ev["questions"] == 0 and ev["gold_ok"], ev


# ---------------------------------------------------------------- 空白起步：結構類先核可；文件 sha256 自動補

def test_structural_kinds_approve_without_questions_but_metrics_do_not(tmp_path):
    root = setup(tmp_path)
    write(tmp_path, "eval/questions.yaml", {"questions": []})
    write(root, "core/package.yaml", {"approvals_required": 1})
    db = Store(root).objects["core.db"].dev_url
    assert gov(root, "carol").propose("source", "crm", {"name": "CRM", "type": "database", "dialect": "sqlite",
                                                        "dev_url": db})["ok"]
    r = gov(root, "bob").approve("crm")
    assert r["effective"] and r["untested"] is True, r
    assert gov(root, "carol").propose("concept", "vip", NEW_CONCEPT)["ok"]
    r = gov(root, "bob").approve("vip")
    assert r["ok"] is False and "驗收題是空的" in r["error"]
    (tmp_path / "eval/questions.yaml").unlink()                             # 沒有題目檔也一樣
    assert gov(root, "carol").propose("semantic_type", "region", {"name": "地區代碼", "examples": ["N"]})["ok"]
    assert gov(root, "bob").approve("region")["effective"]


def test_document_sha256_filled_on_propose_and_update(root):
    d = root / "core/docs/sop.md"
    d.parent.mkdir(parents=True, exist_ok=True)
    d.write_text("# SOP\n\n## §1 定義\n\n已確認才算。\n", encoding="utf-8")
    g = gov(root, "carol")
    assert g.propose("document", "sop", {"name": "SOP", "path": "docs/sop.md"})["ok"]
    assert Store(root).objects["core.sop"].sha256 == sha256(d)
    assert not [x for x in Store(root).gaps() if x.where == "core.sop"]
    d2 = root / "core/docs/sop2.md"
    d2.write_text("# SOP v2\n", encoding="utf-8")
    assert g.update("sop", {"path": "docs/sop2.md"})["ok"]
    assert Store(root).objects["core.sop"].sha256 == sha256(d2)
    assert g.propose("document", "out", {"name": "外面", "path": "../../etc/passwd"}).get("ok") is not True or \
        not Store(root).objects["core.out"].sha256                          # docs/ 以外的檔案不讀

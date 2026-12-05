"""T-020：三個新領域（診所、工廠、SaaS）建置時回報的通用工具問題。

寫入都在 tmp_path（SQLite 小語意）。"""
import sqlite3
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.auth import AuthTable, hash_token
from semantic_mcp.check import auth_tool_warnings, draft_rule_problems, server_tool_names
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools
from semantic_mcp.sources import time_bound
from semantic_mcp.store import norm_sql, strip_sql_comments
from test_governance import NEW_CONCEPT, QUESTIONS, gov, setup
from test_store import write


@pytest.fixture
def root(tmp_path):
    return setup(tmp_path)


def approve_both(root: Path, id: str) -> dict:
    """approvals_required 2：bob、carol 各核可一次（alice 是作者）。"""
    r = gov(root, "bob").approve(id)
    assert r["ok"], r
    return gov(root, "carol").approve(id)


# ---------------------------------------------------------------- SQL 註解不能滿足規則

def test_strip_comments_keeps_strings():
    sql = "SELECT a -- ok = 'Y'\nFROM t /* ok = 'Y' */ WHERE memo = '-- not a comment' AND x = '/* nor */'"
    s = strip_sql_comments(sql)
    assert "ok = 'Y'" not in s and "'-- not a comment'" in s and "'/* nor */'" in s
    assert "ok = 'y'" not in norm_sql(sql)
    assert "ok = 'y'" in norm_sql("SELECT a FROM t WHERE ok='Y' -- 已確認")
    assert strip_sql_comments("SELECT 'it''s -- x' -- c") .startswith("SELECT 'it''s -- x' ")


@pytest.mark.parametrize("trick", ["-- ok = 'Y'\n", "/* ok = 'Y' */ "])
def test_comment_does_not_satisfy_rule(root, trick):
    sql = f"SELECT DISTINCT cust FROM orders {trick}WHERE amt > 0"
    res = gov(root).propose("concept", "vip", {**NEW_CONCEPT, "sql": sql})
    assert res["ok"] is False and any("confirmed" in e for e in res["errors"])
    write(root, "core/concepts/vip.yaml", {**NEW_CONCEPT, "sql": sql, "status": "approved"})
    assert any("confirmed" in p.message for p in Store(root).errors())       # fly check 也擋


def test_comment_does_not_satisfy_rule_in_gold_or_draft_rule(root, tmp_path):
    qs = {**QUESTIONS, "questions": [{**QUESTIONS["questions"][0],
                                      "gold": "SELECT SUM(amt) FROM orders /* ok = 'Y' */ WHERE 1 = 1"}]}
    write(tmp_path, "eval/questions.yaml", qs)
    sc = gov(root).score(Store(root))
    assert not sc["T01"]["ok"] and any("core.confirmed" in r for r in sc["T01"]["reasons"])
    write(root, "core/rules/memo_rule.yaml", {"name": "備註規則", "statement": "x", "applies_to": ["orders"],
                                              "sql_any": ["memo = ''"]})
    write(root, "core/concepts/vip.yaml", {**NEW_CONCEPT, "sql": "SELECT cust FROM orders WHERE ok = 'Y' -- memo = ''"})
    assert any("memo_rule" in str(p) and "core.vip" in str(p) for p in draft_rule_problems(Store(root)))


# ---------------------------------------------------------------- approve 只重跑受影響的題目

def _count_gold(monkeypatch):
    import semantic_mcp.evaluation as ev
    seen: list[str] = []
    real = ev.rows

    def spy(url, sql, *a, **kw):
        seen.append(sql)
        return real(url, sql, *a, **kw)
    monkeypatch.setattr(ev, "rows", spy)
    return seen


def test_approve_reruns_only_affected_questions(root, monkeypatch):
    seen = _count_gold(monkeypatch)
    gov(root).update("intake", {"description": "補說明"})
    r = approve_both(root, "intake")
    assert r["ok"] and r["effective"]
    ev = r["evaluation"]
    assert ev["scope"] == "affected" and ev["rerun"] == ["T01"] and ev["before"] == "1/1"
    assert not any("cust" in s for s in seen)            # T02（客戶表）的 gold 沒跑
    seen.clear()
    monkeypatch.setenv("SEMANTIC_APPROVE_EVAL", "all")   # 全跑選項
    gov(root).update("intake", {"description": "再補說明"})
    r = approve_both(root, "intake")
    assert r["evaluation"]["scope"] == "all" and r["evaluation"]["rerun"] == ["T01", "T02"]
    assert any("cust" in s for s in seen)


def test_structural_approve_reruns_questions_on_that_table_only(root):
    gov(root).update("orders", {"description": "訂單表說明"})
    r = approve_both(root, "orders")
    assert r["ok"] and r["evaluation"]["rerun"] == ["T01"]        # T02 只用客戶類型代碼表，不重跑
    gov(root).update("db", {"description": "改說明"})          # Source：題目在它上面執行，全部受影響
    r = approve_both(root, "db")
    assert r["ok"] and r["evaluation"]["rerun"] == ["T01", "T02"]


def test_unrelated_object_reruns_nothing(root):
    write(root, "core/types/extra_t.yaml", {"name": "無關型別", "status": "approved"})
    gov(root).update("extra_t", {"description": "x"})
    r = approve_both(root, "extra_t")
    assert r["ok"] and r["evaluation"]["rerun"] == [] and r.get("untested")


def test_regression_still_blocked_when_scoped(root):
    """退步仍被擋：拿掉 T01 標準答案需要的規則（規則不在 uses 閉包，靠「受其約束」判定受影響）。"""
    write(root, "core/rules/other.yaml", {"name": "別的規則", "statement": "x", "applies_to": ["ctype"],
                                          "status": "approved"})
    g = gov(root)
    assert g.deprecate("confirmed", "other")["ok"]
    r = gov(root, "bob").approve("confirmed")
    assert r["ok"] is False and [b["id"] for b in r["broken"]] == ["T01"]
    assert r["evaluation"]["scope"] == "affected" and "T02" not in r["evaluation"]["rerun"]


# ---------------------------------------------------------------- pending 顯示作者

def test_pending_shows_authors_for_live_drafts(root):
    g = gov(root)
    assert g.propose("concept", "vip", NEW_CONCEPT)["ok"]
    as_bob = gov(root, "bob")
    as_bob.update("vip", {"description": "bob 補充"})
    items = {i["id"]: i for i in g.pending()["items"]}
    vip = items["core.vip"]
    assert vip["by"] in ("alice", "bob") and vip["authors"] == ["alice", "bob"] and vip["at"]
    big = items["core.big_order"]                       # 手寫的草稿（沒有歷史）：沒有作者，不出錯
    assert big["authors"] == [] and big["by"] is None


def test_pending_authors_reset_after_effective(root):
    gov(root).update("intake", {"description": "a"})
    approve_both(root, "intake")
    gov(root, "dave").update("intake", {"description": "b"})
    item = next(i for i in gov(root).pending()["items"] if i["id"] == "core.intake")
    assert item["authors"] == ["dave"] and item["by"] == "dave"


# ---------------------------------------------------------------- 民國年日期格式

@pytest.mark.parametrize("fmt,expect", [("YYYMMDD", "1151201"), ("YYY/MM/DD", "115/12/01"), ("YYYMM", "11512"),
                                        ("YYYYMMDD", "20261201")])
def test_roc_time_bound(fmt, expect):
    from datetime import date
    assert time_bound("sqlite", date(2026, 12, 1), fmt) == expect


def _roc(tmp_path: Path, fmt: str) -> Tools:
    root = setup(tmp_path)
    con = sqlite3.connect(tmp_path / "erp.db")
    sep = "/" if "/" in fmt else ""
    con.execute(f"update orders set d = printf('%03d', cast(substr(d,1,4) as int) - 1911) || '{sep}' || substr(d,5,2)"
                f" || '{sep}' || substr(d,7,2)")
    con.commit()
    con.close()
    import yaml
    for rel, patch in (("core/fields/order_date.yaml", {"format": fmt}), ("core/types/date_ymd.yaml", {"format": fmt}),
                       ("core/metrics/intake.yaml", {"sql": "SELECT d AS order_date, amt AS value FROM orders "
                                                            "WHERE ok = 'Y'"})):
        p = root / rel
        write(root, rel, {**yaml.safe_load(p.read_text(encoding="utf-8")), **patch})
    store = Store(root)
    assert store.errors() == []
    return Tools(store, "core", today="2026-12-01")


@pytest.mark.parametrize("fmt,lo,hi", [("YYYMMDD", "1151101", "1151201"), ("YYY/MM/DD", "115/11/01", "115/12/01")])
def test_compute_roc_period_and_month_buckets(tmp_path, fmt, lo, hi):
    t = _roc(tmp_path, fmt)
    r = t.compute("intake", period="202611")
    assert "error" not in r, r
    assert r["rows"] == [[100.0]] and r["params"]["cur_from"] == lo and r["params"]["cur_to"] == hi
    assert "order_date >= :cur_from" in r["sql"].replace('"', "").replace("m.", "")     # 期間條件不套函式
    g = t.compute("intake", period="2026Q4", group_by=["month"])
    assert "error" not in g, g
    assert g["rows"] == [["202610", 30.0], ["202611", 100.0]]
    y = t.compute("intake", group_by=["year"])
    assert y["rows"] == [["2026", 130.0]]


# ---------------------------------------------------------------- 核可人數、auth tools 名稱

def test_approvers_fewer_than_required_warns(root):
    write(root, "core/package.yaml", {"approvals_required": 2, "approvers": ["bob"]})
    s = Store(root)
    assert s.errors() == []
    assert any("approvers 只有 1 人" in p.message for p in s.warnings())
    write(root, "core/package.yaml", {"approvals_required": 2, "approvers": ["bob", "carol"]})
    assert not any("approvers" in p.message for p in Store(root).warnings())


def test_auth_unknown_tool_names_warn(root, tmp_path):
    f = tmp_path / "auth.yaml"
    write(tmp_path, "auth.yaml", {"users": [
        {"name": "ann", "token_sha256": hash_token("a"), "read": ["core"], "tools": ["search", "comptue"]},
        {"name": "ben", "token_sha256": hash_token("b"), "read": ["core"], "tools": ["search", "compute"]},
        {"name": "cat", "token_sha256": hash_token("c"), "read": ["core"]}]})
    table = AuthTable.load(str(f))
    store = Store(root)
    known = server_tool_names(Tools(store, "core"), Governance(root, "core", user="x"))
    assert {"search", "compute", "approve"} <= known
    w = auth_tool_warnings(table, known)
    assert len(w) == 1 and "ann" in w[0] and "comptue" in w[0]

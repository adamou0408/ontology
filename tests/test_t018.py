"""T-018：T-012 驗收問題修正（T12V-01..06、T12V-08）與 D-045 收緊。

寫入都在 tmp_path（SQLite 小語意）；PostgreSQL erp_mock 只讀（連不上就 skip）。"""
import json
import os
from datetime import date
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.audit import AuditLog
from semantic_mcp.auth import AuthTable, ToolHook, hash_token, norm_name
from semantic_mcp.check import date_literal_warnings
from semantic_mcp.governance import norm_user
from semantic_mcp.server import Tools
from semantic_mcp.sources import run, url_for
from test_governance import NEW_CONCEPT, gov, setup
from test_store import write
from test_t012_verify import _auth

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def root(tmp_path):
    return setup(tmp_path)


# ---------------------------------------------------------------- T12V-01：寫死日期

@pytest.mark.parametrize("expr", ["d < '20261201'", "CAST('20261201' AS DATE) > d", "to_timestamp('2026-12-01') > d",
                                  "d < date('2026-12-01', '-90 days')", "'2026-12-01'::timestamp > d"])
def test_more_date_literal_forms_warn(root, expr):
    write(root, "core/concepts/late.yaml", {"name": "逾期單", "source": "db", "definition": "x",
                                            "sql": f"SELECT doc FROM orders WHERE {expr}"})
    assert any("core.late" in w for w in date_literal_warnings(Store(root)))


@pytest.mark.parametrize("expr", ["to_date(d, 'YYYYMMDD') > :as_of", "d < to_char(:as_of, 'YYYYMMDD')",
                                  "amt > 20261201", "cust = 'C20261201'"])
def test_non_literal_dates_do_not_warn(root, expr):
    write(root, "core/concepts/late.yaml", {"name": "逾期單", "source": "db", "definition": "x",
                                            "sql": f"SELECT doc FROM orders WHERE {expr}"})
    assert not [w for w in date_literal_warnings(Store(root)) if "core.late" in w]


def test_active_customer_uses_as_of_and_matches_old_window_on_pg():
    os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")
    os.environ.setdefault("SEMANTIC_ALLOW_DEV_URL", "1")
    s = Store(ROOT / "semantics")
    sql = s.objects["core.active_customer"].sql
    assert ":as_of" in sql and "20261201" not in sql and "20260902" not in sql
    url = url_for(s.objects["core.erp_pg"], s.root.parent)
    try:
        run(url, "SELECT 1")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"erp_mock 連不上：{e}")
    old = sql.replace("to_char(:as_of - 90, 'YYYYMMDD')", "'20260902'").replace("to_char(:as_of, 'YYYYMMDD')",
                                                                                 "'20261201'")
    new_n = run(url, f"SELECT COUNT(*) FROM ({sql}) q", {"as_of": date(2026, 12, 1)})[1][0][0]
    old_n = run(url, f"SELECT COUNT(*) FROM ({old}) q")[1][0][0]
    assert new_n == old_n > 0
    later = run(url, f"SELECT COUNT(*) FROM ({sql}) q", {"as_of": date(2027, 3, 1)})[1][0][0]
    assert later != new_n                       # 基準日變了，窗也跟著移動


# ---------------------------------------------------------------- T12V-02：today 跟著日曆

def test_explicit_today_still_wins(root):
    t = Tools(Store(root), "core", "2026-11-06")
    assert t.today == "2026-11-06" and t.query("SELECT :as_of AS d")["rows"][0][0] == "2026-11-06"


# ---------------------------------------------------------------- T12V-03：授權檔

def test_unreadable_auth_file_fails_closed_and_recovers(tmp_path):
    p = _auth(tmp_path / "a.yaml", [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["core"]}])
    t = AuthTable.load(p)
    p.rename(tmp_path / "moved.yaml")                         # 改名＝不見
    assert t.verify("t-a") is None and t.lookup("a") is None
    (tmp_path / "moved.yaml").rename(p)                       # 放回來就恢復
    os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 7_000_000_000))
    assert t.verify("t-a").name == "a"


def test_broken_or_missing_auth_file_writes_config_error_audit(tmp_path, capsys):
    p = _auth(tmp_path / "a.yaml", [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["core"]}])
    t = AuthTable.load(p)
    audit = AuditLog(tmp_path / "audit.jsonl")
    ToolHook("core", audit, t, None)
    p.write_text("users: [", encoding="utf-8")
    os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 9_000_000_000))
    assert t.verify("t-a").name == "a"                        # 壞檔：沿用上一版（D-044）
    p.unlink()
    assert t.verify("t-a") is None                            # 刪檔：fail closed
    rows = [json.loads(x) for x in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in rows] == ["config_error", "config_error"]
    assert "沿用上一版" in rows[0]["error"] and "fail closed" in rows[1]["error"]
    assert "t-a" not in (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert "沿用上一版" in capsys.readouterr().err


# ---------------------------------------------------------------- T12V-04：指向物件的參數

def test_metric_args_in_readable_package_still_allowed(root, tmp_path):
    from semantic_mcp.governance import Governance as G
    p = _auth(tmp_path / "auth.yaml", [{"name": "sam", "token_sha256": hash_token("t-sam"), "read": ["sales", "core"]}])
    hook = ToolHook("sales", None, AuthTable.load(p), G(root, "sales", user=None))
    for tool, args in [("compute", {"metric": "intake", "ratio_to": "core.intake"}),
                       ("list_dimensions", {"metric": "core.intake"}),
                       ("fanout", {"fn": "all_orders", "inputs": {}, "target": "core.orders_by_cust"})]:
        assert hook.check(tool, args, "sam") is None, (tool, args)


def test_ratio_to_and_target_alone_are_checked(root, tmp_path):
    from semantic_mcp.governance import Governance as G
    p = _auth(tmp_path / "auth.yaml", [{"name": "sam", "token_sha256": hash_token("t-sam"), "read": ["sales"]}])
    hook = ToolHook("sales", None, AuthTable.load(p), G(root, "sales", user=None))
    assert hook.check("compute", {"metric": "sales_x", "ratio_to": "core.intake"}, "sam")["denied"]
    assert hook.check("fanout", {"fn": "sales_fn", "inputs": {}, "target": "core.orders_by_cust"}, "sam")["denied"]


# ---------------------------------------------------------------- T12V-05：缺題目檔

def test_missing_eval_file_still_allows_new_structural_but_not_live_codeset(root, tmp_path):
    write(root, "core/package.yaml", {"approvals_required": 1})
    (tmp_path / "eval/questions.yaml").unlink()
    assert gov(root, "carol").propose("codeset", "region", {"name": "地區", "values": [{"code": "N", "label": "北"}]})["ok"]
    assert gov(root, "bob").approve("region")["effective"]                    # 新物件：可以起步
    assert gov(root, "carol").update("region", {"name": "地區碼"})["ok"]
    r = gov(root, "bob").approve("region")                                    # 已生效的修改：要跑驗收題
    assert r["ok"] is False and "找不到驗收題" in r["error"], r


def test_empty_questions_does_not_unlock_live_source_either(root, tmp_path):
    write(root, "core/package.yaml", {"approvals_required": 1})
    write(tmp_path, "eval/questions.yaml", {"questions": []})
    other = tmp_path / "other.db"
    import sqlite3
    sqlite3.connect(other).close()
    assert gov(root, "carol").update("db", {"dev_url": f"sqlite:///{other}"})["ok"]
    assert gov(root, "bob").approve("db")["ok"] is False


# ---------------------------------------------------------------- 加碼：business 不開 evaluate；compute 沒連線；零寬字元

def test_business_role_cannot_evaluate(tmp_path):
    p = _auth(tmp_path / "a.yaml", [{"name": "biz", "token_sha256": hash_token("t-b"), "role": "business",
                                     "read": ["*"]},
                                    {"name": "ana", "token_sha256": hash_token("t-n"), "role": "analyst",
                                     "read": ["*"]}])
    hook = ToolHook("core", None, AuthTable.load(p), None)
    assert hook.check("evaluate", {}, "biz")["denied"]
    assert hook.check("evaluate", {}, "ana") is None
    assert hook.check("compute", {"metric": "intake"}, "biz") is None


def test_compute_without_connection_returns_error_not_exception(root, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.delenv("SEMANTIC_DB_URL", raising=False)
    t = Tools(Store(root), "core", "2026-12-01")
    r = t.compute(metric="intake")
    assert "error" in r and "沒有連線" in r["error"], r


def test_zero_width_chars_are_stripped_from_identity(root):
    assert norm_user("alice​") == norm_user("﻿Al‍ice") == "alice"
    assert norm_name("bob⁠") == "bob"
    write(root, "core/package.yaml", {"approvals_required": 1})
    assert gov(root, "alice").propose("concept", "vip", NEW_CONCEPT)["ok"]
    r = gov(root, "alice​").approve("vip")
    assert r["ok"] is False and r.get("denied"), r

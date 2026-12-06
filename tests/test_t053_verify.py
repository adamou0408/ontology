"""T-053 獨立驗收（存量指標必須宣告 snapshot_mode；推斷只當建議與交叉警告，D-104）。

報告：eval/runs/2026-12-06-t053-verify.md。xfail（strict）＝驗收找到的問題（T53V-n），修好後移除 xfail。
手算（POLICY）：P1 7/10 起、P2 8/5～9/15、P3 9/20 起 → 2026Q3 期末（9/30）有效 2；曆三個月底相加＝5（錯）；批改 3 筆 → 3。
"""
import json
import shutil
from pathlib import Path

import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.check import main as check_main
from semantic_mcp.compute import (SNAPSHOT_QUESTION, Computer, snapshot_cross_warnings, snapshot_inference,
                                  suggest_snapshot_mode)
from semantic_mcp.governance import Governance
from test_store import write
from test_t043 import INFORCE, META, OK
from test_t048 import _gov_pkg, _metric
from test_t053 import CASES, CAL, SNAP, J, _case_store, _q3, _sqlite

ROOT = Path(__file__).resolve().parent.parent
INF = f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}"
PACKAGES = [("semantics", "core"), ("examples/clinic/semantics", "clinic"), ("examples/factory/semantics", "factory"),
            ("examples/saas/semantics", "saas"), ("examples/insurance/semantics", "insurance")]
# 存量指標目前的宣告：T-053 遷移時＝修前 b9e4024 的推斷值（驗收時逐一讀 sql 判斷語意也正確）；
# 例外：core.ar_balance 於 T-065 由 event 改成 as_of（依 :as_of 回推收款），
# 所以 test_migration_went_through_governance 對 ar_balance 檢查的是 T-065 那次 update，不再是 T-053 的遷移。
MIGRATED = {"core.ar_balance": "as_of", "core.overdue_ar": "as_of", "clinic.active_patient_count": "as_of",
            "insurance.inforce_policies": "as_of", "insurance.outstanding_reserve": "as_of",
            "insurance.unearned_premium": "as_of",
            **{f"saas.{m}": "last" for m in ("accounts_receivable", "arr", "deferred_revenue", "mrr", "mrr_local",
                                              "nrr_base_mrr", "nrr_current_mrr", "paid_seats", "paying_customers")}}


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def _err(q):
    return q.get("error") or ""


# ====================================================================== V-1 未宣告一定拒絕：找繞過

@pytest.mark.parametrize("key,value", [("additivity", "Snapshot"), ("additivity", "snapshot "),
                                       ("snapshot_mode", "Last"), ("snapshot_mode", " last"),
                                       ("snapshot_mode", None)])
def test_case_and_whitespace_are_load_errors_not_silent(tmp_path, dev, key, value):
    """大小寫、前後空白、null：載入就是錯誤（物件不載入），不會被當成「沒宣告」或「別的 additivity」默默算。"""
    s = _sqlite(tmp_path, INF, **{key: value})
    assert "s.inforce" not in s.objects
    assert any(key in str(p) for p in s.errors())


def test_no_period_and_ratio_to_denominator_refused(tmp_path, dev):
    s = _sqlite(tmp_path, INF, snapshot_mode="as_of")
    write(tmp_path / "sem", "s/metrics/inf2.yaml", {
        "name": "有效保單數2", "source": "db", "uses": ["pol"], "aggregate": "count", "additivity": "snapshot",
        "time_field": "pol_sdt", "sql": INF, "outputs": [{"column": "簽單日", "type": "ymd"}, {"column": "保單號碼"}],
        **META})
    s = Store(tmp_path / "sem")
    c = Computer(s, "s", today="2026-12-01")
    for q in (c.compute("inforce", period="2026Q3", ratio_to="inf2"), c.compute("inf2"),
              c.compute("inf2", period="2026-09")):
        assert "rows" not in q and "s.inf2" in _err(q) and "D-104" in _err(q), q


def test_concept_is_not_a_compute_path(tmp_path, dev):
    s = _sqlite(tmp_path, INF, snapshot_mode="as_of")
    write(tmp_path / "sem", "s/concepts/c1.yaml", {"name": "有效保單", "source": "db", "definition": "d", "not_": ["x"],
                                                   "examples": [{"question": "q", "correct": "c"}], "sql": INF, **OK})
    q = Computer(Store(tmp_path / "sem"), "s", today="2026-12-01").compute("c1", period="2026Q3")
    assert "rows" not in q and "沒有這個指標" in _err(q)


def test_direct_edit_then_approve_refused(tmp_path, dev, monkeypatch):
    """草稿宣告了 as_of，直接改檔拿掉宣告後 approve：擋下並附建議。"""
    r = _gov_pkg(tmp_path)
    assert Governance(r, "s", user="builder").propose("metric", "inforce",
                                                      _metric(INF, snapshot_mode="as_of")).get("ok")
    write(r, "s/metrics/inforce.yaml", {**META, **_metric(INF), "id": "inforce", "status": "draft"})
    monkeypatch.setattr(Governance, "_eval_unavailable", lambda self, full: None)   # 只看語意驗證這一關
    res = Governance(r, "s", user="boss").approve("inforce")
    assert res.get("ok") is False and any("沒有宣告 snapshot_mode" in e and SNAPSHOT_QUESTION in e
                                          and "看起來像" not in e for e in res["errors"]), res   # D-122


def test_direct_edit_approved_metric_compute_refuses(tmp_path, dev):
    """已核可指標直接改檔拿掉宣告：compute 拒絕，不會靜默算。
    T-056（D-112）起 fly check 報錯（退出碼 1）；原本記錄的現況是只出 warning（退出碼 0，T53V-3）。"""
    s = _sqlite(tmp_path, INF)
    assert check_main(tmp_path / "sem", None) == 1
    assert any("沒有宣告 snapshot_mode" in w.message for w in s.warnings())
    assert "rows" not in _q3(s)


@pytest.fixture
def core_copy(tmp_path):
    shutil.copytree(ROOT / "semantics", tmp_path / "semantics")
    return tmp_path / "semantics"


def test_revert_real_history_to_undeclared_version_refused(core_copy, dev):
    """core.ar_balance 第 1 版（T-053 遷移前，沒有 snapshot_mode）：revert 走 _change → _try，擋下並附建議。"""
    res = Governance(core_copy, "core", user="someone").revert("ar_balance", 1)
    assert res.get("ok") is False and any("沒有宣告 snapshot_mode" in e and SNAPSHOT_QUESTION in e
                                          and "看起來像" not in e for e in res["errors"]), res   # D-122
    assert "snapshot_mode: as_of" in (core_copy / "core/metrics/ar_balance.yaml").read_text(encoding="utf-8")


def test_update_real_metric_drop_declaration_refused(core_copy, dev):
    res = Governance(core_copy, "core", user="someone").update("overdue_ar", {"snapshot_mode": ""})
    assert res.get("ok") is False and any(SNAPSHOT_QUESTION in e and "看起來像" not in e for e in res["errors"]), res


# ====================================================================== V-2 有宣告以宣告為準；宣告錯模式時的交叉警告

@pytest.mark.parametrize("name,sql,good,want,extra", CASES, ids=[c[0] for c in CASES])
def test_declared_as_of_without_param_refused(tmp_path, dev, name, sql, good, want, extra):
    """T48V 各例宣告成 as_of：sql 沒有 :as_of 的一律拒絕（不靜默）；有 :as_of 的（T48V-3）＝手算 3。"""
    q = _q3(_case_store(tmp_path, sql, extra, snapshot_mode="as_of"))
    if ":as_of" in sql:
        assert q.get("rows") == [[want]], q
    else:
        assert "rows" not in q and ":as_of" in _err(q), q


def test_wrong_declaration_with_correct_inference_warns(tmp_path, dev):
    """推斷正確時，宣告錯就有交叉警告（applied＋check），數字照宣告：T48V-2 形狀的反例（SQLite 正常 as_of 的 sql 宣告 last）。"""
    s = _sqlite(tmp_path, INF, snapshot_mode="last")
    q = _q3(s)
    assert q["rows"] == [[1]]   # 照宣告（last 只取 9/20 那一天）
    assert any("交叉檢查" in a and "請再確認" in a and "看起來像" not in a for a in q["applied"])   # D-122：不寫推斷值
    assert len(snapshot_cross_warnings(s)) == 1


LAST_CASES = [c for c in CASES if c[2] == "last"]   # T48V-1、4、5、6：推斷是 event（錯）


@pytest.mark.parametrize("name,sql,good,want,extra", LAST_CASES, ids=[c[0] for c in LAST_CASES])
def test_declared_event_matches_wrong_inference_no_warning(tmp_path, dev, name, sql, good, want, extra):
    """現況記錄（D-104 的設計限制）：宣告錯成 event 且推斷也錯成 event 時算出 5、沒有交叉警告。"""
    s = _case_store(tmp_path, sql, extra, snapshot_mode="event")
    q = _q3(s)
    assert q["rows"] == [[5]] and not any("交叉檢查" in a for a in q["applied"])
    assert snapshot_cross_warnings(s) == []


@pytest.mark.parametrize("name,sql,good,want,extra", LAST_CASES, ids=[c[0] for c in LAST_CASES])
def test_refusal_does_not_recommend_known_wrong_mode(tmp_path, dev, name, sql, good, want, extra):
    q = _q3(_case_store(tmp_path, sql, extra))
    assert "rows" not in q
    assert q.get("suggested_snapshot_mode") != "event" and "看起來像 event" not in _err(q), q


# ====================================================================== V-4 「只寫 snapshot_field 視同 last」

def test_snapshot_field_on_real_snapshot_table_inference_agrees(tmp_path, dev):
    """正確用法（T-022：表的複合主鍵含快照日）：推斷也是 last，對 snapshot_field 做交叉檢查不會誤報。"""
    s = _sqlite(tmp_path, "SELECT 簽單日, 保單號碼 FROM 月快照", script=CAL + SNAP, snapshot_field="snap_sdt",
                time_field="snap_sdt",
                extra_tables=[("snap", {"name": "月快照", "source": "db", "physical": "月快照", "grain": "一列",
                                        "keys": ["簽單日", "保單號碼"]})])
    write(tmp_path / "sem", "s/fields/snap_sdt.yaml", {"name": "快照日", "table": "snap", "column": "簽單日",
                                                       "meaning": "m", "semantic_type": "ymd", **OK})
    s = Store(tmp_path / "sem")
    assert _q3(s)["rows"] == [[2]]
    assert suggest_snapshot_mode(s, "s.inforce")[0] is None                 # D-122
    assert snapshot_inference(s, "s.inforce")["mode"] == "last"


def test_snapshot_field_on_event_table_warns(tmp_path, dev):
    s = _sqlite(tmp_path, INF, snapshot_field="pol_sdt")
    q = _q3(s)
    assert q["rows"] == [[1]]   # 照宣告（last）
    assert any("交叉檢查" in a for a in q["applied"]) or snapshot_cross_warnings(s), q["applied"]


# ====================================================================== V-3 5 個語意包的遷移

def _snapshot_metrics():
    for rel, pkg in PACKAGES:
        s = Store(ROOT / rel)
        for full, o in sorted(s.of_kind("metric").items()):
            if o.additivity == "snapshot":
                yield rel, pkg, s, full, o


def test_all_stock_metrics_declared_as_expected():
    got = {full: o.snapshot_mode for _, _, _, full, o in _snapshot_metrics()}
    assert got == MIGRATED   # 15 個（factory 0），不是卡上的 16
    for rel, _ in PACKAGES:
        assert not [w for w in Store(ROOT / rel).warnings() if "snapshot_mode" in w.message], rel


@pytest.mark.parametrize("full", sorted(set(MIGRATED) - {"insurance.unearned_premium"}))
def test_migration_went_through_governance(full):
    rel = next(r for r, p in PACKAGES if p == full.split(".")[0])
    pkg, name = full.split(".", 1)
    s = Store(ROOT / rel)
    need = s.packages[pkg].approvals_required or 1
    ev = [json.loads(x) for x in (ROOT / rel / ".history" / pkg / f"{name}.jsonl").read_text().splitlines()]
    upd = [e for e in ev if e.get("action") == "update" and (e.get("content") or {}).get("snapshot_mode")][-1]
    assert upd["content"]["snapshot_mode"] == MIGRATED[full]
    eff = [e for e in ev if e.get("action") == "approve" and e.get("effective")
           and upd["version"] in (e.get("version"), e.get("of_version"))]
    assert eff, full
    who = eff[-1]["approvals"]
    assert len(set(who)) == len(who) >= need and upd["by"] not in who, (full, who)
    # 生效內容＝目前檔案（ar_balance 手動還原排版：只差預設值欄位，載入後物件相同）
    cur = yaml.safe_load((ROOT / rel / pkg / "metrics" / f"{name}.yaml").read_text(encoding="utf-8"))
    hist = dict(upd["content"])
    for d in (cur, hist):
        d.pop("status", None)
        d.pop("kind", None)
    defaults = {"aggregate": "sum", "value_column": "value"}
    assert {**defaults, **hist} == {**defaults, **cur}, full


def test_core_needs_two_distinct_approvers():
    assert Store(ROOT / "semantics").packages["core"].approvals_required == 2


def test_no_cross_warnings_in_packages():
    for rel, _ in PACKAGES:
        assert snapshot_cross_warnings(Store(ROOT / rel)) == [], rel

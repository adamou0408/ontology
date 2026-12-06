"""T-062（D-122）：存量模式不再給任何單一建議；交叉警告只請人再確認；遷移工具只依人寫的對照檔寫入；
frozen_heap 自動凍結真的生效（T57V-2）；千分位首組不能以 0 開頭（T57V-1）。

判斷問題與三種模式的說明不綁行業（同一套文字用在任何語意包）。
"""
import gc
import importlib.util
import json
import time
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import (SNAPSHOT_MODE_MEANINGS, SNAPSHOT_QUESTION, Computer, snapshot_cross_warnings,
                                  snapshot_inference, snapshot_suggestion, suggest_snapshot_mode)
from semantic_mcp.evaluation import expect_problem
from semantic_mcp.governance import Governance
from test_store import write
from test_t043 import INFORCE, META
from test_t048 import _gov_pkg, _metric
from test_t053 import _sqlite
from test_t057_t059_verify import CASES, SQ, _mk, _val

ROOT = Path(__file__).resolve().parent.parent
INF = f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}"
MODES = ("as_of", "event", "last")
SUGGEST_WORDS = ("看起來像", "建議改", "建議宣告", "請寫 snapshot_mode", "確認後請")


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")


def _no_single(text: str):
    """沒有單一建議：有判斷問題與三種模式的意思，沒有「看起來像 X／請寫 snapshot_mode: X」。"""
    assert SNAPSHOT_QUESTION in text, text
    for k, v in SNAPSHOT_MODE_MEANINGS.items():
        assert f"{k}＝{v}" in text
    assert not any(w in text for w in SUGGEST_WORDS), text
    assert not any(f"snapshot_mode: {m}" in text for m in MODES), text


# ====================================================================== 判斷問題不綁行業

def test_question_is_domain_neutral():
    words = ("保單", "保險", "病人", "看診", "訂閱", "發票", "工單", "客戶", "policy", "invoice", "patient")
    text = SNAPSHOT_QUESTION + "".join(SNAPSHOT_MODE_MEANINGS.values())
    assert not any(w in text for w in words), text
    assert "事件" in SNAPSHOT_QUESTION and "狀態" in SNAPSHOT_QUESTION


# ====================================================================== compute：白名單內、外的寫法都沒有建議

SQ_CASES = [c for c in CASES if not isinstance(c[1], dict) or SQ in c[1]]


@pytest.mark.parametrize("name,sql,cfg,good,want,cls", SQ_CASES, ids=[c[0] for c in SQ_CASES])
def test_compute_refusal_has_no_single_suggestion(tmp_path, request, dev, name, sql, cfg, good, want, cls):
    s = _mk(tmp_path, request, SQ, "zh", sql, cfg)
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")
    assert "rows" not in q and "snapshot_mode" in q["error"], q
    assert q.get("suggested_snapshot_mode") is None
    assert set(q["possible_snapshot_modes"]) == set(MODES) and q["snapshot_question"] == SNAPSHOT_QUESTION
    assert "inferred" not in json.dumps(q, ensure_ascii=False)
    _no_single(q["error"])
    d = snapshot_suggestion(s, "s.inforce")
    assert d["mode"] is None and d["inferred"] is None
    assert suggest_snapshot_mode(s, "s.inforce")[0] is None
    # 照人回答的正確模式宣告 → 手算答案（數字不變）
    assert _val(_mk(tmp_path, request, SQ, "zh", sql, cfg, snapshot_mode=good)) == [[float(want)]]


def test_whitelist_certain_shape_still_no_suggestion(tmp_path, dev):
    """白名單內、內部推斷確定的寫法（單表 :as_of）：回應一樣不給建議，推斷只留在內部。"""
    s = _sqlite(tmp_path, INF)
    assert snapshot_inference(s, "s.inforce")["mode"] == "as_of"
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")
    _no_single(q["error"])
    assert q["suggested_snapshot_mode"] is None


# ====================================================================== propose／update／approve

def test_propose_update_approve_no_single_suggestion(tmp_path, dev, monkeypatch):
    r = _gov_pkg(tmp_path)
    g = Governance(r, "s", user="builder")
    res = g.propose("metric", "inforce", _metric(INF))
    assert res.get("ok") is False
    _no_single(next(e for e in res["errors"] if "沒有宣告 snapshot_mode" in e))
    assert g.propose("metric", "inforce", _metric(INF, snapshot_mode="as_of")).get("ok")
    res = g.update("inforce", {"snapshot_mode": ""})
    assert res.get("ok") is False
    _no_single(next(e for e in res["errors"] if "沒有宣告 snapshot_mode" in e))
    write(r, "s/metrics/inforce.yaml", {**META, **_metric(INF), "id": "inforce", "status": "draft"})
    monkeypatch.setattr(Governance, "_eval_unavailable", lambda self, full: None)
    res = Governance(r, "s", user="boss").approve("inforce")
    assert res.get("ok") is False
    _no_single(next(e for e in res["errors"] if "沒有宣告 snapshot_mode" in e))


# ====================================================================== 交叉警告

def test_cross_warning_says_recheck_not_suggest(tmp_path, dev):
    s = _sqlite(tmp_path, INF, snapshot_mode="last")      # 內部推斷確定是 as_of
    ws = snapshot_cross_warnings(s)
    assert len(ws) == 1 and "請再確認" in ws[0] and SNAPSHOT_QUESTION in ws[0]
    assert not any(w in ws[0] for w in SUGGEST_WORDS) and "建議" not in ws[0]
    assert "推斷是" not in ws[0] and "as_of＝" not in ws[0]
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")
    assert q["rows"] == [[1]]                              # 數字照宣告
    assert any("交叉檢查" in a and "請再確認" in a for a in q["applied"])


def test_no_cross_warning_when_same_or_uncertain(tmp_path, dev):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert snapshot_cross_warnings(_sqlite(tmp_path / "a", INF, snapshot_mode="as_of")) == []
    sql = "SELECT d.簽單日, p.保單號碼 FROM 保單 d JOIN 保單 p ON p.簽單日 <= d.簽單日"   # 自我 JOIN：推斷不確定
    s = _sqlite(tmp_path / "b", sql, snapshot_mode="as_of")
    assert snapshot_inference(s, "s.inforce")["uncertain"]
    assert snapshot_cross_warnings(s) == []


@pytest.mark.parametrize("name,sql,cfg,good,want,cls", [c for c in SQ_CASES if c[5] == "bug"],
                         ids=[c[0] for c in SQ_CASES if c[5] == "bug"])
def test_t59v_declared_correct_mode_warns_recheck_only(tmp_path, request, dev, name, sql, cfg, good, want, cls):
    """T59V-1～4：宣告正確模式，數字是手算答案；推斷（錯的）不同 → 只請人再確認，不改數字、不建議別的模式。"""
    s = _mk(tmp_path, request, SQ, "zh", sql, cfg, snapshot_mode=good)
    assert _val(s) == [[float(want)]]
    for w in snapshot_cross_warnings(s):
        assert "請再確認" in w and not any(x in w for x in SUGGEST_WORDS)


# ====================================================================== 遷移工具

def _tool():
    spec = importlib.util.spec_from_file_location("snapshot_mode_migrate_t062", ROOT / "eval/tools/snapshot_mode_migrate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _mig(tmp_path):
    r = _gov_pkg(tmp_path)
    for mid in ("a", "b"):
        write(r, f"s/metrics/{mid}.yaml", {**META, **_metric(INF), "id": mid, "name": f"有效數{mid}"})
    return r


def _tree(r: Path) -> dict:
    return {str(p.relative_to(r)): p.read_bytes() for p in sorted(r.rglob("*")) if p.is_file()}


def test_migrate_dry_run_lists_without_suggestion(tmp_path, dev, capsys):
    r = _mig(tmp_path)
    tool = _tool()
    real = tool.plan
    tool.plan = lambda: real([(r.name, "s", None)], root=r.parent)
    before = _tree(tmp_path)
    assert tool.main([]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "dry-run" and [x["metric"] for x in out["undeclared"]] == ["s.a", "s.b"]
    assert out["question"] == SNAPSHOT_QUESTION and set(out["options"]) == set(MODES)
    assert "suggested" not in json.dumps(out) and "inferred" not in json.dumps(out)
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("argv", [["--apply"], ["--apply", "--x"]])
def test_migrate_apply_without_mapping_refused(tmp_path, dev, capsys, argv):
    r = _mig(tmp_path)
    tool = _tool()
    real = tool.plan
    tool.plan = lambda: real([(r.name, "s", None)], root=r.parent)
    before = _tree(tmp_path)
    assert tool.main(argv) == 2
    assert json.loads(capsys.readouterr().out)["mode"] == "refused"
    assert _tree(tmp_path) == before


@pytest.mark.parametrize("content", ['{"s.a": "guess"}', "[]", "{}", "s.a: 1"])
def test_migrate_bad_mapping_refused(tmp_path, dev, capsys, content):
    r = _mig(tmp_path)
    tool = _tool()
    real = tool.plan
    tool.plan = lambda: real([(r.name, "s", None)], root=r.parent)
    m = tmp_path / "map.yaml"
    m.write_text(content, encoding="utf-8")
    before = _tree(r)
    assert tool.main(["--apply", str(m)]) == 2
    assert _tree(r) == before


def test_migrate_apply_writes_only_mapping(tmp_path, dev, capsys, monkeypatch):
    r = _mig(tmp_path)
    tool = _tool()
    monkeypatch.setattr(Governance, "_eval_unavailable", lambda self, full: None)
    real = tool.plan
    tool.plan = lambda: real([(r.name, "s", None)], root=r.parent)
    real_apply = tool.apply
    tool.apply = lambda rows, mapping: real_apply(rows, mapping, root=r.parent, approvers=("boss",))
    m = tmp_path / "map.yaml"
    m.write_text("s.a: as_of\ns.zzz: last\n", encoding="utf-8")
    assert tool.main(["--apply", str(m)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [x["metric"] for x in out["written"]] == ["s.a"] and out["written"][0]["update"]["ok"]
    assert out["unknown_in_mapping"] == ["s.zzz"]
    assert {x["metric"]: x["skipped"] for x in out["skipped"]} == {"s.b": "not_in_mapping"}
    assert [x["metric"] for x in out["undeclared"]] == ["s.b"]
    assert "snapshot_mode: as_of" in (r / "s/metrics/a.yaml").read_text(encoding="utf-8")
    assert "snapshot_mode" not in (r / "s/metrics/b.yaml").read_text(encoding="utf-8")


# ====================================================================== T57V-2：自動凍結真的生效

def test_clock_test_runs_frozen():
    t = time.perf_counter()
    assert gc.get_freeze_count() > 0
    assert time.perf_counter() - t < 60


def test_plain_test_not_frozen():
    assert gc.get_freeze_count() == 0


# ====================================================================== T57V-1：千分位首組

@pytest.mark.parametrize("expect", ["0,123", "00,123", "000,123", "-0,123", "01,234"])
def test_leading_zero_group_red(expect):
    gold = 1234 if expect.startswith("01") else (-123 if expect.startswith("-") else 123)
    assert expect_problem(expect, [(gold,)]) is not None


@pytest.mark.parametrize("expect,gold", [("1,234", 1234), ("100,000", 100000), ("-9,999.5", -9999.5)])
def test_normal_thousands_still_green(expect, gold):
    assert expect_problem(expect, [(gold,)]) is None


def test_store_untouched_by_suggestion(tmp_path, dev):
    """拿建議不連線、不寫檔。"""
    s = _sqlite(tmp_path, INF)
    before = _tree(tmp_path / "sem")
    snapshot_suggestion(Store(tmp_path / "sem"), "s.inforce")
    assert _tree(tmp_path / "sem") == before and s

"""T-081-7A：驗收題的 `compute` 欄位（作答呼叫）與 evaluate 比對 gold（規格 docs/specs/T-081-7-evaluate-gold-compare.md）。

用 test_compute 的圖書館小語意（SQLite）與 test_t022 的訂單小語意（price 機密）。所有寫入都在 tmp_path。
GC-S1 指標口徑錯（少一部分明細）→ 該題紅，原因含 compute 與 gold 兩個值
GC-S2 同上但題目沒寫 compute → 綠（相容）
GC-S6 compute.metric 不在 uses → gold_ok=false，指出題號
GC-S7 restricted=True／False 的請求脈絡下 evaluate 結果相同，不受細粒度限制
GC-S8 多列題列序與 gold 不同 → 相符
GC-S9 沒有 compute 的題目檔：分數不變（compute_checked＝0/N）
另含錯誤情況表：欄數不符、limit／drafts、compute 錯誤、草稿只列一次、逾時、遮罩、截斷。
"""
import copy

import pytest

from semantic_mcp import Store, auth
from semantic_mcp import compute as compute_mod
from semantic_mcp.compute import Computer
from semantic_mcp.evaluation import check_questions, compute_mismatch
from semantic_mcp.governance import Governance
from semantic_mcp.sources import QueryTimeout
from test_compute import lib  # noqa: F401  fixture
from test_governance import QUESTIONS
from test_governance import gov as core_gov
from test_governance import setup as core_setup
from test_store import write
from test_t022 import _store as orders_store

TODAY = "2026-12-01"
OCT = "SELECT SUM(fee) FROM loans WHERE ok = 'Y' AND out_on >= '2026-10-01' AND out_on < '2026-11-01'"
OCT_NAIVE = "SELECT SUM(fee) FROM loans WHERE out_on < '2026-11-01'"
BY_MONTH = ("SELECT substr(replace(out_on, '-', ''), 1, 6) AS m, SUM(fee) FROM loans WHERE ok = 'Y' "
            "AND out_on >= '2026-10-01' AND out_on < '2026-12-01' GROUP BY m ORDER BY m {order}")
BY_MONTH_NAIVE = ("SELECT substr(replace(out_on, '-', ''), 1, 6) AS m, SUM(fee) FROM loans "
                  "WHERE out_on >= '2026-10-01' AND out_on < '2026-12-01' GROUP BY m")
OCT_NOV = {"from": "2026-10-01", "to": "2026-11-30"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_TODAY", TODAY)


@pytest.fixture
def lib_root(lib, tmp_path):  # noqa: F811
    """圖書館語意＋口徑錯的指標 fees_short（漏掉會員 M3 的借閱，模擬 jcic_f4 漏 2645）。"""
    r = tmp_path / "sem"
    write(r, "lib/metrics/fees_short.yaml", {
        "name": "借閱費（漏 M3）", "source": "db", "time_field": "loan_date", "uses": ["loans"],
        "sql": "SELECT l.out_on AS doc_date, l.member AS member_id, l.fee AS value FROM loans l "
               "WHERE l.ok = 'Y' AND l.member <> 'M3'",
        "definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], "status": "approved"})
    assert Store(r).errors() == []
    return r


def _q(qid, uses, gold=OCT, naive=OCT_NAIVE, **extra):
    return {"id": qid, "uses": uses, "question": f"{qid}？", "gold": gold, "naive": naive, **extra}


def _lib_eval(root, *questions) -> dict:
    f = root.parent / "eval" / "q.yaml"
    write(root.parent, "eval/q.yaml", {"context": "t", "source": "db", "questions": list(questions)})
    return Governance(root, "lib", user="alice", eval_file=f).evaluate()


def _failing(ev: dict) -> dict:
    return {f["id"]: f["reasons"] for f in ev["failing"]}


# ---------------------------------------------------------------- GC-S1、S2、GC-I1

def test_s1_wrong_metric_turns_red_with_both_values(lib_root):
    ev = _lib_eval(lib_root, _q("F1", ["fees_short"], compute={"metric": "fees_short", "period": "202610"}))
    assert ev["score"] == "0/1" and ev["compute_checked"] == "1/1", ev
    (msg,) = _failing(ev)["F1"]
    assert msg.startswith("指標結果與 gold 不符：compute 50、gold 80"), msg
    assert "容差 0.5%" in msg


def test_s2_same_metric_without_compute_stays_green(lib_root):
    ev = _lib_eval(lib_root, _q("F1", ["fees_short"]))
    assert ev["score"] == "1/1" and ev["compute_checked"] == "0/1" and ev["gold_ok"], ev


def test_correct_metric_with_compute_is_green(lib_root):
    ev = _lib_eval(lib_root, _q("F1", ["fees"], compute={"metric": "fees", "period": "202610"}))
    assert ev["score"] == "1/1" and ev["gold_ok"] and ev["compute_checked"] == "1/1", ev


def test_within_tolerance_matches():
    assert compute_mismatch([(100.0,)], [(100.4,)]) is None
    msg = compute_mismatch([(0.4170,)], [(0.4127,)])
    assert msg == "指標結果與 gold 不符：compute 0.4127、gold 0.417（差 1.03%，容差 0.5%）", msg


# ---------------------------------------------------------------- GC-S8 多列、維度值以字串比

def test_s8_multi_rows_order_ignored(lib_root):
    ev = _lib_eval(lib_root, _q("F2", ["fees"], gold=BY_MONTH.format(order="DESC"), naive=BY_MONTH_NAIVE,
                                compute={"metric": "fees", "period": OCT_NOV, "group_by": ["month"]}))
    assert ev["score"] == "1/1" and ev["gold_ok"], ev


def test_dimension_compared_as_string(lib_root):
    gold = "SELECT CAST(substr(out_on, 1, 4) AS INTEGER) AS y, SUM(fee) FROM loans WHERE ok = 'Y' GROUP BY y"
    naive = "SELECT CAST(substr(out_on, 1, 4) AS INTEGER) AS y, SUM(fee) FROM loans GROUP BY y"
    ev = _lib_eval(lib_root, _q("F3", ["fees"], gold=gold, naive=naive,
                                compute={"metric": "fees", "group_by": ["year"]}))
    assert ev["score"] == "1/1", ev
    assert compute_mismatch([(2026, 118)], [("2026", 118.0)]) is None
    assert compute_mismatch([(2026.0, 118)], [("2026", 118.0)]) is None


def test_multi_row_mismatch_lists_rows(lib_root):
    ev = _lib_eval(lib_root, _q("F2", ["fees_short"], gold=BY_MONTH.format(order="ASC"), naive=BY_MONTH_NAIVE,
                                compute={"metric": "fees_short", "period": OCT_NOV, "group_by": ["month"]}))
    (msg,) = _failing(ev)["F2"]
    assert msg.startswith("指標結果與 gold 不符：compute ") and "202610" in msg and "80" in msg and "50" in msg, msg


# ---------------------------------------------------------------- GC-S6、題目驗證

def test_s6_metric_not_in_uses(lib_root):
    ev = _lib_eval(lib_root, _q("F1", ["fees"], compute={"metric": "fees_short", "period": "202610"}))
    assert ev["gold_ok"] is False, ev
    assert any(p.startswith("F1") and "uses" in p for p in ev["gold_problems"]), ev
    assert "F1" in _failing(ev)


def test_ratio_to_must_be_in_uses(lib_root):
    ev = _lib_eval(lib_root, _q("F1", ["fees"], compute={"metric": "fees", "period": "202610",
                                                          "ratio_to": "loan_count"}))
    assert ev["gold_ok"] is False and any(p.startswith("F1") and "loan_count" in p for p in ev["gold_problems"]), ev


def test_gold_width_must_match(lib_root):
    ev = _lib_eval(lib_root, _q("F1", ["fees"], compute={"metric": "fees", "period": OCT_NOV, "group_by": ["month"]}))
    assert ev["gold_ok"] is False, ev
    assert any(p.startswith("F1") and "gold 有 1 欄，compute 結果有 2 欄" in p for p in ev["gold_problems"]), ev
    assert "F1" in _failing(ev)


@pytest.mark.parametrize("key", ["limit", "drafts"])
def test_limit_and_drafts_not_allowed(lib_root, key):
    ev = _lib_eval(lib_root, _q("F1", ["fees"], compute={"metric": "fees", "period": "202610", key: 5}))
    assert ev["gold_ok"] is False and any(p.startswith("F1") and key in p for p in ev["gold_problems"]), ev


def test_check_cli_path_reports_compute_problems(lib_root):
    f = lib_root.parent / "eval" / "q.yaml"
    write(lib_root.parent, "eval/q.yaml", {"source": "db", "questions": [
        _q("F1", ["fees"], compute={"metric": "fees_short"})]})
    problems, n = check_questions(Store(lib_root), f, "lib")
    assert n == 1 and [p.where for p in problems] == ["F1"]


# ---------------------------------------------------------------- 錯誤情況

def test_compute_error_is_reason(lib_root):
    ev = _lib_eval(lib_root, _q("F1", ["fees"], compute={"metric": "fees", "period": "not-a-period"}),
                   _q("F2", ["fees"], compute={"metric": "fees", "period": "202610"}))
    fail = _failing(ev)
    assert list(fail) == ["F1"] and fail["F1"][0].startswith("compute 錯誤："), ev


def test_draft_metric_reason_listed_once(lib_root):
    ev = _lib_eval(lib_root, _q("F1", ["draft_metric"], compute={"metric": "draft_metric"}))
    (msg,) = _failing(ev)["F1"]
    assert "draft" in msg and "compute" not in msg, msg


def test_timeout_is_red_and_batch_continues(lib_root, monkeypatch):
    def boom(*a, **kw):
        raise QueryTimeout("查詢超過時限 1 ms 被中斷（SEMANTIC_STATEMENT_TIMEOUT_MS）")
    monkeypatch.setattr(compute_mod, "run", boom)
    ev = _lib_eval(lib_root, _q("F1", ["fees"], compute={"metric": "fees", "period": "202610"}),
                   _q("F2", ["fees"]))
    fail = _failing(ev)
    assert list(fail) == ["F1"] and fail["F1"][0].startswith("compute 逾時"), ev
    assert ev["score"] == "1/2"


def test_masked_result_is_red(lib_root):
    gold = ("SELECT m.phone, SUM(l.fee) FROM loans l JOIN members m ON m.no = l.member WHERE l.ok = 'Y' "
            "GROUP BY m.phone")
    naive = "SELECT m.phone, SUM(l.fee) FROM loans l JOIN members m ON m.no = l.member GROUP BY m.phone"
    ev = _lib_eval(lib_root, _q("F1", ["fees"], gold=gold, naive=naive,
                                compute={"metric": "fees", "group_by": ["member_phone"]}))
    assert _failing(ev)["F1"] == ["compute 結果被遮罩，無法比對"], ev


def test_truncated_result_is_red(lib_root, monkeypatch):
    monkeypatch.setattr(compute_mod, "MAX_ROWS", 1)
    ev = _lib_eval(lib_root, _q("F2", ["fees"], gold=BY_MONTH.format(order="DESC"), naive=BY_MONTH_NAIVE,
                                compute={"metric": "fees", "period": OCT_NOV, "group_by": ["month"]}))
    (msg,) = _failing(ev)["F2"]
    assert "結果超過上限" in msg and "縮小題目" in msg, msg


# ---------------------------------------------------------------- GC-S7 不受呼叫者身分影響

def test_s7_same_result_regardless_of_restriction(tmp_path):
    root = orders_store(tmp_path)
    f = tmp_path / "eval" / "q.yaml"
    write(tmp_path, "eval/q.yaml", {"source": "db", "questions": [{
        "id": "O1", "uses": ["amount"], "question": "各單金額？",
        "gold": "SELECT ono, SUM(qty * price) FROM ln GROUP BY ono",
        "naive": "SELECT ono, SUM(price) FROM ln GROUP BY ono",
        "compute": {"metric": "amount", "group_by": ["ono"]}}]})
    g = Governance(root, "s", user="alice", eval_file=f)
    tok = auth._FINE_RESTRICTED.set(True)
    try:
        assert auth.fine_grain_restricted()
        denied = Computer(Store(root), "s", TODAY).compute("amount", group_by=["ono"])
        assert denied.get("fine_grained"), denied          # 這個脈絡下一般 compute 會被細粒度限制擋
        restricted = g.evaluate()
    finally:
        auth._FINE_RESTRICTED.reset(tok)
    free = g.evaluate()
    assert restricted == free and free["score"] == "1/1" and free["compute_checked"] == "1/1", free


# ---------------------------------------------------------------- GC-S9 沒寫 compute 的題目檔不變

def test_s9_questions_without_compute_unchanged(tmp_path):
    root = core_setup(tmp_path)
    ev = core_gov(root).evaluate()
    assert ev["score"] == "2/2" and ev["gold_ok"] and ev["compute_checked"] == "0/2" and ev["failing"] == [], ev
    qs = copy.deepcopy(QUESTIONS)
    assert all("compute" not in q for q in qs["questions"])

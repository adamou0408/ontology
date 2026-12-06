"""T-044：evaluate 核對題目的 expect；鑑別力不足的訊息不把「容差內」說成「相同」。所有寫入都在 tmp_path。
1. 有 expect 時比對 gold 結果（數值容差同 same：相對 0.5%），不符則該題紅（failing）且 gold_ok=False
2. expect 多值（「a / b」）依欄、列攤平比對；多列結果不計順序
3. gold 與 naive 落在容差內：訊息寫出差距與容差；完全相同照舊說「結果相同」
4. 缺 naive 只回報「缺 naive」，不再多一條 SQL 錯誤
"""
import copy

import pytest

from semantic_mcp import Store
from semantic_mcp.evaluation import check_questions, expect_problem, no_discrimination
from test_governance import QUESTIONS, gov, setup
from test_store import write


@pytest.fixture
def root(tmp_path):
    r = setup(tmp_path)
    assert Store(r).errors() == []
    return r


def _questions(tmp_path, **per_id):
    qs = copy.deepcopy(QUESTIONS)
    for q in qs["questions"]:
        q.update(per_id.get(q["id"], {}))
    write(tmp_path, "eval/questions.yaml", qs)


# ---------------------------------------------------------------- 1. expect

def test_matching_expect_stays_green(root, tmp_path):
    _questions(tmp_path, T01={"expect": "130"}, T02={"expect": 1})
    ev = gov(root).evaluate()
    assert ev["gold_ok"] and ev["score"] == "2/2", ev


def test_wrong_expect_turns_question_red(root, tmp_path):
    _questions(tmp_path, T01={"expect": "1"})                # 重現：E01 的 expect 改成 '1'
    ev = gov(root).evaluate()
    assert ev["gold_ok"] is False and ev["score"] == "1/2", ev
    assert any(p.startswith("T01") and "expect" in p and "130" in p for p in ev["gold_problems"]), ev
    (f,) = ev["failing"]
    assert f["id"] == "T01" and any("expect" in r for r in f["reasons"])


def test_expect_uses_same_tolerance(root, tmp_path):
    _questions(tmp_path, T01={"expect": "130.5"})            # 0.38% 內
    assert gov(root).evaluate()["score"] == "2/2"
    _questions(tmp_path, T01={"expect": "131"})              # 0.76%
    assert gov(root).evaluate()["score"] == "1/2"


def test_check_cli_path_reports_expect(root, tmp_path):
    _questions(tmp_path, T02={"expect": "2"})
    problems, n = check_questions(Store(root), tmp_path / "eval" / "questions.yaml", "core")
    assert n == 2 and [p.where for p in problems] == ["T02"]


# ---------------------------------------------------------------- 2. 多值

def test_expect_multi_values():
    assert expect_problem("52 / -73225.25", [(52, -73225.25)]) is None
    assert expect_problem("81931.00", [(81931.0,)]) is None
    assert expect_problem("1 / 2", [(2,), (1,)]) is None              # 多列不計順序
    assert expect_problem("1 / 2", [(2, 1)]) is not None              # 同一列依欄位順序
    assert expect_problem("1 / 2", [(1,)]) is not None                # 個數不同
    assert expect_problem(["APAC", 3], [("APAC", 3)]) is None
    assert expect_problem("x", [("y",)]) is not None


# ---------------------------------------------------------------- 3. 鑑別力訊息

def test_within_tolerance_message_shows_gap():
    msg = no_discrimination([(150508735,)], [(150864680,)])
    assert "0.24%" in msg and "0.5%" in msg and "鑑別力不足" in msg and "結果相同" not in msg
    assert "150508735" in msg and "150864680" in msg
    assert no_discrimination([(5,)], [(5,)]) == "gold 與 naive 結果相同，題目沒有鑑別力"


def test_within_tolerance_in_evaluate(root, tmp_path):
    _questions(tmp_path, T01={"naive": "SELECT SUM(amt) * 1.002 FROM orders WHERE ok = 'Y'"})
    ev = gov(root).evaluate()
    (p,) = ev["gold_problems"]
    assert p.startswith("T01") and "差距 0.20% 小於容差 0.5%" in p, p


# ---------------------------------------------------------------- 4. 缺 naive

def test_missing_naive_reported_once(root, tmp_path):
    qs = copy.deepcopy(QUESTIONS)
    del qs["questions"][0]["naive"]
    write(tmp_path, "eval/questions.yaml", qs)
    ev = gov(root).evaluate()
    assert [p for p in ev["gold_problems"] if p.startswith("T01")] == ["T01: 缺 naive"], ev

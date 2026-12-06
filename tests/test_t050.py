"""T-050：T-044 驗收問題修正（eval/runs/2026-12-06-t044-t046-verify.md T44V-1～4）。
1. 多列 expect 依 gold 欄數切成列，以列為單位不計列序比對；列內配對（哪個區域配哪個數）不能拆開（T44V-1）
2. gold 值是文字時用字串比（'007' ≠ 7）；gold 是數字才把 expect 轉數字（T44V-2）
3. 鑑別力差距先依 match() 的規則配對列與值再算；不再出現「差距 50% 小於容差」（T44V-3）
"""
import pytest

from semantic_mcp.evaluation import expect_problem, match, no_discrimination

GOLD2 = [("A", 1), ("B", 2)]


# ---------------------------------------------------------------- 1. 多列以列為單位

@pytest.mark.parametrize("expect,ok", [
    ("A / 1 / B / 2", True),
    ("B / 2 / A / 1", True),            # 列序不同
    (["B", 2, "A", 1], True),           # YAML 清單
    ("A / 2 / B / 1", False),           # 配錯列
    ("1 / 2 / A / B", False),           # 欄優先
    ("1 / A / 2 / B", False),           # 列內欄序不同（與單列一樣依欄位順序）
    ("A / 1 / A / 1", False),           # 同一列不能用兩次
    ("A / 1 / B", False),               # 個數不同（切不整齊）
])
def test_multi_row_by_rows(expect, ok):
    assert (expect_problem(expect, GOLD2) is None) is ok


def test_multi_row_tolerance_and_single_column():
    assert expect_problem("B / 200.5 / A / 100", [("A", 100), ("B", 200)]) is None
    assert expect_problem("B / 210 / A / 100", [("A", 100), ("B", 200)]) is not None
    assert expect_problem("3 / 1 / 2", [(1,), (2,), (3,)]) is None
    assert expect_problem("1 / 2", [(2, 1)]) is not None            # 單列仍依欄位順序


# ---------------------------------------------------------------- 2. 文字用字串比

@pytest.mark.parametrize("expect,gold,ok", [
    ("7", [("007",)], False), (7, [("007",)], False), ("007", [("007",)], True), (" 007 ", [("007",)], True),
    ("1", [("01",)], False), ("1000", [("1,000",)], False), ("1,000", [("1,000",)], True),
    ("81,931", [(81931.0,)], True), ("7", [(7,)], True), (7, [("7",)], True),
    ("2026-01-01", [("2026-01-01",)], True),
])
def test_text_gold_compared_as_text(expect, gold, ok):
    assert (expect_problem(expect, gold) is None) is ok


def test_text_message_keeps_values():
    msg = expect_problem("7", [("007",)])
    assert "gold 結果 007 " in msg and "expect 7 " in msg


# ---------------------------------------------------------------- 3. 鑑別力差距依配對

@pytest.mark.parametrize("gold,naive,want", [
    ([(1, 2)], [(2, 1)], "結果相同"),
    ([(100,), (200,)], [(200,), (100,)], "結果相同"),
    ([(100,), (200,)], [(200.5,), (100,)], "差距 0.25% 小於容差 0.5%"),
    ([("A", 100), ("B", 200)], [("B", 200.5), ("A", 100)], "差距 0.25% 小於容差 0.5%"),
    ([(0.0,)], [(0.0000004,)], "差距在絕對誤差 1e-6 內"),
    ([(1000,)], [(1002.4,)], "鑑別力不足（gold 1000、naive 1002.4）"),
])
def test_gap_paired_like_match(gold, naive, want):
    assert match(gold, naive)
    msg = no_discrimination(gold, naive)
    assert want in msg, msg
    assert "差距 50" not in msg and "差距 100" not in msg

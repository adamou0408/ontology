"""T-057：T50V-1（千分位）、T50V-2（多列最大配對）、T54V-1（frozen_heap 搬到 conftest 並自動套用）。"""
import gc

import pytest

from semantic_mcp.evaluation import expect_problem


def _red(expect, gold):
    return expect_problem(expect, gold) is not None


@pytest.mark.parametrize("expect", ["1,234", "1,234.0", "1234", "+1,234", "1,234 "])
def test_proper_thousands_green(expect):
    assert not _red(expect, [(1234,)])


@pytest.mark.parametrize("expect", ["12,34", "1,2,3,4", "1_234", "123,4", "1,23", "1234,567", ",234", "1,234,"])
def test_bad_thousands_red(expect):
    assert _red(expect, [(1234,)])


def test_decimal_comma_not_accepted():
    assert _red("12,5", [(125,)])
    assert _red("12,5", [(12.5,)])


def test_millions_with_fraction():
    assert not _red("1,234,567.8", [(1234567.8,)])
    assert not _red("-1,234", [(-1234,)])


def test_underscore_and_fullwidth_red():
    assert _red("1_234", [(1234,)])
    assert _red("１２３４", [(1234,)])


def test_multirow_max_matching():
    # 貪婪會把 100.3 配給 100，剩 100 對 100.6 配不上
    assert not _red("100.3 / 100", [(100,), (100.6,)])
    assert not _red("100 / 100.3", [(100,), (100.6,)])
    assert not _red("1.001 / 1.002 / 1.003", [(1.003,), (1.002,), (1.001,)])


def test_multirow_still_red_when_no_matching():
    assert _red("100.3 / 100.3", [(100,), (105,)])     # 兩列不能共用同一列 gold
    assert _red("100.3 / 105", [(100,), (100.6,)])
    assert _red("北 / 120 / 北 / 120", [("北", 120), ("南", 80)])
    assert not _red("南 / 80 / 北 / 120", [("北", 120), ("南", 80)])


def test_frozen_heap_is_in_conftest():
    import conftest
    assert hasattr(conftest, "frozen_heap")


def test_frozen_heap_applied_to_timing_tests(request):
    """用到時鐘的測試（含 *_verify.py、經 helper 的）都有自動凍結旗標；沒用時鐘的沒有（T57V-2：改用 stash＋autouse）。"""
    import conftest
    items = {i.nodeid.split("::")[1].split("[")[0]: i for i in request.session.items}
    picked = [i for i in request.session.items
              if i.nodeid.split("::")[1].split("[")[0] in ("test_redact_pii_long_string_fast", "test_length_limit_fast",
                                                            "test_100k_four_readings_under_one_second")]
    if not picked:
        pytest.skip("這次沒有收集計時測試（只跑單檔）")
    for i in picked:
        assert "frozen_heap" in i.fixturenames or i.stash.get(conftest._AUTO, False)
    assert not items["test_proper_thousands_green"].stash.get(conftest._AUTO, False)


def test_timing_test_actually_frozen():
    """原始碼提到 perf_counter 的測試，執行中真的在凍結狀態（不只看 marker／旗標，T57V-2）。"""
    import time
    t = time.perf_counter()
    assert gc.get_freeze_count() > 0
    assert time.perf_counter() - t < 60


def test_not_timing_not_frozen():
    assert gc.get_freeze_count() == 0


def test_frozen_heap_unfreezes_on_failure():
    import conftest
    gen = conftest.frozen_heap.__wrapped__()
    next(gen)
    assert gc.get_freeze_count() > 0
    with pytest.raises(AssertionError):
        gen.throw(AssertionError("x"))
    assert gc.get_freeze_count() == 0

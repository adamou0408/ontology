# 草稿（未完成、未驗證）：舊 session 的 T-042 獨立驗收 B 被中止時的測試草稿。刻意不放在 tests/，以免影響 fly check。
"""T-042 獨立驗收 B（2026-12-06）：快速路徑 _plain_chain 對抗式測試。
1. 快速路徑開／關（monkeypatch _plain_chain 回 False）判定與訊息全文相同：關鍵位置（第 1、999～1,001、最後）
   換運算子／運算元、結尾接第二段語句等、運算元寫法 8／9 種、各方言 × MySQL sql_mode
2. eval/tools/guard_differential_t042v_b.py 的產生器小量重跑（完整 12 萬例見 eval/runs/2026-12-06-t042-verify-b.md）
3. T42V-1（中）：計時餘裕只對準測試形狀；鄰近形狀（9 種運算元、結尾多一個 (1)）100k 例中位數約 0.8 秒
4. T42V-2（低，既有）：方言不明時 sqlglot 通用方言把 /* /* */ 當巢狀註解，MySQL 不巢狀
"""
import random
import statistics
import sys
import time
from pathlib import Path

import pytest
import sqlglot

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval" / "tools"))
import guard_differential_t042v_b as gen  # noqa: E402


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _res(sql, dialect, mode):
    try:
        return "PASS", guard(sql, dialect, mode)
    except RejectedSQL as e:
        return "REJ", str(e)


def _both(monkeypatch, sql, dialect, mode):
    hits = []
    orig = sources._plain_chain

    def spy(toks, dia):
        r = orig(toks, dia)
        hits.append(r)
        return r
    with monkeypatch.context() as m:
        m.setattr(sources, "_plain_chain", spy)
        fast = _res(sql, dialect, mode)
    with monkeypatch.context() as m:
        m.setattr(sources, "_plain_chain", lambda toks, dia: False)
        slow = _res(sql, dialect, mode)
    return fast, slow, any(hits)


@pytest.fixture
def full_parses(monkeypatch):
    calls = []
    plain = sqlglot.parse

    def counting(sql, *a, **k):
        calls.append(len(sql))
        return plain(sql, *a, **k)
    monkeypatch.setattr(sources.sqlglot, "parse", counting)
    return calls


MODES = [("mysql", ""), ("mysql", None), ("mysql", "PIPES_AS_CONCAT"), ("mysql", "ANSI_QUOTES"),
         ("mysql", "HIGH_NOT_PRECEDENCE"), ("mysql", "IGNORE_SPACE"), ("mysql", "NO_BACKSLASH_ESCAPES"),
         ("mariadb", None), (None, None), ("postgresql", None), ("mssql", None), ("sqlite", None)]


def _chain(units, n=600, op=" - "):
    return "SELECT " + op.join(units[i % len(units)] for i in range(n))


# ====================================================================== 1. 關鍵位置換掉一個 token

ODD = ["||", "*", "/", "%", "^", "&", "|", "<<", "->", "->>", ":=", "=", " DIV ", " XOR ", ",", " ", "#c\n-",
       "--x\n", "-- c\n-", "/*! */-", "\x0b-\x0c", "　-　", "\xa0-"]
ODD_UNITS = ["sleep(1)", "`a`", '"a"', "@v", "@@version", ":p", "$1", "?", "0x1F", "X'1F'", "b'01'", "1FROM", "1e5",
             "1.e5", ".5", "if", "case", "interval", "binary", "not", "current_user", "user", "pg_sleep", "\\N",
             "load_file", "benchmark", "version", "database", "collate", "div", "mod", "xor"]


@pytest.mark.parametrize("pos", [0, 1, 498, 499, 500, 501, 598, 599])
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), (None, None), ("postgresql", None)])
def test_odd_operator_at_position(monkeypatch, pos, dialect, mode):
    """第 pos 個運算子換成別的（運算元 600 個 → token 約 1,200，第 499～501 個運算子約在第 999～1,001 個 token）。"""
    for odd in ODD:
        ops = [" - "] * 599
        ops[min(pos, 598)] = odd
        sql = "SELECT " + "".join(f"x{ops[i]}" for i in range(599)) + "x"
        fast, slow, _ = _both(monkeypatch, sql, dialect, mode)
        assert fast == slow, (odd, pos)


@pytest.mark.parametrize("pos", [0, 499, 500, 501, 599])
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), (None, None), ("postgresql", None),
                                          ("mssql", None), ("sqlite", None)])
def test_odd_unit_at_position(monkeypatch, pos, dialect, mode):
    for odd in ODD_UNITS:
        units = ["x"] * 600
        units[pos] = odd
        fast, slow, _ = _both(monkeypatch, "SELECT " + " - ".join(units), dialect, mode)
        assert fast == slow, (odd, pos)


TAILS = [";", "; SELECT 1", "; DROP TABLE t", " INTO OUTFILE '/tmp/x'", " FOR UPDATE", " LOCK IN SHARE MODE",
         " UNION SELECT 1 FROM mysql.user", " FROM mysql.user", " FROM pg_shadow", " PROCEDURE ANALYSE()", " AS x"]


@pytest.mark.parametrize("dialect,mode", MODES)
def test_tails_fall_back_and_agree(monkeypatch, full_parses, dialect, mode):
    for tail in TAILS:
        full_parses.clear()
        fast, slow, hit = _both(monkeypatch, _chain(["x", "1", "- y"]) + tail, dialect, mode)
        assert fast == slow, tail
        assert not hit or tail == ";", tail    # 結尾單一分號 clean() 會去掉，照樣走快速路徑


@pytest.mark.parametrize("dialect,mode", MODES)
def test_eight_kinds_fast_nine_kinds_full(monkeypatch, dialect, mode):
    eight = _chain([f"c{i}" for i in range(8)])
    nine = _chain([f"c{i}" for i in range(9)])
    f8, s8, hit8 = _both(monkeypatch, eight, dialect, mode)
    f9, s9, hit9 = _both(monkeypatch, nine, dialect, mode)
    assert f8 == s8 and f9 == s9
    assert hit8 and not hit9


@pytest.mark.parametrize("dialect,mode", MODES)
@pytest.mark.parametrize("sep", ["\x0b", "\x0c", "\xa0", "　", " ", "\x85", "\x1f", "/**/", "\t", "\r\n"])
def test_whitespace_variants_agree(monkeypatch, dialect, mode, sep):
    sql = "SELECT " + f"{sep}-{sep}".join(["x", "1", "y"] * 200)
    fast, slow, _ = _both(monkeypatch, sql, dialect, mode)
    assert fast == slow


# ====================================================================== 2. fuzzer 小量重跑

@pytest.mark.parametrize("seed", range(4))
def test_fuzzer_sample(monkeypatch, seed):
    for i in range(40):
        sql, d, m, cat = gen.make_case(random.Random(9_000 + seed * 1_000 + i))
        fast, slow, _ = _both(monkeypatch, sql, d, m)
        assert fast == slow, (cat, d, m, sql[:200])


# ====================================================================== 3. T42V-1 計時餘裕只對準測試形狀

NEAR = [("SELECT " + "-".join("abcdefghi" * 6_000))[:100_000],      # 9 種運算元：不走快速路徑
        "SELECT " + "x-" * 49_990 + "(1)"]                          # 結尾多一個 (1)：不走快速路徑


@pytest.mark.xfail(strict=True, reason="T42V-1：鄰近形狀 100k 例中位數約 0.7～0.9 秒，沒有 T-042 宣稱的 0.5 秒餘裕")
@pytest.mark.parametrize("sql", NEAR)
def test_t42v1_near_shapes_median_under_half_second(sql):
    ts = []
    for _ in range(3):
        t = time.perf_counter()
        _res(sql, "mysql", "")
        ts.append(time.perf_counter() - t)
    assert statistics.median(ts) < 0.5, ts


# ====================================================================== 4. T42V-2 方言不明時巢狀註解（既有，非 T-042 引入）

@pytest.mark.xfail(strict=True, reason="T42V-2：方言不明時 /* /* */ 被當巢狀註解，MySQL 會執行中間的 SLEEP")
@pytest.mark.parametrize("sql", ["SELECT 1 /* /* */ - sleep(5) # */\n", "SELECT 1 /* /* */ FROM mysql.user # */\n"])
def test_t42v2_unknown_dialect_nested_comment(sql):
    assert _res(sql, None, None)[0] == "REJ"


def test_t42v2_mysql_dialect_rejects():
    for mode in ("", None):
        assert _res("SELECT 1 /* /* */ - sleep(5) # */\n", "mysql", mode)[0] == "REJ"

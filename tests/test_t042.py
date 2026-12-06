"""T-042：guard 計時餘裕（不碰 GC）。
「SELECT 運算元 ± 運算元 ± …」的長串（MySQL 把 SELECT 1 --x\\n×25000 讀成 1 - -x - -x …）在 token 上認出來，
每種運算元用真的解析器解析一小段確認形狀，不建整棵語法樹。
1. 這類輸入不走整段解析（確定性的檢查，不靠計時）
2. 判定與訊息：快速路徑開／關結果完全相同（隨機長串＋刻意的特殊字）
3. 認不出來的長串照原本整段解析
4. 計時：t036 sql0 等 100k 例中位數 ≤ 0.5 秒
"""
import gc
import random
import statistics
import time

import pytest
import sqlglot

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _res(sql, dialect, mode):
    try:
        return "PASS", guard(sql, dialect, mode)
    except RejectedSQL as e:
        return "REJ", str(e)


def _both(monkeypatch, sql, dialect, mode):
    fast = _res(sql, dialect, mode)
    with monkeypatch.context() as m:
        m.setattr(sources, "_plain_chain", lambda toks, dia: False)
        slow = _res(sql, dialect, mode)
    return fast, slow


@pytest.fixture
def full_parses(monkeypatch):
    """記下 guard 整段解析（sqlglot.parse）的次數。"""
    calls = []
    plain = sqlglot.parse

    def counting(sql, *a, **k):
        calls.append(len(sql))
        return plain(sql, *a, **k)
    monkeypatch.setattr(sources.sqlglot, "parse", counting)
    return calls


SQL0 = ("SELECT 1 " + "--x\n" * 25_000)[:100_000]
MODES = [("mysql", ""), ("mysql", None), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"), ("mariadb", "")]


# ====================================================================== 1. 不建整棵語法樹

@pytest.mark.parametrize("dialect,mode", MODES)
def test_dash_chain_skips_full_parse(full_parses, dialect, mode):
    # T-082（D-154）：MySQL 讀成 1 - -x - -x … 的欄位長串超過巢狀上限，改成拒絕；仍不建整棵語法樹
    verdict, msg = _res(SQL0, dialect, mode)
    assert verdict == "REJ" and "運算式過長" in msg
    assert full_parses == []


@pytest.mark.parametrize("sql", ["SELECT " + "x-" * 49_996 + "x", "SELECT " + "1+" * 49_996 + "1",
                                 "SELECT - -a" + " - - +b" * 12_000, "SELECT 1" + " + x - 2" * 12_000])
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), (None, None), ("postgresql", None),
                                          ("mssql", None), ("sqlite", None)])
def test_long_chains_same_as_full_parse(monkeypatch, full_parses, sql, dialect, mode):
    fast, slow = _both(monkeypatch, sql[:100_000], dialect, mode)
    assert fast == slow
    # T-082（D-154）：MySQL 系方言（含方言不明）下有欄位的長串超過巢狀上限，拒絕；純整數串與其他方言照常放行
    mysqlish = dialect in ("mysql", None)
    has_column = any(c.isalpha() for c in sql[len("SELECT"):])
    assert fast[0] == ("REJ" if mysqlish and has_column else "PASS")


# ====================================================================== 2. 判定與訊息不變

# 解析器可能依文字特別處理的字：快速路徑必須在小段解析時發現形狀不對而退回整段解析，或結果和整段解析一樣
WORDS = ["x", "a", "sleep", "sys", "mysql", "next", "if", "case", "interval", "date", "time", "binary", "current_date",
         "current_user", "user", "straight_join", "high_priority", "sql_calc_found_rows", "distinct", "all", "at",
         "zone", "collate", "div", "mod", "xor", "is", "not", "null", "true", "unknown", "default", "values", "key",
         "row", "array", "map", "struct", "prior", "level", "rownum", "top", "into", "outfile", "from", "e", "N",
         "_utf8mb4", "localtime", "utc_date", "uuid", "pi", "escape", "exists", "union", "limit", "訂單", "ınfo",
         "1", "1.5", "1e5", ".5", "0x1F", "007", "1.", "`a`", '"a"', "[a]", "'s'", "@v", "?", ":p", "$1"]
JOINERS = [" - ", " + ", " -", "- ", "+", "-", " - - ", " + - ", " --x\n", " -- c\n", " /* c */ - ", " - - - - - ",
           " * ", ", ", " ", "(", ")", ";"]


def _chain(rng: random.Random) -> str:
    words = rng.sample(WORDS, rng.randint(1, 6))
    joins = [" - ", " + ", " --x\n"] + rng.sample(JOINERS, rng.randint(0, 2))
    n = rng.choice([400, 600, 1_200, 3_000])
    parts = ["SELECT ", rng.choice(words)]
    for _ in range(n):
        parts += [rng.choice(joins), rng.choice(words)]
    if rng.random() < 0.2:
        parts.append(rng.choice([" FROM t", " FROM mysql.user", " -", " sleep(1)", ";", " x"]))
    return "".join(parts)[:100_000]


ALL_MODES = MODES + [(None, None), ("postgresql", None), ("mssql", None), ("sqlite", None), ("mysql", "ORACLE")]


@pytest.mark.parametrize("seed", range(12))
def test_random_chains_same_as_full_parse(monkeypatch, seed):
    rng = random.Random(4200 + seed)
    for _ in range(12):
        sql = _chain(rng)
        d, m = rng.choice(ALL_MODES)
        fast, slow = _both(monkeypatch, sql, d, m)
        assert fast == slow, (sql[:200], d, m)


@pytest.mark.parametrize("word", WORDS)
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), (None, None), ("postgresql", None), ("mssql", None)])
def test_each_word_same_as_full_parse(monkeypatch, word, dialect, mode):
    for sql in ("SELECT " + " - ".join([word] * 1_500), "SELECT 1" + f" - -{word}" * 1_500,
                f"SELECT {word}" + " + 1" * 1_500):
        fast, slow = _both(monkeypatch, sql, dialect, mode)
        assert fast == slow, (word, dialect, mode)


# ====================================================================== 3. 認不出來就照原本整段解析

@pytest.mark.parametrize("sql", [
    "SELECT 1 " + "--x\n" * 24_000 + " FROM mysql.user",       # 長串後接系統表：要整段解析才拒絕
    "SELECT 1 " + "--x\n" * 24_000 + " sleep(1)",
    "SELECT 1 " + "--x\n" * 24_000 + "-",                      # 結尾是運算子：解析錯誤
    "SELECT " + "- " * 6 + "x" + " - x" * 3_000,               # 正負號太多
    "SELECT " + " - ".join(f"c{i}" for i in range(3_000)),     # 運算元種類太多
    "SELECT 1 " + "- -x " * 3_000 + "AS sleep",
])
def test_unrecognized_falls_back(full_parses, sql):
    _res(sql, "mysql", "")
    assert full_parses, "應該整段解析"


def test_short_chain_parses_as_before(full_parses):
    assert _res("SELECT 1 - -x", "mysql", "")[0] == "PASS"
    assert full_parses


# ====================================================================== 4. 計時（中位數）

from conftest import frozen_heap  # noqa: E402,F401  T-057：搬到 tests/conftest.py


@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None)])
def test_sql0_median_under_half_second(frozen_heap, full_parses, dialect, mode):
    # 主要斷言是走快速路徑（不建整棵語法樹，確定性）；計時門檻不變，只抓數量級的退步（T-054 T47V-3）
    ts = []
    for _ in range(3):
        t = time.thread_time()
        _res(SQL0, dialect, mode)
        ts.append(time.thread_time() - t)
    assert full_parses == []
    assert statistics.median(ts) < 0.5, ts

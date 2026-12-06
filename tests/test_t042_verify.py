"""T-042 獨立驗收：guard 的「SELECT 接長串 +/- 運算元」快速路徑（_plain_chain）。
快速路徑開／關（monkeypatch 成永遠 False＝修前的整段解析）判定與訊息全文必須相同；
這裡涵蓋實作者測試沒有的：sqlglot 全部方言名稱、token 數 999／1000、運算元種類 8／9、正負號 4／5 的邊界、
註解只在部分運算元上（同一個字有無註解算兩種）、Unicode 名稱與數字、尾端附加內容。
T42V-1（xfail strict）：IF 連成的短串整段解析是指數時間（修前就有，快速路徑會退回整段解析所以也一樣）。
"""
import subprocess
import sys
import textwrap

import pytest
import sqlglot
from sqlglot.dialects.dialect import Dialects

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
    """(快速路徑開的結果, 關掉的結果, 快速路徑有沒有放行)。"""
    hits = []
    orig = sources._plain_chain

    def counting(toks, dia):
        r = orig(toks, dia)
        hits.append(r)
        return r
    with monkeypatch.context() as m:
        m.setattr(sources, "_plain_chain", counting)
        fast = _res(sql, dialect, mode)
    with monkeypatch.context() as m:
        m.setattr(sources, "_plain_chain", lambda toks, dia: False)
        slow = _res(sql, dialect, mode)
    return fast, slow, any(hits)


def _ntok(sql, dialect):
    return len(sqlglot.Dialect.get_or_raise(sources.parse_dialect(dialect)).tokenize(sql))


ALL_DIALECTS = [d.value or None for d in Dialects if d.value not in ("dax", "prql")]   # dax／prql 的 SELECT 本來就解析不了
CHAINS = {
    "x": "SELECT " + " - ".join(["x"] * 600),
    "mixed8": "SELECT " + " + ".join(["a", "1", "- b", "1.5", "訂單", "- - c", "+ d", ".5"][i % 8] for i in range(500)),
    "comment_some": "SELECT " + " - ".join("x /* c */" if i % 7 == 0 else "x" for i in range(600)),
    "next": "SELECT " + " - ".join(["NEXT", "x"] * 300),
    "unicode": "SELECT " + " - ".join(["ınfo", "ſys", "Kelvin", "é"] * 150),
}


@pytest.mark.parametrize("name", list(CHAINS))
@pytest.mark.parametrize("dialect", ALL_DIALECTS)
def test_every_sqlglot_dialect_same_as_full_parse(monkeypatch, name, dialect):
    fast, slow, _ = _both(monkeypatch, CHAINS[name], dialect, None)
    assert fast == slow


@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), ("mysql", "ANSI_QUOTES"), ("mariadb", "ORACLE"),
                                          (None, None), ("postgresql", None), ("sqlite", None), ("mssql", None),
                                          ("oracle", None)])
def test_token_count_boundary_999_1000(monkeypatch, dialect, mode):
    """token 數（含 SELECT）999 不走快速路徑、1000 走；兩邊結果都和整段解析相同。"""
    for sql, n_want in (("SELECT - x" + " - x" * 498, 999), ("SELECT x" + " - x" * 499, 1000),
                        ("SELECT x" + " - x" * 498, 998), ("SELECT - x" + " - x" * 499, 1001)):
        assert _ntok(sql, dialect) == n_want
        fast, slow, hit = _both(monkeypatch, sql, dialect, mode)
        assert fast == slow == ("PASS", sql)
        assert hit is (n_want >= 1000)


@pytest.mark.parametrize("dialect,mode", [("mysql", ""), (None, None), ("postgresql", None), ("mssql", None)])
def test_kinds_8_vs_9_and_unary_4_vs_5(monkeypatch, dialect, mode):
    eight = ["a", "b", "c", "d", "e1", "f", "g", "h"]
    for kinds, want in ((eight, True), (eight + ["i"], False)):
        sql = "SELECT " + " - ".join(kinds[i % len(kinds)] for i in range(700))
        fast, slow, hit = _both(monkeypatch, sql, dialect, mode)
        assert fast == slow and hit is want
    for u, want in ((4, True), (5, False)):
        sql = "SELECT " + " - ".join(["- " * u + "x"] * 300)
        fast, slow, hit = _both(monkeypatch, sql, dialect, mode)
        assert fast == slow and hit is want


@pytest.mark.parametrize("tail", [" FROM mysql.user", ", sleep(1)", " - sleep(1)", " INTO OUTFILE '/tmp/x'", "; DROP TABLE t",
                                  " AS sleep", " FOR UPDATE", " - pg_sleep(1)", " - 1 /*! - sleep(1) */", "::int",
                                  " UNION SELECT 1", " - 'a\\' - sleep(1) -- '", " -"])
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), (None, None), ("postgresql", None),
                                          ("sqlite", None), ("mssql", None)])
def test_tails_never_take_fast_path(monkeypatch, tail, dialect, mode):
    sql = "SELECT 1" + " - - x" * 400 + tail
    fast, slow, hit = _both(monkeypatch, sql, dialect, mode)
    assert fast == slow
    # /*! … */ 只有 MySQL／MariaDB 會執行；其他方言是一般註解，長串照樣可以走快速路徑（判定仍和整段解析相同）
    assert not hit or ("/*!" in tail and dialect != "mysql")


T42V1 = textwrap.dedent("""
    import sys, time
    sys.setrecursionlimit(10000)
    from semantic_mcp.sources import guard, RejectedSQL
    t = time.perf_counter()
    try:
        guard("SELECT " + " - ".join(["IF"] * 26), sys.argv[1], None)
    except RejectedSQL:
        pass
    print(time.perf_counter() - t)
""")


@pytest.mark.xfail(strict=True, reason="T42V-1：IF 連成的 26 個運算元（約 130 字元）整段解析是指數時間，guard 沒有時限")
@pytest.mark.parametrize("dialect", ["postgresql", "mysql"])
def test_if_chain_guard_finishes_quickly(dialect):
    try:
        out = subprocess.run([sys.executable, "-c", T42V1, dialect], capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired:
        pytest.fail("guard 5 秒內沒有結束")
    assert float(out.stdout.strip()) < 1.0


@pytest.mark.xfail(strict=True, reason="T42V-2：athena 的解析器把 parse 轉給內部另一個解析器物件，_backtrack_parser 的 _advance "
                                       "記錄不到往回退，IF 長串走快速路徑放行；整段解析是「巢狀太深」拒絕")
@pytest.mark.parametrize("sql", ["SELECT " + " - ".join(["if"] * 600), "SELECT x" + " - if" * 600,
                                 "SELECT " + " - ".join(["if", "x"] * 300)])
def test_athena_if_chain_same_as_full_parse(monkeypatch, sql):
    fast, slow, hit = _both(monkeypatch, sql, "athena", None)
    assert fast == slow, (fast[0], slow[0], hit)

"""T-058：guard 整段解析的步數上限（T42V-1）與 athena 快速路徑的回退追蹤（T42V-2）。
sqlglot 是會往回退的遞迴下降解析器；有些短查詢每多一段時間就乘 2～4（IF - IF - …、x JOIN y, x JOIN y, …、
JOIN START JOIN START …、STRUCT ( STRUCT ( …、MySQL 的 BINARY(BINARY(…）。guard 在 server 的 worker thread 裡同步執行，
整段解析數 _advance 次數，超過「token 數 × 倍數 + 常數」就以「查詢太複雜」拒絕（fail closed）。
指數案例一律在子行程裡跑、設逾時，退化時測試失敗而不是卡住。
"""
import gc
import json
import subprocess
import sys
import textwrap
import weakref

import pytest
import sqlglot
from sqlglot.dialects.dialect import Dialects
from sqlglot.tokens import Token

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

COMPLEX = "查詢太複雜"
MAIN = ["postgresql", "mysql", "sqlite", "mssql", "oracle", None]
OTHERS = [d.value for d in Dialects if d.value not in ("", "dax", "prql", "postgres", "mysql", "sqlite", "tsql", "oracle")]
N_SAMPLE = [1, 2, 5, 10, 13, 14, 15, 16, 18, 20, 26, 30, 40, 44, 45, 50, 60]

# 每種寫法：n → SQL。IF 之外的四種是用隨機短串找「步數／token」特別高的寫法、再量成長倍數找到的（修前每多一段時間乘 2～4）
SHAPES = {
    "if": lambda n: "SELECT " + " - ".join(["IF"] * n),
    "if_lower": lambda n: "SELECT " + " - ".join(["if"] * n),
    "join_list": lambda n: "SELECT " + ", ".join(["x JOIN y"] * n),
    "join_start": lambda n: "SELECT " + "JOIN START " * n,
    "struct_open": lambda n: "SELECT " + "STRUCT ( " * n,
    "binary_nest": lambda n: "SELECT " + "BINARY(" * n + "1" + ")" * n,
}

RUNNER = textwrap.dedent("""
    import json, sys, time
    sys.setrecursionlimit(10000)
    from semantic_mcp.sources import guard, RejectedSQL
    cases = json.loads(sys.stdin.read())
    out = []
    for sql, d in cases:
        t = time.thread_time()
        try:
            guard(sql, d, None)
            v, m = "PASS", ""
        except RejectedSQL as e:
            v, m = "REJ", str(e)
        out.append([v, m[:80], time.thread_time() - t])
    print(json.dumps(out, ensure_ascii=False))
""")


def _run_batch(cases, timeout):
    """子行程依序跑 [(sql, dialect)]，回傳 [(判定, 訊息, thread_time)]；timeout 秒內沒跑完就失敗。"""
    try:
        p = subprocess.run([sys.executable, "-c", RUNNER], input=json.dumps(cases), capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        pytest.fail(f"{len(cases)} 例 {timeout} 秒內沒跑完（解析沒有上限？）")
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(p.stdout)


def _check(results, cases):
    for (v, m, t), (sql, d) in zip(results, cases):
        assert t <= 1.0, (d, sql[:60], v, m, t)
        assert v in ("PASS", "REJ")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


# ====================================================================== 1. T42V-1：指數寫法有界

@pytest.mark.parametrize("dialect", MAIN)
def test_if_chain_1_to_60_bounded(dialect):
    """SELECT IF - IF - …（n=1..60）：每例 ≤ 1 秒，判定是拒絕或放行（放行＝解析在上限內做完，與修前相同）。
    修前 n=19 起超過 5 秒、20–44 個數分鐘以上。"""
    cases = [(SHAPES["if"](n), dialect) for n in range(1, 61)]
    res = _run_batch(cases, 120)
    _check(res, cases)
    assert all(v == "REJ" for v, _, _ in res[19:44])   # 20–44 個：修前逾時，現在拒絕
    assert dialect == "mssql" or any(COMPLEX in m for _, m, _ in res)   # mssql 的 IF 一開始就是語法錯誤


@pytest.mark.parametrize("dialect", OTHERS)
def test_if_chain_other_dialects_bounded(dialect):
    cases = [(SHAPES[k](n), dialect) for k in ("if", "if_lower") for n in N_SAMPLE]
    _check(_run_batch(cases, 120), cases)


@pytest.mark.parametrize("shape", [k for k in SHAPES if not k.startswith("if")])
@pytest.mark.parametrize("dialect", MAIN + ["athena", "duckdb", "bigquery"])
def test_other_backtracking_shapes_bounded(shape, dialect):
    """IF 以外會讓 sqlglot 指數回退的寫法：同樣每例 ≤ 1 秒、fail closed。"""
    cases = [(SHAPES[shape](n), dialect) for n in (1, 5, 10, 14, 20, 30, 45, 60)]
    res = _run_batch(cases, 120)
    _check(res, cases)


def test_other_shapes_were_exponential_before():
    """上面四種寫法在沒有上限時確實是指數（每多 2 段步數至少乘 3），證明測的是回退而不是一般的長查詢。"""
    from sqlglot.parser import Parser
    counts = {}
    orig = Parser._advance

    def counting(self, times=1):
        counts["n"] += 1
        orig(self, times)
    for shape, d in (("join_list", "postgres"), ("join_start", "postgres"), ("struct_open", None),
                     ("binary_nest", "mysql")):
        steps = []
        for n in (6, 8):
            counts["n"] = 0
            Parser._advance = counting
            try:
                sqlglot.parse(SHAPES[shape](n), read=d)
            except Exception:  # noqa: BLE001
                pass
            finally:
                Parser._advance = orig
            steps.append(counts["n"])
        assert steps[1] >= 3 * steps[0], (shape, steps)


def test_complex_message_and_fail_closed():
    with pytest.raises(RejectedSQL, match=COMPLEX):
        guard(SHAPES["if"](26), "postgresql")
    with pytest.raises(RejectedSQL, match=COMPLEX):
        guard(SHAPES["join_list"](40), "mysql", "")


def test_budget_counts_nested_parsers_of_athena():
    """athena 把 parse 轉給內部的 trino／hive 解析器：上限要算到它們身上（不然整段解析在 athena 下沒有上限）。"""
    dia = sqlglot.Dialect.get_or_raise("athena")
    dia.t058_left = [10]
    dia.parser_class = sources._step_limited(type(dia).parser_class)
    p = dia.parser()
    inner = [v for v in vars(p).values() if isinstance(v, sqlglot.parser.Parser)]
    assert inner and all(getattr(type(x), "t058_limited", False) and x.t058_left is dia.t058_left for x in inner)
    with pytest.raises(sources._ParseBudgetExceeded):
        p.parse(dia.tokenize("SELECT " + " - ".join(["x"] * 20)), "")


def test_budget_shared_with_hint_parser():
    """/*+ … */ 提示由 dialect.parser() 另外建一個解析器解析：同樣有上限、扣同一份。"""
    dia = sqlglot.Dialect.get_or_raise("mysql")
    left = [10_000]
    dia.t058_left = left
    dia.parser_class = sources._step_limited(type(dia).parser_class)
    sqlglot.parse("SELECT /*+ BKA(t) NO_ICP(t) */ 1 FROM t", read=dia)
    used = 10_000 - left[0]
    plain = sqlglot.Dialect.get_or_raise("mysql")
    plain.t058_left = [10_000]
    plain.parser_class = sources._step_limited(type(plain).parser_class)
    sqlglot.parse("SELECT 1 FROM t", read=plain)
    assert used > 10_000 - plain.t058_left[0]


# ====================================================================== 2. 正常查詢不受影響

def _budget_used(sql, dialect):
    """guard 整段解析用掉的步數與上限。"""
    seen = []
    orig = sources._share_budget

    def spy(parser, left):
        if not any(x[0] is left for x in seen):
            seen.append((left, left[0]))
        orig(parser, left)
    sources._share_budget = spy
    try:
        guard(sql, dialect)
    finally:
        sources._share_budget = orig
    (left, init), = seen
    return init - left[0], init


@pytest.mark.parametrize("sql", [
    "SELECT a, b FROM t WHERE c = 1 " + "AND x = 1 " * 3000,
    "SELECT " + ", ".join(f"CASE WHEN a{i} > 1 THEN COALESCE(b{i}, 0) ELSE NULLIF(c{i}, 2) END AS v{i}" for i in range(800))
    + " FROM t",
    "SELECT * FROM t1 " + " ".join(f"LEFT JOIN t{i} ON t{i}.id = t1.id AND t{i}.d BETWEEN '2026-01-01' AND '2026-12-31'"
                                   for i in range(2, 600)),
    "WITH " + ", ".join(f"c{i} AS (SELECT x, SUM(y) OVER (PARTITION BY z ORDER BY w) AS s FROM t WHERE x IN (1, 2, 3))"
                        for i in range(300)) + " SELECT * FROM c1",
    "SELECT " + " + ".join(f"CAST(a{i} AS DECIMAL(18, 2))" for i in range(2000)),
    "SELECT ((((((((((1))))))))))" + " + ((((((((((1))))))))))" * 500,
])
def test_normal_large_queries_far_below_budget(sql):
    """正常的大查詢用掉的步數不到上限的一半（正常寫法每個 token 約 1–2 步，上限是 5 步＋常數），不會被誤擋。"""
    used, budget = _budget_used(sql, "postgresql")
    assert used * 2 < budget, (used, budget)


def test_long_if_function_calls_pass():
    """IF( … ) 函式呼叫（MySQL 的正常寫法）照常放行，長的也一樣。"""
    sql = "SELECT " + ", ".join(f"IF(a{i} > 0, b{i}, c{i}) AS v{i}" for i in range(2000)) + " FROM t"
    assert guard(sql, "mysql", "") == sql


# ====================================================================== 3. T42V-2：athena 快速路徑

@pytest.mark.parametrize("sql", ["SELECT " + " - ".join(["if"] * 600), "SELECT " + " - ".join(["x"] * 600)])
def test_athena_never_takes_fast_path(sql):
    """athena 的 parse 轉給內部解析器，回退追蹤看不到：一律不走快速路徑（照修前整段解析）。"""
    dia = sqlglot.Dialect.get_or_raise("athena")
    assert sources._plain_chain(dia.tokenize(sql), dia) is False


@pytest.mark.parametrize("dialect", ["postgres", "mysql", "trino", "presto", None])
def test_fast_path_still_used_elsewhere(dialect):
    dia = sqlglot.Dialect.get_or_raise(dialect)
    assert sources._plain_chain(dia.tokenize("SELECT " + " - ".join(["x"] * 600)), dia) is True


# ====================================================================== 4. 不碰 GC、不累積

def test_rejected_by_budget_frees_dialect_and_tokens(monkeypatch):
    """GC 關著時，被步數上限拒絕的呼叫結束後方言物件與 token 由參照計數釋放（_drop_frames 清掉解析器的 frame）。"""
    real = sqlglot.Dialect.get_or_raise.__func__
    refs = []

    def tracking(cls, d):
        dia = real(cls, d)
        refs.append(weakref.ref(dia))
        return dia
    monkeypatch.setattr(sqlglot.Dialect, "get_or_raise", classmethod(tracking))
    gc.collect()
    assert gc.isenabled()
    gc.disable()
    try:
        for _ in range(5):
            for d in ("postgresql", "mysql"):
                with pytest.raises(RejectedSQL, match=COMPLEX):
                    guard(SHAPES["if"](30), d)
        assert gc.isenabled() is False
        alive_dia = sum(r() is not None for r in refs)
        alive_tok = sum(isinstance(o, Token) for o in gc.get_objects())
    finally:
        gc.enable()
    assert refs and alive_dia == 0
    assert alive_tok < 50

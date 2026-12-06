"""T-058 獨立驗收（guard 整段解析步數上限）：找讓一次請求吃掉 > 2 秒 CPU 的輸入（≤ 10 萬字元）。

性質：guard 與 server 的 query 工具處理一段 SQL（≤ SEMANTIC_MAX_SQL_CHARS）不得超過 2 秒 CPU；超過就是阻斷服務
（guard 與遮罩、規則檢查都在 server 的 worker thread 裡同步執行，一個請求佔住一條執行緒與一顆 CPU）。
每例都在子行程裡跑，子行程設 RLIMIT_CPU，超過就被系統終止，測試不會卡住機器。
通過的性質直接斷言；找到的問題（T58V-n）用 xfail(strict=True) 標記，修好後會 XPASS 變紅、提醒拿掉標記。
報告：eval/runs/2026-12-06-t058-verify.md。
"""
import gc
import json
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from semantic_mcp.sources import RejectedSQL, guard

ROOT = Path(__file__).resolve().parent.parent
LIMIT = 2.0                  # 秒（CPU）：驗收門檻
CPU_KILL = 6                 # 子行程 RLIMIT_CPU（秒）：超過就終止，記成「超過門檻」
MYSQL8_MODE = ("ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,"
               "NO_ENGINE_SUBSTITUTION")

PRELUDE = textwrap.dedent(f"""
    import json, logging, os, resource, sys, time
    logging.disable(logging.CRITICAL)
    resource.setrlimit(resource.RLIMIT_CPU, ({CPU_KILL}, {CPU_KILL} + 1))
    os.environ["SEMANTIC_ALLOW_DEV_URL"] = "1"
    from semantic_mcp.sources import guard, RejectedSQL

    def report(f):
        t = time.thread_time()
        try:
            r = f()
            v = "OK" if not isinstance(r, str) else r
        except RejectedSQL as e:
            v = "REJ:" + str(e)[:60]
        print(json.dumps({{"v": v, "t": time.thread_time() - t}}, ensure_ascii=False))
""")


def _cpu(body: str, wall: float = 120, tmp: Path | None = None) -> tuple[float, str]:
    """子行程跑 PRELUDE + body（body 呼叫 report(lambda: …)），回傳 (CPU 秒, 判定)。被 RLIMIT_CPU 終止時回 (inf, 'KILLED')。
    tmp：子行程的 TMPDIR（body 裡 tempfile.mkdtemp() 建的語意包放這裡）。"""
    env = dict(os.environ, PYTHONPATH=f"{ROOT / 'src'}{os.pathsep}{ROOT / 'tests'}")
    if tmp is not None:
        env["TMPDIR"] = str(tmp)
    try:
        p = subprocess.run([sys.executable, "-c", PRELUDE + textwrap.dedent(body)], capture_output=True, text=True,
                           timeout=wall, env=env, cwd=str(ROOT))
    except subprocess.TimeoutExpired:
        return float("inf"), "WALL_TIMEOUT"
    lines = [x for x in p.stdout.splitlines() if x.startswith("{")]
    if not lines:
        if p.returncode == -signal.SIGXCPU:          # 超過 RLIMIT_CPU
            return float("inf"), "KILLED"
        raise AssertionError(p.stderr[-2000:])
    out = json.loads(lines[-1])
    return out["t"], out["v"]


def _guard_cpu(sql: str, dialect, mode=None) -> tuple[float, str]:
    return _cpu(f"report(lambda: guard({sql!r}, {dialect!r}, {mode!r}))")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


# ====================================================================== 通過的性質

def test_harness_kills_runaway():
    """量測工具本身：真的會被 RLIMIT_CPU 終止並記成超過（否則下面的 xfail 會因工具壞掉而『通過』）。"""
    t, v = _cpu("report(lambda: sum(range(10**12)))")
    assert t > LIMIT and v == "KILLED"


@pytest.mark.parametrize("dialect,mode", [("postgresql", None), ("mysql", None), ("mysql", ""), ("sqlite", None),
                                          ("mssql", None), ("oracle", None), (None, None), ("athena", None)])
def test_known_shapes_bounded_independently(dialect, mode):
    """實作者的 5 種寫法（每種取 n=30）＋放在 :param、WHERE、/*+ */ 提示裡：每例 ≤ 1 秒 CPU。"""
    shapes = ["SELECT " + " - ".join(["IF"] * 30), "SELECT " + " - ".join(["if"] * 30),
              "SELECT " + ", ".join(["x JOIN y"] * 30), "SELECT " + "JOIN START " * 30, "SELECT " + "STRUCT ( " * 30,
              "SELECT " + "BINARY(" * 30 + "1" + ")" * 30,
              "SELECT :a FROM t WHERE :b = " + " - ".join(["IF"] * 30),
              "SELECT /*+ " + " - ".join(["IF"] * 40) + " */ 1", "SELECT /*+ " + "STRUCT ( " * 30 + " */ 1"]
    for sql in shapes:
        t, v = _guard_cpu(sql, dialect, mode)
        assert t <= 1.0, (dialect, mode, sql[:50], t, v)


@pytest.mark.parametrize("depth", [5, 20, 35])
@pytest.mark.parametrize("dialect", ["postgresql", "mysql", "sqlite", "mssql", "oracle", None])
def test_legal_nesting_not_budget_rejected(depth, dialect):
    """合法的巢狀寫法（CASE、函式、CAST、NOT、EXISTS、子查詢、IN 的 tuple 清單）不被步數上限擋下。"""
    legal = ["SELECT " + "CASE WHEN a = 1 THEN " * depth + "1" + " END" * depth,
             "SELECT " + "COALESCE(" * depth + "a" + ", 1)" * depth,
             "SELECT " + "CAST(" * depth + "a" + " AS INT)" * depth,
             "SELECT 1 FROM t WHERE " + "NOT (" * depth + "a = 1" + ")" * depth,
             "SELECT 1 FROM t WHERE " + "EXISTS (SELECT 1 FROM t WHERE " * depth + "a = 1" + ")" * depth,
             "SELECT * FROM " + "(SELECT * FROM " * depth + "t" + ") s" * depth,
             "SELECT 1 FROM t WHERE (a, b) IN (" + ", ".join(["(1, 2)"] * depth * 10) + ")"]
    for sql in legal:
        try:
            guard(sql, dialect)
        except RejectedSQL as e:
            assert "查詢太複雜" not in str(e), (dialect, sql[:80])


def test_budget_rejection_leaves_no_parser_state_with_gc_off():
    """GC 關著時，被步數上限拒絕的呼叫不留下方言、解析器、token、frame（語法樹節點的 parent 循環照設計交給 GC）。"""
    from sqlglot.dialects.dialect import Dialect
    from sqlglot.parser import Parser
    from sqlglot.tokens import Token
    cases = [("SELECT " + " - ".join(["IF"] * 30), "postgresql", None),
             ("SELECT " + " - ".join(["if"] * 30), "athena", None),
             ("SELECT " + "JOIN START " * 30, "mysql", ""),
             ("SELECT " + ", ".join(["x JOIN y"] * 30), "duckdb", None)]

    def count():
        return sum(1 for o in gc.get_objects()
                   if isinstance(o, (Token, Parser, Dialect)) or type(o).__name__ in ("frame", "traceback"))
    for sql, d, m in cases:
        with pytest.raises(RejectedSQL, match="查詢太複雜"):
            guard(sql, d, m)
    gc.collect()
    was = gc.isenabled()
    gc.disable()
    try:
        before = count()
        for _ in range(5):
            for sql, d, m in cases:
                with pytest.raises(RejectedSQL, match="查詢太複雜"):
                    guard(sql, d, m)
        assert count() - before <= 2          # pytest.raises 自己的 frame／ExceptionInfo
        assert not gc.isenabled()
    finally:
        if was:
            gc.enable()


def test_guard_never_touches_gc(monkeypatch):
    """上限被拒的路徑也不呼叫 gc.disable／enable／collect／freeze（T-041）。"""
    calls = []
    for name in ("disable", "enable", "collect", "freeze"):
        monkeypatch.setattr(gc, name, lambda *a, _n=name, **k: calls.append(_n))
    for sql, d in [("SELECT " + " - ".join(["IF"] * 30), "postgresql"), ("SELECT 1", "mysql"),
                   ("SELECT " + "STRUCT ( " * 30, None)]:
        try:
            guard(sql, d)
        except RejectedSQL:
            pass
    assert calls == []


# ====================================================================== T58V-1：步數上限不等於 CPU 上限（每步成本沒有上限）

@pytest.mark.xfail(strict=True, reason="T58V-1：每次往回重試都重新解析整段 JSON 路徑字串，步數很少、CPU 很多")
def test_t58v1_json_path_retried_within_budget():
    """SELECT IF - … - IF - JSON_EXTRACT(x, '$.a.a…') （89,000 字元）：6 個 IF 就 19 秒 CPU，而且放行（步數遠低於上限）。"""
    sql = "SELECT " + " - ".join(["IF"] * 6) + " - JSON_EXTRACT(x, '$" + ".a" * 44_000 + "')"
    t, v = _guard_cpu(sql, "postgresql")
    assert t <= LIMIT, (t, v)


@pytest.mark.xfail(strict=True, reason="T58V-1：_parse_types 每次重試都把整個長識別字重新斷詞一次")
def test_t58v1_long_identifier_retokenized_per_retry():
    """SELECT STRUCT ( ×14 "aaa…"（9 萬字元的識別字）：postgresql 8 秒、方言不明 15 秒 CPU 後才以「太複雜」拒絕。"""
    sql = "SELECT " + "STRUCT ( " * 14 + '"' + "a" * 90_000 + '"'
    t, v = _guard_cpu(sql, "postgresql")
    assert t <= LIMIT, (t, v)


# ====================================================================== T58V-2：讀法已知的 MySQL，_ast_unexplained 平方時間

@pytest.mark.xfail(strict=True, reason="T58V-2：ident_at 對每個命中線性掃描全部識別字（修前就有，T-035 起）")
def test_t58v2_mysql_known_mode_many_visible_hits():
    """MySQL 8 預設 sql_mode：SELECT outfile, outfile, …（11,000 個，99,012 字元）FROM t → 16 秒 CPU（放行）。"""
    sql = "SELECT " + ", ".join(["outfile"] * 11_000) + " FROM t"
    t, v = _guard_cpu(sql, "mysql", MYSQL8_MODE)
    assert t <= LIMIT, (t, v)


# ====================================================================== T58V-3：guard 放行後，server 用別的讀法重新解析、沒有上限

QUERY_NO_DIALECT = """
    import tempfile
    from pathlib import Path
    from test_t046 import _package, _sqlite, SQLITE_NAMES
    from semantic_mcp.server import Tools
    tmp = Path(tempfile.mkdtemp())
    s = _package(tmp / "sem", _sqlite(tmp), "", SQLITE_NAMES)          # Source 沒寫 dialect（網址是 sqlite）
    sql = "SELECT [a - " + " - ".join(["IF"] * 24) + "] FROM 業務員"
    guard(sql, "sqlite")                                                # guard（sqlite 讀法）0.004 秒放行
    report(lambda: Tools(s, "p", "2026-12-01").query(sql, source="db"))
"""


@pytest.mark.xfail(strict=True, reason="T58V-3：query 的 rule_warnings→tables_in_sql 用通用方言重新解析，沒有步數上限")
def test_t58v3_query_tool_reparses_without_budget(tmp_path):
    """Source 沒寫 dialect：guard 照 sqlite 讀 [..] 是識別字；tables_in_sql 用通用方言讀成陣列 → IF 長串指數解析。
    20 個 IF（119 字元）13.5 秒 CPU，24 個超過 RLIMIT。"""
    t, v = _cpu(QUERY_NO_DIALECT, tmp=tmp_path)
    assert t <= LIMIT, (t, v)


@pytest.mark.xfail(strict=True, reason="T58V-3：MySQL 伺服器讀法（ANSI_QUOTES／NO_BACKSLASH_ESCAPES）與 tables_in_sql 的讀法不同")
@pytest.mark.parametrize("mode,q", [("ANSI_QUOTES", '"'), ("NO_BACKSLASH_ESCAPES", "'")])
def test_t58v3_mysql_reading_mismatch(mode, q, tmp_path):
    """guard 照伺服器讀法：'a\\' 收尾、長串在字串裡 → 0.007 秒放行；tables_in_sql／遮罩用 sqlglot 預設的 mysql 讀法：
    \\ 跳脫，長串變成程式碼 → 指數解析。"""
    sql = f"SELECT {q}a\\{q} AS c, {q}{' - IF' * 26}{q} AS d -- {q}"
    body = f"""
        import tempfile
        from pathlib import Path
        from test_t046 import _package, SQLITE_NAMES
        from semantic_mcp.server import Tools
        tmp = Path(tempfile.mkdtemp())
        s = _package(tmp / "sem", "mysql://u:p@127.0.0.1:1/db", "mysql", SQLITE_NAMES)
        sql = {sql!r}
        guard(sql, "mysql", {mode!r})
        report(lambda: Tools(s, "p", "2026-12-01").tables_in_sql(sql, "p.db"))
    """
    t, v = _cpu(body, tmp=tmp_path)
    assert t <= LIMIT, (t, v)


def test_t58v3_mysql_reading_mismatch_guard_side_is_fast():
    """上面兩例的前半：guard 照伺服器讀法確實放行而且很快（問題在 server 後續的重新解析）。"""
    chain = " - IF" * 26
    for mode, q in [("ANSI_QUOTES", '"'), ("NO_BACKSLASH_ESCAPES", "'")]:
        sql = f"SELECT {q}a\\{q} AS c, {q}{chain}{q} AS d -- {q}"
        assert guard(sql, "mysql", mode)


# ====================================================================== T58V-4：tables_in_sql 的 _real_table 平方時間

@pytest.mark.xfail(strict=True, reason="T58V-4：每個表參照都重算整個 WITH 的 cte_key 清單（O(CTE 數²)）")
def test_t58v4_tables_in_sql_many_ctes(tmp_path):
    """WITH c0 AS (SELECT 1 AS x), c1 AS (SELECT x FROM c0), …（3,000 個，85,907 字元）：tables_in_sql 13.7 秒 CPU；
    query 工具每次（成功或資料庫錯誤）都會跑 rule_warnings → tables_in_sql。"""
    body = """
        import tempfile
        from pathlib import Path
        from test_t046 import _package, _sqlite, SQLITE_NAMES
        from semantic_mcp.server import Tools
        tmp = Path(tempfile.mkdtemp())
        s = _package(tmp / "sem", _sqlite(tmp), "sqlite", SQLITE_NAMES)
        sql = "WITH c0 AS (SELECT 1 AS x), " + ", ".join(f"c{k} AS (SELECT x FROM c0)" for k in range(1, 3000)) + " SELECT x FROM c0"
        report(lambda: Tools(s, "p", "2026-12-01").tables_in_sql(sql, "p.db"))
    """
    t, v = _cpu(body, tmp=tmp_path)
    assert t <= LIMIT, (t, v)


# ====================================================================== T58V-5：遮罩名稱層級 指數／平方時間

MASK = """
    from semantic_mcp.masking import masked_columns
    sql = {sql}
    report(lambda: masked_columns(sql, "sqlite", {{"secret"}}, ["x"]))
"""


@pytest.mark.xfail(strict=True, reason="T58V-5：body_tainted／item_tainted 沒有記憶，CTE 每層引用上一層兩次就是 2^n")
def test_t58v5_mask_cte_union_exponential():
    """WITH c0 AS (SELECT 1 AS x), ck AS (SELECT * FROM c(k-1) UNION SELECT * FROM c(k-1)) …（16 層，847 字元）：
    masked_columns 23.7 秒 CPU；query 工具在查詢成功後對有敏感欄位的 Source 一定會跑（端對端 14 層 743 字元 45 秒）。"""
    sql = ('"WITH c0 AS (SELECT 1 AS x), " + ", ".join(f"c{k} AS (SELECT * FROM c{k-1} UNION SELECT * FROM c{k-1})" '
           'for k in range(1, 17)) + " SELECT * FROM c16"')
    t, v = _cpu(MASK.format(sql=sql))
    assert t <= LIMIT, (t, v)


@pytest.mark.xfail(strict=True, reason="T58V-5：while changed 每輪只把污染往外傳一層，O(n²)")
def test_t58v5_mask_exists_chain_quadratic():
    """WHERE EXISTS(SELECT secret AS a1 …) AND EXISTS(SELECT a1 AS a2 …) AND …（1,000 個，58,696 字元）：30.9 秒 CPU。"""
    sql = ('"SELECT 1 AS x WHERE " + " AND ".join(["EXISTS (SELECT secret AS a1 FROM (SELECT 1 AS secret) s)"] + '
           '[f"EXISTS (SELECT a{k} AS a{k+1} FROM (SELECT 1 AS a{k}) s)" for k in range(1, 1000)])')
    t, v = _cpu(MASK.format(sql=sql))
    assert t <= LIMIT, (t, v)


@pytest.mark.xfail(strict=True, reason="T58V-5：cte_of→_cte_scope 每次掃全部 CTE，O(CTE 數²)")
def test_t58v5_mask_many_ctes_quadratic():
    """WITH c0 AS (SELECT 1 AS x), ck AS (SELECT * FROM c0) …（3,000 個，85,907 字元）：24.3 秒 CPU。"""
    sql = ('"WITH c0 AS (SELECT 1 AS x), " + ", ".join(f"c{k} AS (SELECT * FROM c0)" for k in range(1, 3000)) '
           '+ " SELECT * FROM c0"')
    t, v = _cpu(MASK.format(sql=sql))
    assert t <= LIMIT, (t, v)


# ====================================================================== T58V-6：語意物件 SQL 的解析也沒有上限（寫入路徑）

@pytest.mark.xfail(strict=True, reason="T58V-6：sql_uses_param 直接 sqlglot.parse_one，沒有步數上限")
def test_t58v6_sql_uses_param_unbounded():
    """propose／update（governance._try → snapshot_mode_problems）與每次載入 Store 都會對 as_of 存量指標的 sql 呼叫；
    IF 20 個 13.5 秒、24 個超過 30 秒。"""
    t, v = _cpu("""
        from semantic_mcp.store import sql_uses_param
        report(lambda: sql_uses_param("SELECT " + " - ".join(["IF"] * 24) + " FROM t", "postgresql", "as_of"))
    """)
    assert t <= LIMIT, (t, v)


# ====================================================================== T58V-7：上限隨 token 數放大（實作者已記為剩餘風險）

@pytest.mark.xfail(strict=True, reason="T58V-7：上限＝token×5＋2 萬，前面墊便宜 token 就能把指數寫法的預算放大到約 5 秒")
@pytest.mark.parametrize("dialect", ["mysql", "oracle"])
def test_t58v7_padded_budget(dialect):
    """SELECT 1,1,…（約 9.9 萬字元）, JOIN START ×40：mysql 4.96 秒、oracle 5.02 秒 CPU 後才以「太複雜」拒絕。"""
    tail = "JOIN START " * 40
    sql = "SELECT " + "1," * ((99_000 - len(tail)) // 2) + tail
    t, v = _guard_cpu(sql, dialect)
    assert t <= LIMIT, (t, v)

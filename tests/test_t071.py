"""T-071：SQL 分析一律經共用入口（analysis.call）在工作行程裡跑，每次請求的分析總時間有上限（D-136）。

1. 靜態：sqlglot 的 parse／parse_one／tokenize 只在 analysis.py 與 analysis.PARSE_ALLOWED 的函式裡呼叫；
   這些函式（與 TASKS 的工作行程函式）只被同一組函式或 analysis 叫用
2. T58V-1～7 的 13 例：工作行程模式下每例 ≤ 3.5 秒（wall）回應（拒絕或正確結果）；被殺後下一個請求正常
3. T58V-2／4／5 的演算法：大查詢（3,000 個 CTE、1,000 層 EXISTS、11,000 個命中）在同行程模式就跑得完、結果正確
4. 工作行程：gc.freeze 生效、分析不碰 GC、環境變數照呼叫端、例外與訊息和同行程相同、多執行緒同時呼叫
5. 每次請求一份時限；單一 token 長度上限
pytest 主行程預設同行程（conftest）；本檔用 worker fixture 切到工作行程模式。
"""
import ast
import gc
import re
import threading
import time
from pathlib import Path

import pytest

from semantic_mcp import analysis
from semantic_mcp.sources import RejectedSQL, guard

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "semantic_mcp"
WALL = 3.5
MYSQL8_MODE = ("ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,"
               "NO_ENGINE_SUBSTITUTION")
PARSE_NAMES = {"parse", "parse_one", "tokenize", "transpile", "maybe_parse", "parse_into"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in ("SEMANTIC_MAX_SQL_CHARS", "SEMANTIC_ANALYZE_TIMEOUT_S", "SEMANTIC_MAX_TOKEN_CHARS",
              "SEMANTIC_MAX_STRING_CHARS", "SEMANTIC_ANALYZE_INPROCESS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


@pytest.fixture
def worker():
    """工作行程模式（上線預設；server 啟動時 analysis.start() 先開好工作行程，被殺的在背景補）。"""
    analysis.set_inprocess(False)
    analysis.start(wait=True)
    try:
        yield
    finally:
        analysis.set_inprocess(True)


@pytest.fixture(scope="module", autouse=True)
def _shutdown_pool():
    yield
    analysis.shutdown()


# ====================================================================== 1. 靜態：解析只在分析入口後面

def _functions(path: Path):
    """(最外層函式名, 呼叫節點) for 每個呼叫；類別方法記成 類別.方法。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []

    def walk(node, owner):
        for ch in ast.iter_child_nodes(node):
            o = owner
            if owner is None and isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                o = ch.name
            elif owner is None and isinstance(ch, ast.ClassDef):
                for m in ch.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        walk(m, f"{ch.name}.{m.name}")
                continue
            if isinstance(ch, ast.Call):
                out.append((o, ch))
            walk(ch, o)
    walk(tree, None)
    return out


def _callee(call: ast.Call) -> str | None:
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None


def test_parse_only_behind_analysis_entry():
    bad = []
    for p in sorted(SRC.glob("*.py")):
        if p.stem == "analysis":
            continue
        allowed = analysis.PARSE_ALLOWED.get(p.stem, set())
        for owner, call in _functions(p):
            via_entry = isinstance(call.func, ast.Attribute) and ast.unparse(call.func.value) == "analysis"
            if _callee(call) in PARSE_NAMES and owner not in allowed and not via_entry:
                bad.append(f"{p.name}:{call.lineno} {owner} → {ast.unparse(call.func)}")
    assert bad == []


def test_worker_side_functions_only_called_from_worker_side():
    """PARSE_ALLOWED 與 TASKS 的函式只被同一組函式叫用（或由 analysis 依 TASKS 名稱叫用），呼叫端行程碰不到。"""
    worker_side = {(m, f) for m, fs in analysis.PARSE_ALLOWED.items() for f in fs}
    worker_side |= {(v.split(":")[0].rsplit(".", 1)[1], v.split(":")[1]) for v in analysis.TASKS.values()}
    names = {f for _, f in worker_side}
    bad = []
    for p in sorted(SRC.glob("*.py")):
        if p.stem == "analysis":
            continue
        for owner, call in _functions(p):
            c = _callee(call)
            if c in names and (p.stem, owner) not in worker_side:
                bad.append(f"{p.name}:{call.lineno} {owner} → {c}")
    assert bad == []
    for v in analysis.TASKS.values():          # 每個工作都找得到
        assert callable(analysis._resolve(next(k for k, x in analysis.TASKS.items() if x == v)))


def test_public_entry_points_route_through_analysis(worker, monkeypatch):
    """guard、masked_columns、sql_uses_param、Tools.tables_in_sql、compute 解析都經過 analysis.call。"""
    from semantic_mcp.masking import masked_columns
    from semantic_mcp.store import sql_uses_param
    seen = []
    real = analysis.call
    monkeypatch.setattr(analysis, "call", lambda task, *a: seen.append(task) or real(task, *a))
    guard("SELECT 1", "postgresql")
    masked_columns("SELECT secret FROM t", "sqlite", {"secret"}, ["secret"])
    sql_uses_param("SELECT :as_of", "postgresql", "as_of")
    analysis._vetted.clear()
    analysis.parse_one("SELECT 2", read="postgres")
    assert seen == ["guard", "masked_columns", "sql_uses_param", "vet_parse"]


# ====================================================================== 2. T58V-1～7：工作行程模式下 ≤ 3.5 秒

def _timed(f):
    t = time.monotonic()
    try:
        v = f()
    except RejectedSQL as e:
        v = e
    return time.monotonic() - t, v


def _too_complex(v) -> bool:
    return isinstance(v, RejectedSQL) and "查詢太複雜" in str(v)


T58V_GUARD = [
    ("T58V-1a", "SELECT " + " - ".join(["IF"] * 6) + " - JSON_EXTRACT(x, '$" + ".a" * 44_000 + "')", "postgresql", None),
    ("T58V-1b", "SELECT " + "STRUCT ( " * 14 + '"' + "a" * 90_000 + '"', "postgresql", None),
    ("T58V-2", "SELECT " + ", ".join(["outfile"] * 11_000) + " FROM t", "mysql", MYSQL8_MODE),
    ("T58V-7m", "SELECT " + "1," * ((99_000 - 440) // 2) + "JOIN START " * 40, "mysql", None),
    ("T58V-7o", "SELECT " + "1," * ((99_000 - 440) // 2) + "JOIN START " * 40, "oracle", None),
]


@pytest.mark.parametrize("name,sql,dialect,mode", T58V_GUARD, ids=[x[0] for x in T58V_GUARD])
def test_t58v_guard_cases_bounded(worker, name, sql, dialect, mode):
    t, v = _timed(lambda: guard(sql, dialect, mode))
    assert t <= WALL, (name, t)
    assert isinstance(v, (str, RejectedSQL)), v
    assert guard("SELECT 1", "postgresql") == "SELECT 1"      # 工作行程被殺之後，下一個請求正常


def test_t58v1_long_tokens_rejected_by_token_limit(worker):
    """9 萬字元的識別字（T58V-1b）不必等時限：單一 token 長度上限直接拒絕。"""
    t, v = _timed(lambda: guard("SELECT " + "STRUCT ( " * 14 + '"' + "a" * 90_000 + '"', "postgresql"))
    assert isinstance(v, RejectedSQL) and "SEMANTIC_MAX_TOKEN_CHARS" in str(v) and t < 2, (t, v)


def test_t58v6_sql_uses_param_bounded(worker):
    from semantic_mcp.store import sql_uses_param
    t, v = _timed(lambda: sql_uses_param("SELECT " + " - ".join(["IF"] * 24) + " FROM t", "postgresql", "as_of"))
    assert t <= WALL and v is None, (t, v)          # 超過時限＝解析不了


MASK_CASES = [
    ("T58V-5a", "WITH c0 AS (SELECT 1 AS x), " + ", ".join(f"c{k} AS (SELECT * FROM c{k-1} UNION SELECT * FROM c{k-1})"
                                                          for k in range(1, 17)) + " SELECT * FROM c16"),
    ("T58V-5b", "SELECT 1 AS x WHERE " + " AND ".join(["EXISTS (SELECT secret AS a1 FROM (SELECT 1 AS secret) s)"] + [
        f"EXISTS (SELECT a{k} AS a{k+1} FROM (SELECT 1 AS a{k}) s)" for k in range(1, 1000)])),
    ("T58V-5c", "WITH c0 AS (SELECT 1 AS x), " + ", ".join(f"c{k} AS (SELECT * FROM c0)" for k in range(1, 3000))
     + " SELECT * FROM c0"),
]


@pytest.mark.parametrize("name,sql", MASK_CASES, ids=[x[0] for x in MASK_CASES])
def test_t58v5_mask_bounded_and_correct(worker, name, sql):
    """工作行程模式 ≤ 3.5 秒；而且不是靠逾時：結果和同行程算出來的一樣（x 不是敏感欄 → 不遮）。"""
    from semantic_mcp.masking import masked_columns
    t, v = _timed(lambda: masked_columns(sql, "sqlite", {"secret"}, ["x"], strict=True))
    assert t <= WALL and v == [], (name, t, v)


def _pkg(tmp_path, dialect="sqlite", url=None):
    from test_t046 import SQLITE_NAMES, _package, _sqlite
    return _package(tmp_path / "sem", url or _sqlite(tmp_path), dialect, SQLITE_NAMES)


def test_t58v4_tables_in_sql_many_ctes(worker, tmp_path):
    from semantic_mcp.server import Tools
    s = _pkg(tmp_path)
    sql = ("WITH c0 AS (SELECT 1 AS x), " + ", ".join(f"c{k} AS (SELECT x FROM c0)" for k in range(1, 3000))
           + " SELECT x FROM c0")
    t, v = _timed(lambda: Tools(s, "p", "2026-12-01").tables_in_sql(sql, "p.db"))
    assert t <= WALL and v == [], (t, v)


@pytest.mark.parametrize("mode,q", [("ANSI_QUOTES", '"'), ("NO_BACKSLASH_ESCAPES", "'")])
def test_t58v3_mysql_reading_mismatch_bounded(worker, tmp_path, mode, q):
    from semantic_mcp.server import Tools
    s = _pkg(tmp_path, "mysql", "mysql://u:p@127.0.0.1:1/db")
    sql = f"SELECT {q}a\\{q} AS c, {q}{' - IF' * 26}{q} AS d -- {q}"
    assert guard(sql, "mysql", mode)
    t, v = _timed(lambda: Tools(s, "p", "2026-12-01").tables_in_sql(sql, "p.db"))
    assert t <= WALL and _too_complex(v), (t, v)


def test_t58v3_query_tool_fails_closed(worker, tmp_path):
    """Source 沒寫 dialect：guard 放行、rule_warnings 的重新解析超過時限 → query 整個拒絕，不回資料。"""
    from semantic_mcp.server import Tools
    s = _pkg(tmp_path, "")
    sql = "SELECT [a - " + " - ".join(["IF"] * 24) + "] FROM 業務員"
    tools = Tools(s, "p", "2026-12-01")
    with analysis.request():
        t, v = _timed(lambda: tools.query(sql, source="db"))
    assert t <= WALL, t
    assert v.get("rejected") and "查詢太複雜" in v["error"] and "rows" not in v, v
    with analysis.request():
        ok = tools.query("SELECT 區域 FROM 業務員 ORDER BY 1", source="db")   # 下一個請求正常
    assert ok["rows"] == [["北"], ["南"]], ok


def test_t58v3_through_mcp_tool_wrapper(worker, tmp_path):
    """build_server 的每個工具呼叫是一次請求（analysis.request）：時限是整次呼叫共用。"""
    import asyncio

    from semantic_mcp.server import Tools, build_server
    s = _pkg(tmp_path, "")
    server = build_server(Tools(s, "p", "2026-12-01"))
    sql = "SELECT [a - " + " - ".join(["IF"] * 24) + "] FROM 業務員"
    t0 = time.monotonic()
    out = asyncio.run(server.call_tool("query", {"sql": sql, "source": "db"}))
    assert time.monotonic() - t0 <= WALL
    assert "查詢太複雜" in str(out)


# ====================================================================== 3. 演算法：正常大查詢不靠逾時（同行程模式）

def test_t58v2_ident_at_linear():
    sql = "SELECT " + ", ".join(["outfile"] * 11_000) + " FROM t"
    t = time.thread_time()
    assert guard(sql, "mysql", MYSQL8_MODE)
    assert time.thread_time() - t < 2.0


def test_t58v2_ident_at_same_verdicts():
    """二分搜尋版的 ident_at 與逐一掃描判定相同（危險字在識別字裡、字串裡、:param 前後、限定名稱）。"""
    cases = ["SELECT outfile FROM t", "SELECT s.outfile FROM s", "SELECT 1 INTO OUTFILE '/tmp/x'",
             "SELECT `performance_schema`.x FROM t", "SELECT performance_schema.threads.x FROM performance_schema.threads",
             "SELECT :a, outfile, :b FROM t WHERE c = :c", "SELECT `for update` FROM t", "SELECT 1 FROM t FOR UPDATE",
             "SELECT mysql.user FROM t", "SELECT x AS processlist FROM t", "SELECT a FROM `mysql`.`user`",
             "SELECT 'outfile', \"outfile\" FROM t", "SELECT :p, sys.x FROM t"]
    from semantic_mcp.sources import _guard_local
    for sql in cases:
        for mode in (MYSQL8_MODE, "", "ANSI_QUOTES", None):
            a = b = None
            try:
                a = guard(sql, "mysql", mode)
            except RejectedSQL as e:
                a = str(e)
            try:
                b = _guard_local(sql, "mysql", mode)
            except RejectedSQL as e:
                b = str(e)
            assert a == b


def test_t58v4_real_table_cache_linear(tmp_path):
    from semantic_mcp.server import Tools
    s = _pkg(tmp_path)
    sql = ("WITH c0 AS (SELECT 1 AS x), " + ", ".join(f"c{k} AS (SELECT x FROM c0)" for k in range(1, 3000))
           + " SELECT x FROM 業務員, c0")
    t = time.thread_time()
    assert Tools(s, "p", "2026-12-01").tables_in_sql(sql, "p.db") == ["p.agents"]
    assert time.thread_time() - t < 2.0


@pytest.mark.parametrize("name,sql", MASK_CASES, ids=[x[0] for x in MASK_CASES])
def test_t58v5_name_level_bounded_inprocess(name, sql):
    from semantic_mcp.masking import masked_columns
    t = time.thread_time()
    assert masked_columns(sql, "sqlite", {"secret"}, ["x"]) == []
    assert masked_columns(sql.replace("SELECT 1 AS x", "SELECT secret AS x"), "sqlite", {"secret"}, ["x"]) == [0]
    assert time.thread_time() - t < 2.0


def test_t58v5_taint_still_propagates_backwards():
    """別名鏈寫成倒序（外層先寫）也照樣傳到底（輪數上限 64 內）；超過上限就全部遮。"""
    from semantic_mcp.masking import masked_columns
    n = 40
    parts = [f"EXISTS (SELECT a{k} AS a{k+1} FROM (SELECT 1 AS a{k}) s)" for k in range(n - 1, 0, -1)]
    sql = "SELECT a40 AS y, 1 AS x FROM t WHERE " + " AND ".join(
        parts + ["EXISTS (SELECT secret AS a1 FROM (SELECT 1 AS secret) s)"])
    assert masked_columns(sql, "sqlite", {"secret"}, ["y", "x"]) == [0]
    n = 200
    parts = [f"EXISTS (SELECT a{k} AS a{k+1} FROM (SELECT 1 AS a{k}) s)" for k in range(n - 1, 0, -1)]
    sql = "SELECT 1 AS x FROM t WHERE " + " AND ".join(parts + ["EXISTS (SELECT secret AS a1 FROM (SELECT 1 AS secret) s)"])
    assert masked_columns(sql, "sqlite", {"secret"}, ["x"]) == [0]       # 超過輪數上限：全部遮（安全的一側）


# ====================================================================== 4. 工作行程

def test_worker_gc_frozen_and_guard_does_not_touch_gc(worker):
    before = analysis.call("probe")
    assert before["in_worker"] and before["frozen"] > 10_000 and before["gc_enabled"]
    for sql, d in [("SELECT " + " - ".join(["IF"] * 30), "postgresql"), ("SELECT 1", "mysql"), ("SELECT a FROM t", None)]:
        try:
            guard(sql, d)
        except RejectedSQL:
            pass
    after = analysis.call("probe")
    assert after["pid"] == before["pid"] and after["frozen"] == before["frozen"] and after["gc_enabled"]


def test_worker_sees_caller_env(worker, monkeypatch):
    monkeypatch.setenv("SEMANTIC_MAX_SQL_CHARS", "50")
    monkeypatch.setenv("SEMANTIC_MAX_TOKEN_CHARS", "7")
    assert analysis.call("probe")["env"]["SEMANTIC_MAX_TOKEN_CHARS"] == "7"
    with pytest.raises(RejectedSQL, match="SEMANTIC_MAX_TOKEN_CHARS"):
        guard("SELECT abcdefghij FROM t", "postgresql")
    monkeypatch.delenv("SEMANTIC_MAX_TOKEN_CHARS")
    assert "SEMANTIC_MAX_TOKEN_CHARS" not in analysis.call("probe")["env"]
    assert guard("SELECT abcdefghij FROM t", "postgresql")


SAMPLES = [("SELECT 1 FROM", "mysql", ""), ("DELETE FROM t", "postgresql", None), ("SELECT 1; SELECT 2", None, None),
           ("SELECT pg_sleep(1)", "postgresql", None), ("SELECT * FROM mysql.user", "mysql", None),
           ("SELECT a FROM t WHERE b = :x", "sqlite", None), ("SELECT " + "(" * 3000 + "1" + ")" * 3000, None, None),
           ("SELECT a\x00", "mysql", None), ("SELECT " + " - ".join(["IF"] * 30), "postgresql", None),
           ("SELECT 1 FOR UPDATE", "postgresql", None), ("SELECT /*! 1 */", "mysql", None)]


def _verdict(sql, d, m):
    try:
        return "PASS", guard(sql, d, m)
    except RejectedSQL as e:
        return type(e).__name__, str(e)


def test_worker_same_verdicts_and_messages_as_inprocess():
    local = [_verdict(*x) for x in SAMPLES]
    analysis.set_inprocess(False)
    try:
        remote = [_verdict(*x) for x in SAMPLES]
    finally:
        analysis.set_inprocess(True)
    assert remote == local


def test_worker_concurrent_threads(worker, monkeypatch):
    """多執行緒同時呼叫（HTTP server 的工作執行緒）：一個慢查詢被殺，其他照常。"""
    monkeypatch.setenv("SEMANTIC_ANALYZE_TIMEOUT_S", "1")
    out: dict = {}

    def slow():
        out["slow"] = _verdict("SELECT " + " - ".join(["IF"] * 6) + " - JSON_EXTRACT(x, '$" + ".a" * 44_000 + "')",
                               "postgresql", None)

    def fast(i):
        out[i] = [_verdict(f"SELECT a{i} FROM t{k}", "postgresql", None) for k in range(20)]
    ts = [threading.Thread(target=slow)] + [threading.Thread(target=fast, args=(i,)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert out["slow"][0] == "AnalysisTimeout"
    for i in range(6):
        assert out[i] == [("PASS", f"SELECT a{i} FROM t{k}") for k in range(20)]


def test_killed_worker_replaced(worker, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ANALYZE_TIMEOUT_S", "0.5")
    pid = analysis.call("probe")["pid"]
    k = analysis.stats()["killed"]
    with pytest.raises(analysis.AnalysisTimeout, match="查詢太複雜"):
        analysis.call("probe", "spin")
    assert analysis.stats()["killed"] == k + 1
    import os
    with pytest.raises(ProcessLookupError):    # 被殺的行程真的不在了（已回收）
        os.kill(pid, 0)
    monkeypatch.delenv("SEMANTIC_ANALYZE_TIMEOUT_S")
    assert analysis.call("probe")["pid"] != pid
    assert guard("SELECT 1", "postgresql") == "SELECT 1"


# ====================================================================== 5. 每次請求一份時限；token 長度上限

def test_request_budget_shared(worker, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ANALYZE_TIMEOUT_S", "1")
    t0 = time.monotonic()
    with analysis.request():
        with pytest.raises(analysis.AnalysisTimeout):
            analysis.call("probe", "sleep")
        with pytest.raises(analysis.AnalysisTimeout):   # 同一次請求剩 0：不再送進工作行程
            guard("SELECT 1", "postgresql")
    assert time.monotonic() - t0 < 2.5
    assert guard("SELECT 1", "postgresql") == "SELECT 1"   # 下一次請求重新計算


def test_token_length_limit():
    with pytest.raises(RejectedSQL, match="4,001 字元的詞"):
        guard("SELECT " + "a" * 4001 + " FROM t", "postgresql")
    with pytest.raises(RejectedSQL, match="SEMANTIC_MAX_TOKEN_CHARS"):
        guard("SELECT " + "9" * 5000, "mysql")
    with pytest.raises(RejectedSQL, match="SEMANTIC_MAX_TOKEN_CHARS"):
        guard('SELECT "' + "a" * 5000 + '" FROM t', "postgresql")
    assert guard("SELECT " + "a" * 4000 + " FROM t", "postgresql")
    assert guard("SELECT '" + "a" * 50_000 + "' AS s", "postgresql")          # 字串常數預設不另限


def test_string_limit_configurable(monkeypatch):
    monkeypatch.setenv("SEMANTIC_MAX_STRING_CHARS", "1000")
    with pytest.raises(RejectedSQL, match="字串常數.*SEMANTIC_MAX_STRING_CHARS"):
        guard("SELECT '" + "a" * 1001 + "' AS s", "postgresql")


def test_inprocess_env_switch(monkeypatch):
    analysis.set_inprocess(None)
    try:
        monkeypatch.setenv("SEMANTIC_ANALYZE_INPROCESS", "1")
        assert analysis.inprocess()
        monkeypatch.setenv("SEMANTIC_ANALYZE_INPROCESS", "0")
        assert not analysis.inprocess()
        monkeypatch.delenv("SEMANTIC_ANALYZE_INPROCESS")
        assert not analysis.inprocess()           # 上線預設：工作行程
    finally:
        analysis.set_inprocess(True)


def test_compute_vetted_parse_times_out(worker, monkeypatch):
    """compute／fanout／deploy 要在本行程用語法樹：先在工作行程試解析，超過時限丟 AnalysisTimeout，不在本行程解析。"""
    monkeypatch.setenv("SEMANTIC_ANALYZE_TIMEOUT_S", "1")
    called = []
    import sqlglot
    real = sqlglot.parse_one
    monkeypatch.setattr(sqlglot, "parse_one", lambda *a, **k: called.append(1) or real(*a, **k))
    with pytest.raises(analysis.AnalysisTimeout):
        analysis.parse_one("SELECT " + " - ".join(["IF"] * 26) + " FROM t", read="postgres")
    assert called == []
    assert analysis.parse_one("SELECT a FROM t", read="postgres").sql() == "SELECT a FROM t"


def test_no_gc_calls_in_caller_process(worker, monkeypatch):
    calls = []
    for name in ("disable", "enable", "collect", "freeze"):
        monkeypatch.setattr(gc, name, lambda *a, _n=name, **k: calls.append(_n))
    guard("SELECT 1", "mysql")
    try:
        guard("SELECT " + " - ".join(["IF"] * 30), "postgresql")
    except RejectedSQL:
        pass
    assert calls == []


def test_docs_list_new_env_vars():
    deploy = (ROOT / "docs" / "deploy.md").read_text(encoding="utf-8")
    for v in ("SEMANTIC_ANALYZE_TIMEOUT_S", "SEMANTIC_ANALYZE_WORKERS", "SEMANTIC_MAX_TOKEN_CHARS",
              "SEMANTIC_MAX_STRING_CHARS", "SEMANTIC_ANALYZE_INPROCESS"):
        assert re.search(rf"`{v}`", deploy), v

"""T-067 核可時效能健檢：只看執行計畫（PG EXPLAIN 不加 ANALYZE、SQLite EXPLAIN QUERY PLAN），找大表整張掃描、給建議索引。"""
import os
import re
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, text

from semantic_mcp import Store
from semantic_mcp.check import perf_findings, perf_report, perf_warnings
from semantic_mcp.perf import analyze, sql_shape
from semantic_mcp.sources import RejectedSQL, engine, explain_plan, table_stats

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "semantic_mcp"
PG_ADMIN = os.environ.get("T067_PG_ADMIN", "postgresql+psycopg://dev:dev@localhost/postgres")


# ---------------------------------------------------------------- SQLite

def _sqlite(tmp_path: Path, n: int = 3000, index: bool = False) -> str:
    db = tmp_path / f"perf_{uuid.uuid4().hex[:6]}.db"
    con = sqlite3.connect(db)
    con.executescript("create table sales(doc text, no text, cust text, d text, amt real);"
                      "create table cust(id text, region text);")
    con.executemany("insert into sales values (?,?,?,?,?)",
                    [("S", f"{i:06d}", f"C{i % 300:03d}", f"2026{1 + i % 12:02d}01", i) for i in range(n)])
    con.executemany("insert into cust values (?,?)", [(f"C{i:03d}", "N" if i % 2 else "S") for i in range(300)])
    if index:
        con.execute("create index sales_cust on sales(cust)")
    con.commit()
    con.close()
    return f"sqlite:///{db}"


def test_sqlite_full_scan_warned_with_index_suggestion(tmp_path):
    url = _sqlite(tmp_path)
    out = analyze(url, "SELECT SUM(s.amt) FROM sales s WHERE s.cust = :c", {"c": "C001"}, dialect="sqlite",
                  min_rows_=1000)
    assert [(f["table"], f["suggest"][0]["columns"]) for f in out] == [("sales", ["cust"])], out
    assert out[0]["rows"] >= 1000 and "整張掃描" in out[0]["scan"]


def test_sqlite_no_warning_when_index_exists(tmp_path):
    url = _sqlite(tmp_path, index=True)
    assert analyze(url, "SELECT SUM(s.amt) FROM sales s WHERE s.cust = :c", {"c": "C001"}, dialect="sqlite",
                   min_rows_=1000) == []
    # 既有索引已涵蓋：就算計畫仍整張掃描（這裡用 NOT INDEXED 強迫），也不再建議
    assert analyze(url, "SELECT SUM(s.amt) FROM sales s NOT INDEXED WHERE s.cust = :c", {"c": "C001"},
                   dialect="sqlite", min_rows_=1000) == []


def test_sqlite_small_table_below_threshold_not_warned(tmp_path):
    url = _sqlite(tmp_path, n=50)
    assert analyze(url, "SELECT SUM(amt) FROM sales WHERE cust = :c", {"c": "C001"}, dialect="sqlite",
                   min_rows_=1000) == []


def test_sqlite_correlated_subquery_inner_scan(tmp_path):
    """關聯子查詢（每客戶子查詢，docs/performance.md 的 Q35 類型）：內層整張掃描用較低的門檻。"""
    url = _sqlite(tmp_path, n=3000)
    sql = "SELECT c.id, (SELECT SUM(s.amt) FROM sales s WHERE s.cust = c.id) AS v FROM cust c"
    out = analyze(url, sql, dialect="sqlite", min_rows_=10**9, loop_min_rows_=1000)
    assert [(f["table"], f["suggest"][0]["columns"]) for f in out] == [("sales", ["cust"])], out
    assert "巢狀迴圈" in out[0]["scan"]


def test_sqlite_explain_does_not_execute(tmp_path):
    url = _sqlite(tmp_path)
    bad = "SELECT abs(-9223372036854775807 - 1 - length(s.no) * 0) FROM sales s WHERE s.cust = :c"
    with pytest.raises(Exception):     # 真的執行會溢位
        sqlite3.connect(url[len("sqlite:///"):]).execute(bad.replace(":c", "'C001'")).fetchall()
    assert explain_plan(url, bad, {"c": "C001"})   # 只取計畫：不會碰到執行期錯誤


def test_sqlite_stats_and_indexes(tmp_path):
    url = _sqlite(tmp_path, n=1200, index=True)
    st = table_stats(url, ["SALES", "nope"])
    assert set(st) == {"sales"} and st["sales"]["rows"] == 1200 and ("cust",) in st["sales"]["indexes"]


# ---------------------------------------------------------------- 計畫前一定先經 guard、唯讀

@pytest.mark.parametrize("sql", ["DELETE FROM sales", "SELECT 1; DROP TABLE sales", "PRAGMA writable_schema = 1",
                                 "SELECT pg_sleep(10)"])
def test_guard_rejected_sql_is_never_explained(tmp_path, sql):
    url = _sqlite(tmp_path, n=10)
    seen = []
    event.listen(engine(url), "before_cursor_execute", lambda *a: seen.append(a[2]))
    with pytest.raises(RejectedSQL):
        explain_plan(url, sql)
    assert not any("EXPLAIN" in s.upper() for s in seen), seen
    assert sqlite3.connect(url[len("sqlite:///"):]).execute("select count(*) from sales").fetchone()[0] == 10


def test_findings_skip_rejected_sql(tmp_path):
    """check 的健檢遇到 guard 拒絕的 SQL：記成跳過，不 EXPLAIN、不出錯。"""
    from test_server import sem
    from test_store import write
    root = sem(tmp_path)
    write(root, "core/concepts/bad.yaml", {"name": "壞", "source": "db", "status": "draft",
                                           "sql": "SELECT 1; DELETE FROM orders"})
    found, skipped = perf_findings(Store(root), only={"core.bad"}, min_rows=0)
    assert found == [] and any("拒絕" in s for s in skipped), skipped


# ---------------------------------------------------------------- 語法樹的候選欄

def test_shape_candidates_and_expression_notes():
    sql = ("SELECT a.d AS doc_date, a.cust AS customer_id, a.amt AS value FROM sales a "
           "JOIN lines l ON l.doc = a.doc AND l.no = a.no "
           "WHERE a.ok = 'Y' AND a.d <= :as_of AND a.region IN :regions AND l.doc || '-' || l.no IN :keys")
    sh = sql_shape(sql, "postgresql", outputs=lambda n: n in ("doc_date", "customer_id"))
    got = {t: [c.columns for c in cs] for t, cs in sh.candidates.items()}
    assert ("region", "d") in got["sales"]            # 等號（IN 參數）在前、範圍在後；和常數比的 ok 不列
    assert ("doc", "no") in got["lines"]              # JOIN 鍵
    assert ("cust",) in got["sales"] and ("d",) in got["sales"]   # 輸出欄（compute 依它篩選）
    assert all("ok" not in cols for cols in got["sales"]) and all("amt" not in c for c in got["sales"])
    assert any("運算式" in n for n in sh.notes["lines"])


# ---------------------------------------------------------------- PostgreSQL（自己建的庫，做完 DROP）

@pytest.fixture(scope="module")
def pg():
    name = f"t067_{uuid.uuid4().hex[:8]}"
    try:
        admin = create_engine(PG_ADMIN, isolation_level="AUTOCOMMIT")
        with admin.connect() as con:
            con.execute(text(f"CREATE DATABASE {name}"))
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    url = PG_ADMIN.rsplit("/", 1)[0] + "/" + name
    setup = create_engine(url)
    with setup.begin() as con:
        con.execute(text("CREATE TABLE sales (id int primary key, cust text, d date, amt numeric)"))
        con.execute(text("INSERT INTO sales SELECT g, 'C' || (g % 500), DATE '2026-01-01' + (g % 300), g "
                         "FROM generate_series(1, 20000) g"))
        con.execute(text("CREATE TABLE cust (id text primary key, region text)"))
        con.execute(text("INSERT INTO cust SELECT 'C' || g, 'R' || (g % 5) FROM generate_series(0, 499) g"))
        con.execute(text("ANALYZE"))
    os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")
    yield url, setup
    setup.dispose()
    engine.cache_clear()
    with admin.connect() as con:
        con.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
    admin.dispose()


SQL_PG = "SELECT SUM(s.amt) FROM sales s WHERE s.cust = :c AND s.d <= :as_of"


def test_pg_full_scan_warned_then_not_after_index(pg):
    url, setup = pg
    out = analyze(url, SQL_PG, {"c": "C7"}, dialect="postgresql", min_rows_=10_000)
    assert [(f["table"], f["suggest"][0]["columns"]) for f in out] == [("sales", ["cust", "d"])], out
    assert out[0]["rows"] == 20000
    with setup.begin() as con:
        con.execute(text("CREATE INDEX sales_cust_idx ON sales (cust)"))
        con.execute(text("ANALYZE sales"))
    try:
        assert analyze(url, SQL_PG, {"c": "C7"}, dialect="postgresql", min_rows_=10_000) == []
        assert ("cust",) in table_stats(url, ["sales"])["sales"]["indexes"]
    finally:
        with setup.begin() as con:
            con.execute(text("DROP INDEX sales_cust_idx"))
            con.execute(text("ANALYZE sales"))


def test_pg_explain_read_only_and_not_executed(pg):
    url, _ = pg
    seen = []
    eng = engine(url)
    listener = lambda conn, cur, stmt, *a: seen.append(stmt)   # noqa: E731
    event.listen(eng, "before_cursor_execute", listener)
    try:
        # 真的執行會除以零；只取計畫就不會
        scans = explain_plan(url, "SELECT s.amt / (s.id - s.id) FROM sales s WHERE s.cust = :c", {"c": "C1"})
    finally:
        event.remove(eng, "before_cursor_execute", listener)
    assert scans and scans[0]["relation"] == "sales" and scans[0]["full"]
    i = next(k for k, s in enumerate(seen) if "EXPLAIN" in s)
    assert seen[i - 1].strip() == "SET TRANSACTION READ ONLY"
    assert "ANALYZE" not in seen[i].upper().split("SELECT")[0]
    with pytest.raises(Exception, match="division by zero"):
        with eng.connect() as con:
            con.execute(text("SELECT s.amt / (s.id - s.id) FROM sales s")).fetchall()


def test_pg_nested_loop_inner_scan(pg):
    url, setup = pg
    sql = "SELECT c.id, (SELECT SUM(s.amt) FROM sales s WHERE s.cust = c.id) AS v FROM cust c"
    out = analyze(url, sql, dialect="postgresql", min_rows_=10**9, loop_min_rows_=1000)
    assert [(f["table"], f["suggest"][0]["columns"]) for f in out] == [("sales", ["cust"])], out
    assert "巢狀迴圈" in out[0]["scan"]


# ---------------------------------------------------------------- 核可、evaluate：只多警告

def test_approve_result_unchanged_only_adds_perf_warning(tmp_path, monkeypatch):
    from test_governance import as_user, gov, setup
    results = {}
    for flag in ("off", "on"):
        (tmp_path / flag).mkdir()
        root = setup(tmp_path / flag)
        if flag == "on":
            monkeypatch.setenv("SEMANTIC_PERF_MIN_ROWS", "1")
        else:
            monkeypatch.setenv("SEMANTIC_PERF_MIN_ROWS", "1000000")
        carol = gov(root, "carol")
        carol.update("orders_by_cust", {"description": "新說明"})
        r1 = gov(root, "alice").approve("orders_by_cust")
        r2 = as_user(gov(root, "alice"), "bob").approve("orders_by_cust")
        results[flag] = (r1, r2)
    off, on = results["off"], results["on"]
    for a, b in zip(off, on):
        assert {k: v for k, v in b.items() if k != "perf_warnings"} == a
    assert on[1]["ok"] and on[1]["effective"]
    assert "perf_warnings" not in off[1]
    assert any("orders (cust)" in w for w in on[1]["perf_warnings"]), on[1]
    assert any("orders (cust)" in w for w in on[0]["perf_warnings"])


def test_evaluate_and_check_report_perf_warning(tmp_path, monkeypatch, capsys):
    from test_governance import gov, setup
    from semantic_mcp.check import main
    root = setup(tmp_path)
    monkeypatch.setenv("SEMANTIC_PERF_MIN_ROWS", "1")
    monkeypatch.setenv("SEMANTIC_PACKAGE", "core")
    ev = gov(root).evaluate()
    assert any("core.orders_by_cust" in w and "orders (cust)" in w for w in ev["perf_warnings"]), ev
    assert main(root, root.parent / "eval" / "questions.yaml") == 0
    out = capsys.readouterr().out
    assert re.search(r"^! core\.orders_by_cust: sql 效能：整張掃描 orders", out, re.M), out
    assert perf_warnings(Store(root), only={"core.intake"}) == []


# ---------------------------------------------------------------- perf-report

def test_perf_report_markdown(tmp_path):
    from test_server import sem
    md = perf_report(Store(sem(tmp_path)), min_rows=1)
    assert md.startswith("# 建議索引清單（core、sales）")
    assert "| core.db | orders | cust |" in md and "CREATE INDEX ON orders (cust);" in md


def test_perf_report_cli_core():
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "SEMANTIC_ALLOW_DEV_URL": "1", "SEMANTIC_ALLOW_SUPERUSER": "1"}
    p = subprocess.run([sys.executable, "-m", "semantic_mcp", "perf-report", "--semantics", str(ROOT / "semantics"),
                        "--min-rows", "1000"], capture_output=True, text=True, env=env, cwd=ROOT, timeout=120)
    if p.returncode != 0 and "connect" in p.stderr.lower():
        pytest.skip("erp_mock 連不上")
    assert p.returncode == 0, p.stderr
    assert "CREATE INDEX ON coptc (tc004);" in p.stdout and "CREATE INDEX ON acrta (ta004);" in p.stdout, p.stdout


# ---------------------------------------------------------------- 靜態：方言 SQL 只在 sources.py

def test_explain_sql_only_in_sources():
    from test_generic_verify import _code_only
    for p in SRC.glob("*.py"):
        if p.name == "sources.py":
            continue
        code = _code_only(p.read_text(encoding="utf-8")).upper()
        assert not re.search(r"EXPLAIN\s*(\(|QUERY\s+PLAN|SELECT|\\N)", code), p.name
        for w in ("PG_CLASS", "PG_INDEX", "SQLITE_STAT1", "PRAGMA_INDEX"):
            assert w not in code, (p.name, w)
    perf = (SRC / "perf.py").read_text(encoding="utf-8")
    assert "create index" not in _code_only(perf).lower()

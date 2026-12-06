"""T-021：T-017／T-018／T-019 驗收第三輪（V3-01～V3-10）與 T-020 驗收（T20V-1～4）的修正；SQLite 雙引號字串。

驗收者的對抗測試在 tests/test_t017_t018_t019_verify.py、tests/test_t020_verify.py（修好後已拿掉 xfail）；
這裡補實作者自己的邊界測試。PostgreSQL erp_mock 只讀（連不上就 skip）。
"""
import json
import os
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.audit import AuditLog
from semantic_mcp.auth import AuthTable, ToolHook, hash_token
from semantic_mcp.check import _DATE_LITERAL
from semantic_mcp.compute import Computer
from semantic_mcp.governance import Governance
from semantic_mcp.masking import masked_columns
from semantic_mcp.sources import _split_name, readable_columns, run, safe_error, time_bound, time_bucket
from semantic_mcp.store import norm_sql
from sqlglot import exp
from test_governance import setup
from test_store import write
from test_t012_verify import _auth
from test_t015_safety import _PgErr, _wrapped
from test_t017 import rows

PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"
OK = {"status": "approved"}
S = {"td011"}


def _pg_ok() -> bool:
    try:
        run(PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


needs_pg = pytest.mark.skipif(not _pg_ok(), reason="PostgreSQL mock 沒有啟動")


# ====================================================================== V3-01 錯誤訊息的數字

@pytest.mark.parametrize("state", ["XX000", "58P01", "0A000", "21000", "2F005", "P0001"])
def test_non_name_errors_carry_no_numbers(state):
    out = safe_error(_wrapped(_PgErr("value 1771000 at 17710.5", state), "SELECT 1"))
    assert f"SQLSTATE {state}" in out
    assert not any(ch.isdigit() for ch in out.split("（SQLSTATE")[0]), out


def test_name_errors_keep_numbers_for_agent():
    out = safe_error(_wrapped(_PgErr("column t2.c1 does not exist", "42703"), "SELECT t2.c1 FROM t2"))
    assert "t2.c1" in out


# ====================================================================== V3-02 snapshot＋period

def _snap_db(tmp_path: Path):
    db = tmp_path / "s.db"
    con = sqlite3.connect(db)
    con.executescript("""
        create table bal(snap text, cust text, amt real);
        insert into bal values ('2026-07-31','A',10),('2026-07-31','B',20),('2026-08-31','A',11),
          ('2026-08-31','B',21),('2026-09-30','A',12),('2026-09-30','B',22),('2026-10-31','A',13);
        create table ev(d text, cust text, amt real);
        insert into ev values ('2026-09-10','A',5),('2026-10-05','B',7),('2026-11-20','A',9);
    """)
    con.commit()
    con.close()
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "dev_url": f"sqlite:///{db}",
                                   **OK})
    write(r, "s/types/ymd.yaml", {"name": "日", "format": "YYYY-MM-DD", **OK})
    write(r, "s/tables/bal.yaml", {"name": "月底餘額", "source": "db", "physical": "bal", "grain": "一筆",
                                   "keys": ["snap", "cust"], **OK})
    write(r, "s/tables/ev.yaml", {"name": "事件", "source": "db", "physical": "ev", "grain": "一筆", "keys": ["d"], **OK})
    write(r, "s/fields/ev_d.yaml", {"name": "事件日", "table": "ev", "column": "d", "meaning": "m",
                                    "semantic_type": "ymd", **OK})
    meta = {"definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], **OK}
    # 快照日欄由 sql 產生（不是 time_field 的實體欄）：只取期間內最後一個快照日
    write(r, "s/metrics/balance.yaml", {
        "name": "餘額", "source": "db", "time_field": "ev_d", "uses": ["bal"], "additivity": "snapshot",
        "sql": "SELECT b.snap AS snapshot_date, b.cust, b.amt AS value FROM bal b WHERE b.snap <= :as_of",
        "outputs": [{"column": "snapshot_date", "type": "ymd"}, {"column": "cust"}, {"column": "value"}],
        "snapshot_mode": "last", **meta})   # T-053：存量型必須宣告（＝原本推斷值）
    # 事件日＋:as_of：期末那天的存量就是整個結果
    write(r, "s/metrics/recent.yaml", {
        "name": "近 60 天有事件的客戶", "source": "db", "time_field": "ev_d", "uses": ["ev"], "additivity": "snapshot",
        "aggregate": "count_distinct", "value_column": "cust",
        "sql": "SELECT e.d, e.cust FROM ev e WHERE e.d > date(:as_of, '-60 days') AND e.d <= :as_of",
        "outputs": [{"column": "d", "type": "ymd"}, {"column": "cust"}], "snapshot_mode": "as_of", **meta})
    # 一般指標也用 :as_of：和存量型一起算時，兩個基準日要分開綁
    write(r, "s/metrics/ev_amt.yaml", {
        "name": "事件金額", "source": "db", "time_field": "ev_d", "uses": ["ev"],
        "sql": "SELECT e.d, e.cust, e.amt AS value FROM ev e WHERE e.d < :as_of",
        "outputs": [{"column": "d", "type": "ymd"}, {"column": "cust"}, {"column": "value"}], **meta})
    # 逐期流量（D-064）
    write(r, "s/metrics/churn.yaml", {
        "name": "流失", "source": "db", "time_field": "ev_d", "uses": ["ev"], "additivity": "per_period",
        "sql": "SELECT e.d, e.cust, 1 AS value FROM ev e",
        "outputs": [{"column": "d", "type": "ymd"}, {"column": "cust"}, {"column": "value"}], **meta})
    s = Store(r)
    assert s.errors() == [], s.errors()
    return s


@pytest.fixture
def snap(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    return _snap_db(tmp_path)


def test_snapshot_quarter_takes_last_snapshot_not_sum(snap):
    c = Computer(snap, "s", today="2026-12-01")
    q = c.compute("balance", period="2026Q3")
    assert rows(q) == [[34.0]]                                   # 9/30：12＋22，不是 7、8、9 月相加
    assert rows(c.compute("balance", period="2026-09")) == [[34.0]]
    assert q["params"]["as_of"] == "2026-09-30"
    assert any("2026-09-30" in a and "最後一個快照日" in a for a in q["applied"])
    assert rows(c.compute("balance", period="2026-09", group_by=["cust"])) == [["A", 12.0], ["B", 22.0]]


def test_snapshot_period_beyond_today_binds_today(snap):
    r = Computer(snap, "s", today="2026-10-15").compute("balance", period="2026Q4")
    assert r["params"]["as_of"] == "2026-10-15" and rows(r) == [[None]]   # 10/15 還沒有 10 月底快照


def test_event_date_snapshot_evaluated_at_period_end(snap):
    c = Computer(snap, "s", today="2026-12-01")
    r = c.compute("recent", period="2026-10")
    assert rows(r) == rows(Computer(snap, "s", today="2026-10-31").compute("recent")) == [[2]]
    assert any("期末那天的存量" in a for a in r["applied"])


def test_snapshot_ratio_with_today_metric_binds_two_dates(snap):
    r = Computer(snap, "s", today="2026-12-01").compute("ev_amt", period="2026Q3", ratio_to="balance")
    assert r["params"]["as_of"] == "2026-12-01" and r["params"]["as_of_end"] == "2026-09-30"
    assert rows(r) == [[5.0, 34.0, 5.0 / 34.0]]


# ====================================================================== V3-08 per_period

def test_per_period_refuses_multi_bucket_period(snap):
    c = Computer(snap, "s", today="2026-12-01")
    assert rows(c.compute("churn", period="2026-10")) == [[1]]
    for kw in ({"period": "2026Q4"}, {}, {"period": "2026-09..2026-10"}, {"group_by": ["quarter"]}):
        e = c.compute("churn", **kw)
        assert "error" in e and "per_period" in e["error"], (kw, e)
    assert rows(c.compute("churn", period="2026Q4", group_by=["month"])) == [["202610", 1], ["202611", 1]]
    e = c.compute("ev_amt", period="2026Q3", ratio_to="churn")
    assert "error" in e and "per_period" in e["error"]


def test_per_period_value_is_recognised_by_store(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    s = _snap_db(tmp_path)
    assert s.objects["s.churn"].additivity == "per_period" and s.objects["s.churn"].period_grain == "month"
    write(tmp_path / "sem", "s/metrics/bad.yaml", {"name": "x", "source": "db", "sql": "SELECT 1 AS value",
                                                   "additivity": "per_month"})
    assert any("bad" in str(p) for p in Store(tmp_path / "sem").errors())


# ====================================================================== V3-03 表名解析

@pytest.mark.parametrize("name,want", [
    ("coptd", ("", False, "coptd", False)),
    ("COPTD", ("", False, "COPTD", False)),
    ("public.coptd", ("public", False, "coptd", False)),
    ('"Sch"."My ""T"""', ("Sch", True, 'My "T"', True)),
])
def test_split_name(name, want):
    assert _split_name(name) == want


@needs_pg
def test_readable_columns_resolves_case_and_schema():
    got = readable_columns(PG, [("COPTD", "TD011"), ("public.coptd", "td011"), ('"COPTD"', "td011"),
                                ("nope", "x"), ("coptd", "nope")])
    assert list(got) == [("COPTD", "TD011"), ("public.coptd", "td011")]
    assert got.unresolved == [('"COPTD"', "td011"), ("nope", "x"), ("coptd", "nope")]


# ====================================================================== V3-04 table／source 參數

@pytest.fixture
def hook(tmp_path):
    root = setup(tmp_path)
    p = _auth(tmp_path / "auth.yaml", [{"name": "sam", "token_sha256": hash_token("t-sam"), "read": ["sales"]}])
    return ToolHook("sales", None, AuthTable.load(p), Governance(root, "sales", user=None))


def test_physical_table_names_are_not_denied(hook):
    assert hook.check("describe_source", {"table": "public.coptd"}, "sam") is None   # schema 不是語意包
    assert hook.check("describe_source", {"table": "coptd"}, "sam") is None
    assert hook.check("list_functions", {"input_type": "core.ctype"}, "sam")["denied"]


def test_describe_source_hides_tables_of_unreadable_packages(hook):
    out = hook._filter("describe_source", {"tables": [{"table": "core.orders"}, {"table": "sales.x"}]}, "sam")
    assert out["tables"] == [{"table": "sales.x"}]


# ====================================================================== V3-05／06 視窗

@pytest.mark.parametrize("sql,cols,want", [
    ("SELECT td001, ROW_NUMBER() OVER (PARTITION BY td011 ORDER BY td001) AS r FROM coptd", ["td001", "r"], [1]),
    ("SELECT td001, LAG(td001) OVER (ORDER BY td011 DESC) AS p FROM coptd", ["td001", "p"], [1]),
    ("SELECT td001, COUNT(*) OVER (PARTITION BY td001) AS n FROM coptd", ["td001", "n"], []),
    ("SELECT td001, SUM(td008) OVER (ORDER BY td001) AS s FROM coptd", ["td001", "s"], []),
])
def test_window_partition_and_order(sql, cols, want):
    assert masked_columns(sql, "postgresql", S, cols) == want


# ====================================================================== V3-07 時分秒在前的格式

@pytest.mark.parametrize("fmt", ["hh:mm:ss YYYY-MM-DD", "YYYY-hh-MM-DD", "YYYY-MM-ssDD"])
def test_time_prefix_formats_rejected_everywhere(fmt):
    with pytest.raises(ValueError):
        time_bound("sqlite", date(2026, 11, 1), fmt)
    with pytest.raises(ValueError):
        time_bucket(exp.column("d"), "month", fmt)


def test_time_suffix_format_still_ok():
    assert time_bound("sqlite", date(2026, 11, 1), "YYYY-MM-DD hh:mm:ss") == "2026-11-01"


# ====================================================================== V3-09 寫死日期

@pytest.mark.parametrize("sql,hit", [
    ("SELECT 1 FROM t WHERE d >= '2026-12-01'", True),
    ("SELECT 1 FROM t WHERE d < '2026-12-01 00:00:00'", True),
    ("SELECT 1 FROM t WHERE rgdt <= '1151130'", True),
    ("SELECT 1 FROM t WHERE rgdt <= '115/11/30'", True),
    ("SELECT make_date(2026, 12, 1)", True),
    ("SELECT 1 FROM t WHERE code = '1234567'", False),
    ("SELECT 1 FROM t WHERE d < :as_of", False),
])
def test_hardcoded_date_patterns(sql, hit):
    assert bool(_DATE_LITERAL.search(sql)) is hit


# ====================================================================== V3-10 users: []

def test_empty_users_fails_closed_and_audits(tmp_path, capsys):
    p = _auth(tmp_path / "a.yaml", [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["core"]}])
    t = AuthTable.load(p)
    ToolHook("core", AuditLog(tmp_path / "audit.jsonl"), t, None)
    assert t.verify("t-a").name == "a"
    p.write_text("users: []\n", encoding="utf-8")
    os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 9_000_000_000))
    assert t.verify("t-a") is None and t.lookup("a") is None
    recs = [json.loads(x) for x in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in recs] == ["config_error"] and "fail closed" in recs[0]["error"]
    _auth(p, [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["core"]}])
    assert t.verify("t-a").name == "a"                       # 好檔回來就恢復


# ====================================================================== SQLite 雙引號字串、T20V-1／2

def test_sqlite_double_quoted_string_equals_single():
    frag = norm_sql("ok = 'Y'", "sqlite")
    assert frag in norm_sql('SELECT a FROM t WHERE t.ok = "Y"', "sqlite")
    assert norm_sql("ok IN ('Y', 'N')", "sqlite") in norm_sql('SELECT a FROM t WHERE ok IN ("Y", "N")', "sqlite")
    assert frag not in norm_sql('SELECT a FROM t WHERE ok = "Y"', "postgresql")   # PG：雙引號是識別字
    assert frag not in norm_sql('SELECT a FROM t WHERE ok = "Y"')
    assert norm_sql("memo <> ''", "sqlite") in norm_sql('SELECT a FROM t WHERE "memo" <> \'\'', "sqlite")


def test_sqlite_double_quote_rule_coverage_in_store(tmp_path):
    root = setup(tmp_path)
    write(root, "core/sources/db.yaml", {"name": "資料庫", "type": "database", "dialect": "sqlite"})
    from test_governance import NEW_CONCEPT
    write(root, "core/concepts/vip.yaml", {**NEW_CONCEPT, "sql": 'SELECT DISTINCT cust FROM orders WHERE ok = "Y"',
                                           "status": "approved"})
    assert not [p for p in Store(root).errors() if "confirmed" in p.message]


def test_postgres_dialect_reads_dollar_and_e_strings():
    frag = norm_sql("ok = 'Y'", "postgresql")
    assert frag in norm_sql("SELECT a FROM t WHERE memo <> $$x -- y$$ AND ok = 'Y'", "postgresql")
    assert frag in norm_sql("SELECT a FROM t WHERE memo <> E'it\\'s' AND ok = E'Y'", "postgresql")
    assert frag not in norm_sql("SELECT a FROM t /* a /* b */ AND ok = 'Y' */", "postgresql")
    assert frag in norm_sql("SELECT a FROM t /* a /* b */ c */ WHERE ok = 'Y'", "postgresql")


def test_unknown_dialect_ambiguous_sql_fails_closed():
    s = norm_sql("SELECT a FROM t WHERE memo <> $$x$$ AND ok = 'Y'")
    assert "ok = 'y'" not in s and s.startswith("\x00")
    assert "ok = 'y'" in norm_sql("SELECT a FROM t WHERE ok = 'Y'")


def test_quoted_identifiers():
    assert "ok = 'y'" not in norm_sql('SELECT cust AS "ok = \'Y\'" FROM orders')
    assert norm_sql('"Order Date" > 1') in norm_sql('SELECT 1 FROM t WHERE "Order Date" > 1')
    assert norm_sql("tg023 = 'Y'") in norm_sql('SELECT 1 FROM t g WHERE g."tg023"=\'Y\'')

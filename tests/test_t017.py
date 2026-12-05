"""T-017：compute 不跨 Source JOIN、時間戳格式的期間條件、草稿規則與草稿指標一起檢查 sql_any。"""
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.check import draft_rule_problems
from semantic_mcp.compute import Computer
from semantic_mcp.governance import Governance
from semantic_mcp.sources import run, time_bound
from test_store import write

OK = {"status": "approved"}
PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"


def meta(name):
    return {"definition": f"{name}的定義", "not_": ["別的東西"], "examples": [{"question": "q", "correct": "c"}], **OK}


def rows(r):
    assert "error" not in r, r
    return r["rows"]


def _db(path: Path, script: str) -> str:
    con = sqlite3.connect(path)
    con.executescript(script)
    con.commit()
    con.close()
    return f"sqlite:///{path}"


@pytest.fixture
def two(tmp_path, monkeypatch):
    """兩個 Source：shop（訂單、門市）與 crm（客戶）。客戶代號同一個語意型別，但在不同資料庫。
    訂單時間是 'YYYY-MM-DD hh:mm:ss' 字串。"""
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    shop = _db(tmp_path / "shop.db", """
        create table orders(id integer, cust text, store text, at text, amt real);
        create table stores(code text, city text);
        insert into stores values ('S1','北市'),('S2','高市');
        insert into orders values
          (1,'C1','S1','2026-10-31 23:59:59',1),(2,'C1','S1','2026-11-01 00:00:00',10),
          (3,'C2','S2','2026-11-15 12:30:00',100),(4,'C2','S1','2026-11-30 23:59:59',1000),
          (5,'C1','S2','2026-12-01 00:00:00',10000);
    """)
    crm = _db(tmp_path / "crm.db", """
        create table customers(no text, region text);
        insert into customers values ('C1','北區'),('C2','南區');
    """)
    r = tmp_path / "sem"
    write(r, "biz/package.yaml", {"description": "兩個系統"})
    write(r, "biz/sources/shop.yaml", {"name": "門市系統", "type": "database", "dialect": "sqlite", "dev_url": shop, **OK})
    write(r, "biz/sources/crm.yaml", {"name": "客戶系統", "type": "database", "dialect": "sqlite", "dev_url": crm, **OK})
    write(r, "biz/types/cust_id.yaml", {"name": "客戶代號", **OK})
    write(r, "biz/types/store_code.yaml", {"name": "門市代號", **OK})
    write(r, "biz/types/ts.yaml", {"name": "時間戳", "format": "YYYY-MM-DD hh:mm:ss", **OK})
    write(r, "biz/tables/orders.yaml", {"name": "訂單", "source": "shop", "physical": "orders", "grain": "一張訂單",
                                        "keys": ["id"], **OK})
    write(r, "biz/tables/stores.yaml", {"name": "門市", "source": "shop", "physical": "stores", "grain": "一間門市",
                                        "keys": ["code"], **OK})
    write(r, "biz/tables/customers.yaml", {"name": "客戶", "source": "crm", "physical": "customers",
                                           "grain": "一位客戶", "keys": ["no"], **OK})
    for fid, t, c, extra in [
        ("order_cust", "orders", "cust", {"semantic_type": "cust_id"}),
        ("order_store", "orders", "store", {"semantic_type": "store_code"}),
        ("order_at", "orders", "at", {"semantic_type": "ts"}),
        ("store_code_key", "stores", "code", {"semantic_type": "store_code"}),
        ("store_city", "stores", "city", {}),
        ("cust_no", "customers", "no", {"semantic_type": "cust_id"}),
        ("cust_region", "customers", "region", {}),
    ]:
        write(r, f"biz/fields/{fid}.yaml", {"name": fid, "table": t, "column": c, "meaning": fid, **extra, **OK})
    # 跨資料庫的關聯即使宣告成 n-1，compute 也不能沿它 JOIN
    write(r, "biz/relations/order_customer.yaml", {"name": "訂單 → 客戶", "from_fields": ["order_cust"],
                                                   "to_fields": ["cust_no"], "cardinality": "n-1", "use_when": "x",
                                                   **OK})
    write(r, "biz/metrics/sales.yaml", {
        "name": "銷售額", "source": "shop", "time_field": "order_at", "uses": ["orders"], "value_column": "amt",
        "sql": "SELECT o.at, o.cust, o.store, o.amt FROM orders o",
        "outputs": [{"column": "at", "type": "ts"}, {"column": "cust", "type": "cust_id"},
                    {"column": "store", "type": "store_code"}, {"column": "amt"}], **meta("銷售額")})
    store = Store(r)
    assert store.errors() == [], "\n".join(map(str, store.errors()))
    return Computer(store, "biz", today="2026-12-01"), shop


# ------------------------------------------------------------ 不跨 Source

def test_dimensions_stay_in_metric_source(two):
    c, _ = two
    dims = {d["id"] for d in c.list_dimensions("sales")["dimensions"]}
    assert "store_city" in dims                       # 同一個 Source 的表照常可用
    assert "cust_region" not in dims and "cust_no" not in dims
    r = c.compute("sales", group_by=["store_city"])
    assert rows(r) == [["北市", 1011.0], ["高市", 10100.0]]
    assert "customers" not in r["sql"]


def test_cross_source_dimension_has_clear_error(two):
    c, _ = two
    for dim in ("cust_region", "biz.cust_region"):
        r = c.compute("sales", group_by=[dim])
        assert "error" in r
        assert "biz.crm" in r["error"] and "biz.shop" in r["error"] and "分兩次 compute" in r["error"]
    r = c.compute("sales", filters={"cust_region": "北區"})
    assert "分兩次 compute" in r["error"]
    # 指標自己的輸出欄（鍵欄）仍可分組：跨系統時以共同的鍵各算一次
    assert rows(c.compute("sales", group_by=["cust"])) == [["C1", 10011.0], ["C2", 1100.0]]


# ------------------------------------------------------------ 時間戳格式

def test_time_bound_ignores_time_of_day_part():
    d = date(2026, 11, 1)
    assert time_bound("sqlite", d, "YYYY-MM-DD hh:mm:ss") == "2026-11-01"
    assert time_bound("sqlite", d, "YYYY/MM/DD HH:MM:SS") == "2026/11/01"
    assert time_bound("sqlite", d, "YYYYMMDDhhmmss") == "20261101"
    assert time_bound("sqlite", d, "YYYYMM") == "202611"
    assert time_bound("sqlite", d, "YYYY-MM-DD") == "2026-11-01"
    assert time_bound("postgresql", d, "", "date") == d


def test_string_timestamp_period_sqlite(two):
    c, url = two
    r = c.compute("sales", period="202611")
    gold = run(url, "SELECT SUM(amt) FROM orders WHERE at >= '2026-11-01 00:00:00' AND at < '2026-12-01 00:00:00'")
    assert rows(r) == [[gold[1][0][0]]] == [[1110.0]]
    assert r["params"]["cur_from"] == "2026-11-01" and r["params"]["cur_to"] == "2026-12-01"
    assert rows(c.compute("sales", period="20261130")) == [[1000.0]]
    assert rows(c.compute("sales", period="2026Q4", group_by=["month"])) == [
        ["202610", 1.0], ["202611", 1110.0], ["202612", 10000.0]]
    assert rows(c.compute("sales", period="2026-11", group_by=["day"]))[-1] == ["20261130", 1000.0]


def _pg_ok() -> bool:
    try:
        run(PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


VALUES = ("(VALUES (timestamp '2026-10-31 23:59:59', 1), (timestamp '2026-11-01 00:00:00', 10), "
          "(timestamp '2026-11-30 23:59:59', 100), (timestamp '2026-12-01 00:00:00', 1000)) AS t(at, amt)")


@pytest.fixture
def pg(tmp_path, monkeypatch):
    """PostgreSQL：原生 timestamp 與 'YYYY-MM-DD hh:mm:ss' 文字兩種時間欄（資料用 VALUES，不動 mock 的表）。"""
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    if not _pg_ok():
        pytest.skip("PostgreSQL mock 沒有啟動（tools/dev-setup.sh）")
    r = tmp_path / "sem"
    write(r, "pgx/package.yaml", {"description": "PG 時間戳"})
    write(r, "pgx/sources/pg.yaml", {"name": "PG", "type": "database", "dialect": "postgresql", "dev_url": PG, **OK})
    write(r, "pgx/types/native_ts.yaml", {"name": "原生時間戳", "base": "date", **OK})
    write(r, "pgx/types/text_ts.yaml", {"name": "文字時間戳", "format": "YYYY-MM-DD hh:mm:ss", **OK})
    write(r, "pgx/tables/events.yaml", {"name": "事件", "source": "pg", "physical": "events", "grain": "一筆",
                                        "keys": ["id"], **OK})
    write(r, "pgx/fields/ev_native.yaml", {"name": "ev_native", "table": "events", "column": "at",
                                           "meaning": "m", "semantic_type": "native_ts", **OK})
    write(r, "pgx/fields/ev_text.yaml", {"name": "ev_text", "table": "events", "column": "at_text",
                                         "meaning": "m", "semantic_type": "text_ts", **OK})
    write(r, "pgx/metrics/native_amt.yaml", {
        "name": "原生", "source": "pg", "time_field": "ev_native", "value_column": "amt", "uses": ["events"],
        "sql": f"SELECT t.at, t.amt FROM {VALUES}",
        "outputs": [{"column": "at", "type": "native_ts"}, {"column": "amt"}], **meta("原生")})
    write(r, "pgx/metrics/text_amt.yaml", {
        "name": "文字", "source": "pg", "time_field": "ev_text", "value_column": "amt", "uses": ["events"],
        "sql": f"SELECT to_char(t.at, 'YYYY-MM-DD HH24:MI:SS') AS at_text, t.amt FROM {VALUES}",
        "outputs": [{"column": "at_text", "type": "text_ts"}, {"column": "amt"}], **meta("文字")})
    store = Store(r)
    assert store.errors() == [], "\n".join(map(str, store.errors()))
    return Computer(store, "pgx", today="2026-12-01")


@pytest.mark.parametrize("metric", ["native_amt", "text_amt"])
def test_timestamp_period_postgresql(pg, metric):
    assert [[float(x) for x in r] for r in rows(pg.compute(metric, period="202611"))] == [[110.0]]
    assert [[float(x) for x in r] for r in rows(pg.compute(metric, period="20261130"))] == [[100.0]]
    got = rows(pg.compute(metric, period="2026Q4", group_by=["month"]))
    assert [[a, float(b)] for a, b in got] == [["202610", 1.0], ["202611", 110.0], ["202612", 1000.0]]


# ------------------------------------------------------------ 草稿規則先檢查

def _rules_pkg(tmp_path):
    r = tmp_path / "sem"
    write(r, "lib/package.yaml", {"description": "x"})
    write(r, "lib/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite"})   # 草稿：只檢查語法
    write(r, "lib/tables/loans.yaml", {"name": "借閱", "source": "db", "physical": "loans", "grain": "一筆", **OK})
    write(r, "lib/metrics/fees.yaml", {"name": "借閱費", "source": "db", "uses": ["loans"],
                                       "sql": "SELECT fee AS value FROM loans"})            # 草稿指標
    write(r, "lib/metrics/ok_fees.yaml", {"name": "有效借閱費", "source": "db", "uses": ["loans"],
                                          "sql": "SELECT l.fee AS value FROM loans l WHERE l.ok = 'Y'"})
    write(r, "lib/rules/ok_only.yaml", {"name": "只算有效借閱", "statement": "ok = 'Y' 才算",
                                        "applies_to": ["loans"], "sql_any": ["ok = 'Y'"]})   # 草稿規則
    return r


def test_draft_rule_checked_against_draft_metric(tmp_path):
    store = Store(_rules_pkg(tmp_path))
    assert not [p for p in store.errors() if "ok_only" in p.message]     # 草稿規則不擋
    probs = draft_rule_problems(store)
    assert [(p.where, p.level) for p in probs] == [("lib.fees", "warning")]
    assert "lib.ok_only" in probs[0].message and "ok = 'Y'" in probs[0].message
    assert draft_rule_problems(store, only={"lib.ok_fees"}) == []
    assert len(draft_rule_problems(store, only={"lib.ok_only"})) == 1


def test_check_and_propose_report_draft_rule(tmp_path, capsys, monkeypatch):
    from semantic_mcp.check import main
    root = _rules_pkg(tmp_path)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")       # 草稿 Source 不連線：只看驗證與提醒
    main(root, None)
    out = capsys.readouterr().out
    assert "草稿規則 lib.ok_only" in out and "lib.fees" in out
    g = Governance(root, "lib", user="builder")
    res = g.propose("metric", "late_fees", {"name": "逾期費", "source": "db", "uses": ["loans"],
                                            "sql": "SELECT fee AS value FROM loans WHERE late = 1"})
    assert res.get("ok"), res
    assert any("草稿規則 lib.ok_only" in w for w in res["warnings"])
    res = g.propose("rule", "late_only", {"name": "只算逾期", "statement": "late = 1",
                                          "applies_to": ["loans"], "sql_any": ["late = 1"]})
    assert res.get("ok"), res
    assert any(w.startswith("lib.fees:") and "lib.late_only" in w for w in res["warnings"])
    assert not any("lib.late_fees" in w for w in res["warnings"])

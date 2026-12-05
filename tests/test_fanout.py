"""函式池 fan-out（T-004，H-003 R1–R7，architecture 3.7）。

兩個 SQLite 檔當兩個 Source：crm.db（客戶）與 erp.db（訂單、明細、退款），測跨資料庫串接。
"""
import json
import sqlite3

import pytest

from semantic_mcp import Store
from semantic_mcp.fanout import fanout, plan

from test_store import write

OK = {"status": "approved", "provenance": [{"source": "human", "by": "test", "at": "2026-12-05", "confidence": "high"}]}


def db(path, ddl: str, rows: dict[str, list[tuple]]):
    con = sqlite3.connect(path)
    con.executescript(ddl)
    for table, rs in rows.items():
        con.executemany(f"insert into {table} values ({','.join('?' * len(rs[0]))})", rs)
    con.commit()
    con.close()


def fn(root, id, source, params, outputs, sql, status="approved"):
    data = {"name": id, "source": source, "sql": sql, "status": status,
            "params": [{"name": n, "type": t} for n, t in params],
            "outputs": [{"column": c, "type": t} for c, t in outputs]}
    if status == "approved":
        data["provenance"] = OK["provenance"]
    write(root, f"core/functions/{id}.yaml", data)


@pytest.fixture
def pool(tmp_path):
    """tmp_path/semantics 是語意；tmp_path/crm.db、erp.db 是兩個資料庫（dev_url 以 semantics 的上一層為基準）。"""
    db(tmp_path / "crm.db", "create table cust(id text, region text);", {"cust": [
        ("C1", "N"), ("C2", "N"), ("C2", "N"),           # C2 重複兩列 → 傳下去只算一次
        (None, "N"),                                      # None 不往下傳
        ("C3", "S")]})
    db(tmp_path / "erp.db", """
        create table ord(k text, cust text);
        create table item(ord text, item text);
        create table price(cust text, item text, p int);
        create table refund(ord text);""", {
        "ord": [("O1", "C1"), ("O2", "C1"), ("O3", "C2"), ("O4", "C3")],
        "item": [("O1", "I1"), ("O2", "I1"), ("O3", "I2"), ("O4", "I3")],
        "price": [("C1", "I1", 10), ("C2", "I2", 20), ("C2", "I1", 30), ("C3", "I3", 40)],
        "refund": [("O1",)]})
    root = tmp_path / "semantics"
    write(root, "core/sources/crm.yaml", {"name": "CRM", "type": "database", "dialect": "sqlite",
                                          "dev_url": "sqlite:///crm.db", **OK})
    write(root, "core/sources/erp.yaml", {"name": "ERP", "type": "database", "dialect": "sqlite",
                                          "dev_url": "sqlite:///erp.db", **OK})
    for t in ["region_code", "customer_id", "order_key", "item_no", "warehouse_id"]:
        write(root, f"core/types/{t}.yaml", {"name": t, **OK})
    fn(root, "customers_by_region", "crm", [("regions", "region_code")], [("customer_id", "customer_id")],
       "select id as customer_id, region from cust where region in :regions")
    fn(root, "orders_by_customer", "erp", [("customers", "customer_id")],
       [("order_key", "order_key"), ("customer_id", "customer_id")],
       "select k as order_key, cust as customer_id from ord where cust in :customers")
    # 循環：order_key → customer_id → order_key
    fn(root, "customer_of_order", "erp", [("orders", "order_key")], [("customer_id", "customer_id")],
       "select distinct cust as customer_id from ord where k in :orders")
    fn(root, "items_by_order", "erp", [("orders", "order_key")], [("item_no", "item_no")],
       "select ord as order_key, item as item_no from item where ord in :orders")
    fn(root, "refunds_by_order", "erp", [("orders", "order_key")], [("order_key", None)],
       "select ord as order_key from refund where ord in :orders", status="draft")
    # 多參數：兩個參數都有上游 → 執行
    fn(root, "price_by_customer_item", "erp", [("customers", "customer_id"), ("items", "item_no")], [("p", None)],
       "select cust, item, p from price where cust in :customers and item in :items")
    # 多參數：warehouse_id 沒有任何上游 → 不執行
    fn(root, "stock_by_item_wh", "erp", [("items", "item_no"), ("whs", "warehouse_id")], [("item", None)],
       "select item from item where item in :items and ord in :whs")
    s = Store(root)
    assert s.errors() == [], "\n".join(map(str, s.errors()))
    return s


def step(r, name):
    return next(s for s in r.steps if s["fn"] == f"core.{name}")


def test_cross_database_chain_and_distinct(pool):  # R1、R2、R7
    r = fanout(pool, "customers_by_region", {"regions": ["N"]})
    assert step(r, "customers_by_region")["source"] == "core.crm"
    assert step(r, "orders_by_customer")["source"] == "core.erp"
    assert len(r.frames["core.customers_by_region"]) == 4                     # 原樣保留 4 列
    assert step(r, "orders_by_customer")["inputs"] == {"customers": 2}        # DISTINCT、去 None → C1、C2
    assert sorted(r.frames["core.orders_by_customer"]["order_key"]) == ["O1", "O2", "O3"]
    assert sorted(r.frames["core.items_by_order"]["item_no"]) == ["I1", "I1", "I2"]
    assert step(r, "items_by_order")["inputs"] == {"orders": 3}
    df = r.frames["core.orders_by_customer"]
    assert df.attrs["source"] == "core.erp" and df.attrs["queried_at"]


def test_each_function_runs_once_and_cycle_is_cut(pool):  # R4
    r = fanout(pool, "customers_by_region", {"regions": ["N"]})
    names = [s["fn"] for s in r.steps]
    assert len(names) == len(set(names))
    assert names.index("core.orders_by_customer") < names.index("core.customer_of_order")
    assert any("循環" in n and "core.customer_of_order.customer_id → core.orders_by_customer.customers" in n
               for n in r.notes)
    edges = plan(pool, "customers_by_region")
    assert not any(e.src == "core.customer_of_order" and e.dst == "core.orders_by_customer" for e in edges)
    assert not any(e.src == e.dst for e in edges)


def test_multi_param_runs_only_when_all_params_have_upstream(pool):
    r = fanout(pool, "customers_by_region", {"regions": ["N"]})
    p = step(r, "price_by_customer_item")
    assert p["status"] == "ok"
    # customers 由 customers_by_region、orders_by_customer、customer_of_order 合併後 DISTINCT
    assert p["inputs"] == {"customers": 2, "items": 2}
    assert sorted(r.frames["core.price_by_customer_item"]["p"]) == [10, 20, 30]
    s = step(r, "stock_by_item_wh")
    assert s["status"] == "skipped" and "whs" in s["reason"] and "core.stock_by_item_wh" not in r.frames


def test_draft_is_planned_but_not_executed(pool):  # R6
    e = [e for e in plan(pool, "customers_by_region") if e.dst == "core.refunds_by_order"]
    assert e and not e[0].executable
    r = fanout(pool, "customers_by_region", {"regions": ["N"]})
    assert step(r, "refunds_by_order")["status"] == "draft"
    assert "core.refunds_by_order" not in r.frames


def test_target_only_walks_paths_to_target(pool):  # R3
    edges = plan(pool, "customers_by_region", target="items_by_order")
    assert {e.dst for e in edges} == {"core.orders_by_customer", "core.items_by_order"}
    r = fanout(pool, "customers_by_region", {"regions": ["N"]}, target="items_by_order")
    assert set(r.frames) == {"core.customers_by_region", "core.orders_by_customer", "core.items_by_order"}
    # 多參數的目標：另一個參數的上游也要一起跑
    r = fanout(pool, "customers_by_region", {"regions": ["N"]}, target="price_by_customer_item")
    assert step(r, "price_by_customer_item")["status"] == "ok"
    assert "core.refunds_by_order" not in {s["fn"] for s in r.steps}
    with pytest.raises(ValueError):
        plan(pool, "items_by_order", target="customers_by_region")


def test_max_depth(pool):
    edges = plan(pool, "customers_by_region", max_depth=1)
    assert {e.dst for e in edges} == {"core.orders_by_customer", "core.price_by_customer_item"}
    r = fanout(pool, "customers_by_region", {"regions": ["N"]}, max_depth=1)
    assert any("超過 1 層" in n for n in r.notes)
    assert step(r, "price_by_customer_item")["status"] == "skipped"   # items 在第 2 層，沒展開


def test_max_rows_stops_downstream(pool):  # R4
    r = fanout(pool, "customers_by_region", {"regions": ["N"]}, max_rows=2)
    s = step(r, "customers_by_region")
    assert s["status"] == "stopped" and s["truncated"] and s["rows"] == 2 and "max_rows" in s["reason"]
    assert len(r.frames["core.customers_by_region"]) == 2
    o = step(r, "orders_by_customer")
    assert o["status"] == "skipped" and "customers_by_region" in o["reason"]


def test_batches_are_merged(pool):
    whole = fanout(pool, "customers_by_region", {"regions": ["N", "S"]})
    split = fanout(pool, "customers_by_region", {"regions": ["N", "S"]}, batch=1)
    assert step(split, "orders_by_customer")["batches"] == 3        # C1、C2、C3 各一批
    assert step(split, "price_by_customer_item")["batches"] == 9    # 3 個客戶 × 3 個品號
    for k, df in whole.frames.items():
        a = df.sort_values(list(df.columns)).reset_index(drop=True)
        b = split.frames[k].sort_values(list(df.columns)).reset_index(drop=True)
        assert a.equals(b), k


def test_empty_upstream_gives_empty_frames(pool):
    r = fanout(pool, "customers_by_region", {"regions": ["X"]})
    assert step(r, "orders_by_customer")["status"] == "ok"
    assert list(r.frames["core.orders_by_customer"].columns) == ["order_key", "customer_id"]
    assert len(r.frames["core.orders_by_customer"]) == 0


def test_bad_inputs(pool):
    with pytest.raises(ValueError):
        fanout(pool, "customers_by_region", {"region": ["N"]})
    with pytest.raises(ValueError):
        fanout(pool, "customers_by_region", {})
    with pytest.raises(KeyError):
        plan(pool, "no_such_fn")


def test_to_json_is_serializable_and_capped(pool):
    r = fanout(pool, "customers_by_region", {"regions": ["N"]})
    j = r.to_json(max_rows_per_frame=1)
    json.dumps(j, ensure_ascii=False)
    f = j["frames"]["core.customers_by_region"]
    assert f["row_count"] == 4 and len(f["rows"]) == 1 and f["rows_omitted"] == 3
    assert {"fn", "inputs", "rows", "source", "queried_at", "stopped", "reason"} <= set(j["steps"][0])


def test_error_in_one_function_does_not_stop_other_branches(pool, tmp_path):
    fn(tmp_path / "semantics", "items_by_order", "erp", [("orders", "order_key")], [("item_no", "item_no")],
       "select no_such_col as item_no from item where ord in :orders")
    r = fanout(Store(tmp_path / "semantics"), "customers_by_region", {"regions": ["N"]})
    assert step(r, "items_by_order")["status"] == "error"
    assert step(r, "customer_of_order")["status"] == "ok"


# ---- D-022：partial、不能分批時的上限、命令列錯誤

def test_downstream_of_failed_upstream_is_partial(pool, tmp_path):
    # customer_of_order 壞掉 → price_by_customer_item 的 customers 只剩部分上游 → partial
    fn(tmp_path / "semantics", "customer_of_order", "erp", [("orders", "order_key")], [("customer_id", "customer_id")],
       "select nope as customer_id from ord where k in :orders")
    r = fanout(Store(tmp_path / "semantics"), "customers_by_region", {"regions": ["N"]})
    assert step(r, "customer_of_order")["status"] == "error"
    p = step(r, "price_by_customer_item")
    assert p["status"] == "partial" and "core.customer_of_order" in p["reason"]
    assert step(r, "items_by_order")["status"] == "ok"


def test_batch_unsafe_function_is_not_split_and_has_a_limit(pool, tmp_path, monkeypatch):
    from semantic_mcp import fanout as F
    fn(tmp_path / "semantics", "orders_by_customer", "erp", [("customers", "customer_id")],
       [("order_key", "order_key"), ("customer_id", "customer_id")],
       "select k as order_key, cust as customer_id from ord where cust in :customers or k in :customers")
    s = Store(tmp_path / "semantics")
    r = fanout(s, "orders_by_customer", {"customers": ["C1", "C2", "O4"]}, batch=1, target="orders_by_customer")
    st = step(r, "orders_by_customer")
    assert st["batches"] == 1 and "不分批" in st["reason"] and st["rows"] == 4
    monkeypatch.setattr(F, "MAX_UNBATCHED", 2)
    st = step(fanout(s, "orders_by_customer", {"customers": ["C1", "C2", "O4"]}, batch=1,
                     target="orders_by_customer"), "orders_by_customer")
    assert st["status"] == "refused" and "不能分批" in st["reason"]


@pytest.mark.parametrize("sql,why", [
    ("select a from t where a in :p", ""),
    ("select distinct a from t where a in :p and b = 1", ""),
    ("select a from t where a in (select x from u where y in :p group by x)", ""),
    ("select a, count(*) from t where a in :p group by a", "GROUP BY"),
    ("select sum(n) from t where a in :p", "彙總"),
    ("select a from t where a in :p or b in :p", "不只一次"),
    ("select a from t where a in :p or b = 1", "OR"),
    ("select a from t where a not in :p", "NOT"),
    ("select a from t where a in :p limit 5", "LIMIT"),
])
def test_batch_unsafe_detection(sql, why):
    from semantic_mcp.fanout import _batch_unsafe
    got = _batch_unsafe(sql, "sqlite")
    assert (why in got) if why else got == ""


def test_cli_bad_param_is_short_error(pool, capsys):
    from semantic_mcp.__main__ import main
    assert main(["fanout", "customers_by_region", "region=N", "--semantics", str(pool.root)]) == 2
    err = capsys.readouterr().err
    assert "沒有參數 region" in err and "Traceback" not in err

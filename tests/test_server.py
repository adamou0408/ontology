"""P1 MCP 讀取工具（T-003）：每個工具至少兩個測試，用 tmp_path 小語意＋SQLite。"""
import json
import os
import sqlite3
import sys
from pathlib import Path

import anyio
import pytest

from semantic_mcp import Store
from semantic_mcp.server import Tools, build_server
from test_store import write

SRC = Path(__file__).resolve().parent.parent / "src"
OK = {"status": "approved"}


def sem(tmp_path: Path) -> Path:
    """小語意：訂單表＋客戶表、確認碼代碼表、規則、指標、函式、草稿概念、另一個語意包。"""
    db = tmp_path / "erp.db"
    con = sqlite3.connect(db)
    con.executescript("""
        create table orders(doc text, no text, cust text, d text, amt real, ok text, memo text);
        create table cust(id text, typ text);
        create table extra(x int);
        insert into orders values ('220','001','C1','20261105',100,'Y',''),('220','002','C1','20261106',50,'N',''),
                                  ('220','003','C2','20261010',30,'Y','');
        insert into cust values ('C1','1'),('C2','3');
    """)
    con.commit()
    con.close()
    r = tmp_path / "sem"
    write(r, "core/sources/db.yaml", {"name": "ERP", "type": "database", "dialect": "sqlite", "dev_url": f"sqlite:///{db}",
                                      "description": "日期是 YYYYMMDD 字串", **OK})
    write(r, "core/types/date_ymd.yaml", {"name": "日期字串", "format": "YYYYMMDD", **OK})
    write(r, "core/types/cust_id.yaml", {"name": "客戶代號型別", **OK})
    write(r, "core/codesets/confirm.yaml", {"name": "確認碼", "values": [
        {"code": "Y", "label": "已確認"}, {"code": "N", "label": "未確認"}, {"code": "V", "label": "作廢"}], **OK})
    write(r, "core/codesets/ctype.yaml", {"name": "客戶類型", "values": [
        {"code": "1", "label": "一般客戶"}, {"code": "3", "label": "關係企業", "aliases": ["關企"]}], **OK})
    write(r, "core/tables/orders.yaml", {"name": "訂單單頭", "aliases": ["訂單主檔"], "source": "db", "physical": "orders",
                                         "grain": "一張訂單", "keys": ["doc", "no"], **OK})
    write(r, "core/tables/customers.yaml", {"name": "客戶主檔", "source": "db", "physical": "cust", "grain": "一位客戶", **OK})
    write(r, "core/fields/order_date.yaml", {"name": "訂單日期", "table": "orders", "column": "d", "meaning": "接單日",
                                             "semantic_type": "date_ymd", "format": "YYYYMMDD", **OK})
    write(r, "core/fields/order_ok.yaml", {"name": "訂單確認碼", "table": "orders", "column": "ok", "meaning": "Y 才算",
                                           "codeset": "confirm", **OK})
    write(r, "core/fields/order_cust.yaml", {"name": "訂單客戶", "table": "orders", "column": "cust", "meaning": "下單客戶",
                                             "semantic_type": "cust_id", **OK})
    write(r, "core/fields/cust_code.yaml", {"name": "客戶編號", "table": "customers", "column": "id", "meaning": "客戶代號",
                                          "semantic_type": "cust_id", **OK})
    write(r, "core/fields/cust_type.yaml", {"name": "客戶類型代碼", "table": "customers", "column": "typ", "meaning": "類型",
                                            "codeset": "ctype", **OK})
    write(r, "core/relations/order_customer.yaml", {"name": "訂單 → 客戶", "from_fields": ["order_cust"],
                                                     "to_fields": ["cust_code"], "use_when": "查訂單客戶", **OK})
    write(r, "core/rules/confirmed.yaml", {"name": "只算已確認", "statement": "確認碼 Y 才算", "applies_to": ["orders"],
                                           "sql_any": ["ok = 'Y'"], **OK})
    write(r, "core/rules/dates.yaml", {"name": "日期是字串", "statement": "日期欄位是 YYYYMMDD 字串",
                                       "applies_to": ["date_ymd"], **OK})
    write(r, "core/metrics/intake.yaml", {
        "name": "接單金額", "aliases": ["業績", "接單"], "source": "db", "definition": "已確認訂單的金額",
        "not_": ["營收"], "sql": "SELECT d, amt AS value FROM orders WHERE ok = 'Y'", "time_field": "order_date",
        "uses": ["orders"], "examples": [{"question": "11 月接單", "correct": "d 在 11 月加總"}], **OK})
    write(r, "core/functions/orders_by_cust.yaml", {
        "name": "客戶的訂單", "source": "db", "params": [{"name": "custs", "type": "cust_id"}],
        "outputs": [{"column": "no", "type": None}], "sql": "SELECT no FROM orders WHERE cust IN :custs", **OK})
    write(r, "core/functions/all_orders.yaml", {
        "name": "全部訂單", "source": "db", "params": [{"name": "dates", "type": "date_ymd"}],
        "outputs": [{"column": "cust", "type": "cust_id"}], "sql": "SELECT cust FROM orders WHERE d IN :dates", **OK})
    write(r, "core/concepts/big_order.yaml", {"name": "大單", "aliases": ["草稿詞"], "source": "db"})  # 草稿
    write(r, "sales/package.yaml", {"imports": ["core"]})
    write(r, "sales/metrics/margin.yaml", {"name": "毛利", "aliases": ["業績"], "source": "db"})  # 草稿，另一個意思
    return r


@pytest.fixture
def tools(tmp_path):
    store = Store(sem(tmp_path))
    assert store.errors() == [], "\n".join(map(str, store.errors()))
    return Tools(store, "core", today="2026-12-01")


def roundtrip(d):
    assert json.loads(json.dumps(d)) == d
    return d


# ---------------------------------------------------------------- search

def test_search_by_alias_and_code_label(tools):
    r = roundtrip(tools.search("業績"))
    assert [c["id"] for c in r["candidates"] if c["match"] == "exact"] == ["core.intake"]
    c = tools.search("關企")["candidates"][0]
    assert c["id"] == "core.ctype=3" and c["kind"] == "code_value" and "cust.typ = '3'" in c["definition"]


def test_search_ambiguous_returns_all_candidates_with_status(tools):
    r = tools.search("業績", package="sales")
    exact = {c["id"]: c for c in r["candidates"] if c["match"] == "exact"}
    assert set(exact) == {"core.intake", "sales.margin"}
    assert exact["sales.margin"]["status"] == "draft" and "note" in r
    assert all({"kind", "name", "definition"} <= set(c) for c in r["candidates"])


def test_search_substring_fallback(tools):
    ids = [c["id"] for c in tools.search("接單金")["candidates"]]
    assert "core.intake" in ids
    assert tools.search("完全不存在的詞")["candidates"] == []


# ---------------------------------------------------------------- get

def test_get_full_definition_rules_and_related(tools):
    g = roundtrip(tools.get("intake", detail="full"))
    assert g["id"] == "core.intake" and g["sql"].startswith("SELECT") and g["not_"] == ["營收"]
    assert {r["id"]: r["statement"] for r in g["rules"]} == {"core.confirmed": "確認碼 Y 才算", "core.dates": "日期欄位是 YYYYMMDD 字串"}
    assert {"field": "time_field", "id": "core.order_date", "kind": "field", "name": "訂單日期"} in g["related"]["references"]


def test_get_used_by_draft_status_and_missing(tools):
    g = tools.get("core.orders", detail="full")
    assert {u["id"] for u in g["related"]["used_by"]} >= {"core.intake", "core.order_date", "core.confirmed"}
    assert tools.get("big_order")["status"] == "draft"
    miss = tools.get("nothing_here")
    assert "error" in miss and "candidates" in miss


def test_get_brief_is_default_and_compact(tools):
    g = roundtrip(tools.get("intake"))
    assert g["definition"] == "已確認訂單的金額" and g["not_"] == ["營收"] and g["sql"].startswith("SELECT")
    assert g["aggregate"] == "sum" and g["examples"] and g["status"] == "approved"
    assert "provenance" not in g and "related" not in g
    assert "只算已確認（core.confirmed）：確認碼 Y 才算" in g["rules"]
    assert "related" in tools.get("intake", detail="full")


# ---------------------------------------------------------------- context

def test_context_brief_has_definition_sql_rules_codes_and_today(tools):
    c = roundtrip(tools.context("11 月已確認的業績是多少？"))
    md = c["markdown"]
    assert "今天是 2026-12-01" in md
    assert "日期欄位是 YYYYMMDD 字串" in md                 # 全域規則（只套用在語意型別上）
    assert "已確認訂單的金額" in md and "不是：營收" in md
    assert "SELECT d, amt AS value FROM orders" in md
    assert "確認碼 Y 才算" in md
    assert "| ok | 訂單確認碼 |" in md and "Y=已確認" in md    # 欄位意思與代碼
    assert "core.intake" in c["objects"]


def test_context_excludes_drafts_and_maps_code_values(tools):
    c = tools.context("草稿詞 關企 的訂單主檔")
    assert "core.big_order" in c["drafts_skipped"] and "core.big_order" not in c["objects"]
    assert "大單" not in c["markdown"].split("## 未核可")[0]
    assert "cust.typ = '3'" in c["markdown"]
    assert "orders.cust = cust.id" in c["markdown"]          # 兩端的表都在 → 附上 JOIN 路徑


def test_context_without_match_lists_catalog(tools):
    c = tools.context("今天天氣如何")
    assert "沒有比對到任何語意" in c["markdown"] and "core.intake" in c["other_candidates"]


def test_match_terms_prefers_longer_term(tools):
    terms = [t for t, _ in tools.match_terms("接單金額多少")]
    assert "接單金額" in terms and "接單" not in terms


# ---------------------------------------------------------------- describe_source

def test_describe_source_table_lists_undefined_columns(tools):
    d = roundtrip(tools.describe_source("db", "orders"))
    cols = {c["column"]: c for c in d["tables"][0]["columns"]}
    assert cols["ok"]["field"] == "core.order_ok" and cols["ok"]["codes"][0] == {"code": "Y", "label": "已確認"}
    assert cols["d"]["semantic_type"] == "core.date_ymd"
    assert cols["memo"]["meaning"] == "未定義"


def test_describe_source_all_tables_and_physical_only_tables(tools):
    d = roundtrip(tools.describe_source("db"))
    assert {t["table"] for t in d["tables"]} == {"core.orders", "core.customers"}
    o = next(t for t in d["tables"] if t["table"] == "core.orders")   # 沒指定表：精簡清單，不列欄位
    assert "columns" not in o and (o["column_count"], o["defined_columns"], o["undefined_columns"]) == (7, 3, 4)
    assert [u["physical"] for u in d["undefined_tables"]] == ["extra"]
    assert "error" in tools.describe_source("db", "no_such_table")
    assert "error" in tools.describe_source("no_such_source")


# ---------------------------------------------------------------- query

def test_query_returns_rows_and_truncates(tools):
    q = roundtrip(tools.query("SELECT no, amt FROM orders WHERE ok = 'Y' ORDER BY no", limit=1))
    assert q["columns"] == ["no", "amt"] and q["rows"] == [["001", 100.0]]
    assert q["row_count"] == 1 and q["truncated"] is True and q["warnings"] == []


def test_query_rejects_writes(tools, tmp_path):
    for sql in ("DELETE FROM orders", "SELECT 1; DROP TABLE orders", "UPDATE orders SET amt = 0"):
        q = tools.query(sql)
        assert q.get("rejected") is True, sql
    assert sqlite3.connect(tmp_path / "erp.db").execute("select count(*) from orders").fetchone() == (3,)


def test_query_warns_when_rule_condition_missing(tools):
    q = tools.query("SELECT SUM(amt) FROM orders")
    assert q["rows"] == [[180.0]]
    assert len(q["warnings"]) == 1 and "可能漏了規則 core.confirmed" in q["warnings"][0] and "確認碼 Y 才算" in q["warnings"][0]
    assert tools.query("SELECT SUM(o.amt) FROM orders o WHERE o.ok = 'Y'")["warnings"] == []
    assert tools.query("SELECT COUNT(*) FROM cust")["warnings"] == []      # 沒有規則約束的表不警告


def test_query_rule_warning_only_counts_tables_in_from_or_join(tools):
    assert tools.query("SELECT 'orders' AS t FROM cust")["warnings"] == []           # 字串常值
    assert tools.query("SELECT id FROM cust -- orders\n")["warnings"] == []          # 註解
    assert tools.query("WITH orders AS (SELECT 1 AS a) SELECT a FROM orders")["warnings"] == []  # CTE 名稱
    assert tools.query("SELECT c.id FROM cust c JOIN orders o ON o.cust = c.id")["warnings"]     # JOIN 要算


def test_query_reports_sql_errors(tools):
    assert "SQL 錯誤" in tools.query("SELECT nope FROM orders")["error"]


# ---------------------------------------------------------------- list_functions / gaps

def test_list_functions_all_and_by_input_type(tools):
    fs = roundtrip(tools.list_functions())["functions"]
    assert {f["id"] for f in fs} == {"core.orders_by_cust", "core.all_orders"}
    f = next(f for f in fs if f["id"] == "core.all_orders")
    assert f["params"][0]["type"] == "core.date_ymd" and f["outputs"][0]["type"] == "core.cust_id"
    assert [f["id"] for f in tools.list_functions("cust_id")["functions"]] == ["core.orders_by_cust"]
    assert "error" in tools.list_functions("no_such_type")


def test_list_functions_marks_draft_functions(tmp_path):
    root = sem(tmp_path)
    write(root, "core/functions/draft_fn.yaml", {"name": "草稿函式", "source": "db", "params": [{"name": "c", "type": "cust_id"}],
                                                 "sql": "SELECT 1"})
    fs = {f["id"]: f for f in Tools(Store(root), "core").list_functions("cust_id")["functions"]}
    assert fs["core.draft_fn"]["status"] == "draft" and fs["core.orders_by_cust"]["status"] == "approved"


def test_gaps_lists_draft_holes(tools):
    g = roundtrip(tools.gaps())
    assert g["count"] == len(g["gaps"]) > 0
    assert any(x["where"] == "core.big_order" and "定義" in x["message"] for x in g["gaps"])


def test_gaps_empty_on_real_semantics():
    root = Path(__file__).resolve().parent.parent / "semantics"
    assert Tools(Store(root), "core").gaps()["count"] == len(Store(root).gaps())


# ---------------------------------------------------------------- MCP 包裝

def test_server_registers_read_tools(tools):
    server = build_server(tools)
    names = {t.name for t in anyio.run(server.list_tools)}
    assert {"search", "get", "context", "describe_source", "query", "list_functions", "gaps"} <= names
    assert not names & {"propose", "approve", "update", "delete"}


def test_stdio_integration_context(tmp_path):
    """用 mcp SDK 的 stdio client 實際啟動 `python -m semantic_mcp serve`，呼叫一次 context。"""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    root = sem(tmp_path)
    env = {"SEMANTIC_ROOT": str(root), "SEMANTIC_PACKAGE": "core", "SEMANTIC_TODAY": "2026-12-01",
           "PYTHONPATH": os.pathsep.join([str(SRC), os.environ.get("PYTHONPATH", "")]),
           "SEMANTIC_ALLOW_DEV_URL": "1", "SEMANTIC_ALLOW_SUPERUSER": "1"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "semantic_mcp", "serve"], env=env, cwd=str(tmp_path))

    async def go():
        async with stdio_client(params) as (read, write_), ClientSession(read, write_) as session:
            with anyio.fail_after(60):
                init = await session.initialize()
            res = await session.call_tool("context", {"question": "11 月業績"})
            return init, res

    init, res = anyio.run(go)
    assert "context" in (init.instructions or "") and "query" in init.instructions
    assert not res.is_error
    data = res.structured_content
    if data is None or "markdown" not in data:
        data = json.loads(res.content[0].text)
    assert "今天是 2026-12-01" in data["markdown"] and "已確認訂單的金額" in data["markdown"]

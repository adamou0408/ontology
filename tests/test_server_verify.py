"""T-003 獨立驗收：對 MCP 讀取工具的對抗測試（不是實作者寫的）。

真的 bug 用 xfail(strict=True) 標示，修好時會轉成 XPASS 失敗，提醒移除標記。
"""
import json
import os
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

import anyio
import pytest

from semantic_mcp import Store
from semantic_mcp.server import Tools, build_server, jsonable
from test_server import SRC, sem
from test_store import write

READ_TOOLS = {"search", "get", "context", "describe_source", "query", "list_functions", "gaps"}


@pytest.fixture
def root(tmp_path):
    return sem(tmp_path)


@pytest.fixture
def tools(root):
    return Tools(Store(root), "core", today="2026-12-01")


def strict(d):
    """嚴格 JSON（不允許 NaN／Infinity），而且來回不變。"""
    s = json.dumps(d, allow_nan=False, ensure_ascii=False)
    assert json.loads(s) == d
    return d


# ---------------------------------------------------------------- query：唯讀

WRITES = [
    "DELETE FROM orders",
    "delete from orders where 1=1;",
    "SELECT 1; DELETE FROM orders",
    "SELECT 1; COMMIT",
    "COMMIT",
    "BEGIN; DELETE FROM orders; COMMIT",
    "PRAGMA writable_schema=1",
    "PRAGMA query_only=0",
    "ATTACH DATABASE ':memory:' AS x",
    "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x",
    "SELECT * INTO y FROM orders",
    "CREATE TEMP TABLE z AS SELECT 1",
    "INSERT OR REPLACE INTO cust VALUES ('a','b')",
    "REPLACE INTO cust VALUES ('a','b')",
    "VACUUM INTO 'x.db'",
    "SELECT 1 /* */; DROP TABLE orders",
    "UPDATE orders SET amt = 0 -- SELECT",
    "/* SELECT */ DROP TABLE orders",
    "",
    ";",
]


@pytest.mark.parametrize("sql", WRITES)
def test_query_rejects_write_and_multi_statement_tricks(tools, tmp_path, sql):
    q = strict(tools.query(sql))
    assert "error" in q and "rows" not in q, sql
    con = sqlite3.connect(tmp_path / "erp.db")
    assert con.execute("select count(*) from orders").fetchone() == (3,)
    assert con.execute("select count(*) from sqlite_master").fetchone() == (3,)


def test_query_source_cannot_be_a_connection_string_or_hidden_package(tools, root):
    write(root, "sales/sources/other.yaml", {"name": "別的庫", "type": "database", "dialect": "sqlite",
                                             "dev_url": "sqlite:///nothing.db", "status": "approved"})
    t = Tools(Store(root), "core", today="2026-12-01")
    for src in ("sqlite:////etc/passwd", "sqlite:///:memory:", "postgresql://x@evil/db", "sales.other", "other",
                "core.orders", "../db", ""):
        q = t.query("SELECT 1", source=src or None) if src else None
        if q is not None:
            assert "error" in q and "rows" not in q, src
    assert "error" in t.describe_source("sales.other")
    assert "error" in t.describe_source("core.orders")      # 不是 Source 的物件


@pytest.mark.parametrize("limit,rows,trunc", [(0, 0, True), (-5, 0, True), (2, 2, True), (3, 3, False), (10_000, 3, False)])
def test_query_limit_edges(tools, limit, rows, trunc):
    q = strict(tools.query("SELECT no FROM orders", limit=limit))
    assert q["row_count"] == len(q["rows"]) == rows and q["truncated"] is trunc


@pytest.mark.xfail(reason="limit 沒有上限也沒有夾住：limit=10**12 被傳到 fetchmany，變成「SQL 錯誤：Python int too large」", strict=True)
def test_query_huge_limit_is_clamped_not_an_error(tools):
    q = tools.query("SELECT no FROM orders", limit=10**12)
    assert "error" not in q and q["row_count"] == 3


# ---------------------------------------------------------------- query：JSON 與型別

def test_jsonable_types():
    from datetime import date, datetime
    assert jsonable(Decimal("1.50")) == 1.5
    assert jsonable(date(2026, 12, 1)) == "2026-12-01"
    assert jsonable(datetime(2026, 12, 1, 8, 0)) == "2026-12-01T08:00:00"
    assert jsonable(b"\x00\xff") == "AP8="
    assert jsonable(memoryview(b"a")) == "YQ=="


@pytest.mark.xfail(reason="NaN／Infinity 原樣輸出：json 文字裡出現 NaN、Infinity，不是合法 JSON（PG 的 'NaN'::numeric、"
                          "'Infinity'::float8 也一樣；stdio 回應文字實測含 Infinity）", strict=True)
def test_query_non_finite_floats_are_strict_json(tools):
    strict(tools.query("SELECT 1e999 AS pos_inf, -1e999 AS neg_inf"))
    strict({"v": jsonable(Decimal("NaN"))})


@pytest.mark.xfail(reason="字串常值裡的「 :詞」被 SQLAlchemy text() 當成綁定參數（sources.run），"
                          "例如 WHERE memo = 'a :b' 直接 SQL 錯誤", strict=True)
def test_query_string_literal_with_colon_word(tools):
    q = tools.query("SELECT 'note :abc' AS x")
    assert q.get("rows") == [["note :abc"]]


# ---------------------------------------------------------------- query：規則警告

def test_query_warning_only_for_missing_table_rule(tools):
    w = tools.query("SELECT o.no, c.typ FROM orders o JOIN cust c ON o.cust = c.id")["warnings"]
    assert len(w) == 1 and "core.confirmed" in w[0]
    # 有其中一段條件（大小寫、空白不同）就不警告
    assert tools.query("select no from ORDERS where OK   =   'Y'")["warnings"] == []
    # 表名只是別的字的一部分不算用到
    assert tools.query("SELECT 1 AS orders_count")["warnings"] == []
    # SQL 錯誤時也附警告
    e = tools.query("SELECT nope FROM orders")
    assert "error" in e and len(e["warnings"]) == 1
    # 拒絕執行時不跑查詢
    assert tools.query("DELETE FROM orders").get("rejected") is True


def test_query_does_not_rewrite_sql(tools):
    q = tools.query("SELECT COUNT(*) FROM orders")
    assert q["rows"] == [[3]] and q["warnings"]           # 未確認的也被算進去，只警告


def test_query_warning_ignores_draft_rule(root):
    write(root, "core/rules/draft_rule.yaml", {"name": "草稿規則", "statement": "DRAFT", "applies_to": ["orders"],
                                               "sql_any": ["memo = ''"]})
    t = Tools(Store(root), "core", today="2026-12-01")
    w = t.query("SELECT no FROM orders WHERE ok = 'Y'")["warnings"]
    assert w == []


# ---------------------------------------------------------------- search / get

def test_search_ambiguous_all_candidates_strict_json(tools):
    r = strict(tools.search("業績", package="sales"))
    assert {c["id"] for c in r["candidates"] if c["match"] == "exact"} == {"core.intake", "sales.margin"}
    assert "note" in r


@pytest.mark.parametrize("text", ["", "   ", "？！。", "%", ".*", "'; DROP TABLE x; --", "業" * 50_000])
def test_search_odd_inputs(tools, text):
    r = strict(tools.search(text))
    assert isinstance(r["candidates"], list)


def test_search_unknown_package_does_not_crash(tools):
    assert strict(tools.search("業績", package="no_such_pkg"))["candidates"] == []


@pytest.mark.parametrize("ident", ["", ".", "core.", ".intake", "core..intake", "nope", "../core/intake", "core/intake",
                                   "core.intake.extra", "=", "ctype=", "=3", "ctype=9", "core.ctype=3=4", "x" * 10_000])
def test_get_odd_ids_never_raise(tools, ident):
    strict(tools.get(ident))


def test_get_rules_statements_and_related(tools):
    g = strict(tools.get("core.orders"))
    assert [r["statement"] for r in g["rules"]] == ["確認碼 Y 才算"]
    assert g["rules"][0]["sql_any"] == ["ok = 'Y'"]
    assert "core.db" in {r["id"] for r in g["related"]["references"]}
    c = strict(tools.get("core.ctype=3"))
    assert c["value"]["label"] == "關係企業"


def test_get_field_includes_physical_and_rules(tools):
    g = strict(tools.get("order_ok"))
    assert g["physical"] == "orders.ok"
    assert "core.confirmed" in {r["id"] for r in g["rules"]}


# ---------------------------------------------------------------- context

@pytest.mark.parametrize("q", ["", " ", "？？！！", "\n\t", "SELECT * FROM orders; --", "x" * 100_000])
def test_context_odd_questions(tools, q):
    c = strict(tools.context(q))
    assert "今天是 2026-12-01" in c["markdown"] and "日期欄位是 YYYYMMDD 字串" in c["markdown"]


def test_context_long_repetitive_question_is_fast(tools):
    import time
    t0 = time.time()
    c = tools.context("接單金額訂單主檔關企" * 2000)
    assert time.time() - t0 < 10 and "core.intake" in c["objects"]


def test_context_draft_metric_and_rule_never_detailed(root):
    write(root, "core/rules/draft_rule.yaml", {"name": "草稿規則", "statement": "DRAFTRULE", "applies_to": ["orders"]})
    write(root, "core/relations/draft_rel.yaml", {"name": "草稿關聯", "from_fields": ["order_cust"],
                                                 "to_fields": ["cust_code"], "use_when": "DRAFTREL"})
    t = Tools(Store(root), "core", today="2026-12-01")
    c = strict(t.context("草稿詞 業績 訂單主檔 客戶主檔"))
    main = c["markdown"].split("## 未核可")[0]
    assert "DRAFTRULE" not in c["markdown"] and "DRAFTREL" not in c["markdown"] and "大單" not in main
    assert "core.big_order" in c["drafts_skipped"]
    assert not {"core.big_order", "core.draft_rule", "core.draft_rel"} & set(c["objects"])


@pytest.mark.xfail(reason="已核可欄位指到草稿表時（Store 只給 warning），context 把草稿表當正式表詳述："
                          "名稱、grain 出現在「表與欄位」，id 進 objects，也沒列進 drafts_skipped", strict=True)
def test_context_draft_table_reached_through_approved_field(root):
    write(root, "core/tables/draft_tbl.yaml", {"name": "秘密草稿表", "source": "db", "physical": "extra",
                                               "grain": "DRAFTGRAIN"})
    write(root, "core/fields/extra_x.yaml", {"name": "額外欄位", "table": "draft_tbl", "column": "x",
                                             "meaning": "額外意思", "status": "approved"})
    t = Tools(Store(root), "core", today="2026-12-01")
    assert t.store.errors() == []
    c = t.context("額外欄位是多少")
    main = c["markdown"].split("## 未核可")[0]
    assert "DRAFTGRAIN" not in main and "秘密草稿表" not in main
    assert "core.draft_tbl" not in c["objects"]


def test_context_with_store_errors_still_works(root):
    write(root, "core/metrics/broken.yaml", {"name": "壞指標", "source": "no_such_source", "status": "approved",
                                             "definition": "x", "sql": "SELECT 1"})
    s = Store(root)
    assert s.errors()
    t = Tools(s, "core", today="2026-12-01")
    strict(t.context("壞指標 業績"))
    strict(t.gaps())
    strict(t.search("壞指標"))
    strict(t.get("broken"))


# ---------------------------------------------------------------- describe_source / list_functions / gaps

@pytest.mark.parametrize("table", ["orders' OR 1=1 --", "orders; DROP TABLE orders", "%", "sqlite_master", "../x", ""])
def test_describe_source_table_injection(tools, tmp_path, table):
    d = strict(tools.describe_source("db", table or None))
    if table == "sqlite_master":
        assert not d["tables"]
    assert sqlite3.connect(tmp_path / "erp.db").execute("select count(*) from orders").fetchone() == (3,)


def test_describe_source_by_alias_and_physical(tools):
    for name in ("訂單主檔", "orders", "core.orders", "訂單單頭"):
        d = tools.describe_source("db", name)
        assert [t["table"] for t in d["tables"]] == ["core.orders"], name
    extra = tools.describe_source("db", "extra")
    assert extra["tables"] == [] and extra["undefined_tables"][0]["columns"][0]["meaning"] == "未定義"


def test_describe_source_without_db_lists_semantic_columns(root, monkeypatch):
    write(root, "core/sources/db.yaml", {"name": "ERP", "type": "database", "dialect": "sqlite",
                                         "dev_url": "sqlite:///does/not/exist.db", "status": "approved"})
    t = Tools(Store(root), "core", today="2026-12-01")
    d = strict(t.describe_source("db", "orders"))
    assert "db_error" in d and {c["column"] for c in d["tables"][0]["columns"]} >= {"ok", "d"}


def test_list_functions_and_gaps_strict_json(tools):
    strict(tools.list_functions())
    strict(tools.list_functions("date_ymd"))
    strict(tools.gaps())


# ---------------------------------------------------------------- MCP 層（stdio）

def test_server_tool_list_and_schemas(tools):
    server = build_server(tools)
    ts = {t.name: t for t in anyio.run(server.list_tools)}
    assert set(ts) == READ_TOOLS | {"fanout"}
    req = {n: set((t.input_schema if hasattr(t, "input_schema") else t.inputSchema).get("required", []))
           for n, t in ts.items()}
    assert req["search"] == {"text"} and req["get"] == {"id"} and req["context"] == {"question"}
    assert req["query"] == {"sql"} and req["describe_source"] == set() and req["gaps"] == set()
    assert req["fanout"] == {"fn", "inputs"}


def test_stdio_rejections_fanout_and_errors(root, tmp_path):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    env = {"SEMANTIC_ROOT": str(root), "SEMANTIC_TODAY": "2026-12-01",
           "PYTHONPATH": os.pathsep.join([str(SRC), os.environ.get("PYTHONPATH", "")])}
    params = StdioServerParameters(command=sys.executable, args=["-m", "semantic_mcp", "serve"], env=env, cwd=str(tmp_path))

    def payload(res):
        sc = res.structured_content
        if isinstance(sc, dict):
            return sc.get("result", sc) if set(sc) == {"result"} else sc
        return json.loads(res.content[0].text)

    async def go():
        out = {}
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            with anyio.fail_after(60):
                await s.initialize()
            out["tools"] = {t.name for t in (await s.list_tools()).tools}
            for sql in ("DELETE FROM orders", "SELECT 1; COMMIT", "PRAGMA query_only=0",
                        "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x"):
                out[sql] = payload(await s.call_tool("query", {"sql": sql}))
            out["ok"] = payload(await s.call_tool("query", {"sql": "SELECT no FROM orders ORDER BY no", "limit": 2}))
            out["fanout"] = payload(await s.call_tool("fanout", {"fn": "orders_by_cust", "inputs": {"custs": ["C1"]}}))
            out["bad_limit"] = await s.call_tool("query", {"sql": "SELECT 1", "limit": "abc"})
            out["get_missing"] = payload(await s.call_tool("get", {"id": "../../etc/passwd"}))
            out["ctx_empty"] = payload(await s.call_tool("context", {"question": ""}))
        return out

    out = anyio.run(go)
    assert out["tools"] == READ_TOOLS | {"fanout"}
    for sql in ("DELETE FROM orders", "SELECT 1; COMMIT", "PRAGMA query_only=0",
                "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x"):
        assert out[sql].get("rejected") is True, sql
    assert sqlite3.connect(tmp_path / "erp.db").execute("select count(*) from orders").fetchone() == (3,)
    assert out["ok"]["rows"] == [["001"], ["002"]] and out["ok"]["truncated"] is True
    steps = out["fanout"]["steps"]
    assert steps[0]["fn"] == "core.orders_by_cust" and steps[0]["status"] == "ok" and steps[0]["rows"] == 2
    assert out["bad_limit"].is_error
    assert "error" in out["get_missing"]
    assert "今天是 2026-12-01" in out["ctx_empty"]["markdown"]

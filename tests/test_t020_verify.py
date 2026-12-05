"""T-020 獨立驗收（verifier，不是實作者）：對抗式測試。

寫入都在 tmp_path；PostgreSQL 只做唯讀 SELECT（erp_mock，連不上就 skip）。
揭露真實問題的測試標 xfail(strict=True, reason="T20V-n …")，讓整體保持綠燈。"""
import sqlite3
from datetime import date
from pathlib import Path

import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.auth import AuthTable, hash_token
from semantic_mcp.check import auth_tool_warnings, server_tool_names
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools
from semantic_mcp.sources import time_bound
from semantic_mcp.store import norm_sql, strip_sql_comments
from test_governance import NEW_CONCEPT, QUESTIONS, gov, setup
from test_store import write

PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"


@pytest.fixture
def root(tmp_path):
    return setup(tmp_path)


def approve_both(root: Path, id: str) -> dict:
    r = gov(root, "bob").approve(id)
    assert r["ok"], r
    return gov(root, "carol").approve(id)


def covered_errors(root: Path, sql: str) -> list[str]:
    """把 vip 概念（受 confirmed 規則約束：sql_any ok = 'Y'）寫成已核可，回傳規則覆蓋錯誤。"""
    write(root, "core/concepts/vip.yaml", {**NEW_CONCEPT, "sql": sql, "status": "approved"})
    return [p.message for p in Store(root).errors() if "confirmed" in p.message]


# ================================================================ 1. 註解不能讓規則檢查通過

@pytest.mark.parametrize("sql", [
    "SELECT DISTINCT cust FROM orders WHERE amt > 0 -- AND ok = 'Y'",               # 行尾註解、沒有換行
    "SELECT DISTINCT cust FROM orders WHERE amt > 0 /* AND ok = 'Y'",               # 沒結束的區塊註解
    "SELECT DISTINCT cust FROM orders WHERE amt > 0 /* x */ /* AND ok = 'Y' */",
    "SELECT DISTINCT cust FROM orders WHERE memo <> '--' -- AND ok = 'Y'\n",       # 字串裡的 -- 不吃掉真正的註解判斷
    "SELECT DISTINCT cust FROM orders WHERE memo <> 'it''s' /* AND ok = 'Y' */",    # '' 跳脫之後仍正確
    "SELECT DISTINCT cust FROM orders WHERE \"memo\" <> '' --\tAND ok = 'Y'",
])
def test_plain_comments_never_satisfy_rule(root, sql):
    assert "ok = 'y'" not in norm_sql(sql)
    assert covered_errors(root, sql)


@pytest.mark.parametrize("sql", [
    "SELECT DISTINCT cust FROM orders WHERE ok/**/= 'Y'",              # 註解換成空白，ok = 'Y' 真的有寫
    "SELECT DISTINCT cust FROM orders WHERE memo <> '/*' AND ok = 'Y' AND memo <> '*/'",
    "SELECT DISTINCT cust FROM orders WHERE memo <> '--' AND ok = 'Y'",
    "SELECT DISTINCT cust FROM orders -- 註解\nWHERE ok = 'Y'",
])
def test_real_condition_next_to_comment_like_text_still_counts(root, sql):
    assert "ok = 'y'" in norm_sql(sql)
    assert covered_errors(root, sql) == []


def test_strip_keeps_string_and_identifier_contents():
    assert strip_sql_comments("SELECT '/* x */' AS \"a--b\"") == "SELECT '/* x */' AS \"a--b\""
    assert strip_sql_comments("a/*x*/b") == "a b"          # 不讓前後黏成一個詞
    assert strip_sql_comments("SELECT 1 -- c\nFROM t").split() == ["SELECT", "1", "FROM", "t"]


# PostgreSQL 的三種寫法：資料庫把條件當註解（不套用），去註解的掃描卻把它當程式碼 → 規則檢查通過。
PG_TRICKS = {
    "nested": "SELECT DISTINCT cust FROM orders /* /* */ WHERE ok = 'Y' */",
    "e_string": "SELECT DISTINCT cust FROM orders WHERE memo <> E'\\'' -- ' AND ok = 'Y'\n",
    "dollar": "SELECT DISTINCT cust FROM orders WHERE memo <> $q$'$q$ -- ' AND ok = 'Y'\n",
}


@pytest.mark.xfail(strict=True, reason="T20V-1 PG 巢狀註解／E'' 跳脫／$$ 字串讓註解裡的條件通過 sql_any 檢查")
@pytest.mark.parametrize("trick", sorted(PG_TRICKS))
def test_pg_comment_tricks_do_not_satisfy_rule(root, trick):
    sql = PG_TRICKS[trick]
    assert "ok = 'y'" not in norm_sql(sql)
    assert covered_errors(root, sql)


@pytest.mark.parametrize("trick", sorted(PG_TRICKS))
def test_pg_really_ignores_the_condition_in_those_tricks(trick):
    """證據：PostgreSQL 確實沒有套用那段條件（同樣的寫法套在 1 = 0 上照樣回一列）。唯讀 SELECT。"""
    from semantic_mcp.sources import run
    probe = {"nested": "SELECT 1 AS x /* /* */ WHERE 1 = 0 */",
             "e_string": "SELECT 1 AS x WHERE 'a' <> E'\\'' -- ' AND 1 = 0\n",
             "dollar": "SELECT 1 AS x WHERE 'a' <> $q$'$q$ -- ' AND 1 = 0\n"}[trick]
    try:
        _, rs = run(PG, probe)
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    assert rs == [(1,)]                          # 資料庫：條件在註解裡，沒套用
    assert "1 = 0" in norm_sql(probe)            # 規則檢查：看成有寫條件


@pytest.mark.xfail(strict=True, reason="T20V-2 norm_sql 去掉雙引號：別名 \"ok = 'Y'\" 讓規則檢查通過（T-020 前就有）")
def test_quoted_identifier_does_not_satisfy_rule(root):
    sql = "SELECT DISTINCT cust AS \"ok = 'Y'\" FROM orders"
    assert covered_errors(root, sql)


def test_comment_in_gold_does_not_satisfy_rule(root, tmp_path):
    qs = {**QUESTIONS, "questions": [{**QUESTIONS["questions"][0],
                                      "gold": "SELECT SUM(amt) FROM orders WHERE 1 = 1 -- AND ok = 'Y'"}]}
    write(tmp_path, "eval/questions.yaml", qs)
    sc = gov(root).score(Store(root))
    assert not sc["T01"]["ok"]


# ================================================================ 2. approve 只重跑受影響的題目，退步仍被擋

EXTRA_QUESTIONS = [
    # T03：只透過概念間接用到訂單（概念 uses 訂單表）
    {"id": "T03", "uses": ["vip"], "question": "重要客戶有幾位？",
     "gold": "SELECT COUNT(DISTINCT cust) FROM orders WHERE ok = 'Y'"},
    # T04：只用到函式（函式的 Source 是 db；函式本身參照型別 cust_id）
    {"id": "T04", "uses": ["orders_by_cust"], "question": "客戶的訂單",
     "gold": "SELECT no FROM orders WHERE cust IN ('C1')"},
]


@pytest.fixture
def root4(tmp_path):
    r = setup(tmp_path)
    write(r, "core/concepts/vip.yaml", {**NEW_CONCEPT, "status": "approved"})
    write(tmp_path, "eval/questions.yaml", {**QUESTIONS, "questions": [*QUESTIONS["questions"], *EXTRA_QUESTIONS]})
    assert Store(r).errors() == []
    return r


def test_rule_regression_reaches_indirect_question(root4):
    """停用 confirmed：T01（指標）與 T03（概念 → 訂單表）都要重跑，都退步；T02、T04 不重跑。"""
    write(root4, "core/rules/other.yaml", {"name": "別的", "statement": "x", "applies_to": ["ctype"],
                                           "status": "approved"})
    assert gov(root4).deprecate("confirmed", "other")["ok"]
    r = gov(root4, "bob").approve("confirmed")
    assert r["ok"] is False
    assert {b["id"] for b in r["broken"]} == {"T01", "T03"}
    assert set(r["evaluation"]["rerun"]) == {"T01", "T03"}


def test_scoped_rerun_matches_full_rerun_on_breakage(root4, monkeypatch):
    """同一個退步的核可：只跑受影響的題 vs 全跑，擋下的題目一樣。"""
    write(root4, "core/rules/other.yaml", {"name": "別的", "statement": "x", "applies_to": ["ctype"],
                                           "status": "approved"})
    assert gov(root4).deprecate("confirmed", "other")["ok"]
    scoped = gov(root4, "bob").approve("confirmed")
    monkeypatch.setenv("SEMANTIC_APPROVE_EVAL", "ALL ")
    full = gov(root4, "bob").approve("confirmed")
    assert full["evaluation"]["scope"] == "all" and len(full["evaluation"]["rerun"]) == 4
    assert {b["id"] for b in scoped["broken"]} == {b["id"] for b in full["broken"]}


@pytest.mark.parametrize("obj,expect", [
    ("date_ymd", {"T01"}),                 # 型別：指標 time_field → 欄位 → 型別
    ("order_date", {"T01"}),               # 欄位
    ("ctype", {"T02"}),                    # 代碼表
    ("cust_id", {"T04"}),                  # 型別只經由函式參數用到
    ("orders_by_cust", {"T04"}),           # 函式
    ("orders", {"T01", "T03"}),            # 表：指標與概念都依賴
    ("order_customer", set()),             # 關聯：沒有題目依賴
    ("dates", {"T01"}),                    # 規則（掛在型別上，經由 rules_for）
])
def test_affected_scope_by_kind(root4, obj, expect):
    gov(root4).update(obj, {"description": "驗收用的說明"})
    r = approve_both(root4, obj)
    assert r["ok"] and r["effective"], r
    assert set(r["evaluation"]["rerun"]) == expect


def test_concept_uses_change_reruns_only_its_question(root4):
    gov(root4).update("vip", {"uses": ["orders", "customers"]})
    r = approve_both(root4, "vip")
    assert r["ok"] and set(r["evaluation"]["rerun"]) == {"T03"}


def test_source_change_reruns_every_question_on_it(root4):
    gov(root4).update("db", {"description": "x"})
    r = approve_both(root4, "db")
    assert r["ok"] and set(r["evaluation"]["rerun"]) == {"T01", "T02", "T03", "T04"}


def test_rule_only_rerun_is_reported_as_untested(root4):
    """規則核可時題目有重跑（rerun 非空），但 evaluation 仍標 untested（affected 只看 uses 閉包）。"""
    gov(root4).update("confirmed", {"description": "補說明"})
    r = approve_both(root4, "confirmed")
    assert r["ok"] and set(r["evaluation"]["rerun"]) == {"T01", "T03"}
    assert r.get("untested") is True       # 記為 T20V-4（low）：rerun 有題目卻說沒有驗收題用到


# ================================================================ 3. pending 顯示作者

def test_pending_authors_dedupe_case_and_exclude_approvers(root):
    gov(root, "Alice").update("intake", {"description": "a"})
    gov(root, "alice ").update("intake", {"description": "b"})
    gov(root, "bob").approve("intake")                        # 1/2，不生效；bob 不是作者
    item = next(i for i in gov(root).pending()["items"] if i["id"] == "core.intake")
    assert item["authors"] == ["alice"] and item["approved_by"] == ["bob"]


def test_pending_authors_include_deprecator(root):
    write(root, "core/rules/other.yaml", {"name": "別的", "statement": "x", "applies_to": ["ctype"],
                                          "status": "approved"})
    gov(root, "dave").deprecate("confirmed", "other")
    item = next(i for i in gov(root).pending()["items"] if i["id"] == "core.confirmed")
    assert item["authors"] == ["dave"] and item["by"] == "dave"


# ================================================================ 4. 民國年日期

@pytest.mark.parametrize("d,fmt,expect", [
    (date(2027, 1, 1), "YYYMMDD", "1160101"),           # 12 月 → 1 月跨年
    (date(2010, 12, 31), "YYYMMDD", "0991231"),         # 民國 99 年補零
    (date(2011, 1, 1), "YYYMMDD", "1000101"),           # 民國 100 年
    (date(2024, 2, 29), "YYY/MM/DD", "113/02/29"),      # 閏日
    (date(1912, 1, 1), "YYYMMDD", "0010101"),           # 民國 1 年
    (date(2026, 12, 1), "YYY-MM", "115-12"),
])
def test_roc_bounds(d, fmt, expect):
    assert time_bound("postgresql", d, fmt) == expect


def test_roc_99_to_100_sorts_as_strings():
    assert time_bound("sqlite", date(2010, 12, 31), "YYYMMDD") < time_bound("sqlite", date(2011, 1, 1), "YYYMMDD")


@pytest.mark.parametrize("d", [date(1911, 12, 31), date(2911, 1, 1)])
def test_roc_out_of_range_raises(d):
    with pytest.raises(ValueError):
        time_bound("sqlite", d, "YYYMMDD")


def _roc_tools(tmp_path: Path, fmt: str, rows: list[tuple] | None = None) -> Tools:
    root = setup(tmp_path)
    con = sqlite3.connect(tmp_path / "erp.db")
    if fmt == "YYYYMMDD":
        pass
    elif rows is not None:
        con.execute("delete from orders")
        con.executemany("insert into orders values ('220', ?, 'C1', ?, ?, 'Y', '')", rows)
    else:
        sep = "/" if "/" in fmt else ""
        con.execute(f"update orders set d = printf('%03d', cast(substr(d,1,4) as int) - 1911) || '{sep}' || "
                    f"substr(d,5,2) || '{sep}' || substr(d,7,2)")
    con.commit()
    con.close()
    for rel, patch in (("core/fields/order_date.yaml", {"format": fmt}), ("core/types/date_ymd.yaml", {"format": fmt}),
                       ("core/metrics/intake.yaml", {"sql": "SELECT d AS order_date, amt AS value FROM orders "
                                                            "WHERE ok = 'Y'"})):
        write(root, rel, {**yaml.safe_load((root / rel).read_text(encoding="utf-8")), **patch})
    store = Store(root)
    assert store.errors() == []
    return Tools(store, "core", today="2026-12-01")


YEAR_EDGE = [("001", "0991231", 1.0), ("002", "1000101", 2.0), ("003", "1151231", 4.0), ("004", "1160101", 8.0),
             ("005", "1130229", 16.0)]


def test_roc_period_across_year_and_99_100(tmp_path):
    t = _roc_tools(tmp_path, "YYYMMDD", YEAR_EDGE)
    assert t.compute("intake", period="2026-12")["rows"] == [[4.0]]
    assert t.compute("intake", period="2027-01")["rows"] == [[8.0]]
    assert t.compute("intake", period="2010..2011")["rows"] == [[3.0]]        # 民國 99 + 100 年
    assert t.compute("intake", period="2024-02-29")["rows"] == [[16.0]]
    m = t.compute("intake", period="2026-12..2027-01", group_by=["month"])
    assert m["rows"] == [["202612", 4.0], ["202701", 8.0]]
    y = t.compute("intake", period="2010..2011", group_by=["year"])
    assert y["rows"] == [["2010", 1.0], ["2011", 2.0]]
    q = t.compute("intake", period="2026Q4..2027Q1", group_by=["quarter"])
    assert q["rows"] == [["2026Q4", 4.0], ["2027Q1", 8.0]]
    d = t.compute("intake", period="2024-02", group_by=["day"])
    assert ["20240229", 16.0] in d["rows"]


def test_roc_compare_previous_year(tmp_path):
    t = _roc_tools(tmp_path, "YYYMMDD", YEAR_EDGE)
    r = t.compute("intake", period="2011", compare="2010")
    assert "error" not in r, r
    cols = r["columns"]
    row = r["rows"][0]
    assert row[cols.index("value")] == 2.0 and row[cols.index("compare_value")] == 1.0


def test_roc_slash_format_month_buckets(tmp_path):
    t = _roc_tools(tmp_path, "YYY/MM/DD")
    g = t.compute("intake", period="2026Q4", group_by=["month"])
    assert g["rows"] == [["202610", 30.0], ["202611", 100.0]]


@pytest.mark.xfail(strict=True, reason="T20V-3 民國年格式＋開放期間（'2026-11..' 或 '..2026-11'）：哨兵日期 9999-12-31／0001-01-01 "
                                       "無法寫成民國三位年，compute 直接報錯")
@pytest.mark.parametrize("period", ["2026-11..", "..2026-11"])
def test_roc_open_ended_period(tmp_path, period):
    t = _roc_tools(tmp_path, "YYYMMDD")
    r = t.compute("intake", period=period)
    assert "error" not in r, r


def test_western_open_ended_period_works(tmp_path):
    """對照：西元格式的開放期間可以用（所以 T20V-3 是民國格式特有的退化）。"""
    t = _roc_tools(tmp_path, "YYYYMMDD")
    assert t.compute("intake", period="2026-11..")["rows"] == [[100.0]]
    assert t.compute("intake", period="..2026-10")["rows"] == [[30.0]]


# ================================================================ 5. 核可人數、auth tools 名稱

@pytest.mark.parametrize("approvers,required,warn", [
    (["Bob", "bob ", "ＢＯＢ"], 2, True),     # 大小寫、空白、全形都算同一人
    ([], 1, True),
    (["bob", "carol"], 2, False),
    (None, 3, False),                        # 沒設 approvers＝不限
    (["bob"], 1, False),
])
def test_approvers_warning_dedupes(root, approvers, required, warn):
    meta = {"approvals_required": required, **({"approvers": approvers} if approvers is not None else {})}
    write(root, "core/package.yaml", meta)
    s = Store(root)
    assert s.errors() == []
    assert any("approvers" in p.message for p in s.warnings()) is warn


def test_auth_tools_without_governance_warns_on_governance_tool(root, tmp_path):
    write(tmp_path, "auth.yaml", {"users": [
        {"name": "ann", "token_sha256": hash_token("a"), "read": ["core"], "tools": ["approve", "search"]},
        {"name": "ben", "token_sha256": hash_token("b"), "read": ["core"], "tools": []}]})
    table = AuthTable.load(str(tmp_path / "auth.yaml"))
    known = server_tool_names(Tools(Store(root), "core"), None)
    assert "search" in known and "approve" not in known
    w = auth_tool_warnings(table, known)
    assert len(w) == 1 and "ann" in w[0] and "approve" in w[0]


def test_prepare_prints_unknown_tool_warning(root, tmp_path, monkeypatch, capsys):
    from semantic_mcp.deploy import prepare
    write(tmp_path, "auth.yaml", {"users": [
        {"name": "ann", "token_sha256": hash_token("a"), "read": ["core"], "tools": ["serach"]}]})
    monkeypatch.setenv("SEMANTIC_ROOT", str(root))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "core")
    monkeypatch.setenv("SEMANTIC_AUTH_FILE", str(tmp_path / "auth.yaml"))
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.delenv("SEMANTIC_EVAL", raising=False)
    prepare(http=True)
    err = capsys.readouterr().err
    assert "ann" in err and "serach" in err


def test_governance_constructor_unused_import_guard():
    assert Governance  # 匯入完整性

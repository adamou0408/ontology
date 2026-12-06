"""T-048：T-043 驗收的修正（T43V-1～6）。

存量指標推斷時間欄是事件日還是快照日，只看語法結構（表＋欄、CTE 範圍、參數節點），不看識別字長什麼樣：
中文、英文識別字同一套規則。
1. 時間欄來自 time_field 以外的實體欄 → 推斷不到，拒絕並請宣告 snapshot_mode（T43V-1）。
2. 別的實體表的同名欄：time_field 的表也在同一層 FROM／JOIN（日曆表 JOIN 事實表）→ 拒絕；UNION 平行事件表照舊（T43V-2）。
3. CTE 依範圍解析（T43V-3）；:as_of 以參數節點判斷（T43V-4）。
4. snapshot_mode 宣告錯誤：載入時 warning、propose／update／approve 時擋下（T43V-5）。
5. 跨 Source ratio_to 的兩步提示只叫分母用它到得了的維度，two_step 帶完整參數（T43V-6）。
"""
import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer, ComputeError
from semantic_mcp.governance import Governance
from test_store import write
from test_t043 import INFORCE, META, OK, POLICY, _db, _stock
from test_t043_verify import _two_sources

CAL = POLICY + """
    create table 曆(簽單日 text);
    insert into 曆 values ('2026-07-31'),('2026-08-31'),('2026-09-30');
    create table 批改(單號 text, 批改生效日 text);
    insert into 批改 values ('E1','2026-07-10'),('E2','2026-08-05'),('E3','2026-09-20');
"""


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def _mode(s):
    c = Computer(s, "s", today="2026-12-01")
    try:
        return c._snapshot_mode(c.metric("inforce"))
    except ComputeError as e:
        assert "snapshot_mode" in str(e)
        return "reject"


def _q3(s):
    return Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")


def _cal(tmp_path, sql, **kw):
    _db(tmp_path / "p.db", CAL)
    return _stock(tmp_path, sql, **kw)


# ====================================================================== T43V-1：別的實體欄

@pytest.mark.parametrize("sql", [
    "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of",
    # time_field 的表、但不是 time_field 的欄（終止日）
    f"SELECT 終止日 AS 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}",
    # 經 CTE 改名
    "WITH e AS (SELECT b.批改生效日 AS d, b.單號 FROM 批改 b) SELECT e.d AS 簽單日, e.單號 AS 保單號碼 FROM e",
    # 多個實體表、欄位沒寫別名：看不出是哪張表的欄
    "SELECT 簽單日, 單號 AS 保單號碼 FROM 批改 JOIN 保單 ON 1=1",
])
def test_other_physical_column_rejected(tmp_path, dev, sql):
    s = _cal(tmp_path, sql)
    assert _mode(s) == "reject"
    q = _q3(s)
    assert "snapshot_mode" in q["error"] and "rows" not in q


def test_other_physical_column_declared_works(tmp_path, dev):
    sql = "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of"
    assert _q3(_cal(tmp_path, sql, snapshot_mode="as_of"))["rows"] == [[3]]


def test_unqualified_column_single_physical_table_still_event(tmp_path, dev):
    """只有一張實體表（自我 JOIN 也是同一張）時，沒寫別名的欄仍追得到。"""
    s = _cal(tmp_path, f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", snapshot_mode="as_of")   # T-053：宣告＝原本推斷值
    assert _mode(s) == "end"


# ====================================================================== T43V-2：別的實體表的同名欄

@pytest.mark.parametrize("sql", [
    "SELECT c.簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON p.簽單日 <= c.簽單日 AND (p.終止日 IS NULL OR p.終止日 > c.簽單日)",
    # 事實表包在子查詢裡
    "SELECT c.簽單日, p.保單號碼 FROM 曆 c JOIN (SELECT 保單號碼, 簽單日, 終止日 FROM 保單) p ON p.簽單日 <= c.簽單日",
    # 事實表包在 CTE 裡
    "WITH p AS (SELECT 保單號碼, 簽單日 FROM 保單) SELECT c.簽單日, p.保單號碼 FROM 曆 c JOIN p ON p.簽單日 <= c.簽單日",
])
def test_physical_calendar_same_name_rejected(tmp_path, dev, sql):
    assert _mode(_cal(tmp_path, sql)) == "reject"


def test_union_parallel_event_tables_unchanged(tmp_path, dev):
    """UNION 各支是平行的事件表（團險.簽單日）：同一層沒有讀 time_field 的表 → 仍是事件日（與 T-043 相同）。"""
    sql = (f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE} "
           f"UNION ALL SELECT g.簽單日, g.保單號碼 FROM 團險 g WHERE {INFORCE.replace('簽單日', 'g.簽單日')}")
    assert _mode(_stock(tmp_path, sql, snapshot_mode="as_of")) == "end"   # T-053：宣告＝原本推斷值


def test_ascii_identifiers_same_rules(tmp_path, dev):
    """英文 DW：dim_date.date JOIN fact.date 同名 → 拒絕；fact 自己的 date → 事件日。規則不看識別字的語言。"""
    db = _db(tmp_path / "w.db", """
        create table fact(id text primary key, date text, end_date text);
        insert into fact values ('A','2026-07-10',null),('B','2026-08-05','2026-09-15'),('C','2026-09-20',null);
        create table dim_date(date text);
        insert into dim_date values ('2026-07-31'),('2026-08-31'),('2026-09-30');
    """)
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "dev_url": db, **OK})
    write(r, "s/types/ymd.yaml", {"name": "日", "format": "YYYY-MM-DD", **OK})
    write(r, "s/tables/fact.yaml", {"name": "事實", "source": "db", "physical": "main.fact", "grain": "一筆",
                                    "keys": ["id"], **OK})
    write(r, "s/fields/fdate.yaml", {"name": "日期", "table": "fact", "column": "date", "meaning": "m",
                                     "semantic_type": "ymd", **OK})

    def mode(sql, **kw):
        write(r, "s/metrics/inforce.yaml", {
            "name": "有效數", "source": "db", "uses": ["fact"], "aggregate": "count", "additivity": "snapshot",
            "time_field": "fdate", "sql": sql, "outputs": [{"column": "date", "type": "ymd"}, {"column": "id"}],
            **META, **kw})
        return _mode(Store(r))
    assert mode("SELECT d.date, f.id FROM dim_date d JOIN fact f ON f.date <= d.date") == "reject"
    assert mode("SELECT f.date, f.id FROM fact f WHERE f.date <= :as_of", snapshot_mode="as_of") == "end"   # T-053：宣告＝原本推斷值
    assert mode("SELECT f.end_date AS date, f.id FROM fact f WHERE f.date <= :as_of") == "reject"


# ====================================================================== T43V-3：CTE 範圍

def test_cte_scope(tmp_path, dev):
    gen = "WITH m AS (SELECT '2026-08-31' AS d UNION ALL SELECT '2026-09-30') "
    body = "SELECT m.d AS 簽單日, p.保單號碼 FROM m JOIN 保單 p ON p.簽單日 <= m.d"
    # 反過來：外層 m 是實體欄、子查詢裡的同名 m 是常數 → 仍是外層（事件日）
    outer_evt = "WITH m AS (SELECT 簽單日 AS d, 保單號碼 FROM 保單) SELECT m.d AS 簽單日, m.保單號碼 FROM m " \
                "WHERE m.保單號碼 IN (SELECT x FROM (WITH m AS (SELECT 'P1' AS x) SELECT x FROM m) z)"
    assert _mode(_stock(tmp_path, gen + body, snapshot_mode="last")) == "last"   # T-053：宣告＝原本推斷值
    assert _mode(_stock(tmp_path, outer_evt, snapshot_mode="event")) == "event"
    # CTE 引用前一個 CTE
    chain = "WITH a AS (SELECT 簽單日 AS d, 保單號碼 FROM 保單), b AS (SELECT d, 保單號碼 FROM a) " \
            "SELECT b.d AS 簽單日, b.保單號碼 FROM b WHERE b.d <= :as_of"
    assert _mode(_stock(tmp_path, chain, snapshot_mode="as_of")) == "end"   # T-053：宣告＝原本推斷值


# ====================================================================== T43V-4：:as_of 是參數節點

@pytest.mark.parametrize("where", ["p.保單號碼 <> ':as_of'", "1=1 -- :as_of\n", "p.簽單日 <= :as_of_x"])
def test_declared_as_of_needs_parameter_node(tmp_path, dev, where):
    s = _stock(tmp_path, f"SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE {where}", snapshot_mode="as_of")
    q = _q3(s)
    assert ":as_of" in q["error"] and "rows" not in q
    assert any(":as_of" in w.message for w in s.warnings())


def test_inferred_as_of_needs_parameter_node(tmp_path, dev):
    """推斷路徑同樣：字串裡的 ':as_of' 不算用到 :as_of → event（不是 end）。"""
    s = _stock(tmp_path, "SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE p.保單號碼 <> ':as_of'", snapshot_mode="event")   # T-053：宣告＝原本推斷值
    assert _mode(s) == "event"


# ====================================================================== T43V-5：存檔時就擋

def _gov_pkg(tmp_path):
    db = _db(tmp_path / "p.db", POLICY)
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "dev_url": db, **OK})
    write(r, "s/types/ymd.yaml", {"name": "日", "format": "YYYY-MM-DD", **OK})
    write(r, "s/tables/pol.yaml", {"name": "保單", "source": "db", "physical": "保單", "grain": "一張",
                                   "keys": ["保單號碼"], **OK})
    write(r, "s/fields/pol_sdt.yaml", {"name": "保單簽單日", "table": "pol", "column": "簽單日", "meaning": "m",
                                       "semantic_type": "ymd", **OK})
    return r


def _metric(sql, **kw):
    return {"name": "有效保單數", "source": "db", "uses": ["pol"], "aggregate": "count", "additivity": "snapshot",
            "time_field": "pol_sdt", "sql": sql,
            "outputs": [{"column": "簽單日", "type": "ymd"}, {"column": "保單號碼"}], **kw}


@pytest.mark.parametrize("data,word", [
    (_metric("SELECT 簽單日, 保單號碼 FROM 保單", snapshot_mode="as_of"), ":as_of"),
    (_metric(f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", snapshot_mode="as_of", additivity="additive"),
     "additivity"),
    (_metric(f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", snapshot_mode="event", snapshot_field="pol_sdt"),
     "snapshot_field"),
])
def test_propose_rejects_bad_snapshot_mode(tmp_path, dev, data, word):
    g = Governance(_gov_pkg(tmp_path), "s", user="builder")
    res = g.propose("metric", "inforce", data)
    assert res.get("ok") is False and any(word in e and "snapshot_mode" in e for e in res["errors"]), res
    assert not (tmp_path / "sem/s/metrics/inforce.yaml").exists()


def test_update_and_approve_reject_bad_snapshot_mode(tmp_path, dev, monkeypatch):
    r = _gov_pkg(tmp_path)
    g = Governance(r, "s", user="builder")
    good = _metric(f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", snapshot_mode="as_of")
    assert g.propose("metric", "inforce", good).get("ok")
    bad = {**good, "sql": "SELECT 簽單日, 保單號碼 FROM 保單 WHERE 保單號碼 <> ':as_of'"}
    res = g.update("inforce", bad)
    assert res.get("ok") is False and any(":as_of" in e for e in res["errors"]), res
    # 直接改檔（繞過 update）：載入時 warning、approve 擋下
    write(r, "s/metrics/inforce.yaml", {**META, **bad, "id": "inforce", "status": "draft"})
    s = Store(r)
    assert s.errors() == [] and any(":as_of" in w.message for w in s.warnings())
    monkeypatch.setattr(Governance, "_eval_unavailable", lambda self, full: None)   # 只看語意驗證這一關
    res = Governance(r, "s", user="boss").approve("inforce")
    assert res.get("ok") is False and any(":as_of" in e and "snapshot_mode" in e for e in res["errors"]), res


def test_existing_packages_no_snapshot_mode_warnings():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for sem in ["semantics", "examples/saas/semantics", "examples/clinic/semantics", "examples/factory/semantics",
                "examples/insurance/semantics"]:
        assert not [w for w in Store(root / sem).warnings() if "snapshot_mode" in w.message], sem


# ====================================================================== T43V-6：兩步提示

def test_two_step_only_reachable_dims(tmp_path, dev):
    s = _two_sources(tmp_path)
    c = Computer(s, "s", today="2026-12-01")
    q = c.compute("incurred", ratio_to="earned", group_by=["cause"], filters={"cause": "火"})
    assert q["shared_dimensions"] == []
    assert q["two_step"][0] == {"metric": "s.incurred", "group_by": ["cause"], "filters": {"cause": "火"}}
    assert q["two_step"][1] == {"metric": "s.earned"}
    assert "到不了" in q["error"] and "cause" in q["error"]
    # 照第二步做不會因為維度失敗
    step2 = {k: v for k, v in q["two_step"][1].items() if k != "metric"}
    assert "到不了" not in c.compute("earned", **step2).get("error", "")


def test_two_step_without_dims_unchanged(tmp_path, dev):
    s = _two_sources(tmp_path)
    c = Computer(s, "s", today="2026-12-01")
    q = c.compute("incurred", ratio_to="earned")
    assert q["two_step"] == [{"metric": "s.incurred"}, {"metric": "s.earned"}]
    assert "兩次用同一個 period、group_by、filters" in q["error"]


# ====================================================================== T43V-1 與 T-021／T-022 的界線

def test_declared_snapshot_table_column_still_last(tmp_path, dev):
    """別的實體表的日期欄，若那張表在語意包宣告成實體快照表（複合主鍵含這欄，T-022）→ 仍是快照日（last，與 T-021 相同）；
    沒宣告的表 → 拒絕（T43V-1）。"""
    sql = "SELECT b.批改生效日 AS 簽單日, b.單號 AS 保單號碼 FROM 批改 b WHERE b.批改生效日 <= :as_of"
    assert _mode(_cal(tmp_path, sql)) == "reject"
    write(tmp_path / "sem", "s/tables/end.yaml", {"name": "批改", "source": "db", "physical": "批改", "grain": "一筆",
                                                  "keys": ["批改生效日", "單號"], **OK})
    assert _mode(_stock(tmp_path, sql, snapshot_mode="last")) == "last"   # T-053：宣告＝原本推斷值

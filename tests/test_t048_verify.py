"""T-048 獨立驗收（eval/runs/2026-12-06-t048-verify.md）。

T-048 修 T43V-1～6：存量指標沒宣告 snapshot_mode 時，推斷「時間欄是事件日還是快照日」改成比對 time_field 的
實體表＋欄、CTE 依範圍、:as_of 看參數節點；snapshot_mode 宣告錯誤在 propose／update／approve 擋下。

通過的測試＝驗收確認的行為；xfail(strict) ＝本次發現的問題 T48V-n（修好後拿掉標記）。
每個 xfail 的期望都是「拒絕（請宣告 snapshot_mode）或算對」，不指定修法。
手算答案（POLICY）：P1 7/10 起有效、P2 8/5～9/15、P3 9/20 起有效 → 2026Q3 期末（9/30）有效 2 張；
曆（7/31、8/31、9/30）三個月底的存量相加＝1＋2＋2＝5（錯誤答案）。批改 3 筆都在 9/30 以前 → 期末累計 3。
"""
import sqlglot
import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer, ComputeError, _derived_from, _Target
from semantic_mcp.governance import Governance
from test_store import write
from test_t043 import INFORCE, META, OK, _db, _stock
from test_t048 import CAL, _gov_pkg, _metric

J = "p.簽單日 <= c.簽單日 AND (p.終止日 IS NULL OR p.終止日 > c.簽單日)"
SNAP = """
    create table 月快照(簽單日 text, 保單號碼 text);
    insert into 月快照 values ('2026-07-31','P1'),('2026-08-31','P1'),('2026-08-31','P2'),
                             ('2026-09-30','P1'),('2026-09-30','P3');
"""


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def _store(tmp_path, sql, script=CAL, **kw):
    _db(tmp_path / "p.db", script)
    return _stock(tmp_path, sql, **kw)


def _run(s):
    """（推斷的模式或 reject, 2026Q3 的 rows 或 None）。"""
    c = Computer(s, "s", today="2026-12-01")
    try:
        mode = c._snapshot_mode(c.metric("inforce"))
    except ComputeError as e:
        assert "snapshot_mode" in str(e)
        mode = "reject"
    q = c.compute("inforce", period="2026Q3")
    return mode, q.get("rows")


def _reject_or(s, want):
    mode, rows = _run(s)
    assert mode == "reject" or rows == [[want]], (mode, rows)


# ====================================================================== 通過：T-048 擋住的寫法

@pytest.mark.parametrize("sql", [
    f"SELECT c.簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON {J}",
    # 別名對調（p 是日曆、c 是保單）
    "SELECT p.簽單日, c.保單號碼 FROM 曆 p JOIN 保單 c ON c.簽單日 <= p.簽單日 AND (c.終止日 IS NULL OR c.終止日 > p.簽單日)",
    # 同一層的日期包裝：DATE()、CAST、字串相接、視窗函式
    f"SELECT DATE(c.簽單日) AS 簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON {J}",
    f"SELECT CAST(c.簽單日 AS TEXT) AS 簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON {J}",
    f"SELECT c.簽單日 || '' AS 簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON {J}",
    f"SELECT MAX(c.簽單日) OVER (PARTITION BY c.簽單日) AS 簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON {J}",
    # 引號識別字、schema 限定、USING
    f'SELECT "c"."簽單日", "p"."保單號碼" FROM "曆" "c" JOIN "保單" "p" ON {J}',
    f"SELECT c.簽單日, p.保單號碼 FROM main.曆 c JOIN main.保單 p ON {J}",
    "SELECT 簽單日, 保單號碼 FROM 曆 JOIN 保單 USING(簽單日)",
])
def test_same_level_calendar_variants_rejected(tmp_path, dev, sql):
    assert _run(_store(tmp_path, sql))[0] == "reject"


def test_other_event_table_single_key_rejected(tmp_path, dev):
    """批改表（單欄主鍵）的批改生效日當時間欄：拒絕（T43V-1 修好）；宣告 as_of 後＝3。"""
    sql = "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of"
    assert _run(_store(tmp_path, sql))[0] == "reject"


def test_inner_cte_same_name_does_not_shadow_outer(tmp_path, dev):
    sql = (f"WITH x AS (SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}) SELECT x.簽單日, x.保單號碼 FROM x "
           "WHERE x.保單號碼 IN (WITH x AS (SELECT '2026-09-30' AS 簽單日, 'P1' AS 保單號碼 UNION ALL "
           "SELECT '2026-09-30', 'P3') SELECT 保單號碼 FROM x)")
    assert _run(_store(tmp_path, sql)) == ("end", [[2]])


def test_scalar_subquery_and_exists_fine(tmp_path, dev):
    s = _store(tmp_path, "SELECT (SELECT MAX(簽單日) FROM 曆 WHERE 簽單日 <= p.簽單日) AS 簽單日, p.保單號碼 FROM 保單 p")
    assert _run(s)[1] == [[2]] or _run(s)[0] == "reject"


@pytest.mark.parametrize("patch,word", [
    ({"snapshot_mode": "as_of"}, ":as_of"),                                   # 推斷型後來補宣告 as_of
    ({"sql": "SELECT 簽單日, 保單號碼 FROM 保單 -- :as_of"}, ":as_of"),           # 先合法再把 :as_of 移到註解
    ({"additivity": "additive"}, "additivity"),
])
def test_update_cannot_sneak_bad_declaration(tmp_path, dev, patch, word):
    g = Governance(_gov_pkg(tmp_path), "s", user="builder")
    sql = "SELECT 簽單日, 保單號碼 FROM 保單" if "snapshot_mode" in patch else \
        f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}"
    kw = {} if "snapshot_mode" in patch else {"snapshot_mode": "as_of"}
    assert g.propose("metric", "inforce", _metric(sql, **kw)).get("ok")
    res = g.update("inforce", patch)
    assert res.get("ok") is False and any(word in e for e in res["errors"]), res


# ====================================================================== T48V-1：日曆表包一層就繞過 T43V-2 的修正

@pytest.mark.xfail(strict=True, reason="T48V-1：_reads_table 只看欄位所在那一層；日曆表包進 CTE／子查詢後推成 event（5）")
@pytest.mark.parametrize("sql", [
    f"WITH cal AS (SELECT 簽單日 FROM 曆) SELECT c.簽單日, p.保單號碼 FROM cal c JOIN 保單 p ON {J}",
    f"SELECT c.簽單日, p.保單號碼 FROM (SELECT DISTINCT 簽單日 FROM 曆) c JOIN 保單 p ON {J}",
    f"WITH cal AS (SELECT DATE(簽單日) AS 簽單日 FROM 曆) SELECT c.簽單日, p.保單號碼 FROM cal c JOIN 保單 p ON {J}",
])
def test_wrapped_calendar_same_name_not_event(tmp_path, dev, sql):
    _reject_or(_store(tmp_path, sql), 2)


@pytest.mark.xfail(strict=True, reason="T48V-1：PG LATERAL 包日曆表（修前碰巧是 last、修後變 event）")
def test_lateral_calendar_not_event_pg_tree():
    sql = ("SELECT c.簽單日, p.保單號碼 FROM 保單 p CROSS JOIN LATERAL (SELECT 曆.簽單日 FROM 曆 "
           "WHERE 曆.簽單日 >= p.簽單日 AND (p.終止日 IS NULL OR p.終止日 > 曆.簽單日)) c")
    assert _derived_from(sqlglot.parse_one(sql, read="postgres"), "簽單日", _Target("保單", "簽單日")) is not True


@pytest.mark.xfail(strict=True, reason="T48V-1：英文 DW 同樣（dim_date 包進 CTE）")
def test_wrapped_dim_date_ascii(tmp_path, dev):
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
    write(r, "s/tables/fact.yaml", {"name": "事實", "source": "db", "physical": "fact", "grain": "一筆",
                                    "keys": ["id"], **OK})
    write(r, "s/fields/fdate.yaml", {"name": "日期", "table": "fact", "column": "date", "meaning": "m",
                                     "semantic_type": "ymd", **OK})
    write(r, "s/metrics/inforce.yaml", {
        "name": "有效數", "source": "db", "uses": ["fact"], "aggregate": "count", "additivity": "snapshot",
        "time_field": "fdate",
        "sql": "WITH d AS (SELECT date FROM dim_date) SELECT d.date, f.id FROM d JOIN fact f "
               "ON f.date <= d.date AND (f.end_date IS NULL OR f.end_date > d.date)",
        "outputs": [{"column": "date", "type": "ymd"}, {"column": "id"}], **META})
    _reject_or(Store(r), 2)


# ====================================================================== T48V-2：PG 的同名 CTE 遮蔽實體表 → last

def test_cte_shadowing_physical_table_sqlite_fails_loudly(tmp_path, dev):
    """SQLite 對 WITH 保單 AS (… FROM 保單) 報 circular reference：不會算錯（只有 PG 會）。"""
    sql = f"WITH 保單 AS (SELECT 保單號碼, 簽單日, 終止日 FROM 保單 WHERE 業務員 <> 'X') SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}"
    mode, rows = _run(_store(tmp_path, sql))
    assert rows is None


@pytest.mark.xfail(strict=True, reason="T48V-2：非遞迴 CTE 本體裡的同名表在 PG 是實體表，卻被當成遞迴自我引用（False → last）")
def test_cte_shadowing_physical_table_pg_tree():
    sql = (f"WITH 保單 AS (SELECT 保單號碼, 簽單日, 終止日 FROM 保單 WHERE 業務員 <> 'X') "
           f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}")
    assert _derived_from(sqlglot.parse_one(sql, read="postgres"), "簽單日", _Target("保單", "簽單日")) is True


# ====================================================================== T48V-3：複合主鍵推論（含草稿表）

@pytest.mark.xfail(strict=True, reason="T48V-3：事件表的複合主鍵含事件日 → 推成 last（1，應為 3 或拒絕）")
def test_event_table_composite_key_not_snapshot(tmp_path, dev):
    s = _store(tmp_path, "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of")
    write(tmp_path / "sem", "s/tables/endo.yaml", {"name": "批改", "source": "db", "physical": "批改", "grain": "一筆",
                                                   "keys": ["單號", "批改生效日"], **OK})
    _reject_or(Store(tmp_path / "sem"), 3)


@pytest.mark.xfail(strict=True, reason="T48V-3：沒核可的草稿表就能改變已核可指標的算法（拒絕 → last）")
def test_draft_table_does_not_change_approved_metric(tmp_path, dev):
    _store(tmp_path, "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of")
    g = Governance(tmp_path / "sem", "s", user="intern")
    res = g.propose("table", "endo", {"name": "批改", "source": "db", "physical": "批改", "grain": "一筆",
                                      "keys": ["單號", "批改生效日"]})
    assert res.get("ok") and res.get("status") == "draft"
    assert _run(Store(tmp_path / "sem"))[0] == "reject"


# ====================================================================== T48V-4：混合運算式「任一是事件日就算事件日」

@pytest.mark.xfail(strict=True, reason="T48V-4：COALESCE／MAX／CASE 混合快照日與事件日 → event（5）")
@pytest.mark.parametrize("sql", [
    f"SELECT COALESCE(c.簽單日, p.簽單日) AS 簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON {J}",
    "WITH m(d) AS (VALUES ('2026-07-31'),('2026-08-31'),('2026-09-30')) SELECT MAX(m.d, p.簽單日) AS 簽單日, "
    "p.保單號碼 FROM m JOIN 保單 p ON p.簽單日 <= m.d AND (p.終止日 IS NULL OR p.終止日 > m.d)",
])
def test_mixed_expression_not_event(tmp_path, dev, sql):
    _reject_or(_store(tmp_path, sql), 2)


# ====================================================================== T48V-5：別的實體表／schema 的同名欄（不在同一層 JOIN）

@pytest.mark.xfail(strict=True, reason="T48V-5：沒宣告的快照表（月快照.簽單日）與 time_field 同名 → event（5）")
def test_undeclared_snapshot_table_same_name_not_event(tmp_path, dev):
    _reject_or(_store(tmp_path, "SELECT 簽單日, 保單號碼 FROM 月快照", script=CAL + SNAP), 2)


@pytest.mark.xfail(strict=True, reason="T48V-5：physical_key 去掉 schema，snap.保單 被當成 time_field 的 保單")
def test_other_schema_same_table_name_pg_tree():
    tree = sqlglot.parse_one("SELECT s.簽單日, s.保單號碼 FROM snap.保單 s", read="postgres")
    assert _derived_from(tree, "簽單日", _Target("保單", "簽單日")) is not True


# ====================================================================== T48V-6：自我 JOIN 當快照驅動

@pytest.mark.xfail(strict=True, reason="T48V-6：time_field 的表自我 JOIN 當快照日驅動 → event（5）")
def test_self_join_snapshot_driver_not_event(tmp_path, dev):
    sql = ("SELECT d.簽單日, p.保單號碼 FROM 保單 d JOIN 保單 p ON p.簽單日 <= d.簽單日 "
           "AND (p.終止日 IS NULL OR p.終止日 > d.簽單日)")
    _reject_or(_store(tmp_path, sql), 2)


# ====================================================================== T48V-7：applied 仍用子字串判斷 :as_of

@pytest.mark.xfail(strict=True, reason="T48V-7：applied 的「:as_of 綁期末」仍是 ':as_of' in sql 子字串")
def test_applied_bind_note_uses_param_node(tmp_path, dev):
    s = _store(tmp_path, "WITH m AS (SELECT '2026-09-30' AS d) SELECT m.d AS 簽單日, p.保單號碼 FROM m "
                         "JOIN 保單 p ON p.保單號碼 <> ':as_of'")
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")
    assert not any(":as_of 綁期末" in a for a in q["applied"]), q["applied"]

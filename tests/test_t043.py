"""T-043：產險（第五領域）建置發現的通用缺陷。

1. sql_any 去表別名照 Unicode 識別字規則（中文、雙引號、MSSQL 方括號），字串常數不動。
2. 存量型的期末算法：可明確宣告 snapshot_mode；沒宣告時沿時間欄往回追（UNION 各分支、子查詢、CTE、改名），
   推斷不到就拒絕，不靜默改成「只取最後一個快照日」。
3. ratio_to 跨 Source：清楚的錯誤與兩步算法提示。
"""
import sqlite3
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer, snapshot_inference, suggest_snapshot_mode
from semantic_mcp.store import norm_sql
from test_store import write

OK = {"status": "approved"}
META = {"definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], **OK}


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def _db(path: Path, script: str) -> str:
    con = sqlite3.connect(path)
    con.executescript(script)
    con.commit()
    con.close()
    return f"sqlite:///{path}"


# ====================================================================== 1. sql_any 的別名（Unicode 識別字）

FRAG = "業務員代號 NOT LIKE 'TEST%' AND 建檔來源 <> 'UAT測試'"


@pytest.mark.parametrize("sql,dialect", [
    ("SELECT 1 FROM 保單 p WHERE p.業務員代號 NOT LIKE 'TEST%' AND p.建檔來源 <> 'UAT測試'", None),
    ("SELECT 1 FROM 保單 p WHERE p.業務員代號 NOT LIKE 'TEST%' AND p.建檔來源 <> 'UAT測試'", "sqlite"),
    ('SELECT 1 FROM 保單 "保" WHERE "保"."業務員代號" NOT LIKE \'TEST%\' AND "保"."建檔來源" <> \'UAT測試\'',
     "postgresql"),
    ("SELECT 1 FROM 保單 p WHERE [p].[業務員代號] NOT LIKE 'TEST%' AND [p].[建檔來源] <> 'UAT測試'", "mssql"),
    ("SELECT 1 FROM dbo.保單 保 WHERE dbo.保.業務員代號 NOT LIKE 'TEST%' AND 保.建檔來源 <> 'UAT測試'", None),
])
def test_chinese_and_quoted_aliases_are_stripped(sql, dialect):
    assert norm_sql(FRAG, dialect) in norm_sql(sql, dialect)


def test_fragment_with_alias_quoted_or_bracketed_matches_plain():
    assert norm_sql("本公司承保比例 > 0") in norm_sql('SELECT 1 FROM t p WHERE "p"."本公司承保比例">0')
    assert norm_sql('"本公司承保比例" > 0') in norm_sql("SELECT 1 FROM t p WHERE p.本公司承保比例 > 0")
    assert norm_sql("本公司承保比例 > 0", "mssql") in norm_sql("SELECT 1 FROM t p WHERE [p].[本公司承保比例]>0", "mssql")
    # 含空白的引號名稱（雜湊名稱）前面的別名也去掉
    assert norm_sql('"承保 比例" > 0') in norm_sql('SELECT 1 FROM t p WHERE p."承保 比例" > 0')


def test_ascii_behaviour_unchanged_and_strings_untouched():
    assert norm_sql("tg023 = 'Y'") in norm_sql("SELECT 1 FROM t g WHERE g.tg023='Y'")
    assert norm_sql("ma017 <> '3'") in norm_sql("c.ma017!='3'")
    # 字串常數裡的 a.b 不當別名去掉：'p.q' 與 'q' 不同
    assert norm_sql("memo = 'q'") not in norm_sql("SELECT 1 FROM t WHERE memo = 'p.q'")
    assert norm_sql("memo = '保.單'") in norm_sql("SELECT 1 FROM t WHERE memo = '保.單'")
    assert norm_sql("x = 1.5") in norm_sql("SELECT 1 FROM t WHERE t.x = 1.5")
    # 引號識別字的內容仍不能當條件（T20V-2）
    assert "ok = 'y'" not in norm_sql('SELECT cust AS "ok = \'Y\'" FROM orders')


def test_store_rule_with_chinese_alias_passes(tmp_path):
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite",
                                   "dev_url": "sqlite:///x.db", **OK})
    write(r, "s/tables/pol.yaml", {"name": "保單", "source": "db", "physical": "保單", "grain": "一張",
                                   "keys": ["保單號碼"], **OK})
    write(r, "s/rules/no_test.yaml", {"name": "排除測試資料", "statement": "排除測試業務員與 UAT 資料",
                                      "applies_to": ["pol"], "sql_any": [FRAG], **OK})
    write(r, "s/metrics/cnt.yaml", {
        "name": "保單數", "source": "db", "uses": ["pol"], "aggregate": "count",
        "sql": "SELECT p.保單號碼 FROM 保單 p WHERE p.業務員代號 NOT LIKE 'TEST%' AND p.建檔來源 <> 'UAT測試'",
        **META})
    assert Store(r).errors() == []
    write(r, "s/metrics/cnt.yaml", {
        "name": "保單數", "source": "db", "uses": ["pol"], "aggregate": "count",
        "sql": "SELECT p.保單號碼 FROM 保單 p WHERE p.業務員代號 NOT LIKE 'TEST%'", **META})
    assert any("no_test" in str(e) for e in Store(r).errors())


# ====================================================================== 2. 存量型的期末算法

POLICY = """
    create table 保單(保單號碼 text primary key, 簽單日 text, 終止日 text, 業務員 text);
    insert into 保單 values ('P1','2026-07-10',null,'A'),('P2','2026-08-05','2026-09-15','A'),
                           ('P3','2026-09-20',null,'B');
    create table 團險(保單號碼 text primary key, 簽單日 text, 生效日 text, 終止日 text);
    insert into 團險 values ('G1','2026-08-20','2026-09-01',null);
"""
INFORCE = "簽單日 <= :as_of AND (終止日 IS NULL OR 終止日 > :as_of)"


def _stock(tmp_path: Path, sql: str, time_col: str = "簽單日", **extra) -> Store:
    db = f"sqlite:///{tmp_path / 'p.db'}" if (tmp_path / "p.db").exists() else _db(tmp_path / "p.db", POLICY)
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "dev_url": db, **OK})
    write(r, "s/types/ymd.yaml", {"name": "日", "format": "YYYY-MM-DD", **OK})
    write(r, "s/tables/pol.yaml", {"name": "保單", "source": "db", "physical": "保單", "grain": "一張",
                                   "keys": ["保單號碼"], **OK})
    write(r, "s/fields/pol_sdt.yaml", {"name": "保單簽單日", "table": "pol", "column": "簽單日", "meaning": "m",
                                       "semantic_type": "ymd", **OK})
    write(r, "s/metrics/inforce.yaml", {
        "name": "有效保單數", "source": "db", "uses": ["pol"], "aggregate": "count", "additivity": "snapshot",
        "time_field": "pol_sdt", "sql": sql,
        "outputs": [{"column": time_col, "type": "ymd"}, {"column": "保單號碼"}], **META, **extra})
    s = Store(r)
    assert s.errors() == [], s.errors()
    return s


def _rows(q):
    assert "error" not in q, q
    return q["rows"]


def _mode(q):
    return next(a for a in q["applied"] if a.startswith("存量算法"))


def test_direct_event_column_inferred_as_of(tmp_path, dev):
    s = _stock(tmp_path, f"SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE {INFORCE}", snapshot_mode="as_of")   # T-053：宣告＝原本推斷值
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026-08")
    assert _rows(q) == [[2]]                       # 8/31：P1、P2 有效
    assert "as_of" in _mode(q) and suggest_snapshot_mode(s, "s.inforce")[0] is None \
        and snapshot_inference(s, "s.inforce")["mode"] == "as_of"   # D-122：不給建議，推斷只留給交叉警告


def test_renamed_through_cte_and_chinese_alias(tmp_path, dev):
    sql = (f"WITH 有效 AS (SELECT 保.簽單日 AS d, 保.保單號碼 FROM 保單 保 WHERE {INFORCE}) "
           "SELECT x.d AS 日期, x.保單號碼 FROM 有效 x")
    s = _stock(tmp_path, sql, time_col="日期", snapshot_mode="as_of")   # T-053：宣告＝原本推斷值
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026-09")
    assert _rows(q) == [[2]]                       # 9/30：P1、P3（P2 9/15 終止）
    assert "as_of" in _mode(q)


def test_union_top_level_same_column_inferred(tmp_path, dev):
    sql = (f"SELECT 簽單日 AS 簽約日, 保單號碼 FROM 保單 WHERE {INFORCE} "
           f"UNION ALL SELECT g.簽單日, g.保單號碼 FROM 團險 g WHERE {INFORCE.replace('簽單日', 'g.簽單日')}")
    s = _stock(tmp_path, sql, time_col="簽約日", snapshot_mode="as_of")   # T-053：宣告＝原本推斷值
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026-08")
    assert _rows(q) == [[3]]                       # 8/31：P1、P2、G1
    assert "as_of" in _mode(q)


def test_union_branches_disagree_refused_then_declared(tmp_path, dev):
    """頂層 UNION，第二支用生效日（不是 time_field 的實體欄）：推斷不到 → 拒絕，不靜默改成「只取最後一個快照日」。"""
    sql = (f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE} "
           "UNION ALL SELECT 生效日, 保單號碼 FROM 團險 WHERE 生效日 <= :as_of AND 終止日 IS NULL")
    s = _stock(tmp_path, sql)
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026-09")
    assert "snapshot_mode" in q["error"] and q.get("suggested_snapshot_mode") is None   # D-122：不推斷、不建議
    assert snapshot_inference(s, "s.inforce")["mode"] is None and "UNION" in snapshot_inference(s, "s.inforce")["why"]
    s = _stock(tmp_path, sql, snapshot_mode="as_of")
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026-09")
    assert _rows(q) == [[3]]                       # 9/30：P1、P3、G1（期末求值，不依時間欄篩列）
    assert "snapshot_mode 宣告" in _mode(q)


def test_subquery_rename_and_star_passthrough(tmp_path, dev):
    sql = (f"SELECT s.d AS doc_date, s.保單號碼 FROM (SELECT * , 簽單日 AS d FROM 保單 WHERE {INFORCE}) s")
    s = _stock(tmp_path, sql, time_col="doc_date", snapshot_mode="as_of")   # T-053：宣告＝原本推斷值
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026-08")
    assert _rows(q) == [[2]] and "as_of" in _mode(q)


def test_generated_snapshot_date_still_last(tmp_path, dev):
    """時間欄是 SQL 產生的月底（遞迴 CTE）：確定不是實體欄 → last（只取最後一個快照日），照實寫「推斷」。"""
    sql = ("WITH RECURSIVE m(d) AS (SELECT '2026-07-31' UNION ALL SELECT date(d, '+1 day', '+1 month', '-1 day') "
           "FROM m WHERE d < '2026-10-31') "
           "SELECT m.d AS 月底, p.保單號碼 FROM m JOIN 保單 p ON p.簽單日 <= m.d "
           "AND (p.終止日 IS NULL OR p.終止日 > m.d)")
    s = _stock(tmp_path, sql, time_col="月底", snapshot_mode="last")   # T-053：宣告＝原本推斷值
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")
    assert _rows(q) == [[2]]                       # 9/30 一天（P1、P3），不是三個月底相加
    assert "last" in _mode(q) and suggest_snapshot_mode(s, "s.inforce")[0] is None \
        and snapshot_inference(s, "s.inforce")["mode"] == "last"   # D-122：不給建議，推斷只留給交叉警告


def test_declared_mode_overrides_inference(tmp_path, dev):
    s = _stock(tmp_path, f"SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE {INFORCE}", snapshot_mode="event")
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026-08")
    assert _rows(q) == [[1]]                       # 依期間篩事件日：8 月簽單、:as_of（8/31）仍有效的只有 P2
    assert "event" in _mode(q)


def test_declared_mode_validation(tmp_path, dev):
    s = _stock(tmp_path, "SELECT p.簽單日, p.保單號碼 FROM 保單 p", snapshot_mode="as_of")
    assert ":as_of" in Computer(s, "s", today="2026-12-01").compute("inforce", period="2026-08")["error"]
    s = _stock(tmp_path, f"SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE {INFORCE}", snapshot_mode="as_of",
               additivity="additive")
    assert "additivity" in Computer(s, "s", today="2026-12-01").compute("inforce", period="2026-08")["error"]


# ====================================================================== 3. ratio_to 跨 Source

def test_cross_source_ratio_explains_two_steps(tmp_path, dev):
    pdb = _db(tmp_path / "p.db", "create table pol(pno text, prem real, dt text);"
                                 "insert into pol values ('P1',100,'2026-08-01');")
    cdb = _db(tmp_path / "c.db", "create table clm(cno text, pno text, paid real, dt text);"
                                 "insert into clm values ('C1','P1',30,'2026-08-03');")
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/policy.yaml", {"name": "保單系統", "type": "database", "dialect": "sqlite", "dev_url": pdb, **OK})
    write(r, "s/sources/claims.yaml", {"name": "理賠系統", "type": "database", "dialect": "sqlite", "dev_url": cdb,
                                       **OK})
    write(r, "s/metrics/earned.yaml", {"name": "已賺保費", "source": "policy", "sql": "SELECT prem AS value FROM pol",
                                       **META})
    write(r, "s/metrics/incurred.yaml", {"name": "已發生賠款", "source": "claims",
                                         "sql": "SELECT paid AS value FROM clm", **META})
    s = Store(r)
    assert s.errors() == [], s.errors()
    c = Computer(s, "s", today="2026-12-01")
    q = c.compute("incurred", ratio_to="earned")
    err = q["error"]
    assert "不在同一個資料來源" in err and "兩步" in err
    assert "s.incurred" in err and "s.earned" in err and "s.claims" in err and "s.policy" in err
    assert q["two_step"] == [{"metric": "s.incurred"}, {"metric": "s.earned"}]
    assert q["numerator_source"] == "s.claims" and q["denominator_source"] == "s.policy"
    # 兩步各自算得出來
    assert _rows(c.compute("incurred")) == [[30.0]] and _rows(c.compute("earned")) == [[100.0]]


# ====================================================================== 既有語意包

@pytest.mark.parametrize("sem", ["semantics", "examples/saas/semantics", "examples/clinic/semantics",
                                 "examples/factory/semantics", "examples/insurance/semantics"])
def test_existing_snapshot_metrics_still_inferred(sem, dev):
    """既有存量指標（沒寫 snapshot_mode）都推斷得出算法，不會因為「推斷不到」被拒絕。"""
    from semantic_mcp.compute import ComputeError
    s = Store(Path(__file__).resolve().parent.parent / sem)
    for full, obj in s.of_kind("metric").items():
        if obj.additivity != "snapshot" or obj.status != "approved":
            continue
        c = Computer(s, s.package_of(full), today="2026-12-01")
        try:
            mi = c.metric(full)
        except ComputeError as e:
            if "連" in str(e):           # 這個容器連不到該 Source：只驗得到的
                continue
            raise
        assert c._snapshot_mode(mi) in ("end", "event", "last"), full

"""T-043 獨立驗收（2026-12-06）：對抗式重現案例。

預期失敗（已知缺陷）用 xfail(strict=True, reason="T43V-n")；其餘是確認行為正確的正常斷言。
報告：eval/runs/2026-12-06-t043-verify.md
"""
import sqlite3
from pathlib import Path

import pytest

import semantic_mcp.compute as compute_mod
from semantic_mcp import Store
from semantic_mcp.compute import Computer, ComputeError
from semantic_mcp.store import norm_sql
from test_store import write
from test_t043 import INFORCE, META, OK, POLICY, _db, _stock

ROOT = Path(__file__).resolve().parent.parent
FRAG = "業務員代號 NOT LIKE 'TEST%' AND 建檔來源 <> 'UAT測試'"


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def _covers(frag, sql, dialect=None):
    return norm_sql(frag, dialect) in norm_sql(sql, dialect)


# ====================================================================== 1. norm_sql（通過的）

@pytest.mark.parametrize("sql,dialect", [
    ("SELECT 1 FROM t `保` WHERE `保`.`業務員代號` NOT LIKE 'TEST%' AND `保`.`建檔來源` <> 'UAT測試'", "mysql"),
    ("SELECT 1 FROM s.t WHERE s.t.業務員代號 NOT LIKE 'TEST%' AND s.t.建檔來源 <> 'UAT測試'", None),
    ('SELECT 1 FROM d.s.t WHERE "d"."s"."t"."業務員代號" NOT LIKE \'TEST%\' AND d.s.t.建檔來源 <> \'UAT測試\'',
     "postgresql"),
    ("SELECT 1 FROM t P WHERE P.業務員代號 not like 'TEST%' and p.建檔來源 <> 'UAT測試'", None),
    ("SELECT 1 FROM t ｐ WHERE ｐ.業務員代號 NOT LIKE 'TEST%' AND ｐ.建檔來源 <> 'UAT測試'", None),
    ("SELECT 1 FROM t ｐ１ WHERE ｐ１.業務員代號 NOT LIKE 'TEST%' AND ｐ１.建檔來源 <> 'UAT測試'", "postgresql"),
    ("SELECT 1 FROM t p_保 WHERE p_保.業務員代號 NOT LIKE 'TEST%' AND p_保.建檔來源 <> 'UAT測試'", None),
    ("SELECT 1 FROM t 保 WHERE 保.業務員代號 NOT LIKE 'TEST%' /* 保.x */ AND 保.建檔來源 <> 'UAT測試'", None),
])
def test_unicode_alias_variants_match(sql, dialect):
    assert _covers(FRAG, sql, dialect)


def test_strings_comments_and_quoted_dots_not_loosened():
    assert not _covers("memo = '保.單'", "SELECT 1 FROM t WHERE memo = '單'")
    assert not _covers("memo = '單'", "SELECT 1 FROM t WHERE memo = '保.單'")
    assert _covers("memo = '保.單'", "SELECT 1 FROM t WHERE memo = E'保.單'", "postgresql")
    assert _covers("memo = '保.單'", "SELECT 1 FROM t WHERE memo = $$保.單$$", "postgresql")
    # 註解裡的條件不算
    assert not _covers("業務員代號 <> 'X'", "SELECT 1 FROM t 保 WHERE 1=1 -- 保.業務員代號 <> 'X'\n")
    # 一個名叫 "p.業務員代號" 的欄（引號內含點）不等於 業務員代號
    assert not _covers("業務員代號 <> 'X'", 'SELECT 1 FROM t WHERE "p.業務員代號" <> \'X\'')
    assert not _covers("業務員代號 <> 'X'", "SELECT 1 FROM t WHERE [p.業務員代號] <> 'X'", "mssql")
    # 引號識別字內容不能當條件（T20V-2 仍成立）
    assert not _covers("建檔來源 <> 'u'", 'SELECT x AS "建檔來源 <> \'U\'" FROM t', "postgresql")


def test_norm_sql_long_input_linear():
    import time
    for s in ["保" * 100000, "保." * 50000, "'" + "a." * 50000, "p.保 = 1 and " * 8000]:
        t = time.perf_counter()
        norm_sql(s)
        assert time.perf_counter() - t < 1.0


# ====================================================================== 1. norm_sql（缺陷）

@pytest.mark.xfail(strict=True, reason="T43V-7")
@pytest.mark.parametrize("alias", ["😀", "保・單"])
def test_pg_unquoted_alias_with_non_word_chars_stripped(alias):
    """PostgreSQL 不帶引號的識別字可含 emoji、・（store._IDENT_CHAR 也這樣認），去別名卻只認 \\w：
    😀.欄 不去、保・單.欄 只去一半變成 保・欄（fail closed：誤判缺條件）。"""
    sql = f"SELECT 1 FROM t {alias} WHERE {alias}.業務員代號 NOT LIKE 'TEST%' AND {alias}.建檔來源 <> 'UAT測試'"
    assert _covers(FRAG, sql, "postgresql")


@pytest.mark.xfail(strict=True, reason="T43V-8")
def test_rule_fragment_not_satisfied_by_longer_column_name():
    """純子字串比對：舊業務員代號 的條件讓 業務員代號 的規則算已套用（修前就有；中文沒有詞界，撞名機率更高）。"""
    assert not _covers("業務員代號 NOT LIKE 'TEST%'", "SELECT 1 FROM t WHERE 舊業務員代號 NOT LIKE 'TEST%'")


@pytest.mark.xfail(strict=True, reason="T43V-8")
def test_rule_fragment_columns_from_other_table_not_accepted():
    """去別名後多欄條件可由「別的表的同名欄」滿足（中文自 T-043 起與 ASCII 相同）；規則作者也無法用 p. 綁表。"""
    sql = ("SELECT 1 FROM 保單 p JOIN 理賠 c ON c.保單號碼 = p.保單號碼 "
           "WHERE c.業務員代號 NOT LIKE 'TEST%' AND c.建檔來源 <> 'UAT測試'")
    assert not _covers("p.業務員代號 NOT LIKE 'TEST%' AND p.建檔來源 <> 'UAT測試'", sql)


# ====================================================================== 2. snapshot_mode 推斷（通過的）

def _mode_or_reject(s):
    c = Computer(s, "s", today="2026-12-01")
    try:
        return c._snapshot_mode(c.metric("inforce"))
    except ComputeError:
        return "reject"


@pytest.mark.parametrize("sql,time_col,want", [
    (f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE} UNION SELECT 簽單日, 保單號碼 FROM 團險 WHERE {INFORCE}",
     "簽單日", "end"),
    (f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE} INTERSECT SELECT 簽單日, 保單號碼 FROM 保單", "簽單日", "end"),
    (f"(SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}) UNION ALL (SELECT 簽單日, 保單號碼 FROM 團險 WHERE {INFORCE})",
     "簽單日", "end"),
    (f"WITH a AS (SELECT 簽單日 AS x, 保單號碼 FROM 保單 WHERE {INFORCE}), b AS (SELECT x AS y, 保單號碼 FROM a) "
     "SELECT y AS 簽單日, 保單號碼 FROM b", "簽單日", "end"),
    (f"SELECT MAX(簽單日) OVER (PARTITION BY 業務員) AS 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", "簽單日", "end"),
    (f"SELECT COALESCE(簽單日, :as_of) AS 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", "簽單日", "end"),
    (f"SELECT CAST(簽單日 AS DATE) AS 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", "簽單日", "end"),
    (f"SELECT DATE(p.簽單日) AS 簽單日, p.保單號碼 FROM 保單 p WHERE {INFORCE}", "簽單日", "end"),
    (f"SELECT q.簽單日, q.保單號碼 FROM (SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}) AS q", "簽單日", "end"),
    # 追不到 → 拒絕（fail closed）
    (f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE} EXCEPT SELECT 生效日, 保單號碼 FROM 團險", "簽單日", "reject"),
    (f"SELECT (SELECT MAX(x.簽單日) FROM 保單 x WHERE x.保單號碼 = p.保單號碼) AS 簽單日, p.保單號碼 FROM 保單 p "
     f"WHERE {INFORCE.replace('簽單日', 'p.簽單日')}", "簽單日", "reject"),
    ("WITH RECURSIVE r(d, n) AS (SELECT 簽單日, 保單號碼 FROM 保單 UNION ALL SELECT date(d,'+1 month'), n FROM r "
     "WHERE d < '2026-10-01') SELECT d AS 簽單日, n AS 保單號碼 FROM r", "簽單日", "reject"),
    ("WITH m(d) AS (VALUES ('2026-08-31'),('2026-09-30')) SELECT m.d AS 簽單日, p.保單號碼 FROM m "
     "JOIN 保單 p ON p.簽單日 <= m.d", "簽單日", "reject"),
    # CTE 產生的常數月底（名稱不同於實體表）→ last
    ("WITH 月 AS (SELECT '2026-09-30' AS 簽單日) SELECT s.簽單日, p.保單號碼 FROM 月 s JOIN 保單 p ON p.簽單日 <= s.簽單日",
     "簽單日", "last"),
])
def test_inference_cases(tmp_path, dev, sql, time_col, want):
    assert _mode_or_reject(_stock(tmp_path, sql, time_col=time_col)) == want


def test_unparsable_sql_never_silently_last(tmp_path, dev):
    s = _stock(tmp_path, "SELECT 簽單日, 保單號碼 FROM 保單 WHERE (((")
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")
    assert "error" in q and "rows" not in q


# ====================================================================== 2. snapshot_mode 推斷（缺陷）

CAL = POLICY + """
    create table 曆(簽單日 text);
    insert into 曆 values ('2026-07-31'),('2026-08-31'),('2026-09-30');
    create table 批改(單號 text, 批改生效日 text);
    insert into 批改 values ('E1','2026-07-10'),('E2','2026-08-05'),('E3','2026-09-20');
"""


def _stock_cal(tmp_path, sql, **kw):
    _db(tmp_path / "p.db", CAL)
    return _stock(tmp_path, sql, **kw)


def _q3(s):
    return Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")


@pytest.mark.xfail(strict=True, reason="T43V-1")
def test_other_physical_column_not_assumed_snapshot_date(tmp_path, dev):
    """時間欄是實體表的另一個事件日欄（不是 time_field 的欄）：推斷成「確定不是實體欄」→ 靜默 last，
    只算期間內最後一個批改生效日（9/20）那 1 筆；期末存量應是 3（或拒絕請宣告）。"""
    s = _stock_cal(tmp_path, "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of")
    q = _q3(s)
    assert "error" in q or q["rows"] == [[3]], q.get("rows")


@pytest.mark.xfail(strict=True, reason="T43V-2")
def test_physical_calendar_table_same_column_name_not_event(tmp_path, dev):
    """實體日曆表的欄與 time_field 的欄同名：只比欄名、不比表 → 推成 event，Q3 把 3 個月底的存量相加（5，應為 2 或拒絕）。"""
    s = _stock_cal(tmp_path, "SELECT c.簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON p.簽單日 <= c.簽單日 "
                             "AND (p.終止日 IS NULL OR p.終止日 > c.簽單日)")
    q = _q3(s)
    assert "error" in q or q["rows"] == [[2]], q.get("rows")


def test_physical_calendar_declared_last_is_correct(tmp_path, dev):
    s = _stock_cal(tmp_path, "SELECT c.簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON p.簽單日 <= c.簽單日 "
                             "AND (p.終止日 IS NULL OR p.終止日 > c.簽單日)", snapshot_mode="last")
    assert _q3(s)["rows"] == [[2]]


@pytest.mark.xfail(strict=True, reason="T43V-3")
def test_nested_cte_with_same_name_does_not_change_inference(tmp_path, dev):
    """_cte_map 不分範圍：WHERE 子查詢裡另一個同名 CTE m 蓋掉外層 m → 由 last（2）變成 event（4）。"""
    gen = "WITH m AS (SELECT '2026-08-31' AS d UNION ALL SELECT '2026-09-30') "
    body = ("SELECT m.d AS 簽單日, p.保單號碼 FROM m JOIN 保單 p ON p.簽單日 <= m.d "
            "AND (p.終止日 IS NULL OR p.終止日 > m.d)")
    assert _mode_or_reject(_stock(tmp_path, gen + body)) == "last"
    shadow = " WHERE p.保單號碼 IN (SELECT 保單號碼 FROM (WITH m AS (SELECT 簽單日 AS d, 保單號碼 FROM 保單) " \
             "SELECT 保單號碼 FROM m) z)"
    q = _q3(_stock(tmp_path, gen + body + shadow))
    assert q.get("rows") == [[2]], q.get("rows")


@pytest.mark.xfail(strict=True, reason="T43V-4")
def test_declared_as_of_requires_real_parameter(tmp_path, dev):
    """宣告 as_of 的驗證是 ':as_of' in sql 原文：字串常數裡的 ':as_of' 也過，結果是全部列（3）卻標成期末存量。"""
    s = _stock(tmp_path, "SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE p.保單號碼 <> ':as_of'", snapshot_mode="as_of")
    assert "error" in _q3(s)


@pytest.mark.xfail(strict=True, reason="T43V-5")
def test_declared_mode_errors_caught_at_load(tmp_path, dev):
    """snapshot_mode 的宣告錯誤（as_of 沒有 :as_of、配非 snapshot）只在 compute 時報，Store／fly check／核可都看不到。"""
    with pytest.raises(AssertionError):
        _stock(tmp_path, "SELECT p.簽單日, p.保單號碼 FROM 保單 p", snapshot_mode="as_of")


# ====================================================================== 3. ratio_to 跨 Source

def _two_sources(tmp_path):
    pdb = _db(tmp_path / "p.db", "create table pol(pno text, prem real, idno text);"
                                 "insert into pol values ('P1',100,'X1');")
    cdb = _db(tmp_path / "c.db", "create table clm(cno text, paid real, cause text);"
                                 "insert into clm values ('C1',30,'火');")
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/policy.yaml", {"name": "保單系統", "type": "database", "dialect": "sqlite", "dev_url": pdb, **OK})
    write(r, "s/sources/claims.yaml", {"name": "理賠系統", "type": "database", "dialect": "sqlite", "dev_url": cdb, **OK})
    write(r, "s/tables/pol.yaml", {"name": "保單", "source": "policy", "physical": "pol", "grain": "一張",
                                   "keys": ["pno"], **OK})
    write(r, "s/tables/clm.yaml", {"name": "理賠", "source": "claims", "physical": "clm", "grain": "一件",
                                   "keys": ["cno"], **OK})
    write(r, "s/fields/idno.yaml", {"name": "身分證", "table": "pol", "column": "idno", "meaning": "m",
                                    "sensitivity": "pii", **OK})
    write(r, "s/fields/cause.yaml", {"name": "出險原因", "table": "clm", "column": "cause", "meaning": "m", **OK})
    write(r, "s/metrics/earned.yaml", {"name": "已賺保費", "source": "policy", "uses": ["pol"],
                                       "sql": "SELECT prem AS value, idno FROM pol",
                                       "outputs": [{"column": "value"}, {"column": "idno"}], **META})
    write(r, "s/metrics/incurred.yaml", {"name": "已發生賠款", "source": "claims", "uses": ["clm"],
                                         "sql": "SELECT paid AS value, cause FROM clm",
                                         "outputs": [{"column": "value"}, {"column": "cause"}], **META})
    s = Store(r)
    assert s.errors() == [], s.errors()
    return s


def test_cross_source_ratio_runs_no_sql_and_leaks_nothing(tmp_path, dev, monkeypatch):
    s = _two_sources(tmp_path)
    calls = []
    monkeypatch.setattr(compute_mod, "run", lambda *a, **k: calls.append(a) or pytest.fail("不該執行 SQL"))
    q = Computer(s, "s", today="2026-12-01").compute("earned", ratio_to="incurred")
    assert calls == []
    assert q["numerator_source"] == "s.policy" and q["denominator_source"] == "s.claims"
    assert q["two_step"] == [{"metric": "s.earned"}, {"metric": "s.incurred"}]
    blob = repr(q)
    assert "X1" not in blob and "idno" not in blob and "rows" not in q


@pytest.mark.xfail(strict=True, reason="T43V-6")
def test_two_step_hint_does_not_suggest_unreachable_group_by(tmp_path, dev):
    """group_by 的維度分母指標到不了（shared_dimensions 是空的），提示仍叫你第二步用同一個 group_by／filters，照做會失敗。"""
    s = _two_sources(tmp_path)
    c = Computer(s, "s", today="2026-12-01")
    q = c.compute("incurred", ratio_to="earned", group_by=["cause"], filters={"cause": "火"})
    assert q["shared_dimensions"] == []
    assert "error" in c.compute("earned", group_by=["cause"])        # 照提示做的第二步失敗
    assert "compute(metric='s.earned', group_by=['cause']" not in q["error"]


# ====================================================================== 4. 回歸：既有語意包推斷結果與修前相同

def _old_mode(c, mi):
    """T-043 之前（e49d730~1）的推斷：只看頂層 SELECT，同名輸出欄裡有沒有 time_field 的實體欄名；解析失敗 → last。"""
    from sqlglot import exp
    if not mi.time_col or mi.obj.snapshot_field:
        return "last"
    tf = c._res(mi.obj.time_field, mi.full) if mi.obj.time_field else None
    phys = (c._obj(tf).column or "").lower() if tf else ""
    try:
        tree = c._parse(mi.obj.sql, mi.dialect)
    except Exception:  # noqa: BLE001
        return "last"
    event = False
    for e in (tree.expressions if isinstance(tree, exp.Select) else []):
        if e.alias_or_name == mi.time_col:
            event = bool(phys) and any(x.name.lower() == phys for x in e.find_all(exp.Column))
    if not event:
        return "last"
    t = c._res(c._obj(tf).table, tf)
    keys = {k.lower() for k in c._obj(t).keys} if t and t in c.store.objects else set()
    if len(keys) > 1 and phys in keys:
        return "last"
    return "end" if ":as_of" in (mi.obj.sql or "") else "event"


@pytest.mark.parametrize("sem", ["semantics", "examples/saas/semantics", "examples/clinic/semantics",
                                 "examples/factory/semantics", "examples/insurance/semantics"])
def test_existing_packages_mode_unchanged(sem, dev):
    s = Store(ROOT / sem)
    seen = 0
    for full, obj in s.of_kind("metric").items():
        if obj.additivity != "snapshot" or obj.status != "approved":
            continue
        c = Computer(s, s.package_of(full), today="2026-12-01")
        try:
            mi = c.metric(full)
        except ComputeError as e:
            if "連" in str(e):
                continue
            raise
        seen += 1
        assert c._snapshot_mode(mi) == _old_mode(c, mi), full

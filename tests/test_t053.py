"""T-053（D-104）：存量指標（additivity: snapshot）必須宣告 snapshot_mode；推斷只當建議與交叉警告。

- 沒宣告：compute 拒絕並附建議（「看起來像 last，請宣告」）；propose／update 擋下並附建議；載入時 warning。
- 有宣告：以宣告為準；推斷結果不同時 applied 與 check 發警告（不改數字）。
- T48V-1～7 的重現 SQL：宣告後算出手算答案；未宣告全部拒絕（不靜默）。
手算（POLICY）：P1 7/10 起、P2 8/5～9/15、P3 9/20 起 → 2026Q3 期末（9/30）有效 2；批改 3 筆都在 9/30 前 → 3。
"""
import pytest

from semantic_mcp import Store
from semantic_mcp.check import main as check_main
from semantic_mcp.compute import (SNAPSHOT_QUESTION, Computer, ComputeError, snapshot_cross_warnings, snapshot_inference,
                                  suggest_snapshot_mode)
from semantic_mcp.governance import Governance
from test_store import write
from test_t043 import INFORCE, META, OK, POLICY, _db
from test_t048 import CAL, _gov_pkg, _metric

import os as _os  # T-079
_SFX = f"_{_os.getpid()}"   # T-079：PG 庫名／角色名加行程唯一後綴，多個 pytest 行程同時跑不互撞

J = "p.簽單日 <= c.簽單日 AND (p.終止日 IS NULL OR p.終止日 > c.簽單日)"
SNAP = """
    create table 月快照(簽單日 text, 保單號碼 text);
    insert into 月快照 values ('2026-07-31','P1'),('2026-08-31','P1'),('2026-08-31','P2'),
                             ('2026-09-30','P1'),('2026-09-30','P3');
"""
PG_ADMIN = "postgresql://dev:dev@localhost/postgres"
PG_DB = f"t053_snapshot{_SFX}"


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def _pkg(tmp_path, sql, url, dialect="sqlite", extra_tables=(), **kw):
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": dialect, "dev_url": url, **OK})
    write(r, "s/types/ymd.yaml", {"name": "日", "format": "YYYY-MM-DD", **OK} if dialect == "sqlite"
          else {"name": "日", "base": "date", **OK})
    write(r, "s/tables/pol.yaml", {"name": "保單", "source": "db", "physical": "保單", "grain": "一張",
                                   "keys": ["保單號碼"], **OK})
    write(r, "s/fields/pol_sdt.yaml", {"name": "保單簽單日", "table": "pol", "column": "簽單日", "meaning": "m",
                                       "semantic_type": "ymd", **OK})
    for tid, data in extra_tables:
        write(r, f"s/tables/{tid}.yaml", {**data, **OK})
    write(r, "s/metrics/inforce.yaml", {
        "name": "有效保單數", "source": "db", "uses": ["pol"], "aggregate": "count", "additivity": "snapshot",
        "time_field": "pol_sdt", "sql": sql,
        "outputs": [{"column": "簽單日", "type": "ymd"}, {"column": "保單號碼"}], **META, **kw})
    return Store(r)


def _sqlite(tmp_path, sql, script=CAL, **kw):
    if not (tmp_path / "p.db").exists():
        _db(tmp_path / "p.db", script)
    return _pkg(tmp_path, sql, f"sqlite:///{tmp_path / 'p.db'}", **kw)


def _q3(s):
    return Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")


def _refused(s):
    q = _q3(s)
    assert "rows" not in q and "snapshot_mode" in q["error"] and "D-104" in q["error"], q
    return q


# ====================================================================== 1. 沒宣告：compute 拒絕並附建議

def test_undeclared_compute_refuses_with_suggestion(tmp_path, dev):
    s = _sqlite(tmp_path, f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}")
    q = _refused(s)
    # D-122：不給單一建議，列三種模式的意思與判斷問題
    assert "看起來像" not in q["error"] and "snapshot_mode: as_of" not in q["error"]
    assert SNAPSHOT_QUESTION in q["error"] and all(m in q["error"] for m in ("as_of＝", "event＝", "last＝"))
    assert q.get("suggested_snapshot_mode") is None and set(q["possible_snapshot_modes"]) == {"as_of", "event", "last"}
    # 沒給 period（隱含 ..今天）也一樣拒絕，不靜默推斷
    q2 = Computer(s, "s", today="2026-12-01").compute("inforce")
    assert "rows" not in q2 and "snapshot_mode" in q2["error"]


def test_undeclared_suggestion_last_and_unknown(tmp_path, dev):
    s = _sqlite(tmp_path, "WITH m AS (SELECT '2026-09-30' AS d) SELECT m.d AS 簽單日, p.保單號碼 FROM m JOIN 保單 p "
                          "ON p.簽單日 <= m.d")
    q1 = _refused(s)
    assert "看起來像" not in q1["error"] and SNAPSHOT_QUESTION in q1["error"]          # D-122
    assert q1.get("suggested_snapshot_mode") is None
    s2 = _sqlite(tmp_path, "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of")
    q = _refused(s2)
    assert SNAPSHOT_QUESTION in q["error"] and q.get("suggested_snapshot_mode") is None


def test_undeclared_load_warning(tmp_path, dev):
    s = _sqlite(tmp_path, f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}")
    assert s.errors() == []
    assert any("沒有宣告 snapshot_mode" in w.message for w in s.warnings())


def test_snapshot_field_counts_as_declared_last(tmp_path, dev):
    """只寫 snapshot_field（實體快照表，T-022）＝宣告 last，不必再寫 snapshot_mode。"""
    s = _sqlite(tmp_path, "SELECT 簽單日, 保單號碼 FROM 月快照", script=CAL + SNAP, snapshot_field="pol_sdt")
    assert not any("snapshot_mode" in w.message for w in s.warnings())
    q = _q3(s)
    assert q["rows"] == [[2]], q
    assert any("snapshot_field 宣告" in a for a in q["applied"])


# ====================================================================== 2. propose／update 擋下並附建議

def test_propose_undeclared_rejected_with_suggestion(tmp_path, dev):
    g = Governance(_gov_pkg(tmp_path), "s", user="builder")
    res = g.propose("metric", "inforce", _metric(f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}"))
    assert res.get("ok") is False, res
    assert any("沒有宣告 snapshot_mode" in e and SNAPSHOT_QUESTION in e and "看起來像" not in e
               for e in res["errors"]), res   # D-122：不給單一建議
    assert not (tmp_path / "sem/s/metrics/inforce.yaml").exists()
    assert g.propose("metric", "inforce", _metric(f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}",
                                                  snapshot_mode="as_of")).get("ok")


def test_update_cannot_remove_declaration(tmp_path, dev):
    g = Governance(_gov_pkg(tmp_path), "s", user="builder")
    assert g.propose("metric", "inforce", _metric(f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}",
                                                  snapshot_mode="as_of")).get("ok")
    res = g.update("inforce", {"snapshot_mode": ""})
    assert res.get("ok") is False and any("沒有宣告 snapshot_mode" in e for e in res["errors"]), res
    # 把指標改成存量型（原本 additive）也要一起宣告
    res2 = g.propose("metric", "flow", {**_metric("SELECT 簽單日, 保單號碼 FROM 保單", additivity="additive"),
                                            "name": "簽單數"})
    assert res2.get("ok"), res2
    res3 = g.update("flow", {"additivity": "snapshot"})
    assert res3.get("ok") is False and any(SNAPSHOT_QUESTION in e for e in res3["errors"]), res3   # D-122
    assert not any("看起來像" in e for e in res3["errors"])


def test_suggest_works_for_draft_metric(tmp_path, dev):
    s = _sqlite(tmp_path, f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", status="draft")
    name, why = suggest_snapshot_mode(s, "s.inforce")
    assert name is None and SNAPSHOT_QUESTION in why                    # D-122：草稿也不給建議
    assert snapshot_inference(s, "s.inforce")["mode"] == "as_of"         # 推斷只留給交叉警告


# ====================================================================== 3. 有宣告：以宣告為準；不同時交叉警告

def test_declared_matches_inference_no_warning(tmp_path, dev):
    s = _sqlite(tmp_path, f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", snapshot_mode="as_of")
    q = _q3(s)
    assert q["rows"] == [[2]]
    assert not any("交叉檢查" in a for a in q["applied"])
    assert snapshot_cross_warnings(s) == []


def test_declared_differs_from_inference_warns_not_changes(tmp_path, dev, capsys):
    """T48V-1 的 CTE 包日曆：推斷是 event（會算成 5），宣告 last → 2。D-117 起這個寫法不在白名單（時間欄來自別的實體表）
    → 建議不確定、不做交叉比對（D-119）：applied 說明推斷不確定、數字照宣告；check 不出交叉警告。"""
    sql = f"WITH cal AS (SELECT 簽單日 FROM 曆) SELECT c.簽單日, p.保單號碼 FROM cal c JOIN 保單 p ON {J}"
    s = _sqlite(tmp_path, sql, snapshot_mode="last")
    q = _q3(s)
    assert q["rows"] == [[2]], q
    assert any("推斷不確定" in a and "s.inforce" in a and "數字照宣告的 last 算" in a for a in q["applied"]), q["applied"]
    assert not any("交叉檢查" in a or "看起來像" in a for a in q["applied"])
    assert any("存量算法：s.inforce 用 last（snapshot_mode 宣告）" in a for a in q["applied"])
    assert snapshot_cross_warnings(s) == []
    check_main(tmp_path / "sem", None)
    assert "交叉檢查" not in capsys.readouterr().out


def test_declared_unknown_inference_no_warning(tmp_path, dev):
    s = _sqlite(tmp_path, "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of",
                snapshot_mode="as_of")
    q = _q3(s)
    assert q["rows"] == [[3]] and not any("交叉檢查" in a for a in q["applied"])


# ====================================================================== 4. T48V-1～7：宣告後算出手算答案；未宣告全部拒絕

CASES = [   # (編號, sql, 宣告, 手算答案, 額外資料)
    ("T48V-1 CTE", f"WITH cal AS (SELECT 簽單日 FROM 曆) SELECT c.簽單日, p.保單號碼 FROM cal c JOIN 保單 p ON {J}",
     "last", 2, ""),
    ("T48V-1 DISTINCT 子查詢", f"SELECT c.簽單日, p.保單號碼 FROM (SELECT DISTINCT 簽單日 FROM 曆) c JOIN 保單 p ON {J}",
     "last", 2, ""),
    ("T48V-1 CTE DATE()", f"WITH cal AS (SELECT DATE(簽單日) AS 簽單日 FROM 曆) SELECT c.簽單日, p.保單號碼 FROM cal c "
     f"JOIN 保單 p ON {J}", "last", 2, ""),
    ("T48V-3 複合主鍵事件表", "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of",
     "as_of", 3, "endo"),
    ("T48V-4 COALESCE", f"SELECT COALESCE(c.簽單日, p.簽單日) AS 簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON {J}",
     "last", 2, ""),
    ("T48V-4 MAX()", "WITH m(d) AS (VALUES ('2026-07-31'),('2026-08-31'),('2026-09-30')) SELECT MAX(m.d, p.簽單日) "
     "AS 簽單日, p.保單號碼 FROM m JOIN 保單 p ON p.簽單日 <= m.d AND (p.終止日 IS NULL OR p.終止日 > m.d)",
     "last", 2, ""),
    ("T48V-5 未宣告的快照表", "SELECT 簽單日, 保單號碼 FROM 月快照", "last", 2, "snap"),
    ("T48V-6 自我 JOIN", "SELECT d.簽單日, p.保單號碼 FROM 保單 d JOIN 保單 p ON p.簽單日 <= d.簽單日 "
     "AND (p.終止日 IS NULL OR p.終止日 > d.簽單日)", "last", 2, ""),
]
ENDO = ("endo", {"name": "批改", "source": "db", "physical": "批改", "grain": "一筆", "keys": ["單號", "批改生效日"]})


def _case_store(tmp_path, sql, extra, **kw):
    return _sqlite(tmp_path, sql, script=CAL + (SNAP if extra == "snap" else ""),
                   extra_tables=[ENDO] if extra == "endo" else (), **kw)


@pytest.mark.parametrize("name,sql,mode,want,extra", CASES, ids=[c[0] for c in CASES])
def test_t48v_declared_hand_answer(tmp_path, dev, name, sql, mode, want, extra):
    q = _q3(_case_store(tmp_path, sql, extra, snapshot_mode=mode))
    assert q.get("rows") == [[want]], q


@pytest.mark.parametrize("name,sql,mode,want,extra", CASES, ids=[c[0] for c in CASES])
def test_t48v_undeclared_refused(tmp_path, dev, name, sql, mode, want, extra):
    _refused(_case_store(tmp_path, sql, extra))


def test_t48v3_draft_table_cannot_change_declared_metric(tmp_path, dev):
    """T48V-3(b)：草稿表（複合主鍵含批改生效日）不再影響已核可指標：宣告 as_of → 3，提草稿表前後相同。"""
    s = _sqlite(tmp_path, "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of",
                snapshot_mode="as_of")
    assert _q3(s)["rows"] == [[3]]
    g = Governance(tmp_path / "sem", "s", user="intern")
    assert g.propose("table", "endo", {"name": "批改", "source": "db", "physical": "批改", "grain": "一筆",
                                       "keys": ["單號", "批改生效日"]}).get("status") == "draft"
    assert _q3(Store(tmp_path / "sem"))["rows"] == [[3]]


def test_t48v7_bind_note_uses_param_node(tmp_path, dev):
    s = _sqlite(tmp_path, "WITH m AS (SELECT '2026-09-30' AS d) SELECT m.d AS 簽單日, p.保單號碼 FROM m "
                          "JOIN 保單 p ON p.保單號碼 <> ':as_of'", snapshot_mode="last")
    q = _q3(s)
    assert q["rows"] == [[3]], q   # 9/30 這個快照日 JOIN 全部 3 張（sql 沒有有效條件）
    assert not any(":as_of 綁期末" in a for a in q["applied"]), q["applied"]
    _refused(_sqlite(tmp_path, "WITH m AS (SELECT '2026-09-30' AS d) SELECT m.d AS 簽單日, p.保單號碼 FROM m "
                               "JOIN 保單 p ON p.保單號碼 <> ':as_of'"))


# ---------------------------------------------------------------------- PG：T48V-1 LATERAL、T48V-2 同名 CTE

@pytest.fixture(scope="module")
def pg_url():
    psycopg = pytest.importorskip("psycopg")
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            con.execute(f"DROP DATABASE IF EXISTS {PG_DB} WITH (FORCE)")      # 只動本測試自己的資料庫
            con.execute(f"CREATE DATABASE {PG_DB}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    url = f"postgresql://dev:dev@localhost/{PG_DB}"
    with psycopg.connect(url, autocommit=True) as con:
        con.execute("create table 保單(保單號碼 text primary key, 簽單日 date, 終止日 date, 業務員 text)")
        con.execute("insert into 保單 values ('P1','2026-07-10',null,'A'),('P2','2026-08-05','2026-09-15','A'),"
                    "('P3','2026-09-20',null,'B')")
        con.execute("create table 曆(簽單日 date)")
        con.execute("insert into 曆 values ('2026-07-31'),('2026-08-31'),('2026-09-30')")
    return url


PG_CASES = [
    ("T48V-1 LATERAL", "SELECT c.簽單日, p.保單號碼 FROM 保單 p CROSS JOIN LATERAL (SELECT 曆.簽單日 FROM 曆 "
     "WHERE 曆.簽單日 >= p.簽單日 AND (p.終止日 IS NULL OR p.終止日 > 曆.簽單日)) c", "last"),
    ("T48V-2 同名 CTE", f"WITH 保單 AS (SELECT 保單號碼, 簽單日, 終止日 FROM 保單 WHERE 業務員 <> 'X') "
     f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", "as_of"),
]


@pytest.mark.parametrize("name,sql,mode", PG_CASES, ids=[c[0] for c in PG_CASES])
def test_t48v_pg_declared_and_undeclared(tmp_path, dev, monkeypatch, pg_url, name, sql, mode):
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    s = _pkg(tmp_path / "a", sql, pg_url, dialect="postgres", snapshot_mode=mode)
    q = _q3(s)
    assert q.get("rows") == [[2]], q
    _refused(_pkg(tmp_path / "b", sql, pg_url, dialect="postgres"))


def test_policy_script_unchanged():
    assert "('P3','2026-09-20',null,'B')" in POLICY


# ====================================================================== 5. 推斷仍在（當建議）：既有測試改宣告後，推斷本身的覆蓋留在這裡

@pytest.mark.parametrize("sql,want", [
    (f"SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE {INFORCE}", "as_of"),
    (f"WITH 有效 AS (SELECT 保.簽單日 AS d, 保.保單號碼 FROM 保單 保 WHERE {INFORCE}) SELECT x.d AS 簽單日, x.保單號碼 "
     "FROM 有效 x", "as_of"),
    (f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE} UNION ALL SELECT g.簽單日, g.保單號碼 FROM 團險 g "
     f"WHERE {INFORCE.replace('簽單日', 'g.簽單日')}", None),   # 頂層 UNION 另一張表：不在白名單 → 不確定（D-117、D-119）
    ("SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE p.保單號碼 <> ':as_of'", "event"),
    ("WITH m AS (SELECT '2026-08-31' AS d UNION ALL SELECT '2026-09-30') SELECT m.d AS 簽單日, p.保單號碼 FROM m "
     "JOIN 保單 p ON p.簽單日 <= m.d", "last"),
    (f"SELECT c.簽單日, p.保單號碼 FROM 曆 c JOIN 保單 p ON {J}", None),
    ("SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改 WHERE 批改生效日 <= :as_of", None),
])
def test_suggestion_table(tmp_path, dev, sql, want):
    s = _sqlite(tmp_path, sql, snapshot_mode="last")   # 推斷與宣告無關
    assert suggest_snapshot_mode(s, "s.inforce")[0] is None            # D-122：回應不給建議
    assert snapshot_inference(s, "s.inforce")["mode"] == want          # 內部推斷（交叉警告用）不變

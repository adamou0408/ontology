"""T-056 獨立驗收（存量建議遇已知會推錯的結構標「不確定」；遷移工具預設 dry-run；snapshot_field 交叉檢查；
核可存量指標沒宣告 check 紅燈，D-112、D-113）。

報告：eval/runs/2026-12-06-t056-verify.md。xfail（strict）＝驗收找到的問題（T56V-n），修好後移除 xfail。
手算（POLICY）：P1 7/10 起、P2 8/5～9/15、P3 9/20 起 → 2026Q3 期末（9/30）有效 **2**；
把每個簽單日都當快照日相加：7/10{P1}＋8/5{P1,P2}＋9/20{P1,P3}＝**5**（錯）；
月快照 A（7/31 P1、8/31 P1 P2）＋B（9/30 P1 P3）：期末 **2**，相加 **5**（錯）；批改 3 筆（都在 Q3）→ event **3**，last **1**。
「SILENT」＝建議是確定的單一模式（不是不確定），照建議宣告算錯，交叉警告也不響。
"""
import importlib.util
import json
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.check import main as check_main, undeclared_stock_metrics
from semantic_mcp.compute import (SNAPSHOT_QUESTION, Computer, snapshot_cross_warnings, snapshot_inference,
                                  snapshot_suggestion)
from semantic_mcp.governance import Governance
from test_store import write
from test_t043 import INFORCE, META, OK, _db
from test_t048 import _gov_pkg, _metric
from test_t053 import CAL, ENDO, _pkg, _q3, _sqlite

import os as _os  # T-079
_SFX = f"_{_os.getpid()}"   # T-079：PG 庫名／角色名加行程唯一後綴，多個 pytest 行程同時跑不互撞

ROOT = Path(__file__).resolve().parent.parent
INF = f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}"
SNAPAB = """
    create table 月快照A(簽單日 text, 保單號碼 text);
    insert into 月快照A values ('2026-07-31','P1'),('2026-08-31','P1'),('2026-08-31','P2');
    create table 月快照B(簽單日 text, 保單號碼 text);
    insert into 月快照B values ('2026-09-30','P1'),('2026-09-30','P3');
"""
JD = "p.簽單日 <= d.簽單日 AND (p.終止日 IS NULL OR p.終止日 > d.簽單日)"


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def _store(tmp_path, sql, extra=(), **kw):
    tmp_path.mkdir(parents=True, exist_ok=True)
    return _sqlite(tmp_path, sql, script=CAL + SNAPAB, extra_tables=extra, **kw)


def _not_silently_wrong(mk, want):
    """建議要嘛標不確定，要嘛照建議宣告算出手算答案（或有交叉警告）。"""
    d = snapshot_suggestion(mk(), "s.inforce")
    if d["uncertain"] or not d["mode"]:
        return
    s2 = mk(snapshot_mode=d["mode"])
    got = Computer(s2, "s", today="2026-12-01").compute("inforce", period="2026Q3").get("rows")
    assert got == [[want]] or snapshot_cross_warnings(s2), (d["mode"], got)


# ====================================================================== T56V-1 自我 JOIN 藏在子查詢／CTE／LATERAL 後面

SELF = [   # (編號, sql, 正確模式, 手算)
    ("S1 子查詢 DISTINCT", f"SELECT d.簽單日, p.保單號碼 FROM (SELECT DISTINCT 簽單日 FROM 保單) d JOIN 保單 p ON {JD}"),
    ("S2 CTE", f"WITH d AS (SELECT DISTINCT 簽單日 FROM 保單) SELECT d.簽單日, p.保單號碼 FROM d JOIN 保單 p ON {JD}"),
    ("S3 另一邊包子查詢", f"SELECT d.簽單日, p.保單號碼 FROM 保單 d JOIN (SELECT * FROM 保單) p ON {JD}"),
    ("S4 改名 CTE", f"WITH 保單快照 AS (SELECT * FROM 保單) SELECT d.簽單日, p.保單號碼 FROM 保單快照 d JOIN 保單 p ON {JD}"),
    ("S11 兩層子查詢", f"SELECT d.簽單日, p.保單號碼 FROM (SELECT 簽單日 FROM (SELECT 簽單日 FROM 保單) z) d "
                     f"JOIN 保單 p ON {JD}"),
]


@pytest.mark.parametrize("name,sql", SELF, ids=[c[0] for c in SELF])
def test_hidden_self_join_declared_last_hand_answer(tmp_path, dev, name, sql):
    assert _q3(_store(tmp_path, sql, snapshot_mode="last")).get("rows") == [[2]]


@pytest.mark.parametrize("name,sql", SELF, ids=[c[0] for c in SELF])
def test_hidden_self_join_current_silent_event(tmp_path, dev, name, sql):
    """原為現況記錄（T56V-1：建議確定是 event）；T-059 白名單後（D-119 改期望）：建議不確定、不給單一模式（推斷值仍是 event）。
    照 event 宣告仍算出 5（宣告錯就錯，數字照宣告），不確定所以沒有交叉警告。"""
    d = snapshot_inference(_store(tmp_path / "a", sql), "s.inforce")   # D-122：內部推斷（交叉警告用）
    assert d["mode"] is None and d["uncertain"] and d["inferred"] == "event"
    s = _store(tmp_path / "b", sql, snapshot_mode="event")
    assert _q3(s).get("rows") == [[5]] and snapshot_cross_warnings(s) == []


@pytest.mark.parametrize("name,sql", SELF, ids=[c[0] for c in SELF])
def test_hidden_self_join_not_silently_wrong(tmp_path, dev, name, sql):
    n = iter(range(10))
    _not_silently_wrong(lambda **kw: _store(tmp_path / str(next(n)), sql, **kw), 2)


def test_direct_self_join_with_schema_prefix_is_uncertain(tmp_path, dev):
    """對照：同一層兩份實體表（一份寫 main.）有抓到。"""
    d = snapshot_inference(_store(tmp_path, f"SELECT d.簽單日, p.保單號碼 FROM main.保單 d JOIN 保單 p ON {JD}"),
                           "s.inforce")
    assert d["uncertain"] and d["mode"] is None


# ====================================================================== T56V-2 頂層 UNION／EXCEPT 的未宣告快照表

SETOP = [
    ("S5 UNION ALL", "SELECT 簽單日, 保單號碼 FROM 月快照A UNION ALL SELECT 簽單日, 保單號碼 FROM 月快照B"),
    ("S6 EXCEPT", "SELECT 簽單日, 保單號碼 FROM 月快照A UNION ALL SELECT 簽單日, 保單號碼 FROM 月快照B "
                  "EXCEPT SELECT 簽單日, 保單號碼 FROM 月快照A WHERE 1=0"),
    ("S12 加一支空的保單", "SELECT 簽單日, 保單號碼 FROM 月快照A UNION ALL SELECT 簽單日, 保單號碼 FROM 月快照B "
                       "UNION ALL SELECT 簽單日, 保單號碼 FROM 保單 WHERE 1=0"),
]


@pytest.mark.parametrize("name,sql", SETOP, ids=[c[0] for c in SETOP])
def test_setop_snapshots_declared_last_hand_answer(tmp_path, dev, name, sql):
    assert _q3(_store(tmp_path, sql, snapshot_mode="last")).get("rows") == [[2]]


@pytest.mark.parametrize("name,sql", SETOP, ids=[c[0] for c in SETOP])
def test_setop_snapshots_not_silently_wrong(tmp_path, dev, name, sql):
    n = iter(range(10))
    _not_silently_wrong(lambda **kw: _store(tmp_path / str(next(n)), sql, **kw), 2)


def test_single_undeclared_snapshot_is_uncertain(tmp_path, dev):
    """對照：同一張未宣告快照表不在 UNION 裡（T48V-5 原形）有抓到。"""
    assert snapshot_inference(_store(tmp_path, "SELECT 簽單日, 保單號碼 FROM 月快照A"), "s.inforce")["uncertain"]


# ====================================================================== T56V-3 複合主鍵事件表、沒有 :as_of

ENDO_SQL = "SELECT 批改生效日 AS 簽單日, 單號 AS 保單號碼 FROM 批改"


def test_composite_event_no_as_of_declared_event_hand_answer(tmp_path, dev):
    assert _q3(_store(tmp_path, ENDO_SQL, extra=[ENDO], snapshot_mode="event")).get("rows") == [[3]]


def test_composite_event_no_as_of_not_silently_wrong(tmp_path, dev):
    n = iter(range(10))
    _not_silently_wrong(lambda **kw: _store(tmp_path / str(next(n)), ENDO_SQL, extra=[ENDO], **kw), 3)


# ---------------------------------------------------------------------- 英文識別字（同樣的結構）

ASCII_DB = """
    create table policy(id text primary key, start_date text, end_date text);
    insert into policy values ('A','2026-07-10',null),('B','2026-08-05','2026-09-15'),('C','2026-09-20',null);
    create table snap_a(start_date text, id text);
    insert into snap_a values ('2026-07-31','A'),('2026-08-31','A'),('2026-08-31','B');
    create table snap_b(start_date text, id text);
    insert into snap_b values ('2026-09-30','A'),('2026-09-30','C');
    create table endorse(no text, eff_date text);
    insert into endorse values ('E1','2026-07-01'),('E2','2026-08-01'),('E3','2026-09-01');
"""
AJ = "p.start_date <= d.start_date AND (p.end_date IS NULL OR p.end_date > d.start_date)"


def _ascii(root, url, sql, dialect="sqlite", **kw):
    write(root, "s/package.yaml", {"description": "x"})
    write(root, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": dialect, "dev_url": url, **OK})
    write(root, "s/types/ymd.yaml", {"name": "day", "format": "YYYY-MM-DD", **OK} if dialect == "sqlite"
          else {"name": "day", "base": "date", **OK})
    write(root, "s/tables/pol.yaml", {"name": "policy", "source": "db", "physical": "policy", "grain": "one",
                                      "keys": ["id"], **OK})
    write(root, "s/tables/endo.yaml", {"name": "endorse", "source": "db", "physical": "endorse", "grain": "one",
                                       "keys": ["no", "eff_date"], **OK})
    write(root, "s/fields/sdt.yaml", {"name": "policy start", "table": "pol", "column": "start_date", "meaning": "m",
                                      "semantic_type": "ymd", **OK})
    write(root, "s/metrics/inforce.yaml", {
        "name": "inforce count", "source": "db", "uses": ["pol"], "aggregate": "count", "additivity": "snapshot",
        "time_field": "sdt", "sql": sql, "outputs": [{"column": "start_date", "type": "ymd"}, {"column": "id"}],
        **META, **kw})
    return Store(root)


ASCII = [   # (編號, sql, 正確模式, 手算)
    ("E1 self join via subquery", f"SELECT d.start_date, p.id FROM (SELECT DISTINCT start_date FROM policy) d "
                                  f"JOIN policy p ON {AJ}", "last", 2),
    ("E2 self join one side wrapped", f"SELECT d.start_date, p.id FROM policy d JOIN (SELECT * FROM policy) p ON {AJ}",
     "last", 2),
    ("E3 union of undeclared snapshots", "SELECT start_date, id FROM snap_a UNION ALL SELECT start_date, id FROM snap_b",
     "last", 2),
    ("E4 composite key event no as_of", "SELECT eff_date AS start_date, no AS id FROM endorse", "event", 3),
]


@pytest.mark.parametrize("name,sql,good,want", ASCII, ids=[c[0] for c in ASCII])
def test_ascii_declared_hand_answer(tmp_path, dev, name, sql, good, want):
    url = _db(tmp_path / "a.db", ASCII_DB)
    s = _ascii(tmp_path / "s", url, sql, snapshot_mode=good)
    assert Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3").get("rows") == [[want]]


@pytest.mark.parametrize("name,sql,good,want", ASCII, ids=[c[0] for c in ASCII])
def test_ascii_not_silently_wrong(tmp_path, dev, name, sql, good, want):
    url = _db(tmp_path / "a.db", ASCII_DB)
    n = iter(range(10))
    _not_silently_wrong(lambda **kw: _ascii(tmp_path / str(next(n)), url, sql, **kw), want)


# ---------------------------------------------------------------------- PG（自建資料庫，只動自己的）

PG_ADMIN = "postgresql://dev:dev@localhost/postgres"
PG_DB = f"t056v_verify{_SFX}"


@pytest.fixture(scope="module")
def pg_url():
    psycopg = pytest.importorskip("psycopg")
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            con.execute(f"DROP DATABASE IF EXISTS {PG_DB} WITH (FORCE)")
            con.execute(f"CREATE DATABASE {PG_DB}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    url = f"postgresql://dev:dev@localhost/{PG_DB}"
    with psycopg.connect(url, autocommit=True) as con:
        for x in ("create table 保單(保單號碼 text primary key, 簽單日 date, 終止日 date, 業務員 text)",
                  "insert into 保單 values ('P1','2026-07-10',null,'A'),('P2','2026-08-05','2026-09-15','A'),"
                  "('P3','2026-09-20',null,'B')",
                  "create table 月快照A(簽單日 date, 保單號碼 text)",
                  "insert into 月快照A values ('2026-07-31','P1'),('2026-08-31','P1'),('2026-08-31','P2')",
                  "create table 月快照B(簽單日 date, 保單號碼 text)",
                  "insert into 月快照B values ('2026-09-30','P1'),('2026-09-30','P3')",
                  "create table policy(id text primary key, start_date date, end_date date)",
                  "insert into policy values ('A','2026-07-10',null),('B','2026-08-05','2026-09-15'),"
                  "('C','2026-09-20',null)"):
            con.execute(x)
    return url


PG = [
    ("P1 LATERAL 自我 JOIN", "SELECT d.簽單日, p.保單號碼 FROM 保單 p CROSS JOIN LATERAL (SELECT q.簽單日 FROM 保單 q "
     "WHERE q.簽單日 >= p.簽單日 AND (p.終止日 IS NULL OR p.終止日 > q.簽單日)) d", False),
    ("P2 自我 JOIN 經 CTE", f"WITH d AS (SELECT DISTINCT 簽單日 FROM 保單) SELECT d.簽單日, p.保單號碼 FROM d "
     f"JOIN 保單 p ON {JD}", False),
    ("P3 快照表 UNION", "SELECT 簽單日, 保單號碼 FROM 月快照A UNION ALL SELECT 簽單日, 保單號碼 FROM 月快照B", False),
    ("P4 self join via CTE (ascii)", f"WITH d AS (SELECT DISTINCT start_date FROM policy) SELECT d.start_date, p.id "
     f"FROM d JOIN policy p ON {AJ}", True),
]


def _pg_store(root, url, sql, ascii_, **kw):
    return _ascii(root, url, sql, dialect="postgres", **kw) if ascii_ else _pkg(root, sql, url, dialect="postgres", **kw)


@pytest.mark.parametrize("name,sql,ascii_", PG, ids=[c[0] for c in PG])
def test_pg_declared_last_hand_answer(tmp_path, dev, monkeypatch, pg_url, name, sql, ascii_):
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    s = _pg_store(tmp_path, pg_url, sql, ascii_, snapshot_mode="last")
    assert Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3").get("rows") == [[2]]


@pytest.mark.parametrize("name,sql,ascii_", PG, ids=[c[0] for c in PG])
def test_pg_not_silently_wrong(tmp_path, dev, monkeypatch, pg_url, name, sql, ascii_):
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    n = iter(range(10))
    _not_silently_wrong(lambda **kw: _pg_store(tmp_path / str(next(n)), pg_url, sql, ascii_, **kw), 2)


# ====================================================================== 正常指標會不會被誤標不確定

INFP = "p.簽單日 <= :as_of AND (p.終止日 IS NULL OR p.終止日 > :as_of)"
NORMAL_CERTAIN = [   # 確定、而且建議正確
    ("JOIN 維度表", f"SELECT p.簽單日, p.保單號碼 FROM 保單 p JOIN 曆 c ON c.簽單日 = '2026-09-30' WHERE {INFP}", "as_of"),
    ("DISTINCT 子查詢", "SELECT x.簽單日, x.保單號碼 FROM (SELECT DISTINCT 簽單日, 保單號碼, 終止日 FROM 保單) x "
                     "WHERE x.簽單日 <= :as_of AND (x.終止日 IS NULL OR x.終止日 > :as_of)", "as_of"),
    ("DATE() 包住", f"SELECT DATE(p.簽單日) AS 簽單日, p.保單號碼 FROM 保單 p WHERE {INFP}", "as_of"),
    ("EXISTS 讀同表", f"SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE {INFP} AND NOT EXISTS "
                    "(SELECT 1 FROM 保單 q WHERE q.保單號碼 = p.業務員)", "as_of"),
    ("COALESCE 常數", f"SELECT COALESCE(p.簽單日, '1900-01-01') AS 簽單日, p.保單號碼 FROM 保單 p WHERE {INFP}", "as_of"),
    ("頂層 UNION 平行事件表", "SELECT 簽單日, 保單號碼 FROM 保單 UNION ALL SELECT 簽單日, 保單號碼 FROM 團險", "event"),
]
NORMAL_FLAGGED = [   # 正常的事件型存量，現在被標不確定（保守方向：只是不給建議，數字不會錯；T56V-4）
    ("續保自我 JOIN 取前約", f"SELECT p.簽單日, p.保單號碼 FROM 保單 p LEFT JOIN 保單 prev ON prev.保單號碼 = p.業務員 "
                       f"WHERE {INFP}", 2),
    ("CTE 內 UNION 平行事件表", f"WITH a AS (SELECT 簽單日, 保單號碼, 終止日 FROM 保單 UNION ALL SELECT 簽單日, 保單號碼, "
                           f"終止日 FROM 團險) SELECT 簽單日, 保單號碼 FROM a WHERE {INFORCE}", 3),   # 團險 G1 8/20 起也有效
    ("COALESCE 同表另一欄", f"SELECT COALESCE(p.簽單日, p.終止日) AS 簽單日, p.保單號碼 FROM 保單 p WHERE {INFP}", 2),
]


NOT_WHITELISTED = {"EXISTS 讀同表", "頂層 UNION 平行事件表"}   # 保單出現 2 次／時間欄也來自團險（D-117、D-119 改期望）


@pytest.mark.parametrize("name,sql,want", NORMAL_CERTAIN, ids=[c[0] for c in NORMAL_CERTAIN])
def test_normal_shapes_certain(tmp_path, dev, name, sql, want):
    assert snapshot_suggestion(_store(tmp_path, sql), "s.inforce")["mode"] is None   # D-122：回應不給建議
    d = snapshot_inference(_store(tmp_path, sql), "s.inforce")                      # 內部推斷（交叉警告用）
    if name in NOT_WHITELISTED:
        assert d["mode"] is None and d["uncertain"] and d["inferred"] == want, d
    else:
        assert d["mode"] == want and not d["uncertain"], d


@pytest.mark.parametrize("name,sql,want", NORMAL_FLAGGED, ids=[c[0] for c in NORMAL_FLAGGED])
def test_normal_shapes_flagged_record(tmp_path, dev, name, sql, want):
    """現況記錄（T56V-4，低）：正常的 as_of 指標被標不確定；照 as_of 宣告仍算出手算答案，沒有交叉警告。"""
    d = snapshot_inference(_store(tmp_path / "a", sql), "s.inforce")
    assert d["uncertain"] and d["inferred"] == "as_of"
    s = _store(tmp_path / "b", sql, snapshot_mode="as_of")
    assert _q3(s).get("rows") == [[want]] and snapshot_cross_warnings(s) == []


# ====================================================================== 遷移工具：dry-run 不寫檔、不寫 .history

def _tool():
    spec = importlib.util.spec_from_file_location("snapshot_mode_migrate_v", ROOT / "eval/tools/snapshot_mode_migrate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tree(r: Path) -> dict:
    return {str(p.relative_to(r)): p.read_bytes() for p in sorted(r.rglob("*")) if p.is_file()}


def _mig_pkg(tmp_path):
    r = _gov_pkg(tmp_path)
    for mid, sql in (("good", INF), ("unsure", SELF[0][1]),
                     ("unsure2", f"SELECT d.簽單日, p.保單號碼 FROM main.保單 d JOIN 保單 p ON {JD}")):
        write(r, f"s/metrics/{mid}.yaml", {**META, **_metric(sql), "id": mid, "name": f"有效保單數{mid}"})
    (r / ".history").mkdir(exist_ok=True)
    (r / ".history" / "marker.jsonl").write_text("{}\n", encoding="utf-8")
    return r


@pytest.mark.parametrize("argv", [[], ["--APPLY"], ["--apply=1"], ["apply"]])
def test_migrate_dry_run_writes_nothing(tmp_path, dev, capsys, argv):
    r = _mig_pkg(tmp_path)
    tool = _tool()
    real = tool.plan
    tool.plan = lambda: real([(r.name, "s", None)], root=r.parent)
    before = _tree(tmp_path)
    assert tool.main(argv) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "dry-run"
    assert _tree(tmp_path) == before          # 連 .history、.lock 都沒有新增或改動
    # D-122：不推斷、不建議，三個都列為需要人宣告
    assert sorted(x["metric"] for x in out["undeclared"]) == ["s.good", "s.unsure", "s.unsure2"]
    assert not any("suggested" in x or "inferred" in x for x in out["undeclared"])
    assert out["question"] == SNAPSHOT_QUESTION


def test_migrate_apply_skips_uncertain_no_history(tmp_path, dev, monkeypatch):
    r = _mig_pkg(tmp_path)
    tool = _tool()
    monkeypatch.setattr(Governance, "_eval_unavailable", lambda self, full: None)
    # D-122：--apply 只寫對照檔列出的指標；沒列的（不論推斷確不確定）跳過
    rows = tool.apply(tool.plan([(r.name, "s", None)], root=r.parent), {"s.good": "as_of"}, root=r.parent,
                      approvers=("boss",))
    by = {x["metric"]: x for x in rows}
    assert by["s.unsure2"]["skipped"] == "not_in_mapping" and "update" not in by["s.unsure2"]
    assert "snapshot_mode" not in (r / "s/metrics/unsure2.yaml").read_text(encoding="utf-8")
    assert not any("unsure2" in str(p) for p in (r / ".history").rglob("*"))
    # T-059 白名單後（D-119 改期望）：hidden self join 不確定 → 跳過，不寫入、不留 .history
    assert by["s.unsure"]["skipped"] == "not_in_mapping" and "update" not in by["s.unsure"]
    assert "snapshot_mode" not in (r / "s/metrics/unsure.yaml").read_text(encoding="utf-8")
    assert not any(p.stem == "unsure" for p in (r / ".history").rglob("*"))


# ====================================================================== check：只有「已核可且沒宣告」紅燈

@pytest.mark.parametrize("status,code", [("approved", 1), ("draft", 0)])
def test_check_red_only_for_approved(tmp_path, dev, capsys, status, code):
    _sqlite(tmp_path, INF, status=status)
    assert check_main(tmp_path / "sem", None) == code
    lines = capsys.readouterr().out.splitlines()
    red = [x for x in lines if x.startswith("✗") and "沒有宣告 snapshot_mode" in x]
    assert bool(red) == (status == "approved")


def test_check_red_not_triggered_by_non_stock_or_declared(tmp_path, dev):
    _sqlite(tmp_path, INF, additivity="additive")
    assert undeclared_stock_metrics(Store(tmp_path / "sem")) == []
    _sqlite(tmp_path, INF, snapshot_mode="as_of")
    assert undeclared_stock_metrics(Store(tmp_path / "sem")) == []


def test_check_red_even_when_other_metric_fine(tmp_path, dev, capsys):
    """一個已核可的沒宣告＋一個草稿沒宣告：紅燈只算核可那個，草稿印成 !。"""
    _sqlite(tmp_path, INF)
    write(tmp_path / "sem", "s/metrics/inf_d.yaml", {
        "name": "有效保單數草稿", "source": "db", "uses": ["pol"], "aggregate": "count", "additivity": "snapshot",
        "time_field": "pol_sdt", "sql": INF, "outputs": [{"column": "簽單日", "type": "ymd"}, {"column": "保單號碼"}],
        **{**META, "status": "draft"}})
    assert check_main(tmp_path / "sem", None) == 1
    lines = capsys.readouterr().out.splitlines()
    red = [x for x in lines if x.startswith("✗") and "沒有宣告 snapshot_mode" in x]
    warn = [x for x in lines if x.startswith("!") and "沒有宣告 snapshot_mode" in x]
    assert len(red) == 1 and "inforce.yaml" in red[0]
    assert len(warn) == 1 and "inf_d" in warn[0]


def test_t053_verify_expectation_change_matches_d112():
    """實作者把 test_t053_verify 的 check_main==0 改成 ==1：該測試記錄的是 T53V-3 現況，D-112 要它變紅；
    其他斷言（載入 warning、compute 拒絕）都保留。"""
    src = (ROOT / "tests/test_t053_verify.py").read_text(encoding="utf-8")
    body = src.split("def test_direct_edit_approved_metric_compute_refuses", 1)[1].split("\ndef ", 1)[0]
    assert "check_main(tmp_path / \"sem\", None) == 1" in body
    assert "s.warnings()" in body and "\"rows\" not in _q3(s)" in body
    assert "D-112" in (ROOT / ".flywheel/state/DECISIONS.md").read_text(encoding="utf-8")

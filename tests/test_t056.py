"""T-056（T53V-1～3）：存量指標的 snapshot_mode 建議遇到已知會推錯的結構時標「不確定」；遷移工具預設只印；
snapshot_field 也交叉檢查；已核可的存量指標沒宣告 → semantic_mcp check 紅燈（D-112）。

修法要對任何語言的識別字成立：同一組結構另用英文識別字各測一次。
手算（POLICY）：P1 7/10 起、P2 8/5～9/15、P3 9/20 起 → 2026Q3 期末（9/30）有效 2；三個月底相加＝5（錯）；批改 3 筆 → 3。
"""
import importlib.util
from pathlib import Path

import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.check import main as check_main
from semantic_mcp.compute import (SNAPSHOT_MODE_MEANINGS, SNAPSHOT_QUESTION, UNCERTAIN, Computer,
                                  snapshot_cross_warnings, snapshot_inference, snapshot_suggestion,
                                  suggest_snapshot_mode)
from semantic_mcp.governance import Governance
from test_store import write
from test_t043 import INFORCE, META, OK, _db
from test_t048 import _gov_pkg, _metric
from test_t053 import CASES, CAL, SNAP, _case_store, _pkg, _q3, _sqlite

ROOT = Path(__file__).resolve().parent.parent
INF = f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}"
WRONG = [c for c in CASES if c[0] != "T48V-3 複合主鍵事件表"] + [c for c in CASES if c[0] == "T48V-3 複合主鍵事件表"]


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def _no_suggestion(d: dict):
    """D-122：回應給人的內容沒有單一建議、沒有推斷值，只有三種模式的意思與判斷問題。"""
    assert d["mode"] is None and d["inferred"] is None, d
    assert set(d["options"]) == {"as_of", "event", "last"}
    assert SNAPSHOT_QUESTION in d["why"]
    for k, v in SNAPSHOT_MODE_MEANINGS.items():
        assert f"{k}＝{v}" in d["why"]


def _uncertain(d: dict):
    """內部推斷（交叉警告用）：不確定。"""
    assert d["mode"] is None and d["uncertain"] and d["reasons"], d
    assert d["why"].startswith(UNCERTAIN)


def _check(s):
    _uncertain(snapshot_inference(s, "s.inforce"))
    _no_suggestion(snapshot_suggestion(s, "s.inforce"))


# ====================================================================== V-1 已知會推錯的結構：不給單一建議

@pytest.mark.parametrize("name,sql,good,want,extra", WRONG, ids=[c[0] for c in WRONG])
def test_known_wrong_shapes_are_uncertain(tmp_path, dev, name, sql, good, want, extra):
    """T48V-1、3、4、5、6 的 SQLite 重現：拒絕訊息標「推斷不確定」、列三種模式的意思，不給 suggested_snapshot_mode。"""
    s = _case_store(tmp_path, sql, extra)
    q = _q3(s)
    assert "rows" not in q and q.get("suggested_snapshot_mode") is None, q
    assert set(q["possible_snapshot_modes"]) == {"as_of", "event", "last"}   # D-122：不再有 snapshot_mode_uncertain
    assert SNAPSHOT_QUESTION in q["error"] and "看起來像" not in q["error"]
    _check(s)
    assert suggest_snapshot_mode(s, "s.inforce")[0] is None
    # 照正確的宣告仍算出手算答案
    assert _q3(_case_store(tmp_path, sql, extra, snapshot_mode=good)).get("rows") == [[want]]


def _pg(tmp_path, sql, physical="保單"):
    """PG 方言的語意包（建議不連線，只解析 sql）。"""
    s = _pkg(tmp_path, sql, "postgresql://nobody@127.0.0.1:1/none", dialect="postgres")
    if physical != "保單":
        write(tmp_path / "sem", "s/tables/pol.yaml", {"name": "保單", "source": "db", "physical": physical,
                                                      "grain": "一張", "keys": ["保單號碼"], **OK})
        s = Store(tmp_path / "sem")
    return s


@pytest.mark.parametrize("sql", [
    # T48V-2：PG 非遞迴 CTE 遮蔽同名實體表（推斷會變 last）
    f"WITH 保單 AS (SELECT 保單號碼, 簽單日, 終止日 FROM 保單 WHERE 業務員 <> 'X') SELECT 簽單日, 保單號碼 FROM 保單 "
    f"WHERE {INFORCE}",
    # T48V-1：PG LATERAL 包日曆表
    "SELECT c.簽單日, p.保單號碼 FROM 保單 p CROSS JOIN LATERAL (SELECT 曆.簽單日 FROM 曆 "
    "WHERE 曆.簽單日 >= p.簽單日 AND (p.終止日 IS NULL OR p.終止日 > 曆.簽單日)) c",
    # T48V-5：別的 schema 的同名表
    "SELECT s.簽單日, s.保單號碼 FROM snap.保單 s",
])
def test_known_wrong_shapes_pg(tmp_path, dev, sql):
    _check(_pg(tmp_path, sql))


def test_other_schema_vs_declared_physical(tmp_path, dev):
    """表宣告 physical: public.保單；sql 讀 public.保單 → 確定；讀 hist.保單 → 不確定。"""
    s = _pg(tmp_path, f"SELECT 簽單日, 保單號碼 FROM public.保單 WHERE {INFORCE}", physical="public.保單")
    assert suggest_snapshot_mode(s, "s.inforce")[0] is None                      # D-122
    assert snapshot_inference(s, "s.inforce")["mode"] == "as_of"
    _check(_pg(tmp_path, f"SELECT 簽單日, 保單號碼 FROM hist.保單 WHERE {INFORCE}",
                                       physical="public.保單"))


@pytest.mark.parametrize("sql,want", [
    (INF, "as_of"),
    (f"WITH x AS (SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}) SELECT x.簽單日, x.保單號碼 FROM x", "as_of"),
    ("SELECT 簽單日, 保單號碼 FROM 保單", "event"),
    ("WITH m AS (SELECT '2026-09-30' AS d) SELECT m.d AS 簽單日, p.保單號碼 FROM m JOIN 保單 p ON p.簽單日 <= m.d", "last"),
])
def test_reliable_shapes_stay_certain(tmp_path, dev, sql, want):
    s = _sqlite(tmp_path, sql, script=CAL + "create table 保單2(簽單日 text, 保單號碼 text, 終止日 text);")
    assert suggest_snapshot_mode(s, "s.inforce")[0] is None                      # D-122：回應不給建議
    assert snapshot_inference(s, "s.inforce")["mode"] == want                    # 內部推斷確定
    assert not snapshot_inference(s, "s.inforce")["uncertain"]


def test_parallel_union_is_uncertain(tmp_path, dev):
    """頂層 UNION 平行事件表：時間欄也來自別的表，不在白名單（D-117）→ 不確定，推斷值仍是 event（D-119 改期望）。"""
    s = _sqlite(tmp_path, "SELECT 簽單日, 保單號碼 FROM 保單 UNION ALL SELECT 簽單日, 保單號碼 FROM 保單2",
                script=CAL + "create table 保單2(簽單日 text, 保單號碼 text, 終止日 text);")
    d = snapshot_inference(s, "s.inforce")
    _uncertain(d)
    assert d["inferred"] == "event"


def test_real_snapshot_table_without_as_of_is_certain_last(tmp_path, dev):
    s = _sqlite(tmp_path, "SELECT 簽單日, 保單號碼 FROM 月快照", script=CAL + SNAP,
                extra_tables=[("snap", {"name": "月快照", "source": "db", "physical": "月快照", "grain": "一列",
                                        "keys": ["簽單日", "保單號碼"]})], time_field="snap_sdt")
    write(tmp_path / "sem", "s/fields/snap_sdt.yaml", {"name": "快照日", "table": "snap", "column": "簽單日",
                                                       "meaning": "m", "semantic_type": "ymd", **OK})
    # 沒宣告 snapshot_field 的複合主鍵表：不在白名單（D-117 規則 3 只認有宣告的）→ 不確定，推斷值仍是 last（D-119）
    d = snapshot_inference(Store(tmp_path / "sem"), "s.inforce")
    _uncertain(d)
    assert d["inferred"] == "last"


def test_package_metrics_suggestions_certain_and_match_declared():
    """5 個語意包的 15 個存量指標：都不是「不確定」，確定的建議＝宣告（推斷不出的 unearned_premium 除外）。"""
    for rel in ("semantics", "examples/clinic/semantics", "examples/factory/semantics", "examples/saas/semantics",
                "examples/insurance/semantics"):
        s = Store(ROOT / rel)
        for full, o in s.of_kind("metric").items():
            if o.additivity == "snapshot":
                assert snapshot_suggestion(s, full)["mode"] is None, full   # D-122
                d = snapshot_inference(s, full)
                assert not d["uncertain"], (full, d["reasons"])
                assert d["mode"] in (None, o.snapshot_mode), full


def test_governance_message_uncertain(tmp_path, dev):
    """propose 沒宣告、sql 是已知會推錯的結構：擋下，訊息標不確定、不寫「看起來像」。"""
    sql = CASES[0][1]
    res = Governance(_gov_pkg(tmp_path), "s", user="builder").propose("metric", "inforce", _metric(sql))
    assert res.get("ok") is False
    msg = next(e for e in res["errors"] if "沒有宣告 snapshot_mode" in e)
    assert SNAPSHOT_QUESTION in msg and "看起來像" not in msg and "last＝" in msg   # D-122


# ---------------------------------------------------------------------- 英文識別字：同一組結構

ASCII_DB = """
    create table policy(id text primary key, start_date text, end_date text);
    insert into policy values ('A','2026-07-10',null),('B','2026-08-05','2026-09-15'),('C','2026-09-20',null);
    create table dim_date(start_date text);
    insert into dim_date values ('2026-07-31'),('2026-08-31'),('2026-09-30');
    create table endorse(no text, eff_date text);
    insert into endorse values ('E1','2026-07-01'),('E2','2026-08-01'),('E3','2026-09-01');
"""
AJ = "p.start_date <= c.start_date AND (p.end_date IS NULL OR p.end_date > c.start_date)"
AINF = "start_date <= :as_of AND (end_date IS NULL OR end_date > :as_of)"


def _ascii(tmp_path, sql, mode=None, **kw):
    r = tmp_path / "asem"
    db = _db(tmp_path / "a.db", ASCII_DB) if not (tmp_path / "a.db").exists() else f"sqlite:///{tmp_path / 'a.db'}"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "dev_url": db, **OK})
    write(r, "s/types/ymd.yaml", {"name": "day", "format": "YYYY-MM-DD", **OK})
    write(r, "s/tables/pol.yaml", {"name": "policy", "source": "db", "physical": "policy", "grain": "one",
                                   "keys": ["id"], **OK})
    write(r, "s/tables/endo.yaml", {"name": "endorse", "source": "db", "physical": "endorse", "grain": "one",
                                    "keys": ["no", "eff_date"], **OK})
    write(r, "s/fields/sdt.yaml", {"name": "policy start", "table": "pol", "column": "start_date", "meaning": "m",
                                   "semantic_type": "ymd", **OK})
    write(r, "s/metrics/inforce.yaml", {
        "name": "inforce count", "source": "db", "uses": ["pol"], "aggregate": "count", "additivity": "snapshot",
        "time_field": "sdt", "sql": sql, "outputs": [{"column": "start_date", "type": "ymd"}, {"column": "id"}],
        **META, **({"snapshot_mode": mode} if mode else {}), **kw})
    return Store(r)


ASCII_WRONG = [
    ("cte calendar", f"WITH cal AS (SELECT start_date FROM dim_date) SELECT c.start_date, p.id FROM cal c "
                     f"JOIN policy p ON {AJ}", "last", 2),
    ("subquery calendar", f"SELECT c.start_date, p.id FROM (SELECT DISTINCT start_date FROM dim_date) c "
                          f"JOIN policy p ON {AJ}", "last", 2),
    ("coalesce", f"SELECT COALESCE(c.start_date, p.start_date) AS start_date, p.id FROM dim_date c "
                 f"JOIN policy p ON {AJ}", "last", 2),
    ("self join", "SELECT d.start_date, p.id FROM policy d JOIN policy p ON p.start_date <= d.start_date "
                  "AND (p.end_date IS NULL OR p.end_date > d.start_date)", "last", 2),
    ("other table same column", "SELECT start_date, 'x' AS id FROM dim_date", "last", 1),
    ("composite key event table", "SELECT eff_date AS start_date, no AS id FROM endorse WHERE eff_date <= :as_of",
     "as_of", 3),
]


@pytest.mark.parametrize("name,sql,good,want", ASCII_WRONG, ids=[c[0] for c in ASCII_WRONG])
def test_known_wrong_shapes_ascii(tmp_path, dev, name, sql, good, want):
    s = _ascii(tmp_path, sql)
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")
    assert "rows" not in q and q.get("suggested_snapshot_mode") is None and q.get("possible_snapshot_modes"), q
    _check(s)
    s2 = _ascii(tmp_path, sql, mode=good)
    assert Computer(s2, "s", today="2026-12-01").compute("inforce", period="2026Q3").get("rows") == [[want]]


def test_ascii_reliable_shape_certain(tmp_path, dev):
    s = _ascii(tmp_path, f"SELECT start_date, id FROM policy WHERE {AINF}")
    assert suggest_snapshot_mode(s, "s.inforce")[0] is None                      # D-122
    assert snapshot_inference(s, "s.inforce")["mode"] == "as_of"


def test_ascii_pg_cte_shadow(tmp_path, dev):
    r = tmp_path / "pg"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "postgres",
                                   "dev_url": "postgresql://nobody@127.0.0.1:1/none", **OK})
    write(r, "s/types/ymd.yaml", {"name": "day", "base": "date", **OK})
    write(r, "s/tables/pol.yaml", {"name": "policy", "source": "db", "physical": "policy", "grain": "one",
                                   "keys": ["id"], **OK})
    write(r, "s/fields/sdt.yaml", {"name": "policy start", "table": "pol", "column": "start_date", "meaning": "m",
                                   "semantic_type": "ymd", **OK})
    write(r, "s/metrics/inforce.yaml", {
        "name": "inforce count", "source": "db", "uses": ["pol"], "aggregate": "count", "additivity": "snapshot",
        "time_field": "sdt", "sql": f"WITH policy AS (SELECT id, start_date, end_date FROM policy WHERE id <> 'X') "
                                    f"SELECT start_date, id FROM policy WHERE {AINF}",
        "outputs": [{"column": "start_date", "type": "ymd"}, {"column": "id"}], **META})
    _check(Store(r))


# ====================================================================== V-1 遷移工具：預設只印；--apply 跳過不確定

def _tool():
    spec = importlib.util.spec_from_file_location("snapshot_mode_migrate", ROOT / "eval/tools/snapshot_mode_migrate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _two_metrics(tmp_path):
    r = _gov_pkg(tmp_path)
    for mid, sql in (("good", INF), ("unsure", CASES[0][1])):
        write(r, f"s/metrics/{mid}.yaml", {**META, **_metric(sql), "id": mid, "name": f"有效保單數{mid}"})
    return r


def test_migrate_tool_dry_run_default(tmp_path, dev, capsys):
    r = _two_metrics(tmp_path)
    tool = _tool()
    pkgs = [(r.name, "s", None)]
    before = {p: p.read_text(encoding="utf-8") for p in (r / "s/metrics").glob("*.yaml")}
    monkey_plan = tool.plan
    tool.plan = lambda: monkey_plan(pkgs, root=r.parent)
    assert tool.main([]) == 0
    out = yaml.safe_load(capsys.readouterr().out)
    assert out["mode"] == "dry-run"
    # D-122：兩個都列為需要宣告，不給建議
    assert [x["metric"] for x in out["undeclared"]] == ["s.good", "s.unsure"]
    assert not any("suggested" in x or "inferred" in x for x in out["undeclared"])
    assert out["question"] == SNAPSHOT_QUESTION
    assert {p: p.read_text(encoding="utf-8") for p in (r / "s/metrics").glob("*.yaml")} == before


def test_migrate_tool_apply_skips_uncertain(tmp_path, dev, monkeypatch):
    """D-122：--apply 只寫人寫的對照檔列出的指標；沒列的跳過（不依推斷寫入）。"""
    r = _two_metrics(tmp_path)
    tool = _tool()
    monkeypatch.setattr(Governance, "_eval_unavailable", lambda self, full: None)
    rows = tool.apply(tool.plan([(r.name, "s", None)], root=r.parent), {"s.good": "as_of"}, root=r.parent,
                      approvers=("boss",))
    by = {x["metric"]: x for x in rows}
    assert by["s.unsure"]["skipped"] == "not_in_mapping" and "update" not in by["s.unsure"]
    assert by["s.good"]["update"]["ok"], by["s.good"]
    assert "snapshot_mode" not in (r / "s/metrics/unsure.yaml").read_text(encoding="utf-8")
    assert "snapshot_mode: as_of" in (r / "s/metrics/good.yaml").read_text(encoding="utf-8")


# ====================================================================== V-2 snapshot_field 也交叉檢查

def test_snapshot_field_cross_check_in_check_output(tmp_path, dev, capsys):
    s = _sqlite(tmp_path, INF, snapshot_field="pol_sdt")
    ws = snapshot_cross_warnings(s)
    assert len(ws) == 1 and "宣告 snapshot_mode: last" in ws[0] and "請再確認" in ws[0] and "看起來像" not in ws[0]
    check_main(tmp_path / "sem", None)
    assert "交叉檢查" in capsys.readouterr().out


def test_snapshot_field_correct_use_no_warning(tmp_path, dev):
    s = _sqlite(tmp_path, "SELECT 簽單日, 保單號碼 FROM 月快照", script=CAL + SNAP, snapshot_field="snap_sdt",
                time_field="snap_sdt",
                extra_tables=[("snap", {"name": "月快照", "source": "db", "physical": "月快照", "grain": "一列",
                                        "keys": ["簽單日", "保單號碼"]})])
    write(tmp_path / "sem", "s/fields/snap_sdt.yaml", {"name": "快照日", "table": "snap", "column": "簽單日",
                                                       "meaning": "m", "semantic_type": "ymd", **OK})
    s = Store(tmp_path / "sem")
    q = _q3(s)
    assert q["rows"] == [[2]] and not any("交叉檢查" in a for a in q["applied"])
    assert snapshot_cross_warnings(s) == []


# ====================================================================== V-3（D-112）check：核可的沒宣告＝錯誤

def test_check_red_for_approved_undeclared(tmp_path, dev, capsys):
    s = _sqlite(tmp_path, INF)
    assert check_main(tmp_path / "sem", None) == 1
    out = capsys.readouterr().out
    assert any(line.startswith("✗") and "沒有宣告 snapshot_mode" in line for line in out.splitlines())
    assert not any(line.startswith("!") and "沒有宣告 snapshot_mode" in line for line in out.splitlines())
    # Store 載入仍只是 warning（D-100）
    assert s.errors() == [] and any("沒有宣告 snapshot_mode" in w.message for w in s.warnings())


def test_check_draft_undeclared_only_warns(tmp_path, dev, capsys):
    _sqlite(tmp_path, INF, status="draft")
    assert check_main(tmp_path / "sem", None) == 0
    assert any(line.startswith("!") and "沒有宣告 snapshot_mode" in line
               for line in capsys.readouterr().out.splitlines())


@pytest.mark.parametrize("kw", [{"snapshot_mode": "as_of"}, {"snapshot_field": "pol_sdt"}])
def test_check_green_when_declared(tmp_path, dev, kw):
    _sqlite(tmp_path, INF if "snapshot_mode" in kw else "SELECT 簽單日, 保單號碼 FROM 保單", **kw)
    assert check_main(tmp_path / "sem", None) == 0


@pytest.mark.parametrize("rel,ev", [("semantics", None), ("examples/clinic/semantics", None),
                                    ("examples/factory/semantics", None), ("examples/saas/semantics", None),
                                    ("examples/insurance/semantics", None)])
def test_packages_have_no_undeclared_approved_stock(rel, ev):
    from semantic_mcp.check import undeclared_stock_metrics
    assert undeclared_stock_metrics(Store(ROOT / rel)) == []

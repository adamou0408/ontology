"""T-023：核可與 evaluate 走 compute 角色（D-069）＋讀機密欄位指標的最小分組人數（D-070）
＋規則覆蓋只看自己 SQL 用到的表（D-071）。

SQLite 沒有欄位權限：「受限角色讀不到機密欄位」以兩個資料庫替身表示——一般連線（dev_url）的 ln 表沒有 price 欄，
compute 連線（compute_url_env）的有。PostgreSQL erp_mock 只讀（連不上就 skip），不建立任何角色或物件。
"""
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.check import check_sql, draft_rule_problems
from semantic_mcp.compute import MASK, Computer
from semantic_mcp.governance import Governance
from semantic_mcp.sources import run
from test_store import write

ROOT = Path(__file__).resolve().parent.parent
OK = {"status": "approved"}
META = {"definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], **OK}


def _db(path: Path, script: str) -> str:
    con = sqlite3.connect(path)
    con.executescript(script)
    con.commit()
    con.close()
    return f"sqlite:///{path}"


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def rows(r):
    assert "error" not in r, r
    return r["rows"]


# ====================================================================== D-069 核可／evaluate 走 compute 連線

RESTRICTED = """
    create table ln(ono text, lno text, qty real, cat text);
    insert into ln values ('O1','1',2,'A'),('O1','2',1,'B'),('O2','1',4,'A');
"""
FULL = """
    create table ln(ono text, lno text, qty real, price real, cat text);
    insert into ln values ('O1','1',2,10,'A'),('O1','2',1,10,'B'),('O2','1',4,10,'A');
"""
AMOUNT_SQL = "SELECT l.ono, l.lno, l.cat, l.qty * l.price AS value FROM ln l"
QUESTIONS = {"questions": [{"id": "Q1", "question": "金額合計", "uses": ["amount"],
                            "gold": "SELECT SUM(qty * price) AS v FROM ln", "naive": "SELECT SUM(qty) AS v FROM ln"}]}


def _gov_store(tmp_path: Path, monkeypatch, compute: bool = True) -> Path:
    """一般連線讀不到 price（替身：沒有那一欄）；compute 連線讀得到。指標 amount 讀 price（機密）。"""
    restricted = _db(tmp_path / "r.db", RESTRICTED)
    monkeypatch.setenv("T23_COMPUTE_URL", _db(tmp_path / "c.db", FULL))
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x", "approvals_required": 1})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "url_env": "T23_URL",
                                   "dev_url": restricted,
                                   **({"compute_url_env": "T23_COMPUTE_URL"} if compute else {}), **OK})
    write(r, "s/types/oid.yaml", {"name": "單號", **OK})
    write(r, "s/tables/ln.yaml", {"name": "單身", "source": "db", "physical": "ln", "grain": "一行",
                                  "keys": ["ono", "lno"], **OK})
    write(r, "s/fields/ln_price.yaml", {"name": "單價", "table": "ln", "column": "price", "meaning": "m",
                                        "sensitivity": "confidential", **OK})
    write(r, "s/fields/ln_cat.yaml", {"name": "類別", "table": "ln", "column": "cat", "meaning": "m", **OK})
    write(r, "s/metrics/amount.yaml", {
        "name": "金額", "source": "db", "uses": ["ln"], "sql": AMOUNT_SQL,
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "lno"}, {"column": "cat"}, {"column": "value"}],
        **META})
    write(tmp_path, "eval/questions.yaml", QUESTIONS)
    assert Store(r).errors() == []
    return r


def _g(r: Path, user: str) -> Governance:
    return Governance(r, "s", user=user, eval_file=r.parent / "eval" / "questions.yaml")


def test_restricted_connection_really_cannot_read_price(tmp_path, dev, monkeypatch):
    """對照組：沒設 compute_url_env 時，驗收題與指標 SQL 都在受限連線上失敗（替身成立）。"""
    r = _gov_store(tmp_path, monkeypatch, compute=False)
    ev = _g(r, "alice").evaluate()
    assert ev["gold_ok"] is False and ev["score"] == "0/1"
    assert check_sql(Store(r), only={"s.amount"})


def test_evaluate_and_check_sql_use_compute_connection(tmp_path, dev, monkeypatch):
    r = _gov_store(tmp_path, monkeypatch)
    ev = _g(r, "alice").evaluate()
    assert ev["gold_ok"] is True and ev["score"] == "1/1", ev
    assert check_sql(Store(r)) == []


def test_approve_succeeds_when_restricted_role_cannot_read(tmp_path, dev, monkeypatch):
    r = _gov_store(tmp_path, monkeypatch)
    assert _g(r, "alice").update("amount", {"definition": "改過的定義"})["ok"]
    out = _g(r, "bob").approve("amount")
    assert out["ok"] is True, out
    assert out["evaluation"]["before"] == "1/1" and out["evaluation"]["after"] == "1/1"


def test_approve_result_change_measured_on_compute_connection(tmp_path, dev, monkeypatch):
    r = _gov_store(tmp_path, monkeypatch)
    assert _g(r, "alice").update("amount", {"sql": AMOUNT_SQL.replace("l.price", "l.price * 2")})["ok"]
    out = _g(r, "bob").approve("amount")
    assert out.get("needs_ack") is True, out
    change = out["evaluation"]["result_change"]
    assert change["before"] == 70 and change["after"] == 140     # compute 連線（讀得到單價）算出來的


def test_approve_regression_still_blocked(tmp_path, dev, monkeypatch):
    """規則「金額＝數量×單價」掛在 ln 表；把 amount 的 uses 拿掉 ln → 不再套用標準答案需要的規則 → 驗收退步。
    驗收題（gold 讀 price）在 compute 連線上跑得了，核可前是 1/1，退步才看得出來。"""
    r = _gov_store(tmp_path, monkeypatch)
    write(r, "s/rules/amount_rule.yaml", {"name": "金額算法", "statement": "金額＝數量×單價", "applies_to": ["ln"],
                                          "sql_any": ["qty * price"], **OK})
    assert Store(r).errors() == []
    assert _g(r, "alice").evaluate()["score"] == "1/1"
    res = _g(r, "alice").update("amount", {"uses": ["oid"]})
    assert res["ok"], res      # 草稿可以存（SQL 錯誤是核可時的驗收擋）
    out = _g(r, "bob").approve("amount")
    assert out["ok"] is False and out.get("broken"), out
    assert "退步" in out["error"]


# ====================================================================== D-070 最小分組人數

LINES = """
    create table ln(ono text, lno text, d text, qty real, price real, cat text);
    insert into ln values
      ('O1','1','2026-11-03',1,10,'A'),('O1','2','2026-11-04',1,10,'A'),('O2','1','2026-11-05',1,10,'A'),
      ('O3','1','2026-11-06',5,10,'B'),
      ('O4','1','2026-10-03',2,10,'A'),('O4','2','2026-10-04',2,10,'A'),('O5','1','2026-10-05',2,10,'A'),
      ('O6','1','2026-10-06',3,10,'B'),('O6','2','2026-10-07',3,10,'B'),('O7','1','2026-10-08',3,10,'B'),
      ('O8','1','2026-10-09',7,10,'C');
"""


def _k_store(tmp_path: Path, min_group_rows: int | None = None) -> Store:
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = _db(tmp_path / "k.db", LINES)
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "dev_url": db,
                                   **({"min_group_rows": min_group_rows} if min_group_rows is not None else {}),
                                   **OK})
    write(r, "s/types/oid.yaml", {"name": "單號", **OK})
    write(r, "s/types/ymd.yaml", {"name": "日", "format": "YYYY-MM-DD", **OK})
    write(r, "s/tables/ln.yaml", {"name": "單身", "source": "db", "physical": "ln", "grain": "一行",
                                  "keys": ["ono", "lno"], **OK})
    write(r, "s/fields/ln_d.yaml", {"name": "日期", "table": "ln", "column": "d", "meaning": "m",
                                    "semantic_type": "ymd", **OK})
    write(r, "s/fields/ln_price.yaml", {"name": "單價", "table": "ln", "column": "price", "meaning": "m",
                                        "sensitivity": "confidential", **OK})
    write(r, "s/fields/ln_cat.yaml", {"name": "類別", "table": "ln", "column": "cat", "meaning": "m", **OK})
    out = [{"column": "ono", "type": "oid"}, {"column": "d", "type": "ymd"}, {"column": "cat"}, {"column": "value"}]
    write(r, "s/metrics/amount.yaml", {
        "name": "金額", "source": "db", "uses": ["ln"], "time_field": "ln_d",
        "sql": "SELECT l.ono, l.d, l.cat, l.qty * l.price AS value FROM ln l", "outputs": out, **META})
    write(r, "s/metrics/qty.yaml", {
        "name": "數量", "source": "db", "uses": ["ln"], "time_field": "ln_d",
        "sql": "SELECT l.ono, l.d, l.cat, l.qty AS value FROM ln l", "outputs": out, **META})
    s = Store(r)
    assert s.errors() == [], s.errors()
    return s


NOV = "2026-11"


def test_small_group_masked_for_restricted(tmp_path, dev):
    s = _k_store(tmp_path)
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute("amount", period=NOV, group_by=["cat"])
    assert rows(out) == [["A", 30.0], ["B", MASK]]           # B 只有 1 列 < 3
    assert out["columns"] == ["cat", "value"]                 # 列數欄不回傳
    assert out["small_groups_masked"] == 1 and "D-070" in out["warnings"][0]


def test_unrestricted_not_affected(tmp_path, dev):
    s = _k_store(tmp_path)
    out = Computer(s, "s", today="2026-12-01", restricted=False).compute("amount", period=NOV, group_by=["cat"])
    assert rows(out) == [["A", 30.0], ["B", 50.0]] and "warnings" not in out
    assert "__rows_" not in out["sql"]


def test_metric_not_reading_sensitive_not_affected(tmp_path, dev):
    s = _k_store(tmp_path)
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute("qty", period=NOV, group_by=["cat"])
    assert rows(out) == [["A", 3.0], ["B", 5.0]]


def test_min_group_rows_is_source_setting(tmp_path, dev):
    c1 = Computer(_k_store(tmp_path / "a", 1), "s", today="2026-12-01", restricted=True)
    assert rows(c1.compute("amount", period=NOV, group_by=["cat"])) == [["A", 30.0], ["B", 50.0]]
    c4 = Computer(_k_store(tmp_path / "b", 4), "s", today="2026-12-01", restricted=True)
    assert rows(c4.compute("amount", period=NOV, group_by=["cat"])) == [["A", MASK], ["B", MASK]]


def test_min_group_rows_validated(tmp_path, dev):
    s = _k_store(tmp_path)
    write(s.root, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "dev_url": "sqlite://",
                                        "min_group_rows": 0, **OK})
    assert Store(s.root).errors()


def test_whole_result_and_filters_count_as_a_group(tmp_path, dev):
    c = Computer(_k_store(tmp_path), "s", today="2026-12-01", restricted=True)
    assert rows(c.compute("amount", period=NOV)) == [[80.0]]                      # 4 列
    assert rows(c.compute("amount", period=NOV, filters={"cat": "B"})) == [[MASK]]  # 篩到只剩 1 列


def test_ratio_to_masks_numerator_and_denominator(tmp_path, dev):
    c = Computer(_k_store(tmp_path), "s", today="2026-12-01", restricted=True)
    out = c.compute("qty", period=NOV, group_by=["cat"], ratio_to="amount")
    assert out["columns"] == ["cat", "numerator", "denominator", "value"]
    a, b = rows(out)
    assert a[0] == "A" and a[1:] == [3.0, 30.0, 0.1]
    assert b == ["B", MASK, MASK, MASK]


def test_compare_masks_when_either_period_small(tmp_path, dev):
    c = Computer(_k_store(tmp_path), "s", today="2026-12-01", restricted=True)
    out = c.compute("amount", period=NOV, compare="2026-10", group_by=["cat"])
    got = {r[0]: r[1:] for r in rows(out)}
    assert got["A"] == [30.0, 60.0, -30.0, -0.5]                  # 本期 3 列、比較期 3 列
    assert got["B"] == [MASK] * 4                                  # 本期只有 1 列
    assert got["C"] == [MASK] * 4                                  # 比較期只有 1 列
    assert out["small_groups_masked"] == 2


def test_fill_zero_and_top_paths(tmp_path, dev):
    c = Computer(_k_store(tmp_path), "s", today="2026-12-01", restricted=True)
    out = c.compute("amount", period=NOV, group_by=["cat"], fill_zero=True)
    assert rows(out) == [["A", 30.0], ["B", MASK], ["C", 0]]       # 沒有資料的組（0 列）沒有可反推的明細
    top = c.compute("amount", period=NOV, group_by=["cat"], top=5)
    assert top["columns"] == ["cat", "value", "rank"]
    assert {r[0]: r[1] for r in rows(top)} == {"A": 30.0}             # D-075：top 時小組不列出
    assert top["small_groups_omitted"] == 1


PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"


def _pg_ok() -> bool:
    try:
        run(PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


def _pg_store(tmp_path: Path, k: int) -> Store:
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/erp.yaml", {"name": "erp", "type": "database", "dialect": "postgresql", "dev_url": PG,
                                    "min_group_rows": k, **OK})
    write(r, "s/tables/coptd.yaml", {"name": "訂單單身", "source": "erp", "physical": "coptd", "grain": "一行",
                                     "keys": ["td001", "td002", "td003"], **OK})
    write(r, "s/fields/td011.yaml", {"name": "單價", "table": "coptd", "column": "td011", "meaning": "m",
                                     "sensitivity": "confidential", **OK})
    write(r, "s/metrics/line_amount.yaml", {
        "name": "金額", "source": "erp", "uses": ["coptd"],
        "sql": "SELECT d.td016 AS closed, d.td008 * d.td011 AS value FROM coptd d",
        "outputs": [{"column": "closed"}, {"column": "value"}], **META})
    s = Store(r)
    assert s.errors() == [], s.errors()
    return s


@pytest.mark.skipif(not _pg_ok(), reason="PostgreSQL mock 沒有啟動")
def test_pg_small_group_masked(tmp_path, dev):
    """erp_mock 的 td016：'y' 79 列、'N' 1009 列、'Y' 2403 列；門檻 100 → 只有 'y' 遮。"""
    s = _pg_store(tmp_path, 100)
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute("line_amount", group_by=["closed"])
    got = {r[0]: r[1] for r in rows(out)}
    assert got["y"] == MASK and got["N"] != MASK and got["Y"] != MASK
    assert out["small_groups_masked"] == 1
    free = Computer(s, "s", today="2026-12-01", restricted=False).compute("line_amount", group_by=["closed"])
    assert all(r[1] != MASK for r in rows(free))
    dflt = Computer(_pg_store(tmp_path / "d", 3), "s", today="2026-12-01", restricted=True).compute(
        "line_amount", group_by=["closed"])
    assert all(r[1] != MASK for r in rows(dflt))


# ====================================================================== D-071 規則覆蓋只看自己的 SQL

def _rule_store(tmp_path: Path, own_sql: str, rule_status: str = "approved") -> Path:
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", "dialect": "sqlite", "dev_url": "sqlite://", **OK})
    write(r, "s/sources/b.yaml", {"name": "b", "type": "database", "dialect": "sqlite", "dev_url": "sqlite://", **OK})
    write(r, "s/tables/ship.yaml", {"name": "出貨", "source": "a", "physical": "ch_dan", "grain": "一張", **OK})
    write(r, "s/tables/ret.yaml", {"name": "退貨", "source": "b", "physical": "kh_th", "grain": "一張", **OK})
    write(r, "s/rules/no_sample.yaml", {"name": "不含樣品", "statement": "s", "applies_to": ["ship"],
                                        "sql_any": ["ch_lx = 'N'"], "status": rule_status})
    write(r, "s/metrics/ship_qty.yaml", {"name": "出貨量", "source": "a", "uses": ["ship"],
                                         "sql": "SELECT ch_qty AS value FROM ch_dan WHERE ch_lx = 'N'", **META})
    write(r, "s/concepts/ppm.yaml", {"name": "退貨率", "source": "b", "uses": ["ret", "ship_qty"], "sql": own_sql,
                                     "definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}],
                                     **OK})
    return r


def test_rule_not_required_when_linked_only_via_uses(tmp_path):
    sql = "-- 分母在另一個 Source：SELECT SUM(ch_qty) FROM ch_dan WHERE ch_lx = 'N'\nSELECT th_qty FROM kh_th"
    s = Store(_rule_store(tmp_path, sql))
    assert "s.no_sample" in s.rules_for("s.ppm")             # 規則仍然「適用」（說明用），只是不要求 SQL 含條件
    assert s.errors() == [], s.errors()


def test_rule_required_when_own_sql_reads_constrained_table(tmp_path):
    sql = "SELECT k.th_qty, c.ch_qty FROM kh_th k JOIN ch_dan c ON c.lot_no = k.lot_no"
    errs = Store(_rule_store(tmp_path, sql)).errors()
    assert any("s/concepts/ppm.yaml" in str(e) and "no_sample" in str(e) for e in errs), errs


def test_rule_required_when_object_is_direct_target(tmp_path):
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    write(r, "s/rules/no_sample.yaml", {"name": "不含樣品", "statement": "s", "applies_to": ["ship", "ppm"],
                                        "sql_any": ["ch_lx = 'N'"], **OK})
    assert any("ppm" in str(e) for e in Store(r).errors())


def test_draft_rule_warning_follows_same_scope(tmp_path):
    only_uses = Store(_rule_store(tmp_path / "a", "SELECT th_qty FROM kh_th", rule_status="draft"))
    assert not [p for p in draft_rule_problems(only_uses) if "ppm" in str(p)]
    direct = Store(_rule_store(tmp_path / "b", "SELECT ch_qty FROM ch_dan", rule_status="draft"))
    assert [p for p in draft_rule_problems(direct) if "ppm" in str(p)]


def test_factory_example_starts_clean():
    import os
    env = {**os.environ, "SEMANTIC_ALLOW_DEV_URL": "1", "PYTHONPATH": str(ROOT / "src")}
    p = subprocess.run([sys.executable, "-m", "semantic_mcp", "check", "--semantics",
                        str(ROOT / "examples/factory/semantics"), "--eval",
                        str(ROOT / "examples/factory/eval/expert.yaml")], capture_output=True, text=True, env=env, cwd=ROOT)
    assert p.returncode == 0 and "✗" not in p.stdout, p.stdout + p.stderr


def test_fly_check_includes_examples():
    import json
    cmd = json.loads((ROOT / ".flywheel/project.json").read_text(encoding="utf-8"))["commands"]["check"]
    for d in ("clinic", "factory", "saas"):
        assert f"--semantics examples/{d}/semantics --eval examples/{d}/eval/expert.yaml" in cmd

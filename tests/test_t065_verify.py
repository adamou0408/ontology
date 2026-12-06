"""T-065 獨立驗收：ar_balance／overdue_ar 依 :as_of 回推收款；saas 6 個存量指標快照上限改 :as_of。

驗收者另寫的手算（不抄指標 SQL）：
- ERP：Python 逐張結帳單加總（讀 acrta／acrtk／acrtl／copma 原始列，只 SELECT），與 compute 比對多個期末；
- 邊界：用 CTE 同名遮蔽（WITH acrta AS (VALUES ...)）把指標 SQL 套在自造資料上，只 SELECT，不寫資料庫；
- saas：12/31 跨月的真值來自驗收者 scratch 的逐列 Python 手算（見 eval/runs/2026-12-06-t065-verify.md）。
PostgreSQL erp_mock、saas_mock 只讀（連不上就 skip）。
"""
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.compute import Computer
from semantic_mcp.sources import run

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "semantics"
SAAS = ROOT / "examples" / "saas" / "semantics"
ERP_PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"
SAAS_PG = "postgresql+psycopg://dev:dev@localhost/saas_mock"
SIX = ["arr", "deferred_revenue", "paid_seats", "paying_customers", "nrr_base_mrr", "nrr_current_mrr"]


def _ok(url: str) -> bool:
    try:
        run(url, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")


@pytest.fixture
def erp(env):
    if not _ok(ERP_PG):
        pytest.skip("erp_mock 沒有啟動")


@pytest.fixture
def saas(env):
    if not SAAS.exists() or not _ok(SAAS_PG):
        pytest.skip("saas_mock 沒有啟動")


def _one(store, pkg, metric, today, period=None):
    r = Computer(store, pkg, today=today).compute(metric, period=period, limit=5000)
    assert "error" not in r, r
    assert len(r["rows"]) == 1, r
    return float(r["rows"][0][0] or 0)


# ====================================================================== ERP 手算（Python 逐張結帳單）

def _d8(s):
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


@pytest.fixture(scope="module")
def raw():
    import os
    os.environ.setdefault("SEMANTIC_ALLOW_DEV_URL", "1")
    os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")
    if not _ok(ERP_PG):
        pytest.skip("erp_mock 沒有啟動")
    bills = run(ERP_PG, "SELECT ta001, ta002, ta003, ta004, ta020, ta029 FROM acrta", limit=100000)[1]
    hdr = {(a, b): (c, d) for a, b, c, d in run(ERP_PG, "SELECT tk001, tk002, tk003, tk020 FROM acrtk",
                                                  limit=100000)[1]}
    lines = run(ERP_PG, "SELECT tl001, tl002, tl005, tl006, tl007 FROM acrtl", limit=100000)[1]
    pay = {a: int(b) for a, b in run(ERP_PG, "SELECT ma001, ma031 FROM copma", limit=100000)[1]}
    return bills, hdr, lines, pay


def _hand(raw, asof):
    bills, hdr, lines, pay = raw
    paid = {}
    for t1, t2, t5, t6, amt in lines:
        tk3, tk20 = hdr[(t1, t2)]
        if tk20 == "Y" and _d8(tk3) <= asof:
            paid[(t5, t6)] = paid.get((t5, t6), Decimal(0)) + Decimal(amt)
    ar = od = Decimal(0)
    byc = {}
    for a1, a2, a3, a4, a20, a29 in bills:
        if a20 != "Y" or _d8(a3) > asof:
            continue
        bal = Decimal(a29) - paid.get((a1, a2), Decimal(0))
        ar += bal
        byc[a4] = byc.get(a4, Decimal(0)) + bal
        if bal > 0 and _d8(a3) + timedelta(days=pay[a4]) < asof:
            od += bal
    return float(ar), float(od), byc


# 期末、期末前一天、跨年（2025 沒資料＝0；2027 以後＝全部）、目前
AS_OF = [date(2026, 6, 29), date(2026, 6, 30), date(2026, 7, 30), date(2026, 7, 31), date(2026, 8, 31),
         date(2026, 9, 30), date(2026, 10, 15), date(2026, 10, 30), date(2026, 10, 31), date(2026, 11, 29),
         date(2026, 11, 30), date(2026, 12, 1), date(2025, 12, 31), date(2026, 12, 31), date(2027, 1, 5)]


@pytest.mark.parametrize("asof", AS_OF, ids=str)
def test_core_as_of_today_matches_hand(erp, raw, asof):
    s = Store(CORE)
    ar, od, _ = _hand(raw, asof)
    assert _one(s, "core", "ar_balance", asof.isoformat()) == pytest.approx(ar, abs=0.005)
    assert _one(s, "core", "overdue_ar", asof.isoformat()) == pytest.approx(od, abs=0.005)


PERIODS = [("2026-12-01", "2026-06", date(2026, 6, 30)), ("2026-12-01", "2026-09", date(2026, 9, 30)),
           ("2026-12-01", "2026Q3", date(2026, 9, 30)), ("2026-12-01", "2026-10", date(2026, 10, 31)),
           ("2026-12-01", "..2026-10-31", date(2026, 10, 31)), ("2026-12-01", "2026-10-30", date(2026, 10, 30)),
           ("2026-12-01", "2026-11", date(2026, 11, 30)), ("2026-12-01", "2026-12", date(2026, 12, 1)),
           ("2026-12-01", "2026", date(2026, 12, 1)), ("2026-12-01", "2025-12", date(2025, 12, 31)),
           ("2026-12-01", "2026-10-31..2026-11-15", date(2026, 11, 15)),
           ("2027-01-05", "2026-12", date(2026, 12, 31)), ("2027-01-05", "2027-01", date(2027, 1, 5))]


@pytest.mark.parametrize("today,period,asof", PERIODS, ids=lambda x: str(x))
def test_core_period_end_matches_hand(erp, raw, today, period, asof):
    s = Store(CORE)
    ar, od, _ = _hand(raw, asof)
    assert _one(s, "core", "ar_balance", today, period) == pytest.approx(ar, abs=0.005)
    assert _one(s, "core", "overdue_ar", today, period) == pytest.approx(od, abs=0.005)


def test_core_1031_known_values(erp, raw):
    """複核者（review15）手算的 10/31 真值，驗收者另寫的手算也得到同樣數字；目前（12/01）與改前相同。"""
    assert _hand(raw, date(2026, 10, 31))[:2] == pytest.approx((78_175_634.25, 34_245_744.75), abs=0.005)
    assert _hand(raw, date(2026, 12, 1))[:2] == pytest.approx((83_888_868.00, 38_746_354.50), abs=0.005)


def test_core_by_customer_1031_matches_hand(erp, raw):
    _, _, byc = _hand(raw, date(2026, 10, 31))
    r = Computer(Store(CORE), "core", today="2026-12-01").compute("ar_balance", period="2026-10",
                                                                  group_by=["customer_id"], limit=5000)
    assert "error" not in r, r
    got = {k: float(v) for k, v in r["rows"]}
    want = {k: float(v) for k, v in byc.items()}
    assert set(got) == set(want)
    assert all(got[k] == pytest.approx(want[k], abs=0.005) for k in want)


# ====================================================================== 邊界：自造資料（CTE 同名遮蔽，只 SELECT）

FAKE = """WITH acrta(ta001, ta002, ta003, ta004, ta020, ta029, ta031) AS (VALUES
  ('610','B1','20261031','C1','Y',1000.00::numeric,1000.00::numeric),  -- 期末當天收款（全額）
  ('610','B2','20261031','C1','Y',1000.00,1000.00),                    -- 期末隔天才收
  ('610','B3','20260930','C1','Y',1000.00,0.00),                       -- 收款未確認
  ('610','B4','20260930','C2','Y',1000.00,700.00),                     -- 兩次部分收款：9/30 前 300、11/15 400
  ('610','B5','20261101','C1','Y',5000.00,0.00),                       -- 結帳日在期末之後
  ('610','B6','20260930','C1','N',9000.00,0.00),                       -- 結帳單未確認
  ('610','B7','20261001','C2','Y',800.00,800.00),                      -- 到期日＝10/31（C2 收款 30 天）
  ('610','B8','20261231','C2','Y',600.00,600.00)),                     -- 跨年：2027/01/05 收
acrtk(tk001, tk002, tk003, tk020) AS (VALUES
  ('620','R1','20261031','Y'), ('620','R2','20261101','Y'), ('620','R3','20261015','N'),
  ('620','R4','20260929','Y'), ('620','R5','20261115','Y'), ('620','R8','20270105','Y')),
acrtl(tl001, tl002, tl003, tl005, tl006, tl007) AS (VALUES
  ('620','R1','0001','610','B1',1000.00::numeric), ('620','R2','0001','610','B2',1000.00),
  ('620','R3','0001','610','B3',1000.00), ('620','R4','0001','610','B4',300.00),
  ('620','R5','0001','610','B4',400.00), ('620','R8','0001','610','B8',600.00)),
copma(ma001, ma031) AS (VALUES ('C1', 30::numeric), ('C2', 30::numeric))
"""


def _fake(metric, asof):
    sql = Store(CORE).objects[f"core.{metric}"].sql
    assert not sql.lstrip().upper().startswith("WITH")
    cols, rows = run(ERP_PG, f"{FAKE}SELECT ar_key, value FROM ({sql}) q ORDER BY ar_key", {"as_of": asof})
    return {k.split("-")[1]: float(v) for k, v in rows}


@pytest.mark.parametrize("asof,want_ar,want_od", [
    # 10/31：B1 當天收（0）、B2 還沒收（1000）、B3 未確認（1000）、B4 剩 700、B7 800；B5、B6、B8 不算
    (date(2026, 10, 31), {"B1": 0, "B2": 1000, "B3": 1000, "B4": 700, "B7": 800}, {"B3": 1000, "B4": 700}),
    # 10/30：B3、B4 到期日＝10/30（不算逾期，要「超過」到期日）
    (date(2026, 10, 30), {"B3": 1000, "B4": 700, "B7": 800}, {}),
    # 11/01：B2 收了、B5 入帳、B7 到期日 10/31 < 11/01 → 逾期
    (date(2026, 11, 1), {"B1": 0, "B2": 0, "B3": 1000, "B4": 700, "B5": 5000, "B7": 800},
     {"B3": 1000, "B4": 700, "B7": 800}),
    (date(2026, 11, 15), {"B1": 0, "B2": 0, "B3": 1000, "B4": 300, "B5": 5000, "B7": 800},
     {"B3": 1000, "B4": 300, "B7": 800}),
    # 跨年：12/31 結帳、1/05 收款
    (date(2026, 12, 31), {"B1": 0, "B2": 0, "B3": 1000, "B4": 300, "B5": 5000, "B7": 800, "B8": 600},
     {"B3": 1000, "B4": 300, "B5": 5000, "B7": 800}),
    (date(2027, 1, 5), {"B1": 0, "B2": 0, "B3": 1000, "B4": 300, "B5": 5000, "B7": 800, "B8": 0},
     {"B3": 1000, "B4": 300, "B5": 5000, "B7": 800}),
], ids=str)
def test_boundaries_on_fake_rows(erp, asof, want_ar, want_od):
    assert _fake("ar_balance", asof) == pytest.approx({k: float(v) for k, v in want_ar.items()})
    assert _fake("overdue_ar", asof) == pytest.approx({k: float(v) for k, v in want_od.items()})


# ====================================================================== 治理

def _hist(rel, pkg, name):
    import json
    return [json.loads(x) for x in (ROOT / rel / ".history" / pkg / f"{name}.jsonl").read_text().splitlines()]


@pytest.mark.parametrize("rel,pkg,name,need", [("semantics", "core", "ar_balance", 2),
                                              ("semantics", "core", "overdue_ar", 2),
                                              *[("examples/saas/semantics", "saas", m, 1) for m in SIX]])
def test_t065_change_went_through_governance(rel, pkg, name, need):
    ev = _hist(rel, pkg, name)
    upd = [e for e in ev if e.get("action") == "update" and e.get("by") == "t065"]
    assert len(upd) == 1, name
    u = upd[0]
    eff = [e for e in ev if e.get("action") == "approve" and e.get("effective") and e.get("of_version") == u["version"]]
    assert len(eff) == 1, name
    who = eff[0]["approvals"]
    assert len(set(who)) == len(who) >= need and u["by"] not in who
    assert eff[0]["evaluation"]["before"] == eff[0]["evaluation"]["after"]           # 沒有 accept_change
    # 生效內容＝目前檔案（之後沒有人直接改 yaml）
    cur = yaml.safe_load((ROOT / rel / pkg / "metrics" / f"{name}.yaml").read_text(encoding="utf-8"))
    assert eff[0]["content"] == cur, name
    assert ev[-1] == eff[0], name                                                     # 之後沒有別的變更


def test_core_protected_questions_in_affected_set():
    ev = _hist("semantics", "core", "ar_balance")
    eff = [e for e in ev if e.get("by") == "expert2" and e.get("of_version") == 4][0]
    assert {"Q08", "Q19", "Q20"} <= set(eff["evaluation"]["affected"])
    assert eff["evaluation"]["after"] == "8/8"


# ====================================================================== saas 6 個指標：基準日跨月

def test_saas_six_have_no_db_clock():
    s = Store(SAAS)
    for m in SIX:
        sql = s.objects[f"saas.{m}"].sql.lower()
        for clock in ("now()", "current_date", "current_timestamp", "localtimestamp", "clock_timestamp",
                      "statement_timestamp", "transaction_timestamp"):
            assert clock not in sql, (m, clock)
        assert "date_trunc('month', cast(:as_of as date))" in sql and "<= cast(:as_of as date)" in sql, m


# 驗收者逐列手算（scratch saas_hand.py）：12/31 月底；11/30 與 10/31 與 review15 相同
H1231 = {"arr": 123_647_176.6163, "deferred_revenue": 44_657_654.7454, "paid_seats": 150_350,
         "paying_customers": 1_527, "nrr_base_mrr": 7_023_620.5707, "nrr_current_mrr": 7_229_137.4100}
H1130 = {"arr": 123_647_176.6163, "deferred_revenue": 54_199_008.3301, "paid_seats": 150_350,
         "paying_customers": 1_527, "nrr_base_mrr": 6_812_162.5391, "nrr_current_mrr": 7_119_275.2085}


@pytest.mark.parametrize("today,period,want", [
    ("2027-01-05", "2026-12", H1231), ("2027-01-05", None, H1231), ("2026-12-31", None, H1231),
    ("2026-12-31", "2026Q4", H1231), ("2026-12-30", None, H1130), ("2026-12-01", None, H1130)], ids=str)
def test_saas_snapshot_follows_as_of(saas, today, period, want):
    s = Store(SAAS)
    for m, v in want.items():
        assert _one(s, "saas", m, today, period) == pytest.approx(v, abs=0.01), (m, today, period)


# ====================================================================== 新問題（xfail strict）

def test_saas_flow_metrics_follow_as_of(saas):
    """T65V-1（T-076 修正）。saas_mock 12 月沒有任何訂閱異動，所以 new／churned／mrr_movement 的 12 月真值是 0
    （沒有列，SUM 為 NULL）；用期初類指標判斷 12/31 快照有沒有照 :as_of 產生（舊寫法為 NULL）。"""
    s = Store(SAAS)
    for m in ("new_customers", "churned_customers", "mrr_movement", "opening_paying_customers", "grr_base_mrr"):
        r = Computer(s, "saas", today="2027-01-05").compute(m, period="2026-12")
        assert "error" not in r and r["rows"], m
        if m in ("opening_paying_customers", "grr_base_mrr"):
            assert r["rows"][0][0] is not None, m
        else:
            assert r["rows"][0][0] in (None, 0), m


def test_ar_rule_and_aging_follow_as_of():
    """T65V-2：驗收當下規則 as_of_current 與概念 ar_aging 仍是舊口徑；T-068 已修，這裡鎖住修正。"""
    s = Store(CORE)
    rule = s.objects["core.as_of_current"]
    assert "ar_balance" not in (rule.applies_to or []) or "不還原歷史" not in rule.statement
    assert "ta031" not in s.objects["core.ar_aging"].sql

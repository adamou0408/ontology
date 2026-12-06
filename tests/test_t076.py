"""T-076 saas 8 個流量指標與 2 個概念的月底快照上限改用 :as_of（T65V-1），不用資料庫 now()。

PostgreSQL saas_mock 只讀（連不上就 skip）。saas_mock 的訂閱版本最後異動在 2026-11-30，12 月沒有任何事件，
所以 today=2027-01-05、period=2026-12 時：期初類（opening、grr_base、grr_retained）＝11 月底的值，
事件類（churned、new、reactivated、mrr_movement）沒有列（＝0），gross_churned＝0。
"""
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer
from semantic_mcp.sources import run

ROOT = Path(__file__).resolve().parent.parent
SAAS = ROOT / "examples" / "saas" / "semantics"
SAAS_PG = "postgresql+psycopg://dev:dev@localhost/saas_mock"
METRICS = ["churned_customers", "gross_churned_mrr", "grr_base_mrr", "grr_retained_mrr", "mrr_movement",
           "new_customers", "opening_paying_customers", "reactivated_customers"]
CONCEPTS = ["paying_customer", "paused_customer"]


def _ok() -> bool:
    try:
        run(SAAS_PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
def saas(monkeypatch):
    if not SAAS.exists() or not _ok():
        pytest.skip("saas_mock 沒有啟動")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    return Store(SAAS)


def _val(s, metric, period, today="2026-12-01"):
    r = Computer(s, "saas", today=today).compute(metric, period=period)
    assert "error" not in r, (metric, r.get("error"))
    assert len(r["rows"]) == 1, r["rows"]
    return r["rows"][0][0]


def test_no_db_clock():
    s = Store(SAAS)
    for oid in METRICS + CONCEPTS:
        o = s.objects[f"saas.{oid}"]
        low = o.sql.lower()
        for clock in ("now()", "current_date", "current_timestamp", "localtimestamp", "clock_timestamp"):
            assert clock not in low, (oid, clock)
        assert "date_trunc('month', cast(:as_of as date))" in low and "<= cast(:as_of as date)" in low, oid
        assert o.status == "approved", oid


@pytest.mark.parametrize("metric,period,want", [
    ("churned_customers", "2026-10", 20), ("churned_customers", "2026-11", 25),
    ("gross_churned_mrr", "2026-10", 64_667.1262), ("gross_churned_mrr", "2026-11", 114_269.838),
    ("grr_base_mrr", "2026-10", 9_261_170.6061), ("grr_base_mrr", "2026-11", 9_750_089.892),
    ("grr_retained_mrr", "2026-10", 9_196_503.4799), ("grr_retained_mrr", "2026-11", 9_635_820.0539),
    ("mrr_movement", "2026-10", 488_919.2858), ("mrr_movement", "2026-11", 553_841.4927),
    ("new_customers", "2026-10", 44), ("new_customers", "2026-11", 51), ("new_customers", "2026Q3", 149),
    ("new_customers", None, 1037),
    ("opening_paying_customers", "2026-10", 1473), ("opening_paying_customers", "2026-11", 1500),
    ("reactivated_customers", "2026-10", 3), ("reactivated_customers", "2026-11", 1),
    ("reactivated_customers", "2026Q3", 9), ("reactivated_customers", None, 41),
])
def test_current_values_unchanged(saas, metric, period, want):
    """SEMANTIC_TODAY=2026-12-01：與改前（now() 寫法）相同。"""
    assert float(_val(saas, metric, period)) == pytest.approx(want, abs=0.01)


def test_december_follows_as_of(saas):
    """today=2027-01-05：12/31 快照照 :as_of 產生（舊寫法用資料庫時鐘 2026-12，沒有 12 月底，全部是空的）。"""
    # 手算：12 月沒有任何訂閱版本異動 → 12 月底狀態＝11 月底狀態
    _, rows = run(SAAS_PG, "SELECT count(*) FROM subscription_versions "
                           "WHERE valid_from >= TIMESTAMPTZ '2026-12-01 00:00+08' OR valid_to >= TIMESTAMPTZ '2026-12-01 00:00+08'")
    assert rows[0][0] == 0
    t = "2027-01-05"
    nov_paying = _val(saas, "paying_customers", "2026-11")
    nov_mrr = float(_val(saas, "arr", "2026-11")) / 12
    assert _val(saas, "opening_paying_customers", "2026-12", t) == nov_paying == 1527
    assert float(_val(saas, "grr_base_mrr", "2026-12", t)) == pytest.approx(nov_mrr, abs=0.01)
    assert float(_val(saas, "grr_retained_mrr", "2026-12", t)) == pytest.approx(nov_mrr, abs=0.01)
    assert float(_val(saas, "gross_churned_mrr", "2026-12", t)) == 0
    for m in ("churned_customers", "new_customers", "reactivated_customers", "mrr_movement"):
        assert _val(saas, m, "2026-12", t) in (None, 0), m      # 沒有事件：0（SUM 空集合回 NULL）


def test_mid_month_as_of_stops_at_previous_month_end(saas, monkeypatch):
    """基準日 2026-11-15（早於資料庫時鐘的月份）：最近月底是 10/31，不會算到基準日之後的 11/30。"""
    monkeypatch.setenv("SEMANTIC_TODAY", "2026-11-15")
    _, paying = run(SAAS_PG, saas.objects["saas.paying_customer"].sql)
    assert len(paying) == _val(saas, "paying_customers", "2026-10") == 1500
    _, paused = run(SAAS_PG, saas.objects["saas.paused_customer"].sql)
    assert not {r[0] for r in paused} & {r[0] for r in paying}
    t = "2026-11-15"
    assert _val(saas, "churned_customers", "2026-10", t) == 20
    assert _val(saas, "opening_paying_customers", "2026-11", t) is None   # 11 月底還沒到


def test_concepts_current_unchanged(saas, monkeypatch):
    monkeypatch.setenv("SEMANTIC_TODAY", "2026-12-01")
    _, paying = run(SAAS_PG, saas.objects["saas.paying_customer"].sql)
    _, paused = run(SAAS_PG, saas.objects["saas.paused_customer"].sql)
    assert (len(paying), len(paused)) == (1527, 11)


@pytest.mark.parametrize("oid", METRICS + CONCEPTS)
def test_went_through_governance(oid):
    import json
    ev = [json.loads(x) for x in (SAAS / ".history" / "saas" / f"{oid}.jsonl").read_text().splitlines()]
    upd = [e for e in ev if e.get("action") == "update" and e.get("by") == "t076"]
    assert upd, oid
    eff = [e for e in ev if e.get("action") == "approve" and e.get("effective") and e.get("of_version") == upd[-1]["version"]]
    assert eff and "t076" not in eff[-1]["approvals"], oid

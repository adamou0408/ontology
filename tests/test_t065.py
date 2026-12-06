"""T-065 應收期末口徑：ar_balance／overdue_ar 依 :as_of 回推收款；saas 存量指標的快照上限改用 :as_of。

PostgreSQL erp_mock、saas_mock 只讀（連不上就 skip）。真值來自 eval/runs/2026-12-06-snapshot-review15.md 的獨立手算。
"""
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer
from semantic_mcp.sources import run

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "semantics"
SAAS = ROOT / "examples" / "saas" / "semantics"
ERP_PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"
SAAS_PG = "postgresql+psycopg://dev:dev@localhost/saas_mock"
SAAS_NOW = ["arr", "deferred_revenue", "paid_seats", "paying_customers", "nrr_base_mrr", "nrr_current_mrr"]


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


def _val(store, pkg, metric, period=None, today="2026-12-01"):
    rows = Computer(store, pkg, today=today).compute(metric, period=period)["rows"]
    assert len(rows) == 1, rows
    return float(rows[0][0] or 0)


def test_declarations():
    s = Store(CORE)
    for m in ("ar_balance", "overdue_ar"):
        o = s.objects[f"core.{m}"]
        assert o.status == "approved" and o.snapshot_mode == "as_of"
        assert ":as_of" in o.sql and "ta031" not in o.sql      # 不再用「目前的已沖金額」
        assert "acrtl" in o.sql and "tk003" in o.sql and "tk020 = 'Y'" in o.sql


@pytest.mark.parametrize("period", ["2026-10", "..2026-10-31"])
def test_core_period_end_matches_hand_count(env, period):
    if not _ok(ERP_PG):
        pytest.skip("erp_mock 沒有啟動")
    s = Store(CORE)
    assert _val(s, "core", "ar_balance", period) == pytest.approx(78_175_634.25, abs=0.01)
    assert _val(s, "core", "overdue_ar", period) == pytest.approx(34_245_744.75, abs=0.01)


def test_core_current_unchanged(env):
    if not _ok(ERP_PG):
        pytest.skip("erp_mock 沒有啟動")
    s = Store(CORE)
    assert _val(s, "core", "ar_balance") == pytest.approx(83_888_868.00, abs=0.01)
    assert _val(s, "core", "overdue_ar") == pytest.approx(38_746_354.50, abs=0.01)


def test_saas_no_db_clock():
    s = Store(SAAS)
    for m in SAAS_NOW:
        o = s.objects[f"saas.{m}"]
        assert "now()" not in o.sql.lower() and ":as_of" in o.sql, m
        assert o.snapshot_mode == "last", m


def test_saas_current_unchanged(env):
    if not SAAS.exists() or not _ok(SAAS_PG):
        pytest.skip("saas_mock 沒有啟動")
    s = Store(SAAS)
    want = {"arr": 123_647_176.6163, "deferred_revenue": 54_199_008.3301, "paid_seats": 150_350,
            "paying_customers": 1_527, "nrr_base_mrr": 6_812_162.5391, "nrr_current_mrr": 7_119_275.2085}
    for m, v in want.items():
        assert _val(s, "saas", m) == pytest.approx(v, abs=0.01), m
    assert _val(s, "saas", "paid_seats", "2026-10") == 142_765


def test_saas_snapshot_follows_as_of_not_db_clock(env):
    """基準日晚於資料庫時鐘的月份時，月底快照照 :as_of 產生（舊寫法用 now()，會少一個月底）。"""
    if not SAAS.exists() or not _ok(SAAS_PG):
        pytest.skip("saas_mock 沒有啟動")
    s = Store(SAAS)
    for m in ("arr", "paying_customers"):
        assert _val(s, "saas", m, "2026-12", today="2027-01-05") > 0, m

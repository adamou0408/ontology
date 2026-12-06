"""T-068 規則 as_of_current 與概念 ar_aging 跟上 T-065 的期末口徑（已沖金額依收款日 ≤ :as_of 回推）。

PostgreSQL erp_mock 只讀（連不上就 skip）。10/31 分桶真值是獨立手算（逐張結帳單相關子查詢求沖帳，見任務單 T-068 結果段）；
分桶合計＝ar_balance 的 10/31 期末值 78,175,634.25（T-065 複核者真值）。
"""
import datetime as dt
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.sources import run

ROOT = Path(__file__).resolve().parent.parent
ERP_PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"

BUCKETS = "CASE WHEN aging_days <= 30 THEN '0-30' WHEN aging_days <= 60 THEN '31-60' " \
          "WHEN aging_days <= 90 THEN '61-90' ELSE '>90' END"

# 桶 → (張數, 餘額, 客戶數)
OCT31 = {"0-30": (207, 24_327_628.50, 154), "31-60": (181, 21_523_719.00, 138),
         "61-90": (146, 17_734_846.50, 101), ">90": (135, 14_589_440.25, 109)}
DEC01 = {"0-30": (222, 27_612_144.00, 163), "31-60": (187, 21_383_853.75, 144),
         "61-90": (127, 14_715_786.75, 95), ">90": (188, 20_177_083.50, 140)}


def _ok() -> bool:
    try:
        run(ERP_PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    if not _ok():
        pytest.skip("erp_mock 沒有啟動")


def _buckets(as_of: str) -> dict:
    sql = Store(ROOT / "semantics").objects["core.ar_aging"].sql
    q = f"SELECT {BUCKETS} AS b, COUNT(*), SUM(balance), COUNT(DISTINCT customer_id) FROM ({sql}) t GROUP BY 1"
    _, rows = run(ERP_PG, q, {"as_of": dt.date.fromisoformat(as_of)})
    return {r[0]: (int(r[1]), float(r[2]), int(r[3])) for r in rows}


def test_declarations():
    s = Store(ROOT / "semantics")
    c = s.objects["core.ar_aging"]
    assert c.status == "approved" and "ta031" not in c.sql
    assert "acrtl" in c.sql and "tk003" in c.sql and "tk020 = 'Y'" in c.sql
    assert "to_date(a.ta003, 'YYYYMMDD') <= :as_of" in c.sql      # 基準日之後才結帳的單不進來
    r = s.objects["core.as_of_current"]
    assert r.status == "approved"
    assert "ar_balance" not in r.applies_to and "unshipped_amount" in r.applies_to
    assert "回推" in r.statement


@pytest.mark.parametrize("as_of,want", [("2026-10-31", OCT31), ("2026-12-01", DEC01)])
def test_aging_buckets_match_hand_count(env, as_of, want):
    got = _buckets(as_of)
    assert set(got) == set(want)
    for b, (n, amt, cust) in want.items():
        assert got[b][0] == n and got[b][2] == cust, b
        assert got[b][1] == pytest.approx(amt, abs=0.01), b


def test_aging_total_equals_ar_balance_period_end(env):
    """帳齡分桶的餘額合計＝同一基準日的 ar_balance（T-065 真值）。"""
    assert sum(v[1] for v in _buckets("2026-10-31").values()) == pytest.approx(78_175_634.25, abs=0.01)
    assert sum(v[1] for v in _buckets("2026-12-01").values()) == pytest.approx(83_888_868.00, abs=0.01)

"""元模型與儲存的防護：每一條都對應 H-002 的規則。"""
from pathlib import Path

import yaml

from semantic_mcp import Store

ROOT = Path(__file__).resolve().parent.parent


def write(root: Path, rel: str, data: dict):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def base(root: Path):
    write(root, "core/sources/db.yaml", {"name": "資料庫", "type": "database"})
    write(root, "core/tables/orders.yaml", {"name": "訂單", "source": "db", "physical": "coptc", "grain": "一張訂單"})
    write(root, "core/fields/order_date.yaml", {"name": "訂單日期", "table": "orders", "column": "tc003", "meaning": "接單日"})
    write(root, "core/rules/confirmed.yaml", {"name": "只算已確認", "statement": "確認碼 Y", "applies_to": ["orders"], "status": "approved"})
    write(root, "core/metrics/intake.yaml", {"name": "接單金額", "aliases": ["接單"], "source": "db", "uses": ["orders"],
                                             "time_field": "order_date"})


def msgs(store):
    return "\n".join(str(p) for p in store.errors())


def test_real_semantics_load_clean():
    s = Store(ROOT / "semantics")
    assert s.errors() == [], msgs(s)
    assert s.find("業績") == ["core.revenue"]


def test_ref_to_missing_object_fails(tmp_path):  # H-002 R2
    base(tmp_path)
    write(tmp_path, "core/metrics/bad.yaml", {"name": "壞指標", "source": "db", "time_field": "pay_date"})
    assert "time_field 指到不存在的「pay_date」" in msgs(Store(tmp_path))


def test_ref_to_wrong_kind_fails(tmp_path):  # H-002 R2
    base(tmp_path)
    write(tmp_path, "core/metrics/bad.yaml", {"name": "壞指標", "source": "orders"})
    assert "應該指到 source" in msgs(Store(tmp_path))


def test_alias_collision_in_same_layer_fails(tmp_path):  # H-002 R6
    base(tmp_path)
    write(tmp_path, "core/metrics/revenue.yaml", {"name": "營收", "aliases": ["接單"], "source": "db"})
    assert "「接單」同時是" in msgs(Store(tmp_path))


def test_same_word_in_different_layers_is_allowed(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/fields/amount.yaml", {"name": "接單金額", "table": "orders", "column": "tc029", "meaning": "x"})
    assert Store(tmp_path).errors() == []


def test_approved_with_gaps_fails_but_draft_is_listed(tmp_path):  # H-002 R4
    base(tmp_path)
    s = Store(tmp_path)
    assert any("缺「定義（口徑）」" in str(g) for g in s.gaps())
    write(tmp_path, "core/metrics/intake.yaml", {"name": "接單金額", "source": "db", "status": "approved"})
    assert "已核可但「定義（口徑）」" in msgs(Store(tmp_path))


def test_deprecated_needs_replacement(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/metrics/old.yaml", {"name": "舊指標", "source": "db", "status": "deprecated"})
    assert "要寫 replaced_by" in msgs(Store(tmp_path))


def test_rules_expand_through_uses(tmp_path):  # H-002 R3
    base(tmp_path)
    assert Store(tmp_path).rules_for("core.intake") == ["core.confirmed"]


def test_impact_lists_who_uses_it(tmp_path):  # H-002 R8
    base(tmp_path)
    users = {u for u, _ in Store(tmp_path).impact("core.orders")}
    assert users == {"core.order_date", "core.confirmed", "core.intake"}


def test_same_word_in_two_packages_returns_both(tmp_path):  # H-002 R7
    base(tmp_path)
    write(tmp_path, "sales/package.yaml", {"imports": ["core"]})
    write(tmp_path, "sales/metrics/perf.yaml", {"name": "業績", "source": "db"})
    write(tmp_path, "finance/package.yaml", {"imports": ["core"]})
    write(tmp_path, "finance/metrics/perf.yaml", {"name": "業績", "source": "db"})
    s = Store(tmp_path)
    assert s.errors() == [], msgs(s)
    assert s.find("業績", "sales") == ["sales.perf"]
    assert s.find("業績", "finance") == ["finance.perf"]
    assert s.find("接單", "sales") == ["core.intake"]


def test_unknown_field_and_filename_mismatch(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/metrics/x.yaml", {"id": "y", "name": "X", "source": "db"})
    write(tmp_path, "core/metrics/z.yaml", {"name": "Z", "source": "db", "colour": "red"})
    m = msgs(Store(tmp_path))
    assert "必須和檔名相同" in m and "colour" in m


def test_codeset_value_alias_collision(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/codesets/kind.yaml", {"name": "類型", "values": [
        {"code": "1", "label": "一般", "aliases": ["直客"]}, {"code": "2", "label": "經銷", "aliases": ["直客"]}]})
    assert "「直客」同時指向代碼 1 與 2" in msgs(Store(tmp_path))

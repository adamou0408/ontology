"""T-027：T-026 驗收問題修正（T26V-1～3）。只用 SQLite／記憶體 fixture 與 monkeypatch，不碰 PG。"""
import time

import pytest

from semantic_mcp import Store
from semantic_mcp import sources as sources_mod
from semantic_mcp.server import redact_pii
from semantic_mcp.sources import Readable, SensitiveField, clear_privilege_guards, unreadable_columns
from test_store import write
from test_t022 import META, _prod
from semantic_mcp.deploy import check_sensitive_reads


@pytest.fixture(autouse=True)
def _guards():
    clear_privilege_guards()
    yield
    clear_privilege_guards()


# ====================================================================== T26V-1：整串卡號不限 2～6 開頭

@pytest.mark.parametrize("text,kept", [
    ("20261201 9792030000000000", "20261201"),           # Troy 9792，前接日期
    ("訂單 2026 9792030000000000", "2026"),
    ("20261201 123456789012347", "20261201"),            # UATP 1 開頭 15 位
    ("9792030000000000 123", "123"),                     # 後接 CVV
    ("123 9792030000000000 12/28", "12/28"),
])
def test_whole_run_any_prefix_masked(text, kept):
    out = redact_pii(text)
    assert "［卡號］" in out and "9792030000000000" not in out and "123456789012347" not in out, out
    assert kept in out, out


@pytest.mark.parametrize("text", [
    "9792 0300 0000 0000 123",                           # 分群子段仍要 2～6 開頭（D-078），維持原行為
    "1 2 3 4 5 6 7 8 9 10 11 12 13",
    "20261201 9792030000000001",                         # 不過 Luhn
    "20261201 9792030000001",                            # 13 位非 4 開頭
])
def test_grouped_subsegment_rule_unchanged(text):
    assert redact_pii(text) == text


# ====================================================================== T26V-2：compute 角色檢查

def _fake(monkeypatch, readable, missing):
    def fake(url, cols):
        return Readable([(t, c) for t, c in cols if c in readable.get(url, set())],
                        [(t, c) for t, c in cols if c in missing])
    monkeypatch.setattr(sources_mod, "readable_columns", fake)


def test_unreadable_columns_dropped_deprecated_warns(monkeypatch, capsys):
    _fake(monkeypatch, {"u": {"price"}}, {"old_cost", "gone"})
    fields = [SensitiveField("hdr", "price", "s.price"), SensitiveField("hdr", "old_cost", "s.old", True),
              SensitiveField("hdr", "gone", "s.gone"), SensitiveField("hdr", "cost", "s.cost", True)]
    miss = unreadable_columns("u", fields)
    # 停用且找不到→只警告；非停用找不到、停用但讀不到（欄位還在）→照樣列出
    assert miss == ["hdr.gone（s.gone）", "hdr.cost（s.cost）"]
    assert "hdr.old_cost" in capsys.readouterr().err


def test_compute_check_explicit_deprecated_column_still_listed_when_unreadable(monkeypatch):
    _fake(monkeypatch, {"u": set()}, set())
    assert unreadable_columns("u", [SensitiveField("hdr", "old_cost", "s.old", True)]) == ["hdr.old_cost（s.old）"]


def _star_metric(tools, status="deprecated"):
    extra = {"status": "deprecated", "replaced_by": "hdr_region"} if status == "deprecated" else {"status": status}
    write(tools.store.root, "s/fields/hdr_old.yaml", {
        "name": "舊成本", "table": "hdr", "column": "old_cost", "meaning": "m", "sensitivity": "confidential", **extra})
    write(tools.store.root, "s/metrics/hdr_rows.yaml", {
        "name": "單頭列", "source": "db", "uses": ["hdr"], "aggregate": "count", "sql": "SELECT h.* FROM hdr h",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "region"}], **META})
    tools.store = Store(tools.store.root)
    assert tools.store.errors() == [], tools.store.errors()


def test_startup_compute_dropped_deprecated_ok(tmp_path, monkeypatch, capsys):
    tools = _prod(tmp_path, monkeypatch)
    _star_metric(tools)
    _fake(monkeypatch, {"sqlite:///compute": {"price"}}, {"old_cost"})
    assert check_sensitive_reads(tools) == []
    assert "hdr.old_cost" in capsys.readouterr().err


def test_startup_compute_approved_missing_still_blocks(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    _star_metric(tools, status="approved")
    _fake(monkeypatch, {"sqlite:///compute": {"price"}}, {"old_cost"})
    bad = check_sensitive_reads(tools)
    assert any("compute 角色" in b and "hdr.old_cost" in b for b in bad), bad   # 受限角色那條也擋（找不到）


# ====================================================================== T26V-3：redact_pii 線性時間

@pytest.mark.parametrize("s", [
    "9" * 500000,                                        # 沒有 @
    "a" * 250000 + "@" + "b" * 250000,                   # 只有一個 @、網域沒有點
    "a" * 250000 + "@" + "b" * 249990 + ".com",          # 一個 @、local part 很長
    "x." * 250000,
])
def test_redact_pii_long_string_fast(s):
    t0 = time.perf_counter()
    redact_pii(s)
    assert time.perf_counter() - t0 < 2, len(s)


@pytest.mark.parametrize("text,want", [
    ("聯絡 a.b+c@example.com 謝謝", "聯絡 ［Email］ 謝謝"),
    ("Ａ．Ｂ＠ｅｘａｍｐｌｅ．ｃｏｍ", "［Email］"),        # 全形（NFKC 後才有 @）
    ("王小明abc@x.com.tw", "王小明［Email］"),
    ("沒有信箱 user at example.com", "沒有信箱 user at example.com"),
])
def test_email_still_masked(text, want):
    assert redact_pii(text) == want


def test_email_overlong_local_part_still_hides_address():
    """local part 超過 64 字元（不合規）：至少遮掉 @ 前 64 字元與網域，信箱不會整個留著。"""
    out = redact_pii("z" * 100 + "@example.com")
    assert out == "z" * 36 + "［Email］"

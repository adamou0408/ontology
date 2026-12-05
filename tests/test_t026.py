"""T-026：T-025 驗收問題修正。

T25V-1：卡號前後接了其他數字（CVV、延伸碼、年份）時仍要遮；T-025 修好的單號／日期區間不得再被遮。
T25V-2：停用（deprecated）的機密欄位，資料庫裡讀得到才擋；欄位不存在只警告，不讓 Source 啟動失敗或 fail closed。
只用 SQLite／記憶體 fixture 與 monkeypatch，不碰 PG。
"""
import pytest

from semantic_mcp import Store
from semantic_mcp import sources as sources_mod
from semantic_mcp.deploy import check_sensitive_reads, sensitive_fields
from semantic_mcp.server import redact_pii
from semantic_mcp.sources import (Readable, SensitiveField, clear_privilege_guards, ensure_privileges,
                                  register_privilege_guard, sensitive_problems)
from test_store import write
from test_t022 import _prod, _store


@pytest.fixture(autouse=True)
def _guards():
    clear_privilege_guards()
    yield
    clear_privilege_guards()


# ====================================================================== T25V-1：卡號接其他數字

@pytest.mark.parametrize("text,kept", [
    ("卡號 4111 1111 1111 1111 123", "123"),               # 後面接 CVV
    ("卡 4111-1111-1111-1111-99", "-99"),                  # 延伸碼
    ("訂單 2026 4111 1111 1111 1111", "2026"),             # 前面接年份
    ("MC 5500 0000 0000 0004 1", "1"),
    ("AmEx 3782 822463 10005 1234", "1234"),               # 4-6-5 分群
    ("卡號 4111 1111 1111 1111 到期 12/28 CVV 123", "CVV 123"),
])
def test_card_with_adjacent_digits_masked(text, kept):
    out = redact_pii(text)
    assert "［卡號］" in out and "4111 1111" not in out and "4111-1111" not in out, out
    assert kept in out                                     # 只遮卡號那一段，相鄰數字留著


@pytest.mark.parametrize("text", [
    "PO20261201 進貨", "SO20261130", "期間 20261101-20261130", "期間 20261101~20261130",
    "期間 20261101-20261130 123",                         # 日期區間後面接數字：子段裡的日期區間也不算
    "單號 2026110100001", "1 2 3 4 5 6 7 8 9 10 11 12 13", "100 200 300 400 500 600 700",
    "2026 1101 2026 1130 9999", "12345678901234567890123", "統編 12345678", "金額 1,234,567,890"])
def test_no_false_positive_kept(text):
    assert redact_pii(text) == text


@pytest.mark.parametrize("text", ["卡 4111 1111 1111 1111", "卡4111111111111111", "13位Visa 4222222222222"])
def test_whole_card_still_masked(text):
    assert redact_pii(text).endswith("［卡號］")


# ====================================================================== T25V-2：停用欄位、資料庫欄已刪除

def _with_old(tmp_path, status="deprecated", column="old_cost"):
    r = _store(tmp_path)
    extra = {"status": "deprecated", "replaced_by": "hdr_region"} if status == "deprecated" else {}
    write(r, "s/fields/hdr_old.yaml", {"name": "舊成本", "table": "hdr", "column": column, "meaning": "m",
                                       "sensitivity": "confidential", **({"status": "approved"} | extra)})
    return r


def _fake(monkeypatch, readable=(), missing=("old_cost",)):
    def fake(url, cols):
        return Readable([(t, c) for t, c in cols if c in readable], [(t, c) for t, c in cols if c in missing])
    monkeypatch.setattr(sources_mod, "readable_columns", fake)


def test_sensitive_fields_marks_deprecated(tmp_path):
    fields = {f[2]: f for f in sensitive_fields(Store(_with_old(tmp_path)), "s.db")}
    assert isinstance(fields["s.hdr_old"], SensitiveField)
    assert fields["s.hdr_old"].deprecated and not fields["s.ln_price"].deprecated
    t, c, ff = fields["s.hdr_old"]                         # 仍是 3 元 tuple
    assert (t, c, ff) == ("hdr", "old_cost", "s.hdr_old")


def test_deprecated_missing_only_warns(tmp_path, monkeypatch, capsys):
    fields = sensitive_fields(Store(_with_old(tmp_path)), "s.db")
    _fake(monkeypatch)
    assert sensitive_problems("postgresql://x/y", fields) == []
    assert "hdr.old_cost" in capsys.readouterr().err


def test_deprecated_readable_still_blocks(tmp_path, monkeypatch):
    fields = sensitive_fields(Store(_with_old(tmp_path)), "s.db")
    _fake(monkeypatch, readable=("old_cost",), missing=())
    out = sensitive_problems("postgresql://x/y", fields)
    assert len(out) == 1 and "hdr.old_cost" in out[0] and "找不到" not in out[0]


def test_approved_missing_still_blocks(tmp_path, monkeypatch):
    """非停用欄位的行為不變：找不到仍算無法確認，擋下。"""
    fields = sensitive_fields(Store(_with_old(tmp_path, status="approved")), "s.db")
    _fake(monkeypatch)
    out = sensitive_problems("postgresql://x/y", fields)
    assert len(out) == 1 and "hdr.old_cost" in out[0] and "找不到" in out[0]


def test_startup_check_passes_with_dropped_deprecated(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    write(tools.store.root, "s/fields/hdr_old.yaml", {
        "name": "舊成本", "table": "hdr", "column": "old_cost", "meaning": "m", "sensitivity": "confidential",
        "status": "deprecated", "replaced_by": "hdr_region"})
    tools.store = Store(tools.store.root)

    def fake(url, cols):   # 受限角色：讀不到 price、old_cost 已刪；compute 角色：讀得到 price
        ok = [(t, c) for t, c in cols if url == "sqlite:///compute" and c == "price"]
        return Readable(ok, [(t, c) for t, c in cols if c == "old_cost"])
    monkeypatch.setattr(sources_mod, "readable_columns", fake)
    assert check_sensitive_reads(tools) == []


def test_guard_not_fail_closed_for_dropped_deprecated(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    url = "postgresql://x/guard"
    register_privilege_guard(url, lambda: [SensitiveField("hdr", "old_cost", "s.hdr_old", True)], "Source s.db")
    _fake(monkeypatch)
    ensure_privileges(url)                                 # 不丟 SensitiveReadable
    register_privilege_guard(url, lambda: [SensitiveField("hdr", "old_cost", "s.hdr_old", False)], "Source s.db")
    with pytest.raises(sources_mod.SensitiveReadable):
        ensure_privileges(url)


def test_contiguous_card_followed_by_cvv_is_masked():
    """lead 合併時補：不分群的整串卡號後面接空白與 CVV 也要遮（T25V-1 的另一種寫法）。"""
    from semantic_mcp.server import redact_pii
    out = redact_pii("卡 4111111111111111 123")
    assert "4111111111111111" not in out and "［卡號］" in out
    assert redact_pii("PO20261101-20261130") == "PO20261101-20261130"

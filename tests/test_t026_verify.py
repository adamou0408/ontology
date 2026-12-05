"""T-026 獨立驗收（verifier）：T25V-1（卡號接相鄰數字仍遮）、T25V-2（停用機密欄位已刪除只警告）。

只用 SQLite／記憶體 fixture 與 monkeypatch，不碰 PG。確認的問題以 xfail(strict=True) 標記，reason 寫 T26V-n。
"""
import re
import time

import pytest

from semantic_mcp import Store
from semantic_mcp import server as server_mod
from semantic_mcp import sources as sources_mod
from semantic_mcp.deploy import check_sensitive_reads, metric_sensitive_fields, register_guards, sensitive_fields
from semantic_mcp.server import redact_pii
from semantic_mcp.sources import Readable, SensitiveReadable, clear_privilege_guards, ensure_privileges
from test_store import write
from test_t022 import META, _prod


@pytest.fixture(autouse=True)
def _guards():
    clear_privilege_guards()
    yield
    clear_privilege_guards()


# ====================================================================== T25V-1：各種寫法的卡號接相鄰數字

CARD_CASES = [
    # (原文, 遮完後必須留下的相鄰內容)
    ("4111 1111 1111 1111 123", "123"),
    ("4111-1111-1111-1111-123", "-123"),
    ("4111–1111–1111–1111 123", "123"),                 # U+2013
    ("4111—1111—1111—1111—123", "—123"),                # U+2014
    ("4111‐1111‐1111‐1111 123", "123"),                 # U+2010
    ("4111‒1111‒1111‒1111 123", "123"),                 # U+2012
    ("４１１１　１１１１　１１１１　１１１１　１２３", "123"),   # 全形
    ("4111 1111 1111 1111 12/28", "12/28"),             # 到期
    ("4111 1111 1111 1111 1228", "1228"),
    ("4111 1111 1111 1111 2028", "2028"),
    ("4111 1111 1111 1111 12 28 123", "12 28 123"),
    ("12/28 4111 1111 1111 1111", "12/28"),
    ("123 4111 1111 1111 1111", "123"),
    ("2026 4111 1111 1111 1111", "2026"),
    ("4111111111111111 123", "123"),                    # 整串＋CVV
    ("123 4111111111111111", "123"),
    ("4111111111111111-123", "-123"),
    ("3782 822463 10005 1234", "1234"),                 # AmEx 4-6-5
    ("1234 3782 822463 10005", "1234"),
    ("378282246310005 1234", "1234"),
    ("3056 930902 5904 123", "123"),                    # Diners 4-6-4
    ("6011 1111 1111 1117 123", "123"),
    ("3530 1113 3330 0000 123", "123"),                 # JCB
    ("4222 2222 22222 123", "123"),                     # 13 位 Visa
    ("4222222222222 123", "123"),
    ("6799990100000000019 123", "123"),                 # 19 位
    ("4000 0000 0000 0000 006 12", "12"),               # 19 位 4-4-4-4-3
    ("訂單 20261201 4111 1111 1111 1111", "20261201"),
]


@pytest.mark.parametrize("text,kept", CARD_CASES)
def test_card_adjacent_all_writings_masked(text, kept):
    out = redact_pii(text)
    digits = re.sub(r"\D", "", out)
    assert "［卡號］" in out, out
    assert "41111111" not in digits and "378282246" not in digits and "60111111" not in digits, out
    assert kept in out, out


@pytest.mark.parametrize("text", [
    "4111 1111 1111 1111 5500 0000 0000 0004",           # 兩張卡相鄰：都遮
    "4111111111111111 4111111111111111",
])
def test_two_adjacent_cards_both_masked(text):
    out = redact_pii(text)
    assert "4111" not in out and "5500" not in out and "［卡號］" in out, out


NOT_CARD = [
    "PO20261201 進貨", "SO20261130", "期間 20261101-20261130", "期間 20261101~20261130",
    "20261101-20261130 123", "123 20261101-20261130", "20261101—20261130", "2026-11-01-2026-11-30",
    "2026-12-01 2026-12-31 1234", "20261201 20261231 123",
    "單號 2026110100001 數量 12", "2026110100001 2026110100002", "2026 1101 00001 123",
    "1,234,567", "金額 1,234,567,890,123,456", "金額 1 234 567 890 123 456",
    "12345678901234567890123", "ID 4111111111111111111111",
    "3000 4000 5000 6000 7000", "2345 6789 0123 4567 8901 2345",
    "100 200 300 400 500 600 700", "1 2 3 4 5 6 7 8 9 10 11 12 13",
    "訂單 4000 1234 5678 9012 3456 7890", "2026-1101-2026-1130-1234", "統編 12345678",
]


@pytest.mark.parametrize("text", NOT_CARD)
def test_non_card_numbers_untouched(text):
    assert redact_pii(text) == text


@pytest.mark.xfail(strict=True, reason="T26V-1：T-025 會遮、T-026 不遮：1／7／8／9 開頭（UATP、Troy 9792 等）"
                                       "過 Luhn 的整串號碼前面接了另一群數字")
@pytest.mark.parametrize("text", ["20261201 9792030000000000", "訂單 2026 9792030000000000",
                                  "20261201 123456789012347"])
def test_card_other_issuer_prefixed_still_masked(text):
    assert _old_card_sub(text) != text                     # T-025 會遮
    assert "［卡號］" in redact_pii(text)


def _old_card_sub(text: str) -> str:
    """T-025（91e4337）的卡號規則，用來比對退步。"""
    old = re.compile(rf"(?<!\d)\d(?:{server_mod._SEP}?\d){{12,18}}(?!\d)")

    def card(m):
        raw = m.group(0)
        num = re.sub(r"\D", "", raw)
        if server_mod._DATE_RANGE.fullmatch(raw) or not server_mod._luhn(num) or (len(num) == 13 and num[0] != "4"):
            return raw
        return "［卡號］"
    return old.sub(card, text)


def test_standalone_ids_no_new_false_positive_vs_t025():
    """2～6 開頭的 16 位編號（單獨或前接日期）、3 位分群：遮不遮與 T-025 完全相同。"""
    import random
    rnd = random.Random(26)
    samples = []
    for _ in range(3000):
        samples.append(rnd.choice("23456") + "".join(rnd.choice("0123456789") for _ in range(15)))
        samples.append("20261201 " + rnd.choice("23456") + "".join(rnd.choice("0123456789") for _ in range(15)))
        samples.append(" ".join("".join(rnd.choice("0123456789") for _ in range(3)) for _ in range(5)))
    for s in samples:
        assert (server_mod._CARD.sub(server_mod._card, s) != s) == (_old_card_sub(s) != s), s


def test_t025_masked_cards_still_masked():
    """T-025 會遮的單獨卡號，T-026 仍遮。"""
    for t in ["4111 1111 1111 1111", "4111-1111-1111-1111", "4111111111111111", "3782 822463 10005",
              "5500 0000 0000 0004", "4222222222222", "6011‑1111‑1111‑1117"]:
        assert _old_card_sub(t) != t and redact_pii(t) == "［卡號］", t


def test_long_digit_runs_linear_time():
    """子段搜尋在很長的分群數字上不會爆時間。"""
    for s in [" ".join(["4111"] * 200000), "4111 1111 1111 1111 123 " * 20000, "1 " * 200000]:
        t0 = time.perf_counter()
        redact_pii(s)
        assert time.perf_counter() - t0 < 5, len(s)


@pytest.mark.xfail(strict=True, reason="T26V-3：Email 樣式在沒有 @ 的長英數串上是平方時間（既有，非 T-026 退步）")
def test_long_alnum_without_at_is_fast():
    s = "9" * 60000
    t0 = time.perf_counter()
    redact_pii(s)
    assert time.perf_counter() - t0 < 0.5


# ====================================================================== T25V-2：停用欄位、資料庫欄已刪除

def _add_old(tools, status="deprecated"):
    extra = {"status": "deprecated", "replaced_by": "hdr_region"} if status == "deprecated" else {"status": status}
    write(tools.store.root, "s/fields/hdr_old.yaml", {
        "name": "舊成本", "table": "hdr", "column": "old_cost", "meaning": "m", "sensitivity": "confidential",
        **extra})
    tools.store = Store(tools.store.root)


def _fake(monkeypatch, state):
    """state：{"readable": {url: {欄}}, "missing": {欄}}；可在測試中途改內容模擬資料庫變動。"""
    def fake(url, cols):
        ok = [(t, c) for t, c in cols if c in state["readable"].get(url, set())]
        return Readable(ok, [(t, c) for t, c in cols if c in state["missing"]])
    monkeypatch.setattr(sources_mod, "readable_columns", fake)


def test_startup_readable_deprecated_still_blocks(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    _add_old(tools)
    _fake(monkeypatch, {"readable": {"sqlite:///restricted": {"old_cost"}, "sqlite:///compute": {"price"}},
                        "missing": set()})
    bad = check_sensitive_reads(tools)
    assert len(bad) == 1 and "hdr.old_cost" in bad[0] and "找不到" not in bad[0]


def test_startup_approved_missing_still_blocks(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    _add_old(tools, status="approved")
    _fake(monkeypatch, {"readable": {"sqlite:///compute": {"price"}}, "missing": {"old_cost"}})
    bad = check_sensitive_reads(tools)
    assert len(bad) == 1 and "hdr.old_cost" in bad[0] and "找不到" in bad[0]


def test_startup_dropped_deprecated_warns(tmp_path, monkeypatch, capsys):
    tools = _prod(tmp_path, monkeypatch)
    _add_old(tools)
    _fake(monkeypatch, {"readable": {"sqlite:///compute": {"price"}}, "missing": {"old_cost"}})
    assert check_sensitive_reads(tools) == []
    assert "hdr.old_cost" in capsys.readouterr().err


def test_draft_field_still_excluded(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    _add_old(tools, status="draft")
    assert "s.hdr_old" not in {f[2] for f in sensitive_fields(tools.store, "s.db")}


def test_periodic_recheck_via_register_guards(tmp_path, monkeypatch):
    """register_guards 的週期重查：欄位已刪→不擋；之後欄位又出現且讀得到→擋；REVOKE 後恢復。
    同一 guard 上非停用欄位找不到→擋。"""
    tools = _prod(tmp_path, monkeypatch)
    _add_old(tools)
    monkeypatch.setenv("SEMANTIC_PRIV_RECHECK_MIN", "1")
    now = [1000.0]
    monkeypatch.setattr(sources_mod.time, "monotonic", lambda: now[0])
    state = {"readable": {}, "missing": {"old_cost"}}
    _fake(monkeypatch, state)
    register_guards(tools)
    url = "sqlite:///restricted"
    ensure_privileges(url)                                  # 連線建立：已刪除的停用欄位只警告
    state["missing"] = set()
    state["readable"] = {url: {"old_cost"}}
    ensure_privileges(url)                                  # 還沒到重查時間
    now[0] += 61
    with pytest.raises(SensitiveReadable):
        ensure_privileges(url)                              # 重查：讀得到→擋
    state["readable"] = {}
    ensure_privileges(url)                                  # bad 狀態每次重查，REVOKE 後恢復
    _add_old(tools, status="approved")                      # 改成非停用、欄位又不見
    state["missing"] = {"old_cost"}
    now[0] += 61
    with pytest.raises(SensitiveReadable):
        ensure_privileges(url)


@pytest.mark.xfail(strict=True, reason="T26V-2：compute 角色檢查沒套用 T25V-2，指標用 h.* 讀整張表時，"
                                       "已刪除的停用機密欄位讓啟動失敗")
def test_compute_check_star_metric_with_dropped_deprecated(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)                    # 有 compute_url_env
    _add_old(tools)
    write(tools.store.root, "s/metrics/hdr_rows.yaml", {
        "name": "單頭列", "source": "db", "uses": ["hdr"], "aggregate": "count",
        "sql": "SELECT h.* FROM hdr h",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "region"}], **META})
    tools.store = Store(tools.store.root)
    assert tools.store.errors() == [], tools.store.errors()
    need = {f[2] for f in metric_sensitive_fields(tools.store, "s", "s.db")}
    assert "s.hdr_old" in need                              # 前提：h.* 讓停用欄位也算「指標用到」
    # 受限角色讀不到 price、old_cost 已從資料庫刪除；compute 角色讀得到 price
    _fake(monkeypatch, {"readable": {"sqlite:///compute": {"price"}}, "missing": {"old_cost"}})
    assert check_sensitive_reads(tools) == []

"""T-027 獨立驗收（verifier）：T26V-1～3 的修正，加上其他個資樣式有沒有退步。
只用 SQLite／記憶體 fixture 與 monkeypatch，不碰 PG。"""
import random
import time

import pytest

from semantic_mcp import Store
from semantic_mcp import server as server_mod
from semantic_mcp import sources as sources_mod
from semantic_mcp.deploy import check_sensitive_reads
from semantic_mcp.server import redact_pii
from semantic_mcp.sources import (Readable, SensitiveField, clear_privilege_guards, sensitive_problems,
                                  unreadable_columns)
from test_store import write
from test_t022 import META, _prod

CARD = "［卡號］"


@pytest.fixture(autouse=True)
def _guards():
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _luhn_fix(d: str) -> str:
    for x in "0123456789":
        if server_mod._luhn(d[:-1] + x):
            return d[:-1] + x
    raise AssertionError(d)


# ====================================================================== T26V-1：整串卡號不限開頭

@pytest.mark.parametrize("text,card,kept", [
    ("20261201 9792030000000000", "9792030000000000", ["20261201"]),          # Troy
    ("20261201-9792030000000000", "9792030000000000", ["20261201"]),
    ("2026—9792030000000000—123", "9792030000000000", ["2026", "123"]),        # U+2014
    ("１２３ ９７９２０３００００００００００ １２/２８", "9792030000000000", ["123", "12/28"]),  # 全形
    ("付款 20261201 123456789012347 謝謝", "123456789012347", ["20261201"]),   # UATP 1 開頭 15 位
    ("12 34 8000000000000003 56", "8000000000000003", ["12", "34", "56"]),     # 8 開頭
    ("7000000000000000003 123", "7000000000000000003", ["123"]),             # 19 位、7 開頭
    ("9792030000000000 12/28 9792030000000000", "9792030000000000", []),     # 兩張（中間一起遮，涵蓋範圍設計）
])
def test_whole_run_other_prefix_masked_neighbors_kept(text, card, kept):
    assert server_mod._luhn(card)
    out = redact_pii(text)
    assert CARD in out and card not in out, out
    for k in kept:
        assert k in out, out


@pytest.mark.parametrize("text", [
    "訂單 20261101-20261130",                 # 日期區間
    "20261101-20261130 20261201",
    "PO-2026120100001 1",                    # 13 位單號（非 4 開頭）
    "SO 1151201000013-01",                   # 民國日期 13 位單號＋項次
    "金額 1,234,567,890,123 元",
    "1234567890123456 7",                    # 不過 Luhn 的 16 位
    "20261201 9792030000000001",             # 不過 Luhn
    "9792 0300 0000 0000 12",                # 9 開頭分群子段：維持 D-078（只認 2～6）
    "100 200 300 400 500 600 700",
    "20261201 12345678901234567890",         # 20 位
])
def test_no_new_false_positive(text):
    assert redact_pii(text) == text


def test_contiguous_group_consistent_with_standalone():
    """單一數字群 13～19 位：接了其他數字群時遮不遮，與它單獨出現時一致；其他數字群原樣保留。"""
    rnd = random.Random(27)
    for _ in range(3000):
        n = rnd.randint(13, 19)
        g = "".join(rnd.choice("0123456789") for _ in range(n))
        if rnd.random() < 0.5:
            g = _luhn_fix(g)
        nb = [str(rnd.randint(10, 99)), str(rnd.randint(1000, 9999))[:rnd.choice([2, 3])]]
        text = f"單號 {nb[0]} {g} {nb[1]} 結束"
        if server_mod._is_card(f"{nb[0]} {g} {nb[1]}"):
            continue                       # 整段本身就過卡號檢查（T-025 規則），整段遮
        alone = redact_pii(g) != g
        out = redact_pii(text)
        if alone:
            assert g not in out and out.count(CARD) == 1, (text, out)
            assert f" {nb[0]} " in out and f" {nb[1]} " in out, (text, out)
        elif server_mod._luhn(g):          # 13 位非 4 開頭等：單獨不遮，接了數字也不該遮這一群
            assert g in out, (text, out)


@pytest.mark.parametrize("text", [
    "4111 1111 1111 1111", "4111-1111-1111-1111 123", "20261201 4111111111111111", "3782 822463 10005",
    "5555555555554444 12/28", "6011 1111 1111 1117", "4222222222222",
])
def test_t025_t026_cards_still_masked(text):
    assert CARD in redact_pii(text)


# ====================================================================== 其他個資樣式沒有退步

@pytest.mark.parametrize("text,want", [
    ("A123456789", "［身分證］"), ("ａ１２３４５６７８９", "［身分證］"), ("AC12345678", "［身分證］"),
    ("0912-345-678", "［電話］"), ("+886 912 345 678", "［電話］"), ("(02)2345-6789", "［電話］"),
    ("０９１２３４５６７８", "［電話］"),
    ("A123456789 0912345678 a@b.com 4111111111111111", "［身分證］ ［電話］ ［Email］ ［卡號］"),
    ("XA123456789", "XA123456789"), ("A1234567890", "A1234567890"),
])
def test_other_patterns_unchanged(text, want):
    assert redact_pii(text) == want


# ====================================================================== T26V-2：compute 角色檢查

def _fake(monkeypatch, readable, missing):
    def fake(url, cols):
        return Readable([(t, c) for t, c in cols if c.lower() in readable.get(url, set())],
                        [(t, c) for t, c in cols if c.lower() in missing])
    monkeypatch.setattr(sources_mod, "readable_columns", fake)


def _star(tools, status="deprecated"):
    extra = {"status": "deprecated", "replaced_by": "hdr_region"} if status == "deprecated" else {"status": status}
    write(tools.store.root, "s/fields/hdr_old.yaml", {
        "name": "舊成本", "table": "hdr", "column": "old_cost", "meaning": "m", "sensitivity": "confidential", **extra})
    write(tools.store.root, "s/metrics/hdr_rows.yaml", {
        "name": "單頭列", "source": "db", "uses": ["hdr"], "aggregate": "count", "sql": "SELECT h.* FROM hdr h",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "region"}], **META})
    tools.store = Store(tools.store.root)
    assert tools.store.errors() == [], tools.store.errors()


def test_e2e_deprecated_dropped_warns_only(tmp_path, monkeypatch, capsys):
    tools = _prod(tmp_path, monkeypatch)
    _star(tools)
    _fake(monkeypatch, {"sqlite:///compute": {"price"}}, {"old_cost"})
    assert check_sensitive_reads(tools) == []
    err = capsys.readouterr().err
    assert "hdr.old_cost" in err and "compute" in err


def test_e2e_deprecated_existing_unreadable_blocks(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    _star(tools)
    _fake(monkeypatch, {"sqlite:///compute": {"price"}}, set())       # 欄位還在、compute 讀不到
    bad = check_sensitive_reads(tools)
    assert any("compute 角色" in b and "hdr.old_cost" in b for b in bad), bad


def test_e2e_deprecated_existing_readable_ok(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    _star(tools)
    _fake(monkeypatch, {"sqlite:///compute": {"price", "old_cost"}}, set())
    assert check_sensitive_reads(tools) == []


def test_e2e_non_deprecated_dropped_blocks(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    _star(tools, status="approved")
    _fake(monkeypatch, {"sqlite:///compute": {"price"}}, {"old_cost"})
    bad = check_sensitive_reads(tools)
    assert any("compute 角色" in b and "hdr.old_cost" in b for b in bad), bad


def test_unreadable_same_column_deprecated_and_active_still_listed(monkeypatch, capsys):
    """同一實體欄同時有停用與現行兩個語意欄位、欄位不見：現行那個照樣擋。"""
    _fake(monkeypatch, {}, {"old_cost"})
    fields = [SensitiveField("hdr", "old_cost", "s.old", True), SensitiveField("hdr", "old_cost", "s.cost2")]
    assert unreadable_columns("u", fields) == ["hdr.old_cost（s.cost2）"]
    assert "s.old" in capsys.readouterr().err


def test_unreadable_case_insensitive_and_schema(monkeypatch):
    def fake(url, cols):
        return Readable([], [("PUB.HDR", "OLD_COST")])
    monkeypatch.setattr(sources_mod, "readable_columns", fake)
    assert unreadable_columns("u", [SensitiveField("pub.hdr", "old_cost", "s.old", True)]) == []
    assert unreadable_columns("u", [SensitiveField("pub.hdr", "old_cost", "s.old")]) == ["pub.hdr.old_cost（s.old）"]


def test_unreadable_plain_list_and_none(monkeypatch):
    monkeypatch.setattr(sources_mod, "readable_columns", lambda url, cols: [])
    assert unreadable_columns("u", [SensitiveField("hdr", "c", "s.c", True)]) == ["hdr.c（s.c）"]
    monkeypatch.setattr(sources_mod, "readable_columns", lambda url, cols: None)
    assert unreadable_columns("u", [SensitiveField("hdr", "c", "s.c", True)]) is None


def test_sensitive_problems_unchanged(monkeypatch):
    _fake(monkeypatch, {"u": {"price"}}, {"old_cost", "gone"})
    fields = [SensitiveField("hdr", "price", "s.p"), SensitiveField("hdr", "old_cost", "s.old", True),
              SensitiveField("hdr", "gone", "s.gone")]
    out = sensitive_problems("u", fields)
    assert out[0] == "hdr.price（s.p）" and len(out) == 2 and "s.gone" in out[1]


# ====================================================================== T26V-3：線性時間與 Email 仍遮

N = 500_000


@pytest.mark.parametrize("name,s", [
    ("no_at_alnum", "a" * N),
    ("no_at_dots", "a." * (N // 2)),
    ("many_at", "@" * N),
    ("a_at", "a@" * (N // 2)),
    ("a_at_b_dot", "a@b." * (N // 4)),
    ("local64_then_long_run", ("a" * 64 + "@" + "b" * 2000) * (N // 2065)),
    ("at_long_run", "x@" + "b" * N),
    ("at_long_dash", "x@" + "-" * N),
    ("long_dotted_domain", "a@" + "b." * (N // 2)),
    ("dots_then_at", "." * N + "@"),
    ("local63_at_rep", ("b" * 63 + "@") * (N // 64)),
    ("digits_at", ("1" * 20 + "@") * (N // 21)),
    ("chinese_fullwidth", "中文ａ＠ｂ．" * (N // 6)),
    ("fullwidth_at", "＠" * N),
    ("small_at", "﹫ｘ" * (N // 2)),
])
def test_redact_linear_adversarial(name, s):
    t0 = time.perf_counter()
    redact_pii(s)
    assert time.perf_counter() - t0 < 2, name


@pytest.mark.parametrize("text,want", [
    ("a.b+tag@mail.sub.example.com.tw", "［Email］"),
    ("JOHN_DOE%x@EXAMPLE.CO.JP", "［Email］"),
    ("Ｊｏｈｎ．Ｄｏｅ＋ｔａｇ＠ｍａｉｌ．ｅｘａｍｐｌｅ．ｃｏｍ", "［Email］"),
    ("x﹫sub.example.com", "［Email］"),                     # U+FE6B，NFKC → @
    ("a@b.com,c@d.org;e@f.net", "［Email］,［Email］;［Email］"),
    ("請寄 user@example.com。", "請寄 ［Email］。"),
    ("王小明abc@x.com.tw", "王小明［Email］"),
    ("a" * 64 + "@x.com", "［Email］"),                       # 剛好 64 字元整個遮
    ("u@localhost", "u@localhost"),
    ("沒有信箱 user at example.com", "沒有信箱 user at example.com"),
])
def test_email_masked(text, want):
    assert redact_pii(text) == want


def test_email_inside_huge_text_masked_and_fast():
    s = "x" * 300_000 + " a.b+c@sub.example.com " + "中" * 300_000
    t0 = time.perf_counter()
    out = redact_pii(s)
    assert time.perf_counter() - t0 < 2
    assert "［Email］" in out and "a.b+c" not in out

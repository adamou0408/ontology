"""T-025：T-024 驗收問題修正（T24V-1～6）的補充測試。主要重現測試在 tests/test_t024_verify.py（已拿掉 xfail）。"""
from pathlib import Path

import pytest

from semantic_mcp import Store, evaluation
from semantic_mcp.compute import MASK, Computer
from semantic_mcp.deploy import sensitive_fields
from semantic_mcp.server import redact_pii
from semantic_mcp.sources import clear_privilege_guards
from semantic_mcp.store import norm_sql, sql_comments_ambiguous
from test_store import write
from test_t022 import OK
from test_t022_verify import _with_conf_dim
from test_t023 import NOV, _k_store


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def rows(r):
    assert "error" not in r, r
    return r["rows"]


# ---------------------------------------------------------------- T24V-1：order 時小組不依值排序

def test_order_big_groups_still_sorted_by_value_small_groups_last(tmp_path):
    c = Computer(_k_store(tmp_path, 3), "s", today="2026-12-01", restricted=True)
    for order in ("asc", "desc"):
        out = c.compute("amount", period="2026-10", group_by=["cat", "day"], order=order)
        got = rows(out)
        big = [r for r in got if r[-1] != MASK]
        small = [r for r in got if r[-1] == MASK]
        assert got == big + small                                             # 小組在最後
        vals = [r[-1] for r in big]
        assert vals == sorted(vals, reverse=order == "desc")                  # 一般組仍依值
        assert [tuple(r[:2]) for r in small] == sorted(tuple(r[:2]) for r in small)   # 小組只依維度


def test_order_unrestricted_unchanged(tmp_path):
    c = Computer(_k_store(tmp_path, 4), "s", today="2026-12-01", restricted=False)
    asc = rows(c.compute("amount", period=NOV, group_by=["cat"], order="asc"))
    desc = rows(c.compute("amount", period=NOV, group_by=["cat"], order="desc"))
    assert [r[0] for r in asc] == [r[0] for r in reversed(desc)]
    assert all(r[-1] != MASK for r in asc)


# ---------------------------------------------------------------- T24V-2：MySQL 註解歧義 fail closed

@pytest.mark.parametrize("sql", ["SELECT a FROM t WHERE ok = 'Y' --1", "SELECT a FROM /*! t */ x",
                                 "SELECT a FROM t # x", "SELECT a FROM t WHERE x = 'a\\'b'", "SELECT 1--"])
def test_mysql_ambiguous(sql):
    assert sql_comments_ambiguous(sql, "mysql")
    assert not sql_comments_ambiguous(sql.replace("--", "-- "), "postgresql")


def test_mysql_double_dash_without_space_cannot_satisfy_rule():
    # MySQL 的 --1 不是註解：ok = 'Y' --1 OR 1=1 實際是 ok = ('Y' - -1) OR 1=1；規則條件不能算有
    sql = "SELECT a FROM t WHERE ok = 'Y' --1 OR 1=1"
    assert norm_sql("ok = 'Y'", "mysql") not in norm_sql(sql, "mysql")
    assert norm_sql("ok = 'Y'", "mysql") in norm_sql("SELECT a FROM t WHERE ok = 'Y' -- note", "mysql")


# ---------------------------------------------------------------- T24V-3：同一實體欄的別名 Field

def test_alias_field_on_confidential_column_masked_for_unrestricted(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    s = _with_conf_dim(tmp_path)
    write(s.root, "s/fields/hdr_cost2.yaml", {"name": "成本（別名）", "table": "hdr", "column": "COST",
                                              "meaning": "m", **OK})
    s = Store(s.root)
    out = Computer(s, "s", today="2026-12-01", restricted=False).compute("line_count", group_by=["hdr_cost2"])
    assert {r[0] for r in rows(out)} == {MASK}
    # 一般欄位不受影響
    assert Computer(s, "s", today="2026-12-01", restricted=True).compute("line_count", group_by=["cat"]).get(
        "error") is None


# ---------------------------------------------------------------- T24V-4：個資樣式

@pytest.mark.parametrize("text", ["SO20261130 出貨", "期間 20261101~20261130", "批號 1234567890123",
                                  "1 2 3 4 5 6 7 8 9 10 11 12 13", "信箱 a.b@ex.com.tw，謝謝"])
def test_redact_pii_no_false_positive_more(text):
    out = redact_pii(text)
    if "@" in text:
        assert out.startswith("信箱 ［Email］") and out.endswith("謝謝")   # 命中時整段 NFKC（全形逗號變半形）
    else:
        assert out == text


@pytest.mark.parametrize("text", ["手機 0912‐345‐678", "手機 0912—345—678", "手機 0912–345–678",
                                  "卡 4111‐1111‐1111‐1111", "居留證 AC12345678"])
def test_redact_pii_unicode_dashes_and_old_arc(text):
    assert "［" in redact_pii(text)


# ---------------------------------------------------------------- T24V-5：停用的機密欄位仍檢查、草稿不檢查

def test_privilege_fields_exclude_only_drafts(tmp_path):
    from test_t022 import _store
    r = _store(tmp_path)
    write(r, "s/fields/ln_price.yaml", {"name": "單價", "table": "ln", "column": "price", "meaning": "m",
                                        "sensitivity": "confidential", "status": "deprecated",
                                        "replaced_by": "ln_cat"})
    write(r, "s/fields/ln_typo.yaml", {"name": "錯字", "table": "ln", "column": "pricee", "meaning": "m",
                                       "sensitivity": "confidential", "status": "draft"})
    assert [f for _, _, f in sensitive_fields(Store(r), "s.db")] == ["s.ln_price"]


# ---------------------------------------------------------------- T24V-6：export 不給隱藏內容

def test_export_with_semantics_skips_hidden(tmp_path, monkeypatch):
    from test_t024_verify import _approved_with_change
    r = _approved_with_change(tmp_path, monkeypatch)
    (r / ".feedback").mkdir(exist_ok=True)
    (r / ".feedback" / "q.jsonl").write_text('{"question": "我的身分證 A123456789"}\n', encoding="utf-8")
    (r / "s" / ".drafts").mkdir(exist_ok=True)
    (r / "x.lock").write_text("", encoding="utf-8")
    out = tmp_path / "exp"
    evaluation.export(Store(r), tmp_path / "eval/questions.yaml", out, with_semantics=True)
    sem = out / "semantics"
    assert (sem / "s" / "package.yaml").exists() and (sem / "s" / "metrics").is_dir()
    assert not [p for p in sem.rglob("*") if p.name.startswith(".") or p.name.endswith(".lock")]
    assert Path(sem).is_dir() and Store(sem).errors() == []

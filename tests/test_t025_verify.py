"""T-025 獨立驗收（verifier）：T24V-1～6 是否真的修好，以及修法帶來的新缺口（T25V-n）。

確認未修的問題以 xfail(strict=True) 標記，reason 寫 finding id。只用 SQLite／記憶體 fixture，不碰 PG。
"""
from pathlib import Path

import pytest

from semantic_mcp import Store, evaluation
from semantic_mcp import sources as sources_mod
from semantic_mcp.compute import MASK, Computer
from semantic_mcp.deploy import sensitive_fields
from semantic_mcp.server import redact_pii
from semantic_mcp.sources import Readable, clear_privilege_guards, sensitive_problems
from semantic_mcp.store import norm_sql, sql_comments_ambiguous
from test_store import write
from test_t022 import META, OK
from test_t022_verify import _with_conf_dim
from test_t023 import NOV, _k_store, _rule_store


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def rows(r):
    assert "error" not in r, r
    return r["rows"]


# ====================================================================== T24V-1：order 時小組不依值排序

@pytest.mark.parametrize("dims,k,period", [(["cat"], 4, NOV), (["cat", "day"], 3, "2026-10"),
                                           (["day", "cat"], 3, "2026-10")])
def test_small_groups_identical_order_for_asc_and_desc(tmp_path, dims, k, period):
    """小組的相對順序在 asc／desc 下完全相同（只依維度）＝順序與值無關。"""
    c = Computer(_k_store(tmp_path, k), "s", today="2026-12-01", restricted=True)
    small = {}
    for order in ("asc", "desc"):
        got = rows(c.compute("amount", period=period, group_by=dims, order=order))
        flags = [r[-1] == MASK for r in got]
        assert flags == sorted(flags)                                   # 小組全在最後
        small[order] = [tuple(r[:-1]) for r in got if r[-1] == MASK]
    assert small["asc"] == small["desc"]
    assert small["asc"] == sorted(small["asc"], key=lambda t: tuple("" if v is None else str(v) for v in t))


def test_order_sql_value_key_nulls_small_groups(tmp_path):
    c = Computer(_k_store(tmp_path, 4), "s", today="2026-12-01", restricted=True)
    out = c.compute("amount", period=NOV, group_by=["cat"], order="desc")
    import re
    assert "THEN NULL ELSE" in re.sub(r"\s+", " ", out["sql"].upper())


# ====================================================================== T24V-2：MySQL 註解歧義 fail closed

@pytest.mark.parametrize("sql", ["SELECT ch_qty AS value FROM /*! ch_dan */ x",
                                 "SELECT 1--1 AS z, ch_qty AS value FROM ch_dan",
                                 "SELECT ch_qty AS value FROM x # \n JOIN ch_dan c ON 1=1",
                                 "SELECT ch_qty AS value FROM x WHERE a = 'it\\'s' --\nUNION SELECT ch_qty FROM ch_dan"])
def test_mysql_hidden_table_binds_rule_more(tmp_path, sql):
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", "dialect": "mysql", "dev_url": "sqlite://", **OK})
    write(r, "s/metrics/ship_qty.yaml", {"name": "出貨量", "source": "a", "uses": ["ship"], "sql": sql, **META})
    s = Store(r)
    assert s.sql_binds_rule(sql, "mysql", "s.no_sample")
    assert any("ship_qty" in str(e) and "no_sample" in str(e) for e in s.errors())


def test_mysql_plain_sql_still_passes(tmp_path):
    """沒有歧義的一般 MySQL SQL（`-- ` 後有空白的註解）仍照常通過，不被誤判。"""
    sql = "SELECT ch_qty AS value FROM ch_dan WHERE ch_lx = 'N' -- 正常註解"
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", "dialect": "mysql", "dev_url": "sqlite://", **OK})
    write(r, "s/metrics/ship_qty.yaml", {"name": "出貨量", "source": "a", "uses": ["ship"], "sql": sql, **META})
    assert Store(r).errors() == []
    assert not sql_comments_ambiguous(sql, "mysql")


@pytest.mark.parametrize("sql", ["SELECT ch_qty AS value FROM /*! ch_dan */ x",
                                 "SELECT 1--1 AS z, ch_qty AS value FROM ch_dan"])
@pytest.mark.xfail(strict=True, reason="T25V-3：方言沒寫（Source.dialect 空白、實際是 MySQL）時，/*! */ 與 --x "
                                      "不算歧義，_sql_tables 仍看不到 ch_dan")
def test_unknown_dialect_mysql_constructs_fail_closed(tmp_path, sql):
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", "dev_url": "sqlite://", **OK})
    write(r, "s/metrics/ship_qty.yaml", {"name": "出貨量", "source": "a", "uses": ["ship"], "sql": sql, **META})
    s = Store(r)
    assert s.sql_binds_rule(sql, None, "s.no_sample")


@pytest.mark.xfail(strict=True, reason="T25V-3：方言不明時 `ok = 'Y' --1 OR 1=1` 被當成條件已寫（B1 只套用在 mysql）")
def test_unknown_dialect_double_dash_cannot_satisfy_rule():
    sql = "SELECT a FROM t WHERE ok = 'Y' --1 OR 1=1"
    assert norm_sql("ok = 'Y'", None) not in norm_sql(sql, None)


# ====================================================================== T24V-3：實體欄機密判斷

def _alias_store(tmp_path, field: dict, extra_table: dict | None = None) -> Store:
    tmp_path.mkdir(parents=True, exist_ok=True)
    s = _with_conf_dim(tmp_path)
    if extra_table:
        write(s.root, "s/tables/hdr_b.yaml", extra_table)
    write(s.root, "s/fields/hdr_cost2.yaml", {"name": "成本別名", "meaning": "m", **OK, **field})
    return Store(s.root)


def test_alias_via_second_table_object_same_physical(tmp_path):
    """另一個 Table 物件以 main."HDR" 指到同一實體表，別名 Field 仍算機密。"""
    s = _alias_store(tmp_path, {"table": "hdr_b", "column": "Cost"},
                     {"name": "單頭b", "source": "db", "physical": 'main."HDR"', "grain": "一張", "keys": ["ono"], **OK})
    c = Computer(s, "s", today="2026-12-01")
    assert c._field_phys("s.hdr_cost2") in c._sensitive_cols()


def test_alias_filter_blocked_for_restricted(tmp_path):
    s = _alias_store(tmp_path, {"table": "hdr", "column": "COST"})
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute(
        "line_count", group_by=["hdr_cost2"])
    assert "error" in out
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute(
        "line_count", filters={"hdr_cost2": 500})
    assert "error" in out or MASK in str(out)


def test_same_column_name_other_table_not_overflagged(tmp_path):
    """別張表剛好也叫 cost 的欄，不因 hdr.cost 機密而被判機密。"""
    s = _alias_store(tmp_path, {"table": "ln", "column": "cost"})
    c = Computer(s, "s", today="2026-12-01")
    assert c._field_phys("s.hdr_cost2") not in c._sensitive_cols()
    assert c._field_phys("s.hdr_cost") in c._sensitive_cols()


# ====================================================================== T24V-4：redact_pii

@pytest.mark.parametrize("text", [
    "身分證 A123456789", "身分證a223456789", "新式居留證 A800000014", "舊式居留證 AB12345678",
    "手機 0912-345-678", "手機 0912 345 678", "手機0912345678", "手機 0912-345678", "+886-912-345-678",
    "+886 912 345 678", "市話 (02)2345-6789", "02-2345-6789", "０９１２３４５６７８",
    "卡 4111 1111 1111 1111", "卡 4111-1111-1111-1111", "卡4111111111111111", "MC 5500 0000 0000 0004",
    "AmEx 3782 822463 10005", "13位Visa 4222222222222", "寄到abc@example.com謝謝", "user@mail.example.co.uk",
    "手機 0912‐345‐678", "手機 0912―345―678"])
def test_redact_pii_real_pii_still_masked(text):
    assert "［" in redact_pii(text), redact_pii(text)


@pytest.mark.parametrize("text", ["PO20261201 進貨", "SO20261130", "期間 20261101-20261130", "期間 20261101~20261130",
                                  "單號 2026110100001", "1 2 3 4 5 6 7 8 9 10 11 12 13", "統編 12345678",
                                  "金額 1,234,567,890", "AE12345678"])
def test_redact_pii_no_false_positive(text):
    assert redact_pii(text) == text


@pytest.mark.parametrize("text", ["卡號 4111 1111 1111 1111 123", "訂單 2026 4111 1111 1111 1111",
                                  "卡 4111-1111-1111-1111-99"])
@pytest.mark.xfail(strict=True, reason="T25V-1：卡號比對貪婪吃到前後相鄰數字（CVV、年份等），整段 Luhn 不過就整段放行，"
                                      "真卡號漏遮（T-025 之前會遮）")
def test_redact_pii_card_adjacent_digits(text):
    assert "4111" not in redact_pii(text), redact_pii(text)


@pytest.mark.parametrize("text", ["手機 0912−345−678", "手機 0912.345.678", "+886 9 1234 5678"])
@pytest.mark.xfail(strict=True, reason="T25V-4：U+2212 減號、點分隔、+886 9 1234 5678 等寫法的手機仍漏遮")
def test_redact_pii_more_phone_formats(text):
    assert "［電話］" in redact_pii(text), redact_pii(text)


# ====================================================================== T24V-5：停用欄位仍檢查

def test_deprecated_included_draft_excluded(tmp_path):
    from test_t022 import _store
    r = _store(tmp_path)
    write(r, "s/fields/hdr_secret.yaml", {"name": "秘", "table": "hdr", "column": "secret", "meaning": "m",
                                          "sensitivity": "pii", "status": "deprecated", "replaced_by": "hdr_region"})
    names = [f for _, _, f in sensitive_fields(Store(r), "s.db")]
    assert "s.hdr_secret" in names and "s.ln_price" in names


@pytest.mark.xfail(strict=True, reason="T25V-2：停用的機密欄位對應的資料庫欄已刪除時，權限檢查回「找不到、無法確認」，"
                                      "整個 Source 啟動失敗／查詢 fail closed（停用最常見的原因就是欄位被移除）")
def test_deprecated_field_with_dropped_column_does_not_block(tmp_path, monkeypatch):
    from test_t022 import _store
    r = _store(tmp_path)
    write(r, "s/fields/hdr_old.yaml", {"name": "舊成本", "table": "hdr", "column": "old_cost", "meaning": "m",
                                       "sensitivity": "confidential", "status": "deprecated",
                                       "replaced_by": "hdr_region"})
    fields = sensitive_fields(Store(r), "s.db")

    def fake(url, cols):   # 模擬 PG：ln.price 讀不到（已 REVOKE），hdr.old_cost 在資料庫裡已不存在
        return Readable([], [(t, c) for t, c in cols if c == "old_cost"])
    monkeypatch.setattr(sources_mod, "readable_columns", fake)
    assert sensitive_problems("postgresql://x/y", fields) == []


# ====================================================================== T24V-6：export 不給隱藏內容

def test_export_skips_nested_hidden_but_keeps_docs(tmp_path, monkeypatch):
    from test_t024_verify import _approved_with_change
    r = _approved_with_change(tmp_path, monkeypatch)
    (r / ".git").mkdir(exist_ok=True)
    (r / ".git" / "config").write_text("x", encoding="utf-8")
    (r / "s" / "docs").mkdir(exist_ok=True)
    (r / "s" / "docs" / "manual.md").write_text("手冊", encoding="utf-8")
    (r / "s" / "metrics" / ".amount.yaml.swp").write_text("x", encoding="utf-8")
    out = tmp_path / "exp"
    evaluation.export(Store(r), tmp_path / "eval/questions.yaml", out, with_semantics=True)
    sem = out / "semantics"
    assert (sem / "s" / "docs" / "manual.md").exists()
    assert not [p for p in sem.rglob("*") if any(part.startswith(".") for part in p.relative_to(sem).parts)]
    assert '"after"' not in "".join(p.read_text(errors="ignore") for p in sem.rglob("*") if p.is_file())
    assert set(Store(sem).objects) == set(Store(r).objects)

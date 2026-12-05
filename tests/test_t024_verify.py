"""T-024 獨立驗收（verifier）：T22V-2～8、T-023 遺留（D-075 top）、D-071 延伸到 gold、T23V-1～3。

真的問題以 xfail(strict=True, reason="T24V-n …") 標記；修好後拿掉 xfail。報告：eval/runs/2026-12-05-t024-verify.md
只用 sqlite 替身與 norm_sql／reads_columns 等純函式；不連 PostgreSQL，不建立任何資料庫物件。
"""
from pathlib import Path

import pytest
import sqlglot
import yaml

from semantic_mcp import Store, evaluation
from semantic_mcp.compute import MASK, Computer, reads_columns
from semantic_mcp.deploy import sensitive_fields
from semantic_mcp.server import redact_pii
from semantic_mcp.sources import clear_privilege_guards
from semantic_mcp.store import norm_sql
from test_store import write
from test_t022 import META, OK, _snap_table
from test_t022_verify import _with_conf_dim
from test_t023 import NOV, _k_store, _rule_store
from test_t024 import _gold_reasons

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def rows(r):
    assert "error" not in r, r
    return r["rows"]


# ====================================================================== T22V-2：機密維度

def _banded(tmp_path: Path) -> Store:
    tmp_path.mkdir(parents=True, exist_ok=True)
    s = _with_conf_dim(tmp_path)
    write(s.root, "s/metrics/banded.yaml", {
        "name": "分級行數", "source": "db", "uses": ["ln"], "aggregate": "count",
        "sql": "SELECT l.ono, l.cat, CASE WHEN l.price > 5 THEN 'hi' ELSE 'lo' END AS band FROM ln l",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "cat"}, {"column": "band"}], **META})
    s = Store(s.root)
    assert s.errors() == []
    return s


def test_derived_confidential_output_column_refused_as_dim_and_filter(tmp_path):
    c = Computer(_banded(tmp_path), "s", today="2026-12-01", restricted=True)
    for kw in ({}, {"top": 1}, {"order": "asc"}, {"fill_zero": True}):
        assert c.compute("banded", group_by=["band"], **kw).get("sensitive_dimensions") == ["band"]
    assert "error" in c.compute("banded", filters={"band": "hi"})
    # 分母側：分母指標的同名維度源自機密欄位也擋
    assert c.compute("line_count", group_by=["hdr_cost"], ratio_to="line_count").get("sensitive_dimensions")
    assert c.compute("line_count", group_by=["cat"], filters={"hdr_cost": 90}).get("error")
    # 一般維度不受影響
    assert c.compute("banded", group_by=["cat"]).get("error") is None


@pytest.mark.xfail(strict=True, reason="T24V-3 同一實體欄另有沒標 sensitivity 的 Field：受限身分可依它分組，看到原始機密值")
def test_second_field_on_confidential_column_is_also_sensitive(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    s = _with_conf_dim(tmp_path)
    write(s.root, "s/fields/hdr_cost2.yaml", {"name": "成本（別名）", "table": "hdr", "column": "cost", "meaning": "m",
                                              **OK})
    s = Store(s.root)
    assert s.errors() == []
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute("line_count", group_by=["hdr_cost2"])
    # 現況：[[90.0, 1], [500.0, 2]]——hdr.cost（confidential）原值直接出現
    assert "error" in out or {r[0] for r in out["rows"]} <= {MASK}, out


# ====================================================================== T22V-3／4：存量型

def test_snapshot_without_usable_time_column_refused_all_paths(tmp_path):
    s = _snap_table(tmp_path, {})                                       # 沒有 time_field
    c = Computer(s, "s", today="2026-12-01")
    for kw in ({}, {"group_by": ["cust"]}, {"top": 1, "group_by": ["cust"]}, {"filters": {"cust": "A"}}):
        out = c.compute("balance", **kw)
        assert "存量型" in out.get("error", ""), (kw, out)
    (tmp_path / "b").mkdir()
    # snapshot_field 宣告了但沒在輸出：一樣拒絕（不是 109）
    s2 = _snap_table(tmp_path / "b", {"time_field": "bal_snap"})
    write(s2.root, "s/metrics/balance.yaml", {
        "name": "餘額", "source": "db", "uses": ["bal"], "additivity": "snapshot", "time_field": "bal_snap",
        "snapshot_field": "bal_snap", "sql": "SELECT b.cust, b.amt AS value FROM bal b",
        "outputs": [{"column": "cust"}, {"column": "value"}], **META})
    out = Computer(Store(s2.root), "s", today="2026-12-01").compute("balance")
    assert "error" in out and out.get("rows") is None, out


def test_snapshot_last_mode_note_unchanged_and_event_note_truthful(tmp_path):
    last = Computer(_snap_table(tmp_path, {"time_field": "bal_snap"}), "s", today="2026-12-01").compute("balance")
    assert rows(last) == [[13.0]]
    assert not any("所有事件日" in a for a in last["applied"])


# ====================================================================== T22V-5：$tag$

@pytest.mark.parametrize("tag", ["１", "😀", "　", "・", "é１", "_x", "標_9", " "])
def test_dollar_tag_any_non_ascii(tag):
    sql = f"SELECT a FROM orders WHERE memo <> ${tag}$ AND ok = 'Y' ${tag}$"
    assert norm_sql("ok = 'Y'", "postgresql") not in norm_sql(sql, "postgresql")
    assert norm_sql("ok = 'Y'", None) not in norm_sql(sql, None)        # 方言不明：fail closed


def test_positional_param_is_not_a_dollar_tag():
    sql = "SELECT a FROM orders WHERE x = $1 AND ok = 'Y' AND y = $2"
    assert norm_sql("ok = 'Y'", "postgresql") in norm_sql(sql, "postgresql")


# ====================================================================== T22V-6：個資

@pytest.mark.parametrize("text", [
    "身分證Ａ１２３４５６７８９。", "電話０９１２－３４５－６７８", "居留證 ＡＢ１２３４５６７８", "身分證 a123456789",
    "卡 ４１１１　１１１１　１１１１　１１１１", "mail: ｔｅｓｔ＠ｅｘａｍｐｌｅ．ｃｏｍ", "手機+886 912 345 678",
    "卡號 3782 822463 10005", "電話（02）2345-6789",
])
def test_redact_pii_variants(text):
    assert redact_pii(text) != text and "［" in redact_pii(text)


@pytest.mark.parametrize("text", ["統編 12345678", "2026年11月 前 10 名客戶", "金額 9,999,999,999,999",
                                  "全形ＡＢＣ（１２３）", "代碼 AB1234"])
def test_redact_pii_leaves_normal_text(text):
    assert redact_pii(text) == text


@pytest.mark.xfail(strict=True, reason="T24V-4 redact_pii 誤遮一般單號／日期區間；Email 樣式吃掉前後中文")
@pytest.mark.parametrize("text", ["訂單 PO20261201 的金額", "期間 20261101-20261130 營收",
                                  "訂單號 2026110100001 狀態", "請寄信到abc@example.com謝謝"])
def test_redact_pii_no_false_positive_on_order_numbers(text):
    out = redact_pii(text)
    assert out == text or (out.startswith("請寄信到") and out.endswith("謝謝")), out


# ====================================================================== T22V-7：草稿／停用欄位

def test_draft_field_excluded_from_privilege_fields(tmp_path):
    from test_t022 import _store
    r = _store(tmp_path)
    write(r, "s/fields/ln_typo.yaml", {"name": "錯字", "table": "ln", "column": "pricee", "meaning": "m",
                                       "sensitivity": "confidential", "status": "draft"})
    assert [f for _, _, f in sensitive_fields(Store(r), "s.db")] == ["s.ln_price"]


@pytest.mark.xfail(strict=True, reason="T24V-5 sensitive_fields 只取 approved：停用（deprecated）的機密欄位不再做權限檢查")
def test_deprecated_confidential_field_still_guarded(tmp_path):
    from test_t022 import _store
    r = _store(tmp_path)
    write(r, "s/fields/ln_price.yaml", {"name": "單價", "table": "ln", "column": "price", "meaning": "m",
                                        "sensitivity": "confidential", "status": "deprecated"})
    assert [f for _, _, f in sensitive_fields(Store(r), "s.db")] == ["s.ln_price"]


# ====================================================================== T22V-8：_reads_sensitive

@pytest.mark.parametrize("sql,dialect", [
    ("WITH x AS (SELECT * FROM ln) SELECT x.ono FROM x", "postgres"),
    ("WITH x AS (SELECT ono, price AS p FROM ln) SELECT ono, p FROM x", "postgres"),
    ("SELECT t.ono, to_jsonb(t) AS v FROM (SELECT * FROM ln) t", "postgres"),
    ("SELECT ono, l::text AS v FROM ln l", "postgres"),
    ("SELECT ono, md5(ln::text) AS v FROM ln", "postgres"),
    ("SELECT ono, (l).price AS v FROM ln l", "postgres"),
    ('SELECT ono, json_agg("L") AS v FROM ln "L" GROUP BY ono', "postgres"),
    ("SELECT ono, (SELECT MAX(v) FROM jsonb_each_text(to_jsonb(l)) e(k, v)) AS v FROM ln l", "postgres"),
    ("SELECT ono, ROW(l.*) AS v FROM ln l", "postgres"),
    ("SELECT erp.ln.ono, erp.ln.* FROM erp.ln", "postgres"),
    ("SELECT q.ono FROM (SELECT * FROM erp.ln) AS q", "postgres"),
])
def test_reads_columns_more_shapes(sql, dialect):
    assert reads_columns(sqlglot.parse_one(sql, read=dialect), {"price"}, {"ln"}) is True


@pytest.mark.parametrize("sql", ["SELECT l.ono, COUNT(*) AS v FROM ln l GROUP BY 1",
                                 "WITH x AS (SELECT ono FROM ln) SELECT x.* FROM x"])
def test_reads_columns_no_false_positive(sql):
    assert reads_columns(sqlglot.parse_one(sql, read="postgres"), {"price"}, {"ln"}) is False


# ====================================================================== D-075：top 時小組不列出

COMBOS = [
    {"period": NOV}, {"period": "2026-10"}, {"period": "2026-10", "fill_zero": True},
    {"period": NOV, "compare": "2026-10"}, {"period": "2026-10", "ratio_to": "qty"},
    {"period": "2026-10", "order": "asc"}, {"period": "2026-10", "group_by": ["cat", "month"]},
]


@pytest.mark.parametrize("k", [None, 4])
@pytest.mark.parametrize("kw", COMBOS)
def test_top_omits_exactly_the_masked_groups(tmp_path, k, kw):
    c = Computer(_k_store(tmp_path, k), "s", today="2026-12-01", restricted=True)
    kw = {"group_by": ["cat"], **kw}
    full = c.compute("amount", **{x: v for x, v in kw.items() if x != "order"})
    n_small = full.get("small_groups_masked", 0)
    big = {tuple(r[:len(kw["group_by"])]) for r in rows(full) if MASK not in r}
    top = c.compute("amount", top=50, **kw)
    assert top.get("small_groups_omitted", 0) == n_small, (top, full)
    got = rows(top)
    assert all(MASK not in r and r[-1] is not None for r in got), got
    assert {tuple(r[:len(kw["group_by"])]) for r in got} <= big
    assert "__small" not in str(top["columns"])


def test_top_all_small_reports_count_and_nothing_else(tmp_path):
    c = Computer(_k_store(tmp_path, 10), "s", today="2026-12-01", restricted=True)
    out = c.compute("amount", period="2026-10", group_by=["cat"], top=1, order="asc")
    assert rows(out) == [] and out["small_groups_omitted"] == 3 and out["truncated"] is False


@pytest.mark.xfail(strict=True, reason="T24V-1 order（沒有 top）時小組雖排在最後，但小組之間仍依真實值排序")
def test_order_does_not_sort_small_groups_by_value(tmp_path):
    c = Computer(_k_store(tmp_path, 4), "s", today="2026-12-01", restricted=True)
    # 11 月：A 3 列（30）、B 1 列（50），門檻 4 → 兩組都遮；應只依維度排（A、B）
    asc = c.compute("amount", period=NOV, group_by=["cat"], order="asc")
    desc = c.compute("amount", period=NOV, group_by=["cat"], order="desc")
    assert [r[0] for r in rows(asc)] == [r[0] for r in rows(desc)] == ["A", "B"], (rows(asc), rows(desc))


@pytest.mark.xfail(strict=True, reason="T24V-1 依 day 分組時同理：小組依值排序洩漏大小")
def test_order_desc_small_groups_by_dim_only_day(tmp_path):
    c = Computer(_k_store(tmp_path), "s", today="2026-12-01", restricted=True)
    out = c.compute("amount", period="2026-10", group_by=["cat", "day"], order="desc")
    got = [tuple(r[:2]) for r in rows(out)]
    assert got == sorted(got), got        # 現況 C(70) 先、B(30)、A(20)：依值


# ====================================================================== D-071 延伸到 gold

@pytest.mark.parametrize("gold", [
    "WITH c AS (SELECT ch_qty FROM ch_dan) SELECT SUM(k.th_qty) * 1e6 / (SELECT SUM(ch_qty) FROM c) FROM kh_th k",
    'SELECT SUM(k.th_qty) * 1e6 / (SELECT SUM(x.ch_qty) FROM main."ch_dan" x) FROM kh_th k',
    "SELECT SUM(k.th_qty) * 1e6 / (SELECT SUM(ch_qty) FROM [CH_DAN]) FROM kh_th k",
    "SELECT SUM(k.th_qty) * 1e6 / (SELECT SUM(ch_qty) FROM /* x */ ch_dan) FROM kh_th k",
    "SELECT SUM(k.th_qty) * 1e6 / (SELECT SUM(ch_qty) FROM ch_dan) FROM kh_th k -- ch_lx = 'N'",
])
def test_gold_reading_constrained_table_still_needs_rule(tmp_path, gold):
    assert [x for x in _gold_reasons(tmp_path, gold) if "no_sample" in x]


@pytest.mark.xfail(strict=True, reason="T24V-2 D-071 判斷用不用約束表時沒有像 norm_sql 那樣 fail closed（MySQL /*! */、--x）")
@pytest.mark.parametrize("sql", ["SELECT ch_qty AS value FROM /*! ch_dan */ x",
                                 "SELECT 1--1 AS z, ch_qty AS value FROM ch_dan"])
def test_mysql_hidden_table_still_binds_rule(tmp_path, sql):
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", "dialect": "mysql", "dev_url": "sqlite://", **OK})
    write(r, "s/metrics/ship_qty.yaml", {"name": "出貨量", "source": "a", "uses": ["ship"], "sql": sql, **META})
    s = Store(r)
    assert s.sql_binds_rule(sql, "mysql", "s.no_sample")              # gold 路徑
    assert any("ship_qty" in str(e) and "no_sample" in str(e) for e in s.errors()), s.errors()   # 物件路徑


# ====================================================================== T23V-1～3

def _approved_with_change(tmp_path, monkeypatch) -> Path:
    from test_t023 import AMOUNT_SQL, _g, _gov_store
    r = _gov_store(tmp_path, monkeypatch)
    pkg = yaml.safe_load((r / "s/package.yaml").read_text(encoding="utf-8"))
    write(r, "s/package.yaml", {**pkg, "approvals_required": 2})
    assert _g(r, "alice").update("amount", {"sql": AMOUNT_SQL + " WHERE l.ono = 'O2'"})["ok"]
    assert _g(r, "bob").approve("amount", accept_change=True)["ok"]
    return r


def test_export_connection_and_schema_restricted(tmp_path, monkeypatch):
    import os
    r = _approved_with_change(tmp_path, monkeypatch)
    out = tmp_path / "exp"
    evaluation.export(Store(r), tmp_path / "eval/questions.yaml", out, with_semantics=False)
    assert (out / "connection.txt").read_text().strip() != os.environ["T23_COMPUTE_URL"]
    assert "price" not in (out / "schema.sql").read_text()            # 受限替身沒有 price 欄


@pytest.mark.xfail(strict=True, reason="T24V-6 export --with-semantics 整個複製語意目錄，連 .history（含 result_change 前後值）一起給作答者")
def test_export_with_semantics_does_not_ship_history(tmp_path, monkeypatch):
    r = _approved_with_change(tmp_path, monkeypatch)
    assert '"after": 40' in "".join(p.read_text() for p in (r / ".history").rglob("*.jsonl"))
    out = tmp_path / "exp"
    evaluation.export(Store(r), tmp_path / "eval/questions.yaml", out, with_semantics=True)
    assert not (out / "semantics" / ".history").exists() and not (out / "semantics" / ".drafts").exists()


def test_history_strips_values_only_for_restricted(tmp_path, monkeypatch):
    from semantic_mcp import auth
    from test_t023 import _g
    r = _approved_with_change(tmp_path, monkeypatch)
    tok = auth._FINE_RESTRICTED.set(True)
    try:
        h = _g(r, "carol").history("amount")
    finally:
        auth._FINE_RESTRICTED.reset(tok)
    assert "40" not in str([e.get("evaluation") for e in h["entries"]])
    assert '"after": 40' not in str(h).replace("'", '"')

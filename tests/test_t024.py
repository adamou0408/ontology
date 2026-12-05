"""T-024：T-022 驗收問題修正（T22V-1～8）、最小分組不保留真實排名、D-071 延伸到驗收題 gold。

PostgreSQL erp_mock 只讀（連不上就 skip），不建立任何資料庫物件。
"""
from pathlib import Path

import pytest
import sqlglot
import yaml

from semantic_mcp import Store
from semantic_mcp.compute import MASK, Computer, reads_columns
from semantic_mcp.deploy import metric_sensitive_fields, sensitive_fields
from semantic_mcp.governance import Governance
from semantic_mcp.server import redact_pii
from semantic_mcp.sources import _PrivGuard, clear_privilege_guards, run
from semantic_mcp.store import norm_sql
from test_store import write
from test_t022 import META, OK, _snap_table, _store
from test_t022_verify import _with_conf_dim
from test_t023 import NOV, _k_store, _rule_store

ROOT = Path(__file__).resolve().parent.parent
PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def rows(r):
    assert "error" not in r, r
    return r["rows"]


def _pg_up() -> bool:
    try:
        run(PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


# ====================================================================== T22V-1：1:1 屬性由 D-070 最小分組處理（D-072）

def test_customer_name_single_row_groups_masked_by_min_group():
    if not _pg_up():
        pytest.skip("erp_mock 沒有啟動")
    c = Computer(Store(ROOT / "semantics"), "core", today="2026-12-01", restricted=True)
    out = c.compute("unshipped_amount", group_by=["customer_name"])
    assert out["small_groups_masked"] >= 48        # 驗收報告：48 個客戶只有一行未交訂單，全部被遮
    free = Computer(Store(ROOT / "semantics"), "core", today="2026-12-01", restricted=False)
    assert "small_groups_masked" not in free.compute("unshipped_amount", group_by=["customer_name"])


# ====================================================================== T22V-2：機密維度不能分組

def test_restricted_confidential_dimension_refused_also_with_top_and_fill_zero(tmp_path):
    s = _with_conf_dim(tmp_path)
    c = Computer(s, "s", today="2026-12-01", restricted=True)
    for kw in ({"top": 1}, {"order": "desc"}, {"fill_zero": True}):
        out = c.compute("line_count", group_by=["hdr_cost"], **kw)
        assert out.get("sensitive_dimensions") == ["hdr_cost"], out
    assert c.compute("amount", group_by=["cat"], ratio_to="line_count").get("error") is None
    # 不受限的身分照舊：值遮罩
    free = Computer(s, "s", today="2026-12-01", restricted=False).compute("line_count", group_by=["hdr_cost"])
    assert {r[0] for r in rows(free)} == {MASK}


# ====================================================================== T22V-3／T22V-4：存量型

def test_snapshot_without_time_column_refused_but_period_error_unchanged(tmp_path):
    s = _snap_table(tmp_path, {})
    out = Computer(s, "s", today="2026-12-01").compute("balance")
    assert "存量型" in out["error"] and "相加" in out["error"], out
    assert "error" in Computer(s, "s", today="2026-12-01").compute("balance", period="2026Q3")


def test_snapshot_ratio_denominator_without_time_column_refused(tmp_path):
    s = _snap_table(tmp_path, {})
    write(s.root, "s/metrics/cnt.yaml", {
        "name": "筆數", "source": "db", "uses": ["bal"], "aggregate": "count",
        "sql": "SELECT b.cust FROM bal b", "outputs": [{"column": "cust"}], **META})
    out = Computer(Store(s.root), "s", today="2026-12-01").compute("cnt", ratio_to="balance")
    assert "存量型" in out.get("error", ""), out


def test_event_mode_implicit_note_says_all_event_rows(tmp_path):
    s = _snap_table(tmp_path, {"time_field": "bal_snap"})
    write(s.root, "s/tables/bal.yaml", {"name": "月底餘額", "source": "db", "physical": "bal", "grain": "一筆",
                                        "keys": ["cust"], **OK})
    out = Computer(Store(s.root), "s", today="2026-12-01").compute("balance")
    assert rows(out) == [[109.0]]
    assert any("所有事件日的列" in a for a in out["applied"]), out["applied"]
    # 快照日模式的說明不變
    (tmp_path / "b").mkdir()
    last = Computer(_snap_table(tmp_path / "b", {"time_field": "bal_snap"}), "s", today="2026-12-01").compute("balance")
    assert rows(last) == [[13.0]] and any("不把各期相加" in a for a in last["applied"])


# ====================================================================== T22V-5：$tag$

@pytest.mark.parametrize("tag", ["a１", "x😀", "é", "_・"])
def test_dollar_tag_with_non_ascii_after_first_char(tag):
    sql = f"SELECT a FROM orders WHERE memo <> ${tag}$'${tag}$ -- ' AND ok = 'Y'"
    assert norm_sql("ok = 'Y'", "postgresql") not in norm_sql(sql, "postgresql")


def test_identifier_ending_with_non_ascii_is_not_a_dollar_tag_start():
    # 「欄１$x$」的 $ 接在識別字後面，不是字串開頭；條件照常算有寫
    sql = "SELECT 欄１$x$ FROM orders WHERE ok = 'Y'"
    assert norm_sql("ok = 'Y'", "postgresql") in norm_sql(sql, "postgresql")


# ====================================================================== T22V-6：個資

def test_redact_pii_keeps_text_without_pii_unchanged():
    for text in ("全形ＡＢＣ與數字１２３", "訂單 2026-11-01 共 12 件", "代碼 AB1234"):
        assert redact_pii(text) == text
    assert "［身分證］" in redact_pii("身分證Ａ１２３４５６７８９")
    assert "［卡號］" in redact_pii("卡號 3782 822463 10005")


# ====================================================================== T22V-7：草稿欄位與訊息

def test_metric_sensitive_fields_skip_drafts(tmp_path):
    r = _store(tmp_path)
    write(r, "s/fields/ln_qty.yaml", {"name": "數量", "table": "ln", "column": "qty", "meaning": "m",
                                      "sensitivity": "confidential", "status": "draft"})
    s = Store(r)
    assert [f for _, _, f in sensitive_fields(s, "s.db")] == ["s.ln_price"]
    assert [f for _, _, f in metric_sensitive_fields(s, "s", "s.db")] == ["s.ln_price"]


def test_guard_message_distinguishes_missing_from_readable(monkeypatch):
    from semantic_mcp import sources
    monkeypatch.setattr(sources, "sensitive_problems", lambda url, f: [
        "ln.pricee（s.x，資料庫裡找不到這個表或欄，無法確認權限）"])
    monkeypatch.setattr(sources, "dev_mode", lambda: False)
    g = _PrivGuard("sqlite://", lambda: [], "Source s.db")
    with pytest.raises(sources.SensitiveReadable) as e:
        g.ensure()
    assert "REVOKE" not in str(e.value) and "欄名" in str(e.value)
    monkeypatch.setattr(sources, "sensitive_problems", lambda url, f: ["ln.price（s.ln_price）"])
    g = _PrivGuard("sqlite://", lambda: [], "Source s.db")
    with pytest.raises(sources.SensitiveReadable) as e:
        g.ensure()
    assert "REVOKE" in str(e.value)


# ====================================================================== T22V-8：整列參照

@pytest.mark.parametrize("sql,dialect,hit", [
    ("SELECT l.ono, json_array(l.*) AS v FROM ln l", "sqlite", True),
    ("SELECT to_jsonb(l) AS v, l.ono FROM ln l", "postgres", True),
    ("SELECT row_to_json(l) AS v FROM ln AS l", "postgres", True),
    ("SELECT x.* FROM (SELECT ono FROM hdr) x", "sqlite", True),        # 指不出是哪張表：保守
    ("SELECT * FROM ln", "sqlite", True),
    ("SELECT COUNT(*) AS value FROM ln", "sqlite", False),
    ("SELECT h.* FROM hdr h", "sqlite", False),                          # hdr 沒有機密欄
    ("SELECT ono, qty AS value FROM ln", "sqlite", False),
    ("SELECT ono, price AS value FROM ln", "sqlite", True),
])
def test_reads_columns(sql, dialect, hit):
    assert reads_columns(sqlglot.parse_one(sql, read=dialect), {"price"}, {"ln"}) is hit


def test_startup_check_sees_star_metric(tmp_path):
    r = _store(tmp_path)
    write(r, "s/metrics/line_count.yaml", {
        "name": "行數", "source": "db", "uses": ["ln"], "aggregate": "count",
        "sql": "SELECT l.ono, l.cat, json_array(l.*) AS j FROM ln l",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "cat"}, {"column": "j"}], **META})
    write(r, "s/metrics/amount.yaml", {
        "name": "金額", "source": "db", "uses": ["ln"], "sql": "SELECT l.ono, l.qty AS value FROM ln l",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "value"}], **META})
    s = Store(r)
    assert [f for _, _, f in metric_sensitive_fields(s, "s", "s.db")] == ["s.ln_price"]
    c = Computer(s, "s", today="2026-12-01", restricted=True)
    assert c.compute("line_count", group_by=["ono"]).get("fine_grained") == ["ono"]
    assert c.compute("amount", group_by=["ono"]).get("error") is None    # 沒讀機密欄：不限制


# ====================================================================== T-023 遺留：小組不保留真實排名

def test_small_group_does_not_take_real_rank(tmp_path):
    c = Computer(_k_store(tmp_path), "s", today="2026-12-01", restricted=True)
    # 10 月：A 3 列（值 60）、B 3 列（值 90）、C 1 列（值 70，小組）
    top = c.compute("amount", period="2026-10", group_by=["cat"], top=2)
    assert rows(top) == [["B", 90.0, 1], ["A", 60.0, 2], ["C", MASK, None]], top
    assert any("不參與排名" in a for a in top["applied"])
    asc = c.compute("amount", period="2026-10", group_by=["cat"], order="asc")
    assert [r[0] for r in rows(asc)] == ["A", "B", "C"]                  # 小組排在最後，不依真實值
    desc = c.compute("amount", period="2026-10", group_by=["cat"], order="desc")
    assert [r[0] for r in rows(desc)] == ["B", "A", "C"]
    free = Computer(_k_store(tmp_path / "f"), "s", today="2026-12-01", restricted=False)
    assert rows(free.compute("amount", period="2026-10", group_by=["cat"], top=2)) == [["B", 90.0, 1], ["C", 70.0, 2]]


def test_small_group_with_zero_value_not_filtered_by_value(tmp_path):
    c = Computer(_k_store(tmp_path), "s", today="2026-12-01", restricted=True)
    out = c.compute("amount", period=NOV, group_by=["cat"], top=1)
    assert rows(out) == [["A", 30.0, 1], ["B", MASK, None]]


# ====================================================================== D-071 延伸到驗收題 gold

def _gold_reasons(tmp_path: Path, gold: str) -> list[str]:
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    (tmp_path / "eval").mkdir(parents=True, exist_ok=True)
    (tmp_path / "eval" / "q.yaml").write_text(yaml.safe_dump({"questions": [
        {"id": "Q1", "uses": ["ppm"], "question": "q", "gold": gold}]}, allow_unicode=True), encoding="utf-8")
    g = Governance(r, "s", user="x", eval_file=tmp_path / "eval" / "q.yaml")
    return g.score(Store(r))["Q1"]["reasons"]


def test_gold_rule_condition_only_required_when_gold_reads_constrained_table(tmp_path):
    only_comment = "SELECT SUM(th_qty) * 1e6 / 226595.0 FROM kh_th  -- 226595 = SELECT SUM(ch_qty) FROM ch_dan"
    assert not [x for x in _gold_reasons(tmp_path / "a", only_comment) if "no_sample" in x]
    direct = "SELECT SUM(k.th_qty) * 1e6 / (SELECT SUM(ch_qty) FROM ch_dan) FROM kh_th k"
    assert [x for x in _gold_reasons(tmp_path / "b", direct) if "no_sample" in x]
    ok = "SELECT SUM(k.th_qty) * 1e6 / (SELECT SUM(ch_qty) FROM ch_dan WHERE ch_lx = 'N') FROM kh_th k"
    assert not [x for x in _gold_reasons(tmp_path / "c", ok) if "no_sample" in x]


def test_factory_expert_eval_all_pass():
    g = Governance(ROOT / "examples/factory/semantics", "factory", user="x",
                   eval_file=ROOT / "examples/factory/eval/expert.yaml")
    ev = g.evaluate()
    if not ev["gold_ok"]:
        pytest.skip(f"工廠範例資料庫沒有準備好：{ev['gold_problems'][:1]}")
    assert ev["score"] == "16/16", ev

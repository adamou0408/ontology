"""T-022 獨立驗收（verifier）：上線審查第二輪 N-3～N-11、實體快照表、T21V-1～7 的修正。

報告：eval/runs/2026-12-05-t022-verify.md。真的問題寫成 strict xfail（reason 以 T22V-n 開頭），修好就移除 xfail。
PostgreSQL erp_mock／saas_mock 只讀（連不上就 skip）；權限重查在真 PG 上的驗證（另建 scratch 資料庫與角色）寫在報告，
這裡不建立任何資料庫物件。
"""
import asyncio
import re
import sqlite3
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer
from semantic_mcp.deploy import HealthCheck, sensitive_fields
from semantic_mcp.server import Tools, masked_columns, redact_pii
from semantic_mcp.sources import clear_privilege_guards, run
from semantic_mcp.store import norm_sql
from test_store import write
from test_t022 import META, OK, _snap_table, _store

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "semantic_mcp"
PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"
SAAS_PG = "postgresql+psycopg://dev:dev@localhost/saas_mock"
FRAG = "ok = 'Y'"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _pg_up(url: str) -> bool:
    try:
        run(url, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


def rows(r):
    assert "error" not in r, r
    return r["rows"]


# ====================================================================== D-065：compute_url 只給 compute

def test_compute_url_only_referenced_by_compute_and_startup_checks():
    """query／fanout／profile／describe_source 都不碰 compute_url_for（靜態檢查）。
    D-069（T-023）起，核可與 evaluate 跑指標／概念／驗收題 SQL 也走 compute 連線：check／evaluation／governance 列入。"""
    users = sorted(p.name for p in SRC.glob("*.py") if "compute_url_for" in p.read_text(encoding="utf-8"))
    assert users == ["check.py", "compute.py", "deploy.py", "evaluation.py", "governance.py", "server.py", "sources.py"]
    server = (SRC / "server.py").read_text(encoding="utf-8")
    # server.py 只在 check_roles（啟動帳號檢查）用到
    body = server[server.index("def check_roles"):]
    assert server.count("compute_url_for") == body.count("compute_url_for")
    for mod in ("fanout.py",):  # evaluation／governance 依 D-069 改走 compute 連線
        assert "compute_url" not in (SRC / mod).read_text(encoding="utf-8")


def test_evaluate_style_run_uses_restricted_connection(tmp_path, monkeypatch):
    """compute_url_env 指到另一個資料庫（單價 100）時，Tools.query 與 describe_source 仍用受限連線（單價 10）。"""
    from test_t022 import LINES, _db
    r = _store(tmp_path, compute_env="T22V_CURL")
    monkeypatch.setenv("T22V_CURL", _db(tmp_path / "c.db", LINES.format(p=100)))
    t = Tools(Store(r), "s", today="2026-12-01")
    assert t.query("SELECT SUM(qty * price) AS v FROM ln")["rows"] == [[70.0]]
    assert rows(Computer(Store(r), "s", today="2026-12-01", restricted=False).compute("amount")) == [[700.0]]
    assert "error" not in t.describe_source(None, "ln")


# ====================================================================== D-065：細粒度維度

@pytest.mark.xfail(strict=True, reason="T22V-1 主鍵類輸出欄（customer_id）被擋，但一對一的屬性（customer_name）"
                                       "分組結果相同卻放行；erp_mock 上 195 個客戶組裡 48 組只有一行訂單")
def test_key_equivalent_attribute_is_also_fine_grained():
    c = Computer(Store(ROOT / "semantics"), "core", today="2026-12-01", restricted=True)
    assert c.compute("unshipped_amount", group_by=["customer_id"]).get("fine_grained")
    out = c.compute("unshipped_amount", group_by=["customer_name"])
    assert out.get("fine_grained"), out


def _with_conf_dim(tmp_path: Path) -> Store:
    r = _store(tmp_path)
    con = sqlite3.connect(tmp_path / "r.db")
    con.executescript("alter table hdr add column cost real; "
                      "update hdr set cost = case ono when 'O1' then 500 else 90 end;")
    con.commit()
    con.close()
    write(r, "s/fields/hdr_cost.yaml", {"name": "成本", "table": "hdr", "column": "cost", "meaning": "m",
                                        "sensitivity": "confidential", **OK})
    s = Store(r)
    assert s.errors() == []
    return s


def test_confidential_dim_values_are_masked(tmp_path):
    s = _with_conf_dim(tmp_path)
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute("line_count", group_by=["hdr_cost"])
    assert {r[0] for r in rows(out)} == {"***"}


@pytest.mark.xfail(strict=True, reason="T22V-2 受限身分可依機密欄位分組：值遮了但結果依機密值排序（排名外洩），"
                                       "而且這段 SQL 在 compute 角色（讀得到機密欄）上執行")
def test_restricted_cannot_group_by_confidential_dimension(tmp_path):
    s = _with_conf_dim(tmp_path)
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute("line_count", group_by=["hdr_cost"])
    # 現況：[['***', 1], ['***', 2]]＝O2（成本 90）排在 O1（成本 500）前面
    assert "error" in out, out


@pytest.mark.xfail(strict=True, reason="T22V-8 指標 SQL 不寫出機密欄名（l.*、to_jsonb(l)）也讀得到機密值，"
                                       "_reads_sensitive 判成沒讀到，細粒度限制不套用")
def test_reads_sensitive_sees_star_and_row_value(tmp_path):
    r = _store(tmp_path)
    write(r, "s/metrics/amount2.yaml", {
        "name": "金額2", "source": "db", "uses": ["ln"],
        "sql": "SELECT l.ono, l.cat, l.qty * CAST(json_extract(json_array(l.*), '$[3]') AS real) AS value FROM ln l",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "cat"}, {"column": "value"}], **META})
    c = Computer(Store(r), "s", today="2026-12-01", restricted=True)
    assert c._reads_sensitive(c.metric("amount2"))


def test_fine_filter_and_ratio_and_top_still_blocked(tmp_path):
    s = Store(_store(tmp_path))
    c = Computer(s, "s", today="2026-12-01", restricted=True)
    assert c.compute("amount", filters={"ono": ["O1", "O2"]}).get("fine_grained") == ["ono"]
    assert c.compute("amount", group_by=["ono"], top=1).get("fine_grained") == ["ono"]
    assert c.compute("amount", filters={"hdr_ono": {"op": ">=", "value": "O2"}}).get("fine_grained")
    assert c.compute("line_count", filters={"ono": "O1"}, ratio_to="amount").get("fine_grained") == ["ono"]


# ====================================================================== N-9 /healthz

def test_healthz_never_reaches_app_or_db():
    called = []

    async def app(scope, receive, send):
        called.append(scope["path"])
    sent = []

    async def send(m):
        sent.append(m)
    h = HealthCheck(app)
    for path, method in (("/healthz", "GET"), ("/healthz", "HEAD"), ("/healthz", "POST")):
        asyncio.run(h({"type": "http", "path": path, "method": method}, None, send))
    assert called == []
    assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [200, 200, 405]
    asyncio.run(h({"type": "http", "path": "/healthz/", "method": "GET"}, None, send))
    assert called == ["/healthz/"]     # 其他路徑照常交給 app（要 token）


# ====================================================================== N-5 個資遮罩

@pytest.mark.parametrize("text", [
    "王小明身分證A123456789電話0912345678",
    "居留證A800000014，手機+886 912 345 678",
    "市話(02)2345-6789 信箱wang.xm@example.com.tw",
    "卡號4111-1111-1111-1111",
])
def test_redact_pii_mixed_chinese(text):
    out = redact_pii(text)
    assert not re.search(r"\d{6,}|@", out.replace("-", "").replace(" ", "")), out


@pytest.mark.xfail(strict=True, reason="T22V-6 全形字（Ａ１２３…、０９１２…、＠）、舊式居留證（兩個英文字）、"
                                       "15 位卡號沒有遮")
@pytest.mark.parametrize("text", [
    "身分證Ａ１２３４５６７８９",
    "手機０９１２３４５６７８",
    "信箱wang＠example.com",
    "居留證AB12345678",
    "卡號378282246310005",
])
def test_redact_pii_fullwidth_and_variants(text):
    assert redact_pii(text) != text


# ====================================================================== N-4 權限重查

@pytest.mark.xfail(strict=True, reason="T22V-7 權限重查與啟動檢查把草稿欄位也算進去：一個打錯欄名的草稿"
                                       "就讓整個 Source 對所有人 fail closed")
def test_privilege_fields_exclude_drafts(tmp_path):
    r = _store(tmp_path)
    write(r, "s/fields/ln_typo.yaml", {"name": "打錯", "table": "ln", "column": "pricee", "meaning": "m",
                                       "sensitivity": "confidential", "status": "draft"})
    s = Store(r)
    assert [f for _, _, f in sensitive_fields(s, "s.db")] == ["s.ln_price"]


# ====================================================================== 存量（snapshot）

@pytest.mark.xfail(strict=True, reason="T22V-3 宣告 snapshot_field 但 SQL 沒輸出快照日欄：沒給 period 時把所有快照"
                                       "相加（109，應為 13），沒有錯誤也沒有說明")
def test_snapshot_field_not_in_outputs_is_refused_or_latest(tmp_path):
    s = _snap_table(tmp_path, {"snapshot_field": "bal_snap"})
    write(s.root, "s/metrics/balance.yaml", {
        "name": "餘額", "source": "db", "uses": ["bal"], "additivity": "snapshot", "snapshot_field": "bal_snap",
        "sql": "SELECT b.cust, b.amt AS value FROM bal b", "outputs": [{"column": "cust"}, {"column": "value"}],
        **META})
    s = Store(s.root)
    out = Computer(s, "s", today="2026-12-01").compute("balance")
    assert s.errors() or "error" in out or out["rows"] == [[13.0]], out


@pytest.mark.xfail(strict=True, reason="T22V-3 存量型指標沒有 time_field：沒給 period 時把所有快照相加，沒有警告")
def test_snapshot_without_time_field_warns_or_refuses(tmp_path):
    s = _snap_table(tmp_path, {})
    out = Computer(s, "s", today="2026-12-01").compute("balance")
    assert "error" in out or out.get("warnings") or out.get("applied"), out


@pytest.mark.xfail(strict=True, reason="T22V-4 事件日模式（主鍵不含時間欄）沒給 period：applied 說「不把各期相加」，"
                                       "實際把所有列相加（109）")
def test_event_mode_implicit_period_note_is_truthful(tmp_path):
    s = _snap_table(tmp_path, {"time_field": "bal_snap"})
    write(s.root, "s/tables/bal.yaml", {"name": "月底餘額", "source": "db", "physical": "bal", "grain": "一筆",
                                        "keys": ["cust"], **OK})
    out = Computer(Store(s.root), "s", today="2026-12-01").compute("balance")
    assert rows(out) == [[109.0]]
    assert not any("不把各期相加" in a for a in out["applied"]), out["applied"]


def test_snapshot_ratio_and_future_periods(tmp_path):
    s = _snap_table(tmp_path, {"snapshot_field": "bal_snap"})
    write(s.root, "s/metrics/cnt.yaml", {
        "name": "筆數", "source": "db", "uses": ["bal"], "aggregate": "count", "time_field": "bal_snap",
        "sql": "SELECT b.snap, b.cust FROM bal b", "outputs": [{"column": "snap", "type": "ymd"}, {"column": "cust"}],
        **META})
    c = Computer(Store(s.root), "s", today="2026-12-01")
    assert rows(c.compute("cnt", ratio_to="balance"))[0][:2] == [7, 13.0]       # 分母只取最後快照（B11：分子到今天）
    assert rows(c.compute("balance", ratio_to="cnt", period="2026Q3"))[0][:2] == [34.0, 6]
    assert rows(c.compute("balance", period="2026Q4")) == [[13.0]]
    assert "之後" in c.compute("balance", period="2027Q1")["error"]
    assert "compare" in c.compute("balance", period="2026Q3", compare="2026Q2")["error"] or \
        "比較" in c.compute("balance", period="2026Q3", compare="2026Q2")["error"]


def test_saas_snapshot_metrics_without_period_take_latest():
    if not _pg_up(SAAS_PG):
        pytest.skip("saas_mock 沒有啟動")
    c = Computer(Store(ROOT / "examples" / "saas" / "semantics"), "saas", today="2026-12-01", restricted=False)
    assert round(rows(c.compute("mrr"))[0][0]) == 10303931
    assert rows(c.compute("paying_customers")) == [[1527]]
    assert rows(c.compute("mrr")) == rows(c.compute("mrr", period="..2026-12-01"))


# ====================================================================== T21V-4、T21V-5 回歸

@pytest.mark.parametrize("sql", [
    "SELECT td001, RANK() OVER w2 AS r FROM coptd WINDOW w AS (ORDER BY td011), w2 AS (w)",
    "SELECT td001, r FROM (SELECT td001, RANK() OVER w AS r FROM coptd WINDOW w AS (ORDER BY td011)) x",
    "WITH c AS (SELECT td001, RANK() OVER w AS r FROM coptd WINDOW w AS (ORDER BY td011)) SELECT td001, r FROM c",
    "SELECT td001, LAG(td001) OVER w AS r FROM coptd WINDOW w AS (ORDER BY td011)",
    'SELECT td001, RANK() OVER "W" AS r FROM coptd WINDOW "W" AS (ORDER BY td011 * 2)',
])
def test_named_window_variants_masked(sql):
    assert masked_columns(sql, "postgresql", {"td011"}, ["td001", "r"]) == [1]


NON_LETTER_TAGS = ["１", "😀", "　", "・"]


@pytest.mark.xfail(strict=True, reason="T22V-5 PG 的 $tag$ 可用任何非 ASCII 字元（全形數字、emoji、全形空白、・），"
                                       "_DOLLAR_TAG 只認 Unicode 字母，規則條件被當成有寫")
@pytest.mark.parametrize("dialect", ["postgresql", None])
@pytest.mark.parametrize("tag", NON_LETTER_TAGS)
def test_non_letter_dollar_tag_does_not_satisfy_rule(dialect, tag):
    sql = f"SELECT a FROM orders WHERE memo <> ${tag}$'${tag}$ -- ' AND ok = 'Y'"
    assert norm_sql(FRAG, dialect) not in norm_sql(sql, dialect)


@pytest.mark.parametrize("tag", NON_LETTER_TAGS)
def test_pg_really_treats_non_letter_dollar_tag_as_string(tag):
    """證據：PG 把 $１$'$１$ 等當字串，後面的 -- 是註解，1 = 0 沒有套用（回一列）。"""
    if not _pg_up(PG):
        pytest.skip("erp_mock 沒有啟動")
    assert run(PG, f"SELECT 1 AS x WHERE 'a' <> ${tag}$'${tag}$ -- ' AND 1 = 0")[1] == [(1,)]

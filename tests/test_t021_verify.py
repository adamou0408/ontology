"""T-021 獨立驗收（verifier）：V3-01～V3-10、T20V-1～4 的修正與 B1～B7（D-064、D-067）。

真的缺陷寫成 strict xfail（reason 以 T21V-n 開頭）；其餘是鎖住已成立行為的回歸測試。
PostgreSQL erp_mock／saas_mock 只讀（連不上就 skip）。報告：eval/runs/2026-12-05-t021-verify.md。
"""
import logging
import os
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.auth import AuthTable, hash_token
from semantic_mcp.compute import Computer
from semantic_mcp.masking import masked_columns
from semantic_mcp.server import Tools
from semantic_mcp.sources import readable_columns, run
from semantic_mcp.store import norm_sql
from test_store import write
from test_t012_verify import _auth
from test_t017 import rows
from test_t021 import _snap_db

ROOT = Path(__file__).resolve().parents[1]
PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"
SAAS_PG = "postgresql+psycopg://dev:dev@localhost/saas_mock"
META = {"definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], "status": "approved"}
S = {"td011"}


def _ok(url) -> bool:
    try:
        run(url, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


needs_pg = pytest.mark.skipif(not _ok(PG), reason="erp_mock 沒有啟動")


@pytest.fixture
def snap(tmp_path, monkeypatch):
    """test_t021 的 SQLite 小庫，再加：實體快照表（time_field 就是快照日欄、SQL 沒有 :as_of）、
    事件日＋:as_of 但只有下界、季粒度與日粒度的 per_period 指標。"""
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    _snap_db(tmp_path)
    r = tmp_path / "sem"
    write(r, "s/fields/bal_snap.yaml", {"name": "快照日", "table": "bal", "column": "snap", "meaning": "m",
                                        "semantic_type": "ymd", "status": "approved"})
    write(r, "s/metrics/bal2.yaml", {
        "name": "餘額（實體快照表）", "source": "db", "time_field": "bal_snap", "uses": ["bal"], "additivity": "snapshot",
        "sql": "SELECT b.snap, b.cust, b.amt AS value FROM bal b",
        "outputs": [{"column": "snap", "type": "ymd"}, {"column": "cust"}, {"column": "value"}], **META})
    write(r, "s/metrics/recent2.yaml", {
        "name": "近 60 天（只有下界）", "source": "db", "time_field": "ev_d", "uses": ["ev"], "additivity": "snapshot",
        "aggregate": "count_distinct", "value_column": "cust",
        "sql": "SELECT e.d, e.cust FROM ev e WHERE e.d > date(:as_of, '-60 days')",
        "outputs": [{"column": "d", "type": "ymd"}, {"column": "cust"}], **META})
    for g in ("quarter", "day"):
        write(r, f"s/metrics/churn_{g}.yaml", {
            "name": f"流失 {g}", "source": "db", "time_field": "ev_d", "uses": ["ev"], "additivity": "per_period",
            "period_grain": g, "sql": "SELECT e.d, e.cust, 1 AS value FROM ev e",
            "outputs": [{"column": "d", "type": "ymd"}, {"column": "cust"}, {"column": "value"}], **META})
    s = Store(r)
    assert s.errors() == [], s.errors()
    return Computer(s, "s", today="2026-12-01")


def _err(r) -> bool:
    return "error" in r


# ====================================================================== V3-02 snapshot＋period（成立的部分）

@pytest.mark.parametrize("period,want,as_of", [
    ("2026Q3", 34.0, "2026-09-30"), ("2026H2", 13.0, "2026-12-01"), ("2026", 13.0, "2026-12-01"),
    ("..2026-08", 32.0, "2026-08-31"), ("2026-08..", 13.0, "2026-12-01"), ({"from": "2026-07"}, 13.0, "2026-12-01"),
    ("2026-07-15..2026-08-15", 30.0, "2026-08-15"),
])
def test_snapshot_periods_take_last_snapshot(snap, period, want, as_of):
    r = snap.compute("balance", period=period)
    assert rows(r) == [[want]] and r["params"]["as_of"] == as_of, r


def test_snapshot_refuses_time_grouping_and_compare(snap):
    assert _err(snap.compute("balance", period="2026Q3", group_by=["month"]))
    assert _err(snap.compute("balance", period="2026Q3", compare="2026Q2"))
    assert _err(snap.compute("ev_amt", period="2026Q3", compare="2026Q2", ratio_to="balance"))


def test_snapshot_as_ratio_denominator_and_mixed_as_of(snap):
    r = snap.compute("recent", period="2026-10", ratio_to="balance")
    assert rows(r) == [[2, 13.0, 2 / 13.0]] and r["params"]["as_of"] == "2026-10-31"
    r = snap.compute("ev_amt", period="2026Q3", ratio_to="recent")          # 一般指標（今天）＋存量（期末）
    assert r["params"]["as_of"] == "2026-12-01" and r["params"]["as_of_end"] == "2026-09-30"
    assert ":as_of_end" in r["sql"] and rows(r) == [[5.0, 1, 5.0]]
    r = snap.compute("balance", period="2026Q3", group_by=["cust"], fill_zero=True)
    assert rows(r) == [["A", 12.0], ["B", 22.0]]


# ====================================================================== T21V-1 存量型不給 period：所有快照相加

@pytest.mark.xfail(strict=True, reason="T21V-1 存量型指標不給 period 時把所有快照日相加（109＝7 個月底列之和），沒有警告")
def test_snapshot_without_period_is_not_summed(snap):
    r = snap.compute("balance")
    assert _err(r) or rows(r) == [[13.0]], rows(r)      # 今天以前最後一個快照（10/31）


def _saas():
    if not _ok(SAAS_PG):
        pytest.skip("saas_mock 沒有啟動")
    t = Tools(Store(ROOT / "examples" / "saas" / "semantics"), "saas", today="2026-12-01")
    if t.store.objects.get("saas.mrr") is None or t.store.objects["saas.mrr"].status != "approved":
        pytest.skip("SaaS mrr 未核可")
    return t


@pytest.mark.xfail(strict=True, reason="T21V-1 SaaS mrr 不給 period＝169,552,987（2024-12～2026-11 每個月底相加），11 月底是 10,303,931")
def test_saas_mrr_without_period_is_not_summed(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    t = _saas()
    r = t.compute(metric="mrr")
    assert _err(r) or rows(r) == rows(t.compute(metric="mrr", period="2026-11")), rows(r)


def test_saas_mrr_year_and_open_period_capped_at_today(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    t = _saas()
    nov = rows(t.compute(metric="mrr", period="2026-11"))
    assert rows(t.compute(metric="mrr", period="2026")) == nov
    assert rows(t.compute(metric="mrr", period="2026-11..")) == nov
    assert rows(t.compute(metric="mrr", period="2026Q3")) == rows(t.compute(metric="mrr", period="2026-09"))


# ====================================================================== T21V-2 實體快照表走「事件日」分支

@pytest.mark.xfail(strict=True, reason="T21V-2 time_field 本身是快照日、SQL 沒有 :as_of：季＝3 個月底相加（96），"
                                       "applied 還說「事件日、目前的餘額」")
def test_physical_snapshot_table_quarter_not_summed(snap):
    r = snap.compute("bal2", period="2026Q3")
    assert _err(r) or rows(r) == [[34.0]], rows(r)


# ====================================================================== T21V-3 期末求值不夾上界

@pytest.mark.xfail(strict=True, reason="T21V-3 事件日＋:as_of 的期末求值拿掉了期間條件：SQL 只有下界時，期末之後的事件也算進去")
def test_end_mode_excludes_events_after_period_end(snap):
    r = snap.compute("recent2", period="2026-09")
    assert rows(r) == [[1]], rows(r)                     # 9/30 往前 60 天只有 A；B 的 10/05、A 的 11/20 在期末之後


@pytest.mark.xfail(strict=True, reason="T21V-3 整段在未來的期間（2027）回傳今天的值並標成該期間")
def test_future_period_is_refused_or_empty(snap):
    r = snap.compute("recent", period="2027")
    assert _err(r) or rows(r) in ([[0]], [[None]]), rows(r)


def test_clinic_active_patients_at_period_end(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    sem = ROOT / "examples" / "clinic" / "semantics"
    if not sem.exists():
        pytest.skip("沒有 clinic 範例")
    try:
        oct_ = Tools(Store(sem), "clinic", today="2026-12-01").compute(metric="active_patient_count", period="202610")
        end = Tools(Store(sem), "clinic", today="2026-10-31").compute(metric="active_patient_count")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"clinic mock 讀不到：{e}")
    if _err(end):
        pytest.skip(end["error"])
    assert rows(oct_) == rows(end) and oct_["params"]["as_of"] == "2026-10-31"


# ====================================================================== V3-08 per_period

def test_per_period_grains(snap):
    # 季粒度：單一季可，跨季或依年分組拒絕，依月（較細）可
    assert rows(snap.compute("churn_quarter", period="2026Q4")) == [[2]]
    assert _err(snap.compute("churn_quarter", period="2026"))
    assert _err(snap.compute("churn_quarter", period="2026", group_by=["year"]))
    assert rows(snap.compute("churn_quarter", period="2026", group_by=["month"])) == [
        ["202609", 1], ["202610", 1], ["202611", 1]]
    assert rows(snap.compute("churn_quarter", group_by=["quarter"])) == [["2026Q3", 1], ["2026Q4", 2]]
    # 日粒度：單日可，跨日拒絕，依 month 分組拒絕
    assert rows(snap.compute("churn_day", period="20261005")) == [[1]]
    assert _err(snap.compute("churn_day", period="2026-10"))
    assert _err(snap.compute("churn_day", period="2026-10", group_by=["month"]))
    assert _err(snap.compute("churn_day"))                                   # 沒給 period＝全部期間


def test_per_period_filters_ratio_compare(snap):
    assert _err(snap.compute("churn", period="2026Q4", filters={"cust": "A"}))
    assert rows(snap.compute("churn", period="2026-11", filters={"cust": "A"})) == [[1]]
    assert _err(snap.compute("churn", period="2026Q4", group_by=["cust"]))
    assert _err(snap.compute("churn", period="2026Q4", ratio_to="ev_amt"))
    assert _err(snap.compute("ev_amt", period="2026Q4", ratio_to="churn"))
    assert not _err(snap.compute("churn", period="2026Q4", ratio_to="ev_amt", group_by=["month"]))
    assert _err(snap.compute("churn", period="2026-10", compare="2026Q3"))   # 比較期跨 3 個月
    r = snap.compute("churn", period="2026-10", compare="2026-09")
    assert rows(r) == [[1, 1, 0, 0.0]]


# ====================================================================== V3-01 錯誤訊息

@needs_pg
def test_xx000_cache_lookup_leak_is_stripped():
    logging.disable(logging.WARNING)
    try:
        t = Tools(Store(ROOT / "semantics"), "core", today="2026-12-01")
        exact = run(PG, "SELECT (td011 * 100)::int FROM coptd WHERE td011 IS NOT NULL ORDER BY td001, td002, td003 "
                        "LIMIT 1")[1][0][0]
        sub = "(SELECT * FROM coptd WHERE td011 IS NOT NULL ORDER BY td001, td002, td003 LIMIT 1) d"
        errs = [t.query(f"SELECT 1 AS x FROM {sub} WHERE {p}").get("error", "") for p in (
            "to_tsvector(((td011*100)::int)::text::regconfig, 'a') IS NULL",
            "((td011*100)::int)::text::regclass IS NULL",
            "convert_from('\\x00'::bytea, (td011*100)::int::text) IS NULL")]
    finally:
        logging.disable(logging.NOTSET)
    assert all(e for e in errs) and not any(str(exact) in e for e in errs), errs
    assert "SQLSTATE XX000" in errs[0] and "text search configuration" in errs[0]   # 類別與種類文字仍在


# ====================================================================== V3-03 表名解析

@needs_pg
def test_readable_columns_quoting_and_schema():
    got = readable_columns(PG, [("PUBLIC.COPTD", "TD011"), ('"public"."coptd"', "td011"), ('public."coptd"', "td011"),
                                ('"PUBLIC".coptd', "td011"), ("nope.coptd", "td011"), ('"Coptd"', "td011"),
                                ("information_schema.tables", "table_name")])
    assert [t for t, _ in got] == ["PUBLIC.COPTD", '"public"."coptd"', 'public."coptd"', "information_schema.tables"]
    assert [t for t, _ in got.unresolved] == ['"PUBLIC".coptd', "nope.coptd", '"Coptd"']


# ====================================================================== V3-05／06 視窗

@pytest.mark.parametrize("sql", [
    "SELECT td001, COUNT(*) OVER (ORDER BY td011) AS r FROM coptd",
    "SELECT td001, ntile(1000) OVER (ORDER BY td011) AS r FROM coptd",
    "SELECT td001, COUNT(*) OVER (ORDER BY td011 > 2000) AS r FROM coptd",
    "SELECT x.td001, x.r FROM (SELECT td001, dense_rank() OVER (ORDER BY td011) AS r FROM coptd) x",
])
def test_window_order_partition_masked(sql):
    assert masked_columns(sql, "postgresql", S, ["td001", "r"]) == [1]


@pytest.mark.parametrize("sql", [
    "SELECT td001, COUNT(*) OVER () AS r FROM coptd",
    "SELECT td001, COUNT(td008) OVER (PARTITION BY td001) AS r FROM coptd",
    "SELECT td001, SUM(td008) OVER (PARTITION BY td001 ORDER BY td002) AS r FROM coptd",
])
def test_window_without_sensitive_not_masked(sql):
    assert masked_columns(sql, "postgresql", S, ["td001", "r"]) == []


@pytest.mark.xfail(strict=True, reason="T21V-4 具名視窗（WINDOW w AS (ORDER BY td011)）繞過 V3-05：RANK() OVER w 不遮")
@pytest.mark.parametrize("sql", [
    "SELECT td001, RANK() OVER w AS r FROM coptd WINDOW w AS (ORDER BY td011)",
    "SELECT td001, ROW_NUMBER() OVER (w) AS r FROM coptd WINDOW w AS (PARTITION BY td001 ORDER BY td011)",
])
def test_named_window_masked(sql):
    assert masked_columns(sql, "postgresql", S, ["td001", "r"]) == [1]


# ====================================================================== T20V-1／2、B5 規則覆蓋的方言掃描

FRAG = "ok = 'Y'"


@pytest.mark.xfail(strict=True, reason="T21V-5 PG 的 $tag$ 可用非 ASCII 字母（$é$），_scan 只認 [A-Za-z_]：註解裡的條件讓規則通過")
@pytest.mark.parametrize("dialect", ["postgresql", None])
@pytest.mark.parametrize("tag", ["é", "标"])
def test_non_ascii_dollar_tag_does_not_satisfy_rule(dialect, tag):
    sql = f"SELECT a FROM orders WHERE memo <> ${tag}$'${tag}$ -- ' AND ok = 'Y'"
    assert norm_sql(FRAG, dialect) not in norm_sql(sql, dialect)


@needs_pg
@pytest.mark.parametrize("tag", ["é", "标"])
def test_pg_really_treats_non_ascii_dollar_tag_as_string(tag):
    """證據：PG 把 $é$'$é$ 當字串，後面的 -- 是註解，1 = 0 沒有套用（回一列）。"""
    assert run(PG, f"SELECT 1 AS x WHERE 'a' <> ${tag}$'${tag}$ -- ' AND 1 = 0")[1] == [(1,)]


@pytest.mark.parametrize("sql", [
    "SELECT a FROM orders /* a /* b */ WHERE ok = 'Y' */",
    "SELECT a FROM orders WHERE memo <> E'\\'' -- ' AND ok = 'Y'",
    "SELECT a FROM orders WHERE memo <> $q$'$q$ -- ' AND ok = 'Y'",
    "SELECT cust AS \"ok = 'Y'\" FROM orders",
    "SELECT a FROM orders WHERE memo = 'ok = ''Y''' ",
    "SELECT a FROM orders WHERE memo = $$ok = 'Y'$$",
])
@pytest.mark.parametrize("dialect", ["postgresql", None, "sqlite"])
def test_comment_and_string_tricks_fail_closed(sql, dialect):
    assert norm_sql(FRAG, dialect) not in norm_sql(sql, dialect)


@pytest.mark.parametrize("sql", [
    "SELECT a FROM orders WHERE memo <> U&'\\0027' AND ok = 'Y'",
    "SELECT a FROM orders o /* x */ WHERE o.ok='Y'",
    "SELECT a FROM orders WHERE \"ok\" = 'Y'",
])
def test_real_conditions_still_pass_on_pg(sql):
    assert norm_sql(FRAG, "postgresql") in norm_sql(sql, "postgresql")


@pytest.mark.xfail(strict=True, reason="T21V-6 mysql 方言（sources._DIALECT 有列）用標準掃描：# 註解與 \\' 跳脫讓註解裡的條件通過")
@pytest.mark.parametrize("sql", [
    "SELECT a FROM orders WHERE 1 = 1 # AND ok = 'Y'",
    "SELECT a FROM orders WHERE memo <> '\\'' -- ' AND ok = 'Y'",
])
def test_mysql_comment_tricks_fail_closed(sql):
    assert norm_sql(FRAG, "mysql") not in norm_sql(sql, "mysql")


# ====================================================================== V3-10 授權檔

def _bump(p: Path):
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 7_000_000_000))


def test_empty_users_list_fails_closed(tmp_path):
    p = _auth(tmp_path / "a.yaml", [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["core"]}])
    t = AuthTable.load(p)
    assert t.verify("t-a").name == "a"
    p.write_text("users: []\n", encoding="utf-8")
    _bump(p)
    assert t.verify("t-a") is None


@pytest.mark.xfail(strict=True, reason="T21V-7 users:（null）或整份清空：仍「沿用上一版」，所有 token 照樣有效（V3-10 的同一個意圖）")
@pytest.mark.parametrize("content", ["users:\n", "", "# 全部撤銷\n"])
def test_null_or_blank_users_fails_closed(tmp_path, content):
    p = _auth(tmp_path / "a.yaml", [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["core"]}])
    t = AuthTable.load(p)
    assert t.verify("t-a").name == "a"
    p.write_text(content, encoding="utf-8")
    _bump(p)
    assert t.verify("t-a") is None


def test_typo_in_users_still_keeps_previous(tmp_path):
    """D-044 的設計保留：有內容但打錯（不是空的）時沿用上一版。"""
    p = _auth(tmp_path / "a.yaml", [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["core"]}])
    t = AuthTable.load(p)
    p.write_text("users:\n  - name: a\n    token_sha256: [\n", encoding="utf-8")
    _bump(p)
    assert t.verify("t-a").name == "a"

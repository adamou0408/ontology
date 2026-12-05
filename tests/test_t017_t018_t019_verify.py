"""T-017／T-018／T-019 獨立驗收（對抗測試）。

- 通過的測試＝完成條件在對抗輸入下仍成立（回歸保護）。
- strict xfail＝確認的缺陷（ID 對應 /tmp/.../t171819_verify.md 的問題表；修好後拿掉 xfail）。

PostgreSQL erp_mock 只讀（連不上就 skip）；不建角色、不改權限；欄位權限的「讀不到」情境用 monkeypatch。
"""
import logging
import sqlite3
from datetime import date
from pathlib import Path

import pytest
import yaml

from semantic_mcp import Store, deploy, sources
from semantic_mcp.auth import AuthTable, ToolHook, hash_token
from semantic_mcp.compute import Computer
from semantic_mcp.governance import Governance
from semantic_mcp.masking import masked_columns
from semantic_mcp.server import Tools
from semantic_mcp.sources import readable_columns, run, safe_error, time_bound
from test_governance import gov, setup
from test_store import write
from test_t012_verify import _auth
from test_t015_safety import _PgErr, _wrapped
from test_t017 import rows, two  # noqa: F401  (two 是 fixture)

ROOT = Path(__file__).resolve().parent.parent
PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"
OK = {"status": "approved"}
S = {"td011"}


def _pg_ok() -> bool:
    try:
        run(PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


needs_pg = pytest.mark.skipif(not _pg_ok(), reason="PostgreSQL mock 沒有啟動")


# ====================================================================== T-019 遮罩：新的繞法都要遮

@pytest.mark.parametrize("sql,cols,want", [
    ("SELECT x.v FROM coptc c, LATERAL (SELECT d.td011 AS v FROM coptd d WHERE d.td001 = c.tc001 LIMIT 1) x",
     ["v"], [0]),
    ("SELECT v.a FROM (VALUES ((SELECT max(td011) + 0 FROM coptd))) v(a)", ["a"], [0]),
    ("SELECT l.v FROM coptd d, LATERAL (VALUES (d.td011 * 1)) AS l(v)", ["v"], [0]),
    ("WITH RECURSIVE r(n, v) AS (SELECT 1, td011 FROM coptd UNION ALL SELECT n + 1, v FROM r WHERE n < 1) "
     "SELECT n, v FROM r", ["n", "v"], [1]),
    ("SELECT SUM(td011) OVER (PARTITION BY td001, td002, td003) AS s FROM coptd", ["s"], [0]),
    ("SELECT DISTINCT ON (td011) td001 AS k, td011 + 0 AS z FROM coptd", ["k", "z"], [1]),
    ("SELECT jsonb_build_object('p', td011) AS j FROM coptd", ["j"], [0]),
    ("SELECT (td011, 0) > (100, 0) AS b FROM coptd", ["b"], [0]),
    ("SELECT string_to_array(td011::text, '.') AS a FROM coptd", ["a"], [0]),
    ("SELECT s FROM coptd d, regexp_split_to_table(d.td011::text, '') s", ["s"], [0]),
    ("SELECT regexp_split_to_table(td011::text, '') AS s FROM coptd", ["s"], [0]),
    ("SELECT td011(d) AS p FROM coptd d", ["p"], [0]),                  # PG 函式寫法的欄位參照
    ("SELECT (r).f1 AS p FROM (SELECT ROW(td011, 1) AS r FROM coptd) s", ["p"], [0]),
    ("SELECT x FROM (TABLE coptd) x", ["x"], [0]),
    ("SELECT g FROM generate_series(1, (SELECT max(td011)::int FROM coptd)) g", ["g"], [0]),
    ("SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY td011) AS m FROM coptd", ["m"], [0]),
    ("SELECT td001 AS k FROM coptd UNION ALL SELECT td011::text FROM coptd", ["k"], [0]),
    ("WITH a(x) AS (SELECT td011 FROM coptd) SELECT b.x FROM a b", ["x"], [0]),
])
def test_new_masking_bypasses_are_masked(sql, cols, want):
    assert masked_columns(sql, "postgresql", S, cols) == want


# 過度遮罩：由非機密日期衍生的月份、日曆（generate_series、遞迴 CTE、VALUES、unnest）不遮
@pytest.mark.parametrize("sql,cols", [
    ("SELECT m.month, COALESCE(x.amt, 0) AS amt FROM (SELECT to_char(g, 'YYYYMM') AS month FROM "
     "generate_series('2026-06-01'::date, '2026-11-01', '1 month') g) m LEFT JOIN (SELECT substr(tc003, 1, 6) AS month, "
     "SUM(td011 * td008) AS amt FROM coptd JOIN coptc ON tc001 = td001 GROUP BY 1) x USING (month)", ["month", "amt"]),
    ("WITH RECURSIVE cal(d) AS (SELECT date '2026-06-01' UNION ALL SELECT (d + interval '1 month')::date FROM cal "
     "WHERE d < '2026-11-01') SELECT to_char(cal.d, 'YYYYMM') AS m, SUM(td011) AS s FROM cal LEFT JOIN coptc "
     "ON substr(tc003, 1, 6) = to_char(cal.d, 'YYYYMM') LEFT JOIN coptd ON td001 = tc001 GROUP BY 1", ["m", "s"]),
    ("SELECT v.m, SUM(td011) AS s FROM (VALUES ('202610'), ('202611')) v(m) LEFT JOIN coptc ON substr(tc003, 1, 6) = v.m "
     "LEFT JOIN coptd ON td001 = tc001 GROUP BY 1", ["m", "s"]),
    ("SELECT m, SUM(td011) AS s FROM unnest(ARRAY['202610', '202611']) m LEFT JOIN coptc ON substr(tc003, 1, 6) = m "
     "LEFT JOIN coptd ON td001 = tc001 GROUP BY 1", ["m", "s"]),
    ("SELECT to_char(generate_series, 'YYYYMM') AS m FROM generate_series('2026-10-01'::date, '2026-11-01', '1 month')",
     ["m"]),
    ("SELECT date_trunc('month', to_date(tc003, 'YYYYMMDD')) AS m, SUM(td011 * td008) AS s FROM coptd "
     "JOIN coptc ON tc001 = td001 GROUP BY 1", ["m", "s"]),
    ("SELECT l.mon, SUM(d.td011) AS s FROM coptd d JOIN coptc c ON c.tc001 = d.td001, "
     "LATERAL (SELECT substr(c.tc003, 1, 6) AS mon) l GROUP BY 1", ["mon", "s"]),
])
def test_calendar_months_not_over_masked(sql, cols):
    assert masked_columns(sql, "postgresql", S, cols) == []


@pytest.mark.xfail(strict=True, reason="V3-05：視窗的 ORDER BY／PARTITION BY 用到機密欄位時不遮（RANK 洩漏排序；D-034 列了視窗函式）")
def test_window_order_by_sensitive_is_masked():
    assert masked_columns("SELECT td001, RANK() OVER (ORDER BY td011) AS r FROM coptd", "postgresql", S,
                          ["td001", "r"]) == [1]


@pytest.mark.xfail(strict=True, reason="V3-06：COUNT(*) OVER (…) 在沒有機密欄位的表上也被遮（過度遮罩）")
def test_count_star_window_on_plain_table_not_masked():
    sql = "SELECT substr(tc003, 1, 6) AS m, COUNT(*) OVER (PARTITION BY substr(tc003, 1, 6)) AS n FROM coptc"
    assert masked_columns(sql, "postgresql", S, ["m", "n"]) == []


# ====================================================================== T-019 safe_error：錯誤訊息不帶資料數字

@pytest.mark.xfail(strict=True, reason="V3-01：XX000（內部錯誤）訊息的數字沒去掉；pg_describe_object(td011::int,0,0) 帶出機密值")
@pytest.mark.parametrize("msg", ["unrecognized object class: 1771000", "could not open relation with OID 17710"])
def test_internal_errors_carry_no_data_numbers(msg):
    out = safe_error(_wrapped(_PgErr(msg, "XX000"), "SELECT pg_describe_object((td011*100)::int, 0, 0) FROM coptd"))
    body = out.split("（SQLSTATE")[0]
    assert not any(ch.isdigit() for ch in body), out


@needs_pg
@pytest.mark.xfail(strict=True, reason="V3-01：真實 PG 上用 pg_describe_object 從 WHERE 子句讀出機密單價")
def test_internal_error_leak_end_to_end():
    logging.disable(logging.WARNING)
    try:
        t = Tools(Store(ROOT / "semantics"), "core", today="2026-12-01")
        exact = run(PG, "SELECT (td011 * 100)::int FROM coptd WHERE td011 IS NOT NULL ORDER BY td001, td002, td003 "
                        "LIMIT 1")[1][0][0]
        r = t.query("SELECT 1 AS x FROM (SELECT * FROM coptd WHERE td011 IS NOT NULL ORDER BY td001, td002, td003 "
                    "LIMIT 1) d WHERE pg_describe_object((td011 * 100)::int, 0, 0) IS NULL")
    finally:
        logging.disable(logging.NOTSET)
    assert str(exact) not in r.get("error", ""), r


# ====================================================================== T-019 啟動時欄位權限檢查

def _pg_sem(tmp_path: Path, physical: str) -> Tools:
    r = tmp_path / "sem"
    write(r, "p/package.yaml", {"description": "x"})
    write(r, "p/sources/pg.yaml", {"name": "pg", "type": "database", "dialect": "postgresql", "url_env": "V3_PG_URL",
                                   "dev_url": PG, **OK})
    write(r, "p/tables/lines.yaml", {"name": "明細", "source": "pg", "physical": physical, "grain": "一筆",
                                     "keys": ["td001"], **OK})
    write(r, "p/fields/price.yaml", {"name": "單價", "table": "lines", "column": "td011", "meaning": "m",
                                     "sensitivity": "confidential", **OK})
    return Tools(Store(r), "p")


@needs_pg
def test_startup_check_real_pg_lowercase(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("V3_PG_URL", PG)
    monkeypatch.delenv("SEMANTIC_ALLOW_SENSITIVE_READ", raising=False)
    bad = deploy.check_sensitive_reads(_pg_sem(tmp_path, "coptd"))
    assert len(bad) == 1 and "coptd.td011" in bad[0]


@needs_pg
@pytest.mark.xfail(strict=True, reason="V3-03：表名大小寫不同（或帶 schema）時 to_regclass(quote_ident(…)) 找不到 → 當成讀不到 → 放行（fail open）")
@pytest.mark.parametrize("physical", ["COPTD", "public.coptd"])
def test_startup_check_fails_closed_when_table_not_resolved(tmp_path, monkeypatch, physical):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("V3_PG_URL", PG)
    monkeypatch.delenv("SEMANTIC_ALLOW_SENSITIVE_READ", raising=False)
    assert deploy.check_sensitive_reads(_pg_sem(tmp_path, physical)) != []


def test_startup_check_connection_error_only_warns(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("V3_PG_URL", "postgresql+psycopg://x@nowhere/db")

    def boom(url, cols):
        raise OSError("connection refused host=secret.example port=5432")
    monkeypatch.setattr(sources, "readable_columns", boom)
    assert deploy.check_sensitive_reads(_pg_sem(tmp_path, "coptd")) == []
    err = capsys.readouterr().err
    assert "連不上" in err and "secret.example" not in err


# ====================================================================== T-018 授權檔 fail closed

def test_auth_file_deleted_dir_or_unreadable_fails_closed(tmp_path, monkeypatch):
    p = _auth(tmp_path / "auth.yaml", [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["*"]}])
    good = p.read_text(encoding="utf-8")
    t = AuthTable.load(p)
    assert t.verify("t-a").name == "a"
    p.unlink()
    assert t.verify("t-a") is None and t.lookup("a") is None
    p.mkdir()                                            # 換成目錄：讀不到 → 仍關閉
    assert t.verify("t-a") is None
    p.rmdir()
    p.write_text("users: [", encoding="utf-8")          # 回來但是壞檔：沿用「上一版」＝空表
    assert t.verify("t-a") is None
    _auth(p, [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["*"]}])
    assert t.verify("t-a").name == "a"                  # 好檔回來就恢復
    real = Path.read_text

    def deny(self, *a, **k):
        if self == p:
            raise PermissionError("denied")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", deny)
    _auth(p, [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["*"]}])
    assert t.verify("t-a") is None
    assert good


# ====================================================================== T-018 讀取權限涵蓋指名參數

@pytest.fixture
def sales_hook(tmp_path):
    root = setup(tmp_path)
    p = _auth(tmp_path / "auth.yaml", [{"name": "sam", "token_sha256": hash_token("t-sam"), "read": ["sales"]}])
    return ToolHook("sales", None, AuthTable.load(p), Governance(root, "sales", user=None))


@pytest.mark.parametrize("tool,args", [
    ("get", {"id": "core.orders"}), ("get", {"id": "orders"}), ("impact", {"id": "core.intake"}),
    ("collect", {"doc_id": "core.x"}), ("compute", {"metric": "core.intake"}),
    ("compute", {"metric": "sales_x", "ratio_to": "core.intake"}), ("list_dimensions", {"metric": "core.intake"}),
    ("fanout", {"fn": "core.all_orders", "inputs": {}}),
    ("fanout", {"fn": "sales_fn", "inputs": {}, "target": "core.orders_by_cust"}),
    ("search", {"text": "x", "package": "core"}),
])
def test_named_object_args_into_unreadable_import_are_denied(sales_hook, tool, args):
    assert sales_hook.check(tool, args, "sam")["denied"]


@pytest.mark.xfail(strict=True, reason="V3-04：describe_source／profile 的 table、source 參數不檢查讀取權；"
                                       "get(core.orders) 被擋但 describe_source(table=core.orders) 回全部欄位語意")
@pytest.mark.parametrize("tool,args", [
    ("describe_source", {"table": "core.orders"}),
    ("profile", {"source": "core.db", "table": "core.orders"}),
])
def test_table_and_source_args_into_unreadable_import_are_denied(sales_hook, tool, args):
    assert (sales_hook.check(tool, args, "sam") or {}).get("denied")


# ====================================================================== T-018 沒有題目時不得核可生效中物件

@pytest.mark.parametrize("kind,id,patch", [
    ("table", "orders", {"grain": "一張訂單（改）"}),
    ("field", "order_cust", {"meaning": "改過"}),
])
def test_live_structural_change_needs_questions(tmp_path, kind, id, patch):
    root = setup(tmp_path)
    write(root, "core/package.yaml", {"approvals_required": 1})
    (tmp_path / "eval/questions.yaml").unlink()
    assert gov(root, "carol").update(id, patch)["ok"]
    r = gov(root, "bob").approve(id)
    assert r["ok"] is False and "驗收題" in r["error"], r


def test_live_delete_needs_questions(tmp_path):
    root = setup(tmp_path)
    write(root, "core/package.yaml", {"approvals_required": 1})
    (tmp_path / "eval/questions.yaml").write_text("questions: [", encoding="utf-8")   # 壞檔也不能當「沒有題目」
    g = gov(root, "carol")
    res = g.propose("codeset", "region", {"name": "地區", "values": [{"code": "N", "label": "北"}]})
    assert res["ok"]
    r = gov(root, "bob").approve("region")
    assert r["ok"] is False, r                         # 題目檔壞掉：連新物件都不放行（fail closed）


# ====================================================================== T-017 compute 不跨 Source

def test_cross_source_refused_in_every_entry(two):
    c, _ = two
    for kw in ({"group_by": ["cust_region"], "fill_zero": True},
               {"group_by": ["store_city"], "filters": {"cust_region": "北區"}},
               {"group_by": ["cust_region"], "via": ["order_customer"]},
               {"group_by": ["cust_region"], "period": "202611", "compare": "202610"}):
        r = c.compute("sales", **kw)
        assert "error" in r and "分兩次 compute" in r["error"], (kw, r)
    ld = c.list_dimensions("sales")
    assert not any(d.get("field", "").startswith("biz.cust") for d in ld["dimensions"])


def test_string_timestamp_compare_period(two):
    c, _ = two
    r = c.compute("sales", period="202611", compare="202610")
    assert rows(r) == [[1110.0, 1.0, 1109.0, 1109.0]]


@pytest.mark.xfail(strict=True, reason="V3-07：格式前面有時分秒（'hh:mm:ss YYYY-MM-DD'）時，邊界把格式字串當字面值")
def test_time_bound_rejects_time_prefix_format():
    with pytest.raises(ValueError):
        time_bound("sqlite", date(2026, 11, 1), "hh:mm:ss YYYY-MM-DD")


# ====================================================================== snapshot＋period（D-037；lifecycle-guide 階段 9）

@pytest.fixture
def snap(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    db = tmp_path / "c.db"
    con = sqlite3.connect(db)
    con.executescript("""
        create table visits(id integer, pt text, d text);
        insert into visits values (1,'P1','2026-06-10'),(2,'P2','2026-08-01'),(3,'P3','2026-10-05'),
          (4,'P1','2026-10-20'),(5,'P4','2026-11-15'),(6,'P5','2026-03-01'),(7,'P6','2026-09-15');
    """)
    con.commit()
    con.close()
    r = tmp_path / "sem"
    write(r, "c/package.yaml", {"description": "x"})
    write(r, "c/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "dev_url": f"sqlite:///{db}",
                                   **OK})
    write(r, "c/types/ymd.yaml", {"name": "日", "format": "YYYY-MM-DD", **OK})
    write(r, "c/tables/visits.yaml", {"name": "看診", "source": "db", "physical": "visits", "grain": "一筆",
                                      "keys": ["id"], **OK})
    write(r, "c/fields/visit_d.yaml", {"name": "看診日", "table": "visits", "column": "d", "meaning": "m",
                                       "semantic_type": "ymd", **OK})
    write(r, "c/metrics/active.yaml", {
        "name": "活躍病人", "source": "db", "time_field": "visit_d", "uses": ["visits"], "value_column": "pt",
        "aggregate": "count_distinct", "additivity": "snapshot",
        "sql": "SELECT v.pt, v.d FROM visits v WHERE v.d >= date(:as_of, 'start of month', '-6 months') "
               "AND v.d < date(:as_of, 'start of month')",
        "outputs": [{"column": "pt"}, {"column": "d", "type": "ymd"}],
        "definition": "最近 6 個完整月有看診", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], **OK})
    s = Store(r)
    assert s.errors() == [], s.errors()
    return s


def test_snapshot_without_period_uses_today(snap):
    assert rows(Computer(snap, "c", today="2026-12-01").compute("active")) == [[5]]   # P1 P2 P3 P4 P6（6～11 月）


@pytest.mark.xfail(strict=True, reason="V3-02：snapshot 指標給 period 時，仍用今天當 :as_of 再依時間欄篩列，"
                                       "得到「窗內且在該期有紀錄」的數（2），不是期末的存量（3），也沒有警告")
def test_snapshot_with_period_refuses_or_evaluates_at_period_end(snap):
    r = Computer(snap, "c", today="2026-12-01").compute("active", period="202610")
    at_end = rows(Computer(snap, "c", today="2026-10-31").compute("active"))   # 期末那天的存量：P1 P2 P6
    assert at_end == [[3]]
    assert "error" in r or r["rows"] == at_end, r


# ====================================================================== SaaS 範例（lead 追加）：過度遮罩與 snapshot

SAAS = ROOT / "examples" / "saas" / "semantics"
SAAS_PG = "postgresql+psycopg://dev:dev@localhost/saas_mock"


def _saas_metrics():
    out = []
    for f in sorted((SAAS / "saas" / "metrics").glob("*.yaml")):
        d = yaml.safe_load(f.read_text(encoding="utf-8"))
        if d.get("sql") and d.get("outputs"):
            out.append((f.stem, d["sql"], [o["column"] for o in d["outputs"]]))
    return out


@pytest.mark.parametrize("name,sql,cols", _saas_metrics(), ids=[m[0] for m in _saas_metrics()])
def test_saas_metric_outputs_not_over_masked(name, sql, cols):
    """SaaS 專家回報的 month_end／snapshot_date／aging_bucket／movement_type 被遮：T-019 前的遮罩（generate_series 別名
    被當成受污染表函式，整列參照）。HEAD 已修好；這裡鎖住：只有 billing_email 是 pii，指標輸出與常見包法都不遮。"""
    s = {"billing_email"}
    assert masked_columns(sql, "postgresql", s, cols) == []
    k = cols[0]
    for wrapped, wc in [
        (f"SELECT {k} AS k, sum(value) AS v FROM ({sql}) q GROUP BY 1", ["k", "v"]),
        (f"SELECT a.k, a.v * 100.0 / NULLIF(b.v, 0) AS r FROM (SELECT {k} AS k, sum(value) v FROM ({sql}) q GROUP BY 1) a "
         f"JOIN (SELECT {k} AS k, sum(value) v FROM ({sql}) q2 GROUP BY 1) b ON a.k = b.k", ["k", "r"]),
        (f"WITH t AS (SELECT {k} AS k, sum(value) AS d FROM ({sql}) q GROUP BY 1) "
         "SELECT t1.k, t1.d - t0.d AS diff FROM t t1 JOIN t t0 ON t0.k < t1.k", ["k", "diff"]),
    ]:
        assert masked_columns(wrapped, "postgresql", s, wc) == [], wrapped[:80]


def _saas_ok() -> bool:
    try:
        run(SAAS_PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture
def saas(monkeypatch):
    if not SAAS.exists() or not _saas_ok():
        pytest.skip("SaaS 範例或 saas_mock 不在")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    store = Store(SAAS)
    if any(store.objects.get(f"saas.{m}") is None or store.objects[f"saas.{m}"].status != "approved"
           for m in ("mrr", "paying_customers", "churned_customers")):
        pytest.skip("這個版本的 SaaS 範例指標還沒核可（0f29dd7 之後才核可）")
    return Tools(store, "saas", today="2026-12-01")


@pytest.mark.xfail(strict=True, reason="V3-02：snapshot 指標給多個月的 period 會把每月月底的存量加總（mrr 2026Q3 ≈ 三個月 MRR 之和）")
@pytest.mark.parametrize("metric", ["mrr", "paying_customers"])
def test_saas_snapshot_quarter_is_not_summed(saas, metric):
    q = saas.compute(metric=metric, period="2026Q3")
    sep = saas.compute(metric=metric, period="2026-09")          # 期末（9 月底）的存量
    assert "error" in q or q["rows"] == sep["rows"], (q.get("rows"), sep.get("rows"))


def test_saas_flow_metric_quarter_is_sum_of_months(saas):
    """記錄現況（不是缺陷斷言）：churned_customers 的季值＝月值相加（74）；手冊的季流失＝季初、季末直接比（71）。
    compute 沒有「跨期不可加」的標記可依循，見報告 V3-08（建議新增 additivity 值，由 lead 決定）。"""
    q = rows(saas.compute(metric="churned_customers", period="2026Q3"))[0][0]
    ms = [rows(saas.compute(metric="churned_customers", period=p))[0][0] for p in ("2026-07", "2026-08", "2026-09")]
    assert q == sum(ms)

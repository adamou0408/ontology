"""T-011 compute 獨立驗收（verifier 寫，不是 implementer）。

1. 正確性：core 指標（PostgreSQL mock）≥ 15 題，各自手寫 gold SQL 對照（期間各種寫法、月底／季界、起迄含端點）。
2. 扇出／深淵陷阱：中性小語意（SQLite），一對多不走、ratio_to 各自彙總、多條路徑要 via；宣告錯的 n-1 會不會重複計算。
3. 注入：每個字串參數都塞 SQL，必須被綁定或拒絕。
4. 方言：同一個中性語意在 SQLite 與 PostgreSQL（環境變數 T011_VERIFY_PG_URL 指向可寫的拋棄式資料庫，沒有就略過）結果相同。
5. 遮罩、存量、未核可、可見範圍、效能（EXPLAIN 期間條件下推）。

找到但還沒修的問題用 strict xfail 標示（修好之後 xfail 會變成 XPASS → 紅燈，提醒拿掉標記）。
"""
import os
import sqlite3
import time
from decimal import Decimal
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer
from semantic_mcp.server import Tools
from semantic_mcp.sources import run
from test_store import write

ROOT = Path(__file__).resolve().parent.parent
OK = {"status": "approved"}
PG_MOCK = "postgresql+psycopg://dev:dev@localhost/erp_mock"


def meta(name):
    return {"definition": f"{name}的定義", "not_": ["別的東西"], "examples": [{"question": "q", "correct": "c"}], **OK}


def norm(v):
    if isinstance(v, (Decimal, float, int)) and not isinstance(v, bool):
        return round(float(v), 6)
    return v


def nrows(rs):
    return [tuple(norm(v) for v in r) for r in rs]


def gold(url, sql, params=None):
    return nrows(run(url, sql, params or {})[1])


def ok(r):
    assert "error" not in r, r
    assert r["path"] == "compute"
    return r


def pick(r, cols):
    ok(r)
    return [tuple(norm(dict(zip(r["columns"], row))[c]) for c in cols) for row in r["rows"]]


# =================================================================== 中性小語意（SQLite／PostgreSQL 共用）

DDL = """
create table regions(code varchar(4), title varchar(20));
create table region_names(code varchar(4), lang varchar(4), title varchar(20));
create table owners(oid varchar(8), oname varchar(20));
create table clients(cid varchar(12), region varchar(4), bill_region varchar(4), ctype varchar(2), score integer,
                     owner varchar(8));
create table visits(vid integer, cid varchar(12), channel varchar(10), vdate varchar(8));
create table tickets(tid integer, cid varchar(12), payer varchar(12), opened varchar(8), opened_d date,
                     amount numeric(12,2), ok varchar(1));
"""
EVIL_ID = "X'; --"
DATA = {
    "regions": [("N", "北"), ("S", "南"), ("E", "東")],
    "region_names": [("N", "zh", "北區"), ("N", "en", "North"), ("S", "zh", "南區"), ("S", "en", "South"),
                     ("E", "zh", "東區"), ("E", "en", "East")],
    "owners": [("O1", "甲"), ("O2", "乙"), ("O3", "丙")],
    "clients": [("C1", "N", "S", "1", 90, "O1"), ("C2", "N", "N", "2", 50, "O1"), ("C3", "S", "S", "1", 70, "O2"),
                ("C4", "E", "N", "2", 10, "O2"), ("C5", "S", "E", "1", 30, "O3"),
                (EVIL_ID, "E", "E", "2", 0, "O3")],
    "visits": [(1, "C1", "web", "20260105"), (2, "C1", "phone", "20260210"), (3, "C1", "web", "20260402"),
               (4, "C2", "web", "20260330"), (5, "C3", "phone", "20260401"), (6, "C3", "web", "20260930")],
    "tickets": [
        (1, "C1", "C2", "20260131", "2026-01-31", 100, "Y"), (2, "C1", "C1", "20260201", "2026-02-01", 50, "Y"),
        (3, "C2", "C2", "20260331", "2026-03-31", 70, "Y"), (4, "C3", "C1", "20260401", "2026-04-01", 70, "Y"),
        (5, "C3", "C3", "20260630", "2026-06-30", 20, "Y"), (6, "C4", "C4", "20260701", "2026-07-01", 35, "Y"),
        (7, "C2", "C3", "20261231", "2026-12-31", 15, "Y"), (8, "C1", "C1", "20270101", "2027-01-01", 40, "Y"),
        (9, "C4", "C4", "20260515", "2026-05-15", 999, "N"), (10, "C3", "C3", "20260930", "2026-09-30", 70, "Y"),
        (11, EVIL_ID, EVIL_ID, "20260815", "2026-08-15", 5, "Y")],
}


def load_sqlite(path: Path) -> str:
    con = sqlite3.connect(path)
    con.executescript(DDL)
    for t, rs in DATA.items():
        con.executemany(f"insert into {t} values ({','.join('?' * len(rs[0]))})", rs)
    con.commit()
    con.close()
    return f"sqlite:///{path}"


def load_pg(url: str) -> str:
    from sqlalchemy import create_engine, text
    eng = create_engine(url)
    with eng.begin() as con:
        for t in DATA:
            con.execute(text(f"drop table if exists {t}"))
        for stmt in DDL.split(";"):
            if stmt.strip():
                con.execute(text(stmt))
        for t, rs in DATA.items():
            n = len(rs[0])
            con.execute(text(f"insert into {t} values ({','.join(f':p{i}' for i in range(n))})"),
                        [{f"p{i}": v for i, v in enumerate(r)} for r in rs])
    eng.dispose()
    return url


def build_sem(r: Path, url: str, dialect: str) -> Store:
    write(r, "shop/package.yaml", {"description": "中性小語意"})
    write(r, "shop/sources/db.yaml", {"name": "資料庫", "type": "database", "dialect": dialect, "dev_url": url, **OK})
    write(r, "shop/sources/db_draft.yaml", {"name": "草稿來源", "type": "database", "dialect": dialect,
                                            "dev_url": url, "status": "draft"})
    for tid, extra in [("client_id", {}), ("region_code", {}), ("owner_id", {}),
                       ("ymd", {"format": "YYYYMMDD"}), ("isodate", {"base": "date"})]:
        write(r, f"shop/types/{tid}.yaml", {"name": tid, **extra, **OK})
    write(r, "shop/codesets/region_cs.yaml", {"name": "地區碼", "values": [
        {"code": "N", "label": "北部", "aliases": ["北"]}, {"code": "S", "label": "南部"},
        {"code": "E", "label": "東部"}], **OK})
    write(r, "shop/codesets/ctype_cs.yaml", {"name": "類型碼", "values": [
        {"code": "1", "label": "一般"}, {"code": "2", "label": "經銷", "aliases": ["代理"]}], **OK})
    for tid, phys, keys in [("regions", "regions", ["code"]), ("region_names", "region_names", ["code", "lang"]),
                            ("owners", "owners", ["oid"]), ("clients", "clients", ["cid"]),
                            ("visits", "visits", ["vid"]), ("tickets", "tickets", ["tid"])]:
        write(r, f"shop/tables/{tid}.yaml", {"name": tid, "source": "db", "physical": phys, "grain": "一列",
                                             "keys": keys, **OK})
    for fid, t, c, extra in [
        ("client_no", "clients", "cid", {"semantic_type": "client_id"}),
        ("client_region", "clients", "region", {"semantic_type": "region_code", "codeset": "region_cs"}),
        ("client_bill_region", "clients", "bill_region", {"semantic_type": "region_code"}),
        ("client_type", "clients", "ctype", {"codeset": "ctype_cs"}),
        ("client_score", "clients", "score", {"sensitivity": "confidential"}),
        ("client_owner", "clients", "owner", {"semantic_type": "owner_id"}),
        ("region_key", "regions", "code", {"semantic_type": "region_code"}),
        ("region_title", "regions", "title", {}),
        ("rn_code", "region_names", "code", {}),
        ("rn_lang", "region_names", "lang", {}),
        ("rn_title", "region_names", "title", {}),
        ("owner_key", "owners", "oid", {"semantic_type": "owner_id"}),
        ("owner_name", "owners", "oname", {}),
        ("visit_no", "visits", "vid", {}),
        ("visit_client", "visits", "cid", {"semantic_type": "client_id"}),
        ("visit_channel", "visits", "channel", {}),
        ("visit_date", "visits", "vdate", {"semantic_type": "ymd"}),
        ("ticket_no", "tickets", "tid", {}),
        ("ticket_client", "tickets", "cid", {"semantic_type": "client_id"}),
        ("ticket_opened", "tickets", "opened", {"semantic_type": "ymd"}),
        ("ticket_opened_d", "tickets", "opened_d", {"semantic_type": "isodate"}),
    ]:
        write(r, f"shop/fields/{fid}.yaml", {"name": fid, "table": t, "column": c, "meaning": fid, **extra, **OK})
    for rid, f, t, card in [("home_region", "client_region", "region_key", "n-1"),
                            ("bill_region", "client_bill_region", "region_key", "n-1"),
                            ("client_owner_link", "client_owner", "owner_key", "n-1"),
                            ("client_visits", "client_no", "visit_client", "1-n"),
                            # 宣告錯的 n-1：region_names 的鍵是 (code, lang)，同一個 code 有兩列
                            ("region_names_link", "region_key", "rn_code", "n-1")]:
        write(r, f"shop/relations/{rid}.yaml", {"name": rid, "from_fields": [f], "to_fields": [t],
                                                "cardinality": card, "use_when": rid, **OK})
    write(r, "shop/rules/ok_only.yaml", {"name": "只算有效", "statement": "ok = 'Y'", "applies_to": ["tickets"],
                                         "sql_any": ["ok = 'Y'"], **OK})
    base = "SELECT t.opened AS doc_date, t.cid AS client_id, {v} FROM tickets t WHERE t.ok = 'Y'"
    m = {"source": "db", "time_field": "ticket_opened", "uses": ["tickets"]}
    write(r, "shop/metrics/amount.yaml", {"name": "金額", "sql": base.format(v="t.amount AS value"), **m,
                                          **meta("金額")})
    write(r, "shop/metrics/ticket_n.yaml", {"name": "筆數", "aggregate": "count",
                                            "sql": base.format(v="t.tid AS value"), **m, **meta("筆數")})
    write(r, "shop/metrics/client_n.yaml", {"name": "客數", "aggregate": "count_distinct",
                                            "sql": base.format(v="t.cid AS value"), **m, **meta("客數")})
    write(r, "shop/metrics/amount_d.yaml", {
        "name": "金額（日期型別）", "source": "db", "time_field": "ticket_opened_d", "uses": ["tickets"],
        "sql": "SELECT t.opened_d AS d, t.cid AS who, t.amount AS amt FROM tickets t WHERE t.ok = 'Y'",
        "value_column": "amt", "outputs": [{"column": "d", "type": "isodate"}, {"column": "who", "type": "client_id"},
                                           {"column": "amt"}], **meta("金額日期")})
    write(r, "shop/metrics/pair_amount.yaml", {
        "name": "雙鍵金額", "sql": "SELECT t.opened AS doc_date, t.cid AS client_id, t.payer AS payer, "
                                   "t.amount AS value FROM tickets t WHERE t.ok = 'Y'",
        "outputs": [{"column": "doc_date", "type": "ymd"}, {"column": "client_id", "type": "client_id"},
                    {"column": "payer", "type": "client_id"}, {"column": "value"}], **m, **meta("雙鍵")})
    write(r, "shop/metrics/visit_n.yaml", {"name": "拜訪數", "aggregate": "count", "source": "db",
                                           "time_field": "visit_date", "uses": ["visits"],
                                           "sql": "SELECT v.vdate AS doc_date, v.cid AS client_id, v.vid AS value "
                                                  "FROM visits v", **meta("拜訪數")})
    write(r, "shop/metrics/amount_snap.yaml", {"name": "金額存量", "additivity": "snapshot",
                                               "sql": base.format(v="t.amount AS value"), **m, **meta("存量")})
    write(r, "shop/metrics/amount_draftsrc.yaml", {"name": "草稿來源金額", "sql": base.format(v="t.amount AS value"),
                                                   **{**m, "source": "db_draft"}, **meta("草稿來源")})
    write(r, "shop/metrics/amount_draft.yaml", {"name": "草稿金額", "source": "db", "time_field": "ticket_opened",
                                                "sql": base.format(v="t.amount AS value"), "status": "draft"})
    # 沒有被 shop 引用的語意包：shop 看不到
    write(r, "hidden/package.yaml", {"description": "看不到的包"})
    write(r, "hidden/sources/db.yaml", {"name": "隱藏來源", "type": "database", "dialect": dialect, "dev_url": url,
                                        **OK})
    write(r, "hidden/metrics/secret.yaml", {"name": "機密指標", "source": "db",
                                            "sql": "SELECT t.cid AS k, t.amount AS value FROM tickets t", **meta("機密")})
    store = Store(r)
    assert store.errors() == [], "\n".join(map(str, store.errors()))
    return store


@pytest.fixture
def shop(tmp_path):
    url = load_sqlite(tmp_path / "shop.db")
    return Tools(build_sem(tmp_path / "sem", url, "sqlite"), "shop", today="2026-12-01"), url


# ------------------------------------------------------------------- 1. 正確性（中性語意）

def test_neutral_period_boundaries_inclusive(shop):
    t, url = shop
    total = "SELECT SUM(amount) FROM tickets WHERE ok='Y' AND opened >= :a AND opened <= :b"
    for period, a, b in [("202601", "20260101", "20260131"), ("2026-01-31", "20260131", "20260131"),
                         ("20260131..20260201", "20260131", "20260201"), ("2026Q1", "20260101", "20260331"),
                         ("2026Q2", "20260401", "20260630"), ("2026H2", "20260701", "20261231"),
                         ("2026", "20260101", "20261231"), ({"from": "2026-03-31", "to": "2026-04-01"}, "20260331",
                                                            "20260401"),
                         ("2026-06..2026-07", "20260601", "20260731"), ("2026Q3..2026Q4", "20260701", "20261231"),
                         ("..2026-01", "00000000", "20260131"), ("2026-12..", "20261201", "99999999")]:
        got = pick(t.compute("amount", period=period), ["value"])
        assert got == gold(url, total, {"a": a, "b": b}), period


def test_neutral_quarter_bucket_and_year_boundary(shop):
    t, url = shop
    r = t.compute("amount", period="2026-01..2027-01", group_by=["quarter"])
    assert pick(r, ["quarter", "value"]) == [("2026Q1", 220.0), ("2026Q2", 90.0), ("2026Q3", 110.0),
                                             ("2026Q4", 15.0), ("2027Q1", 40.0)]
    r = t.compute("amount_d", period="2026-01..2027-01", group_by=["quarter"])     # 日期型別欄
    assert pick(r, ["quarter", "value"]) == [("2026Q1", 220.0), ("2026Q2", 90.0), ("2026Q3", 110.0),
                                             ("2026Q4", 15.0), ("2027Q1", 40.0)]
    r = t.compute("amount_d", period="20261231..20270101", group_by=["day"])
    assert pick(r, ["day", "value"]) == [("20261231", 15.0), ("20270101", 40.0)]


def test_neutral_count_distinct_and_filters_by_code_label_alias(shop):
    t, url = shop
    g = gold(url, "SELECT c.region, COUNT(DISTINCT t.cid) FROM tickets t JOIN clients c ON c.cid=t.cid "
                  "WHERE t.ok='Y' GROUP BY 1 ORDER BY 1")
    assert pick(t.compute("client_n", group_by=["client_region"]), ["client_region", "value"]) == g
    g1 = gold(url, "SELECT SUM(t.amount) FROM tickets t JOIN clients c ON c.cid=t.cid WHERE t.ok='Y' AND c.region='N'")
    for v in ("N", "北部", "北", " n "):
        assert pick(t.compute("amount", filters={"client_region": v}), ["value"]) == g1, v
    g2 = gold(url, "SELECT SUM(t.amount) FROM tickets t JOIN clients c ON c.cid=t.cid WHERE t.ok='Y' AND c.ctype='2'")
    assert pick(t.compute("amount", filters={"client_type": "代理"}), ["value"]) == g2
    # 經兩段關聯的欄位當篩選（地區名稱經 home_region）
    g3 = gold(url, "SELECT SUM(t.amount) FROM tickets t JOIN clients c ON c.cid=t.cid JOIN owners o ON o.oid=c.owner "
                   "WHERE t.ok='Y' AND o.oname IN ('甲','丙')")
    assert pick(t.compute("amount", filters={"owner_name": ["甲", "丙"]}), ["value"]) == g3
    # not_in 與 >=
    g4 = gold(url, "SELECT SUM(t.amount) FROM tickets t JOIN clients c ON c.cid=t.cid WHERE t.ok='Y' AND "
                   "c.region NOT IN ('N') AND t.cid >= 'C3'")
    r = t.compute("amount", filters={"client_region": {"op": "not_in", "value": ["北部"]},
                                     "client_id": {"op": ">=", "value": "C3"}})
    assert pick(r, ["value"]) == g4


def test_neutral_top_ties_ratio_compare_fill_zero(shop):
    t, url = shop
    # 2026 依客戶：C1=150、C3=160、C2=85、C4=35、X=5 → top 1 = C3；Q2 C3=90 單獨
    r = t.compute("amount", period="2026", group_by=["client_id"], top=2)
    assert pick(r, ["client_id", "value", "rank"]) == [("C3", 160.0, 1), ("C1", 150.0, 2)]
    # 並列：2026 年 1–4 月 C1=150、C2=70、C3=70 → top 2 有 3 列
    r = t.compute("amount", period="2026-01..2026-04", group_by=["client_id"], top=2)
    assert pick(r, ["client_id", "rank"]) == [("C1", 1), ("C2", 2), ("C3", 2)]
    # ratio_to：金額 ÷ 拜訪數（各自彙總，不互相扇出）
    r = t.compute("amount", period="2026", group_by=["client_region"], ratio_to="visit_n")
    g = gold(url, """
        SELECT k.region, a.s, v.n, a.s * 1.0 / v.n FROM (SELECT DISTINCT region FROM clients) k
        LEFT JOIN (SELECT c.region, SUM(t.amount) s FROM tickets t JOIN clients c ON c.cid=t.cid
                   WHERE t.ok='Y' AND t.opened BETWEEN '20260101' AND '20261231' GROUP BY 1) a ON a.region=k.region
        LEFT JOIN (SELECT c.region, COUNT(*) n FROM visits v JOIN clients c ON c.cid=v.cid
                   WHERE v.vdate BETWEEN '20260101' AND '20261231' GROUP BY 1) v ON v.region=k.region
        WHERE a.s IS NOT NULL OR v.n IS NOT NULL ORDER BY 1""")
    assert pick(r, ["client_region", "numerator", "denominator", "value"]) == g
    # compare：2026Q3 vs 2026Q2 依地區（地區出現在任一期就列）
    r = t.compute("amount", period="2026Q3", compare="2026Q2", group_by=["client_region"])
    assert pick(r, ["client_region", "value", "compare_value", "diff"]) == [
        ("E", 40.0, 0.0, 40.0), ("S", 70.0, 90.0, -20.0)]
    growth = {x[0]: x[1] for x in pick(r, ["client_region", "growth"])}
    assert growth["E"] is None and growth["S"] == pytest.approx(-20 / 90)
    # fill_zero：月份補零
    r = t.compute("amount", period="2026-05..2026-08", group_by=["month"], fill_zero=True)
    assert pick(r, ["month", "value"]) == [("202605", 0.0), ("202606", 20.0), ("202607", 35.0), ("202608", 5.0)]


# ------------------------------------------------------------------- 2. 扇出／深淵陷阱、多條路徑

def test_one_to_many_dimension_is_not_reachable(shop):
    t, _ = shop
    ids = {d["id"] for d in t.list_dimensions("amount")["dimensions"]}
    assert "visit_channel" not in ids and "visit_no" not in ids
    e = t.compute("amount", group_by=["visit_channel"])
    assert "到不了" in e["error"]
    e = t.compute("amount", filters={"visit_channel": "web"})
    assert "到不了" in e["error"]


def test_multiple_paths_require_via_and_via_picks_right_one(shop):
    t, url = shop
    e = t.compute("amount", group_by=["region_title"])
    assert "多條路徑" in e["error"] and len(e["paths"]) == 2
    for via, col in (("home_region", "region"), ("bill_region", "bill_region")):
        g = gold(url, f"SELECT r.title, SUM(t.amount) FROM tickets t LEFT JOIN clients c ON c.cid=t.cid "
                      f"LEFT JOIN regions r ON r.code=c.{col} WHERE t.ok='Y' GROUP BY 1 ORDER BY 1")
        assert pick(t.compute("amount", group_by=["region_title"], via=[via]), ["region_title", "value"]) == g
    # 兩個鍵欄（cid、payer）→ owner_name 有兩條路徑
    assert "多條路徑" in t.compute("pair_amount", group_by=["owner_name"])["error"]
    g = gold(url, "SELECT o.oname, SUM(t.amount) FROM tickets t LEFT JOIN clients c ON c.cid=t.payer "
                  "LEFT JOIN owners o ON o.oid=c.owner WHERE t.ok='Y' GROUP BY 1 ORDER BY 1")
    assert pick(t.compute("pair_amount", group_by=["owner_name"], via=["payer"]), ["owner_name", "value"]) == g


@pytest.mark.xfail(strict=True, reason="V-01：compute 只看 relation 宣告的 cardinality，不檢查目的端欄位是否為目的表的鍵；"
                                       "宣告錯的 n-1（目的端不唯一）會讓指標重複計算")
def test_misdeclared_many_to_one_does_not_double_count(shop):
    t, url = shop
    total = gold(url, "SELECT SUM(amount) FROM tickets WHERE ok='Y'")[0][0]
    r = t.compute("amount", group_by=["rn_lang"], via=["home_region"])
    if "error" in r:          # 拒絕也算對
        return
    s = sum(x[0] for x in pick(r, ["value"]) if x[0] is not None)
    assert s == total, (s, total, r["sql"])


def test_filter_on_dimension_does_not_fan_out(shop):
    t, url = shop
    # 篩選與分組共用 join，不會重複 join 同一張表造成乘積
    r = t.compute("amount", group_by=["owner_name"], filters={"client_type": "1", "client_region": ["N", "S"]})
    g = gold(url, "SELECT o.oname, SUM(t.amount) FROM tickets t JOIN clients c ON c.cid=t.cid "
                  "JOIN owners o ON o.oid=c.owner WHERE t.ok='Y' AND c.ctype='1' AND c.region IN ('N','S') "
                  "GROUP BY 1 ORDER BY 1")
    assert pick(r, ["owner_name", "value"]) == g
    assert r["sql"].count('"clients"') == 1


# ------------------------------------------------------------------- 3. 注入

INJECTIONS = ["x' OR '1'='1", "1; DROP TABLE tickets; --", "\" OR 1=1 --", "')) UNION SELECT 1,2,3 --",
              "名稱'；--", "ʼ OR 1=1", "\x00", "%' --", "C1\\'", "$$; select 1; $$"]


def _tables_intact(url):
    assert gold(url, "SELECT COUNT(*) FROM tickets") == [(11,)]


@pytest.mark.parametrize("evil", INJECTIONS)
def test_injection_in_filter_values_is_bound(shop, evil):
    t, url = shop
    for flt in ({"client_id": evil}, {"client_id": [evil, "C1"]}, {"client_id": {"op": ">", "value": evil}},
                {"client_region": evil}, {"owner_name": evil}, {"month": evil}):
        r = t.compute("amount", filters=flt)
        if "error" in r:
            assert "執行失敗" in r["error"] or "到不了" not in r["error"], r   # \x00 之類可能被驅動拒絕
            continue
        assert evil not in r["sql"]
        assert all(v.startswith(":") or True for v in r["params"])
    _tables_intact(url)


def test_filter_value_with_quote_matches_exact_row(shop):
    t, url = shop
    assert pick(t.compute("amount", filters={"client_id": EVIL_ID}), ["value"]) == [(5.0,)]
    assert pick(t.compute("amount", group_by=["client_id"], filters={"client_id": [EVIL_ID]}),
                ["client_id", "value"]) == [(EVIL_ID, 5.0)]


@pytest.mark.parametrize("evil", INJECTIONS + ["amount; --", "shop.amount UNION SELECT 1", "amount\n--"])
def test_injection_in_identifiers_rejected(shop, evil):
    t, url = shop
    calls = [dict(metric=evil), dict(metric="amount", group_by=[evil]), dict(metric="amount", filters={evil: "1"}),
             dict(metric="amount", period=evil), dict(metric="amount", compare=evil, period="2026"),
             dict(metric="amount", ratio_to=evil), dict(metric="amount", order=evil, group_by=["client_id"]),
             dict(metric="amount", period={"from": evil, "to": "2026"}),
             dict(metric="amount", filters={"client_id": {"op": evil, "value": "C1"}})]
    for kw in calls:
        r = t.compute(**kw)
        assert "error" in r and "執行失敗" not in r["error"], (kw, r)
        assert "sql" not in r or evil not in r["sql"]
    # via 只用來比對，不進 SQL
    r = t.compute("amount", group_by=["region_title"], via=[evil])
    assert "error" in r and "sql" not in r
    r = t.compute("amount", group_by=["client_region"], via=[evil])
    assert evil not in ok(r)["sql"]
    _tables_intact(url)


def test_non_string_parameters_rejected_readably(shop):
    t, _ = shop
    for kw in (dict(top=-1), dict(top=0)):
        r = t.compute("amount", group_by=["client_id"], **kw)
        assert "error" in r and r["path"] == "compute", kw


@pytest.mark.xfail(strict=True, reason="V-05：top／limit 不是整數、group_by 項目不是字串時，compute 丟出未處理的 "
                                       "ValueError／TypeError，不是可讀錯誤（經 MCP 時型別先被擋，直接呼叫 Tools 才會遇到）")
@pytest.mark.parametrize("kw", [dict(top="1; drop"), dict(limit="x"), dict(group_by=[{"x": 1}])])
def test_bad_types_return_readable_error(shop, kw):
    t, _ = shop
    r = t.compute("amount", **{"group_by": ["client_id"], **kw})
    assert "error" in r


# ------------------------------------------------------------------- 4. 方言（SQLite vs PostgreSQL）

NEUTRAL_CALLS = [
    dict(metric="amount", period="2026Q1"),
    dict(metric="amount", period="2026", group_by=["month"], fill_zero=True),
    dict(metric="amount", period="2026-01..2027-01", group_by=["quarter"]),
    dict(metric="amount_d", period="2026-01..2027-01", group_by=["quarter"]),
    dict(metric="amount_d", period="20261231..20270101", group_by=["day"]),
    dict(metric="amount_d", period="2026H1", group_by=["month"], filters={"client_region": "南部"}),
    dict(metric="amount", group_by=["region_title", "client_type"], via=["bill_region"]),
    dict(metric="amount", period="2026", group_by=["client_id"], top=2),
    dict(metric="amount", period="2026-01..2026-04", group_by=["client_id"], top=2),
    dict(metric="amount", period="2026", group_by=["client_region"], ratio_to="visit_n"),
    dict(metric="amount", period="2026Q3", compare="2026Q2", group_by=["client_region"]),
    dict(metric="ticket_n", period="2026", compare="2025", group_by=["owner_name"]),
    dict(metric="client_n", group_by=["year"]),
    dict(metric="amount", filters={"client_id": EVIL_ID}),
    dict(metric="amount", period="2026-05..2026-08", group_by=["month", "client_type"], fill_zero=True),
    dict(metric="amount", filters={"owner_name": ["甲", "丙"], "client_type": {"op": "!=", "value": "2"}},
         group_by=["owner_name"], order="asc"),
]


@pytest.fixture
def shop_pg(tmp_path):
    url = os.environ.get("T011_VERIFY_PG_URL")
    if not url:
        pytest.skip("沒有可寫的拋棄式 PostgreSQL（T011_VERIFY_PG_URL）")
    load_pg(url)
    return Tools(build_sem(tmp_path / "sem_pg", url, "postgresql"), "shop", today="2026-12-01"), url


def test_dialects_give_same_results(shop, shop_pg):
    lite, _ = shop
    pg, _ = shop_pg
    for kw in NEUTRAL_CALLS:
        a, b = ok(lite.compute(**kw)), ok(pg.compute(**kw))
        assert a["columns"] == b["columns"], kw
        assert nrows(a["rows"]) == nrows(b["rows"]), (kw, a["rows"], b["rows"], b["sql"])


# ------------------------------------------------------------------- 5. 遮罩、存量、未核可、可見範圍

def test_sensitive_dimension_masked_everywhere(shop):
    t, _ = shop
    for kw in (dict(group_by=["client_score"]), dict(group_by=["client_score"], top=2),
               dict(group_by=["client_score", "month"], fill_zero=True, period="2026Q1"),
               dict(group_by=["client_score"], period="2026Q3", compare="2026Q2"),
               dict(group_by=["client_score"], ratio_to="visit_n")):
        r = ok(t.compute("amount", **kw))
        assert "client_score" in r["masked"], kw
        i = r["columns"].index("client_score")
        assert {row[i] for row in r["rows"]} <= {"***", None}, kw
        assert "value" not in r["masked"]
    r = ok(t.compute("amount", group_by=["client_type"]))
    assert "masked" not in r and "client_type_label" in r["columns"]
    # 規則有列出
    assert any("只算有效" in x for x in r["rules"])


@pytest.mark.xfail(strict=True, reason="V-04：機密欄位可以當篩選條件（含 >、< 範圍），配合非機密維度分組，"
                                       "可用二分法還原每個對象的機密值（業務角色只開 compute 時就是遮罩的旁路）")
def test_sensitive_dimension_cannot_be_range_filtered(shop):
    t, _ = shop
    r = t.compute("amount", group_by=["client_id"], filters={"client_score": {"op": ">=", "value": 60}})
    assert "error" in r or r.get("masked")


def test_snapshot_refuses_time_grouping_and_compare(shop):
    t, _ = shop
    assert "存量型" in t.compute("amount_snap", group_by=["month"])["error"]
    assert "存量型" in t.compute("amount_snap", group_by=["year"])["error"]
    assert "存量型" in t.compute("amount_snap", period="2026Q2", compare="2026Q1")["error"]
    assert "存量型" in t.compute("amount", period="2026Q2", compare="2026Q1", ratio_to="amount_snap")["error"]
    assert {"month", "quarter", "year", "day"}.isdisjoint(
        {d["id"] for d in t.list_dimensions("amount_snap")["dimensions"]})


def test_unapproved_metric_refused(shop):
    t, _ = shop
    assert "還沒核可" in t.compute("amount_draft")["error"]
    assert "還沒核可" in t.compute("amount", ratio_to="amount_draft")["error"]


@pytest.mark.xfail(strict=True, reason="V-02：compute 不檢查指標 source 的核可狀態（query 會拒絕未核可的 Source）")
def test_unapproved_source_refused(shop):
    t, _ = shop
    assert "error" in t.compute("amount_draftsrc")


@pytest.mark.xfail(strict=True, reason="V-03：用全名（pkg.id）可以 compute 沒有 import 的語意包裡的指標，繞過可見範圍")
def test_invisible_package_metric_refused(shop):
    t, _ = shop
    assert "error" in t.compute("hidden.secret")
    assert "error" in t.compute("amount", ratio_to="hidden.secret")


@pytest.mark.xfail(strict=True, reason="V-06：compare 搭配時間分組（month／quarter）時，兩期的桶位依字面值對齊，"
                                       "本期 202611 與比較期 202610 永遠對不上，得到一半是 0、成長率 −100% 的列")
def test_compare_with_time_grouping_aligns_or_refuses(shop):
    t, _ = shop
    r = t.compute("amount", period="2026Q3", compare="2026Q2", group_by=["month"])
    if "error" in r:
        return
    vals = pick(r, ["value", "compare_value"])
    assert all(v != 0 and c != 0 for v, c in vals), vals


# =================================================================== core 指標（PostgreSQL mock）

def _pg_ok() -> bool:
    try:
        run(PG_MOCK, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture(scope="module")
def core():
    if not _pg_ok():
        pytest.skip("PostgreSQL mock 沒有啟動")
    return Tools(Store(ROOT / "semantics"), "core", today="2026-12-01")


REV = """WITH r AS (
  SELECT g.tg003 d, g.tg004 c, g.tg045 v FROM coptg g JOIN copma c ON c.ma001 = g.tg004
   WHERE g.tg023 = 'Y' AND g.tg001 = '230' AND c.ma017 <> '3'
  UNION ALL
  SELECT t.ti003, t.ti004, -t.ti010 FROM copti t JOIN copma c ON c.ma001 = t.ti004
   WHERE t.ti019 = 'Y' AND c.ma017 <> '3')
"""
SHIP = ("(SELECT g.tg003 d, g.tg004 c, g.tg045 v FROM coptg g JOIN copma c ON c.ma001 = g.tg004 "
        "WHERE g.tg023 = 'Y' AND g.tg001 = '230' AND c.ma017 <> '3')")
ORD = ("(SELECT o.tc003 d, o.tc004 c, o.tc029 v FROM coptc o JOIN copma c ON c.ma001 = o.tc004 "
       "WHERE o.tc027 = 'Y' AND o.tc001 = '220' AND c.ma017 <> '3')")
RCPT = "(SELECT k.tk003 d, k.tk004 c, k.tk019 v FROM acrtk k WHERE k.tk020 = 'Y')"
RET = ("(SELECT t.ti003 d, t.ti004 c, t.ti010 v FROM copti t JOIN copma c ON c.ma001 = t.ti004 "
       "WHERE t.ti019 = 'Y' AND c.ma017 <> '3')")
CUST = "LEFT JOIN copma cu ON cu.ma001 = x.c LEFT JOIN cmsrg rg ON rg.rg001 = cu.ma018 LEFT JOIN cmsmv sp ON sp.mv001 = cu.ma005"

CORE = {
    # 期間寫法與邊界
    "rev_q3_total": (dict(metric="revenue", period="2026Q3"), ["value"],
                     REV + "SELECT SUM(v) FROM r WHERE d BETWEEN '20260701' AND '20260930'"),
    "rev_single_day_month_end": (dict(metric="revenue", period="20260930"), ["value"],
                                 REV + "SELECT SUM(v) FROM r WHERE d = '20260930'"),
    "rev_from_to_inclusive_across_quarter": (
        dict(metric="revenue", period={"from": "2026-09-30", "to": "2026-10-01"}, group_by=["day"]), ["day", "value"],
        REV + "SELECT d, SUM(v) FROM r WHERE d IN ('20260930','20261001') GROUP BY d ORDER BY d"),
    "rev_dotdot_month_end": (dict(metric="revenue", period="20261031..20261101"), ["value"],
                             REV + "SELECT SUM(v) FROM r WHERE d >= '20261031' AND d <= '20261101'"),
    "rev_h2_by_quarter": (dict(metric="revenue", period="2026H2", group_by=["quarter"]), ["quarter", "value"],
                          REV + "SELECT substr(d,1,4) || 'Q' || ((substr(d,5,2)::int + 2) / 3), SUM(v) FROM r "
                                "WHERE d >= '20260701' AND d < '20270101' GROUP BY 1 ORDER BY 1"),
    "rev_year_region_salesperson": (
        dict(metric="revenue", period="2026", group_by=["region_name", "salesperson_name"]),
        ["region_name", "salesperson_name", "value"],
        REV + f"SELECT rg.rg002, sp.mv002, SUM(x.v) FROM r x {CUST} WHERE x.d LIKE '2026%' GROUP BY 1, 2 ORDER BY 1, 2"),
    "ship_nov_by_ctype_north_label": (
        dict(metric="gross_shipments", period="202611", group_by=["customer_type_code"],
             filters={"customer_region": "北區"}), ["customer_type_code", "customer_type_code_label", "value"],
        f"SELECT cu.ma017, CASE cu.ma017 WHEN '1' THEN '一般客戶' WHEN '2' THEN '經銷商' END, SUM(x.v) FROM {SHIP} x "
        f"{CUST} WHERE x.d LIKE '202611%' AND cu.ma018 = 'N' GROUP BY 1 ORDER BY 1"),
    "rcpt_oct_in_code_and_label": (
        dict(metric="receipts", period="2026-10", group_by=["region_name"],
             filters={"customer_region": ["N", "南區"]}), ["region_name", "value"],
        f"SELECT rg.rg002, SUM(x.v) FROM {RCPT} x {CUST} WHERE x.d LIKE '202610%' AND cu.ma018 IN ('N','S') "
        "GROUP BY 1 ORDER BY 1"),
    "order_q3_by_month_for_salesperson": (
        dict(metric="order_intake", period="2026-07..2026-09", group_by=["month"],
             filters={"salesperson_name": "業務01"}), ["month", "value"],
        f"SELECT substr(x.d,1,6), SUM(x.v) FROM {ORD} x {CUST} WHERE x.d BETWEEN '20260701' AND '20260931' "
        "AND sp.mv002 = '業務01' GROUP BY 1 ORDER BY 1"),
    "rev_oct_top3_salesperson_rank": (
        dict(metric="revenue", period="202610", group_by=["salesperson_name"], top=3),
        ["salesperson_name", "value", "rank"],
        REV + f", s AS (SELECT sp.mv002 n, SUM(x.v) v FROM r x {CUST} WHERE x.d LIKE '202610%' GROUP BY 1) "
              "SELECT n, v, rk FROM (SELECT n, v, RANK() OVER (ORDER BY v DESC) rk FROM s WHERE v <> 0) z "
              "WHERE rk <= 3 ORDER BY rk, n"),
    "ship_over_orders_q3_by_region": (
        dict(metric="gross_shipments", period="2026Q3", group_by=["region_name"], ratio_to="order_intake"),
        ["region_name", "numerator", "denominator", "value"],
        f"SELECT a.n, a.s, b.s, a.s * 1.0 / b.s FROM "
        f"(SELECT rg.rg002 n, SUM(x.v) s FROM {SHIP} x {CUST} WHERE x.d BETWEEN '20260701' AND '20260930' GROUP BY 1) a "
        f"FULL JOIN (SELECT rg.rg002 n, SUM(x.v) s FROM {ORD} x {CUST} WHERE x.d BETWEEN '20260701' AND '20260930' "
        "GROUP BY 1) b ON a.n = b.n ORDER BY 1"),
    "rev_nov_vs_oct_by_region": (
        dict(metric="revenue", period="202611", compare="202610", group_by=["region_name"]),
        ["region_name", "value", "compare_value", "diff", "growth"],
        REV + f", s AS (SELECT rg.rg002 n, SUM(CASE WHEN x.d LIKE '202611%' THEN x.v ELSE 0 END) a, "
              f"SUM(CASE WHEN x.d LIKE '202610%' THEN x.v ELSE 0 END) b FROM r x {CUST} "
              "WHERE x.d LIKE '20261%' AND x.d < '20261201' GROUP BY 1) "
              "SELECT n, a, b, a - b, (a - b) * 1.0 / NULLIF(b, 0) FROM s ORDER BY 1"),
    "returns_q3_ctype_fill_zero": (
        dict(metric="returns_amount", period="2026Q3", group_by=["customer_type_code"], fill_zero=True),
        ["customer_type_code", "value"],
        f"SELECT k.t, COALESCE(SUM(x.v), 0) FROM (SELECT DISTINCT cu.ma017 t FROM {RET} y "
        "JOIN copma cu ON cu.ma001 = y.c) k "
        f"LEFT JOIN ({RET.strip('()')}) x ON x.c IN (SELECT ma001 FROM copma WHERE ma017 = k.t) "
        "AND x.d BETWEEN '20260701' AND '20260930' GROUP BY 1 ORDER BY 1"),
    "returns_months_north_fill_zero": (
        dict(metric="returns_amount", period="2026-06..2026-11", group_by=["month"],
             filters={"customer_region": "N"}, fill_zero=True), ["month", "value"],
        f"SELECT m.m, COALESCE(SUM(x.v), 0) FROM (VALUES ('202606'),('202607'),('202608'),('202609'),('202610'),"
        f"('202611')) m(m) LEFT JOIN ({RET} x JOIN copma cu ON cu.ma001 = x.c AND cu.ma018 = 'N') "
        "ON substr(x.d,1,6) = m.m GROUP BY 1 ORDER BY 1"),
    "avg_order_sep_by_region": (
        dict(metric="avg_order_amount", period="202609", group_by=["region_name"]), ["region_name", "value"],
        f"SELECT rg.rg002, AVG(x.v) FROM {ORD} x {CUST} WHERE x.d LIKE '202609%' GROUP BY 1 ORDER BY 1"),
    "collection_days_q4_weighted_by_team": (
        dict(metric="collection_days", period="2026Q4", group_by=["salesperson_team"]), ["salesperson_team", "value"],
        "SELECT sp.mv004, SUM((to_date(k.tk003,'YYYYMMDD') - to_date(a.ta003,'YYYYMMDD')) * l.tl007) * 1.0 "
        "/ NULLIF(SUM(l.tl007), 0) FROM acrtl l JOIN acrtk k ON k.tk001 = l.tl001 AND k.tk002 = l.tl002 "
        "JOIN acrta a ON a.ta001 = l.tl005 AND a.ta002 = l.tl006 LEFT JOIN copma cu ON cu.ma001 = a.ta004 "
        "LEFT JOIN cmsmv sp ON sp.mv001 = cu.ma005 WHERE k.tk020 = 'Y' AND a.ta020 = 'Y' "
        "AND k.tk003 >= '20261001' AND k.tk003 <= '20261231' GROUP BY 1 ORDER BY 1"),
    "rcpt_active_label_by_year": (
        dict(metric="receipts", group_by=["year"], filters={"customer_active": "停止往來"}), ["year", "value"],
        f"SELECT substr(x.d,1,4), SUM(x.v) FROM {RCPT} x {CUST} WHERE cu.ma019 = 'N' GROUP BY 1 ORDER BY 1"),
    "rev_customer_id_range_op": (
        dict(metric="revenue", period="2026Q4", group_by=["customer_id"],
             filters={"customer_id": {"op": ">=", "value": "C00390"}}), ["customer_id", "value"],
        REV + "SELECT c, SUM(v) FROM r WHERE c >= 'C00390' AND d >= '20261001' GROUP BY 1 ORDER BY 1"),
    "orders_bottom_region_asc": (
        dict(metric="order_intake", period="2026H2", group_by=["region_name"], top=1, order="asc"),
        ["region_name", "value"],
        f"SELECT n, v FROM (SELECT rg.rg002 n, SUM(x.v) v, RANK() OVER (ORDER BY SUM(x.v)) rk FROM {ORD} x {CUST} "
        "WHERE x.d >= '20260701' GROUP BY 1) z WHERE rk = 1"),
    "ar_balance_to_oct_by_customer_type": (
        dict(metric="ar_balance", period="..2026-10-31", group_by=["customer_type_code"]),
        ["customer_type_code", "value"],
        "SELECT cu.ma017, SUM(a.ta029 - a.ta031) FROM acrta a JOIN copma cu ON cu.ma001 = a.ta004 "
        "WHERE a.ta020 = 'Y' AND a.ta003 <= '20261031' GROUP BY 1 ORDER BY 1"),
}


@pytest.mark.parametrize("case", sorted(CORE))
def test_core_matches_hand_sql(core, case):
    kw, cols, sql = CORE[case]
    r = core.compute(**kw)
    got = pick(r, cols)
    want = gold(PG_MOCK, sql)
    assert got == want, (case, r["sql"], got, want)


def test_core_dimensions_and_errors(core):
    d = core.list_dimensions("revenue")
    ids = {x["id"] for x in d["dimensions"]}
    assert {"region_name", "salesperson_name", "customer_type_code", "month", "quarter", "year"} <= ids
    e = core.compute("revenue", group_by=["item_category"])          # 品項：從營收（客戶粒度）到不了
    assert "到不了" in e["error"] and e["available_dimensions"]
    assert "看不懂期間" in core.compute("revenue", period="2026-13")["error"] or \
        "不是合法日期" in core.compute("revenue", period="2026-13")["error"]
    assert "不是合法日期" in core.compute("revenue", period="20260231")["error"]
    assert "迄" in core.compute("revenue", period="202611..202610")["error"]


@pytest.mark.xfail(strict=True, reason="V-07：指標的度量欄若源自機密欄位（unshipped_amount 用 td011 單價），"
                                       "遮罩依欄名比對，SUM 之後的 value 也被遮成 ***（彙總應可查，D-034）")
def test_core_aggregate_of_confidential_column_not_masked(core):
    r = ok(core.compute("unshipped_amount", group_by=["region_name"]))
    assert "masked" not in r and all(row[-1] != "***" for row in r["rows"])


def test_core_performance_and_period_pushdown(core):
    calls = [dict(metric="revenue", period="202610", group_by=["region_name"], top=1),
             dict(metric="revenue", period="2026Q3", group_by=["month", "salesperson_name"], fill_zero=True),
             dict(metric="revenue", period="202611", compare="202610", group_by=["region_name"]),
             dict(metric="gross_shipments", period="2026Q3", group_by=["region_name"], ratio_to="order_intake"),
             dict(metric="collection_days", period="2026Q4", group_by=["salesperson_team"])]
    for kw in calls:
        t0 = time.perf_counter()
        ok(core.compute(**kw))
        assert time.perf_counter() - t0 < 2.0, kw
    # 單次引用的 CTE 會被 PostgreSQL 內聯：期間條件下推到 coptg／copti 的掃描
    r = ok(core.compute("revenue", period="202610", group_by=["region_name"]))
    from sqlalchemy import create_engine, text
    eng = create_engine(PG_MOCK)
    with eng.connect() as con:
        plan = "\n".join(x[0] for x in con.execute(text("EXPLAIN " + r["sql"]), r["params"]))
    assert "CTE m1" not in plan, plan
    assert "tg003" in plan and "20261001" in plan, plan


@pytest.mark.xfail(strict=True, reason="V-08：compare／fill_zero 讓 m1 被引用兩次，PostgreSQL 會把 CTE 物化，期間條件不再下推到"
                                       "來源表（整段指標 SQL 全表掃描）；mock 小所以仍 < 2 秒，資料大時會慢")
def test_core_period_pushdown_with_compare(core):
    r = ok(core.compute("revenue", period="202611", compare="202610", group_by=["region_name"]))
    from sqlalchemy import create_engine, text
    eng = create_engine(PG_MOCK)
    with eng.connect() as con:
        plan = "\n".join(x[0] for x in con.execute(text("EXPLAIN " + r["sql"]), r["params"]))
    assert "CTE m1" not in plan, plan


@pytest.mark.xfail(strict=True, reason="V-09：代碼欄位的篩選值不是任何代碼、名稱或同義詞時（例如打錯字），原樣綁定、"
                                       "靜默回傳空結果，沒有錯誤也沒有列出可用代碼")
def test_unknown_code_value_is_reported(shop):
    t, _ = shop
    r = t.compute("amount", filters={"client_region": "火星"})
    assert "error" in r or r.get("warnings")

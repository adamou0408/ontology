"""T-007 獨立驗收（對抗測試）：換一個完全不同的行業（診所預約＋帳務），兩個語意包（base、dept import base）、
兩個 SQLite Source，從只有 package.yaml 的空白語意根目錄開始，全程經 Governance／Tools 建置與答題。

刻意放進實作者沒測過的東西：大寫表名、含空白的表名與欄位名、空表、SQLite 日期函式、字串裡的時間（10:30）、
多語意包＋多 Source 的不猜測行為、跨 Source 的 fanout、update／history／revert／deprecate／impact。
找到但未修的問題以 xfail(strict=True) 標記。
"""
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

import anyio
import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.check import main as check_main
from semantic_mcp.evaluation import schema_ddl
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools, build_server
from semantic_mcp.sources import url_for

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "semantic_mcp"


def clinic_db(path: Path):
    con = sqlite3.connect(path)
    con.executescript("""
        create table "Patients"("PatientID" text, "Full Name" text, dob text);
        create table "Visit Notes"(note_id integer, "PatientID" text, body text);
        create table appointments(appt_id integer, patient_id text, doctor text, appt_date text, appt_time text,
                                  status text);
        create table waitlist(id integer, patient_id text, requested_on text);
        insert into "Patients" values ('P1','王小明','1980-01-02'),('P2','李小華','1975-05-06'),('P3','陳大同',null);
        insert into "Visit Notes" values (1,'P1','ok: 追蹤'),(2,'P2','note');
        insert into appointments values
          (10,'P1','D01','2026-11-03','09:00','D'),(11,'P1','D02','2026-11-20','10:30','C'),
          (12,'P2','D01','2026-11-21','10:30','D'),(13,'P3','D01','2026-10-30','14:00','D'),
          (14,'P2','D02','2026-12-01','08:00','B');
    """)
    con.commit()
    con.close()


def billing_db(path: Path):
    con = sqlite3.connect(path)
    con.executescript("""
        create table invoices(inv_id integer, appt_id integer, amount real, paid text);
        insert into invoices values (100,10,500,'Y'),(101,12,800,'N'),(102,13,300,'Y');
    """)
    con.commit()
    con.close()


QUESTIONS = {
    "context": "診所",
    "package": "dept",
    "source": "clinic",       # dept 看得到 clinic 與 billing 兩個 Source：題目檔必須寫明
    "questions": [
        {"id": "H01", "uses": ["done_visits_nov"], "question": "2026 年 11 月完成的看診有幾次？",
         "gold": "SELECT COUNT(*) FROM appointments WHERE status = 'D' AND strftime('%Y-%m', appt_date) = '2026-11'",
         "naive": "SELECT COUNT(*) FROM appointments WHERE strftime('%Y-%m', appt_date) = '2026-11'"},
    ],
}


def write_pkg(root: Path, name: str, **meta):
    (root / name).mkdir(parents=True, exist_ok=True)
    (root / name / "package.yaml").write_text(yaml.safe_dump(meta, allow_unicode=True), encoding="utf-8")


@pytest.fixture
def blank(tmp_path, monkeypatch):
    monkeypatch.delenv("SEMANTIC_PACKAGE", raising=False)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clinic_db(tmp_path / "clinic.db")
    billing_db(tmp_path / "billing.db")
    root = tmp_path / "sem"
    write_pkg(root, "base", description="共通")
    write_pkg(root, "dept", description="門診部", imports=["base"], approvals_required=2)
    (tmp_path / "eval").mkdir()
    (tmp_path / "eval" / "questions.yaml").write_text(yaml.safe_dump(QUESTIONS, allow_unicode=True), encoding="utf-8")
    return root


def ok(r):
    assert r.get("ok") is True and "error" not in r, r
    return r


def approve_all(gov_a, gov_b, ids):
    """dept 需要兩人核可；base 一人。"""
    for oid in ids:
        gov_a.refresh()                                     # server 每個工具呼叫前都會 refresh；直接呼叫 API 時自己做
        r = ok(gov_a.approve(oid))
        if r.get("effective") is False:
            gov_b.refresh()
            ok(gov_b.approve(oid))


def build(root):
    """經 Governance 建好兩個語意包的內容並全部核可。回傳 (tools_dept, gov_base, gov_dept_a, gov_dept_b)。"""
    store = Store(root)
    with pytest.raises(ValueError, match="多個語意包"):
        Tools(store)                                        # 兩個語意包又沒指定：不猜
    tb = Tools(store, "base", today="2026-12-05")
    gb = Governance(root, user="alice", tools=tb)
    assert gb.package == "base"

    ok(gb.propose("source", "clinic", {"name": "掛號系統", "type": "database", "dialect": "sqlite",
                                       "dev_url": "sqlite:///clinic.db"}))
    assert "還沒核可" in tb.query("SELECT 1")["error"]     # 草稿 Source 不能連（T-010 R-04）
    approve_all(gb, gb, ["clinic"])
    assert tb.query("SELECT 1")["rows"] == [[1]]           # base 只看到一個 Source：直接用
    ok(gb.propose("semantic_type", "patient_id", {"name": "病歷號", "examples": ["P1"]}))
    ok(gb.propose("semantic_type", "appt_id", {"name": "預約號", "base": "number", "examples": ["10"]}))
    ok(gb.propose("table", "patients", {"name": "病人", "source": "clinic", "physical": "Patients", "grain": "一位病人"}))
    ok(gb.propose("table", "visit_notes", {"name": "看診紀錄", "source": "clinic", "physical": "Visit Notes",
                                            "grain": "一則紀錄"}))
    ok(gb.propose("table", "appointments", {"name": "預約", "source": "clinic", "physical": "appointments",
                                             "grain": "一次預約"}))
    ok(gb.propose("field", "patient_name", {"name": "姓名", "table": "patients", "column": "Full Name",
                                             "meaning": "病人全名", "sensitivity": "pii"}))
    ok(gb.propose("field", "appt_status", {"name": "預約狀態", "table": "appointments", "column": "status",
                                            "meaning": "B 已預約、C 取消、D 完成"}))
    ok(gb.propose("rule", "exclude_cancelled", {"name": "排除取消", "statement": "預約相關統計排除取消（C）",
                                                 "applies_to": ["appointments"],
                                                 "sql_any": ["status = 'D'", "status <> 'C'", "status != 'C'"]}))
    ok(gb.propose("function", "patient_appts", {
        "name": "病人的預約", "source": "clinic", "params": [{"name": "p", "type": "patient_id"}],
        "outputs": [{"column": "appt_id", "type": "appt_id"}],
        "sql": "SELECT patient_id, appt_id FROM appointments WHERE patient_id IN :p AND status <> 'C'"}))
    approve_all(gb, gb, ["patient_id", "appt_id", "patients", "visit_notes", "appointments",
                         "patient_name", "appt_status", "exclude_cancelled", "patient_appts"])

    # dept：import base，再加一個 Source → dept 看得到兩個 Source
    td = Tools(Store(root), "dept", today="2026-12-05")
    ga = Governance(root, user="alice", tools=td)
    gbob = Governance(root, user="bob", tools=Tools(Store(root), "dept", today="2026-12-05"))
    assert ga.package == "dept"
    ok(ga.propose("source", "billing", {"name": "帳務", "type": "database", "dialect": "sqlite",
                                        "dev_url": "sqlite:///billing.db"}))
    approve_all(ga, gbob, ["billing"])                     # 草稿 Source 不能連，先核可才能驗證下面的 SQL（R-04）
    ok(ga.propose("table", "invoices", {"name": "帳單", "source": "billing", "physical": "invoices", "grain": "一張帳單"}))
    ok(ga.propose("function", "appt_invoices", {
        "name": "預約的帳單", "source": "billing", "params": [{"name": "a", "type": "appt_id"}],
        "outputs": [{"column": "amount"}],
        "sql": "SELECT appt_id, inv_id, amount FROM invoices WHERE appt_id IN :a"}))
    r = ok(ga.propose("metric", "done_visits_nov", {
        "name": "11 月完成看診", "aliases": ["完成看診次數"], "source": "clinic",
        "definition": "狀態 D 且預約日在 2026-11", "not_": ["含取消的預約"], "uses": ["appointments"],
        "value_column": "appt_id", "aggregate": "count",
        "sql": "SELECT appt_id FROM appointments WHERE status = 'D' AND strftime('%Y-%m', appt_date) = '2026-11'",
        "examples": [{"question": "11 月完成幾次", "correct": "2", "wrong": "3"}]}))
    assert r["status"] == "draft"
    approve_all(ga, gbob, ["invoices", "appt_invoices", "done_visits_nov"])
    return td, gb, ga, gbob


def test_two_packages_two_sources_end_to_end(blank):
    td, gb, ga, gbob = build(blank)
    assert ga.pending()["count"] == 0
    # dept 看得到兩個 Source：不指定就回錯誤並列出
    err = td.query("SELECT 1")["error"]
    assert "base.clinic" in err and "dept.billing" in err
    assert "多個 Source" in td.describe_source()["error"]
    assert "多個 Source" in ga.profile(None, "invoices")["error"]
    assert td.query("SELECT COUNT(*) FROM invoices", source="billing")["rows"] == [[3]]

    ev = ga.evaluate()
    assert ev["gold_ok"] and ev["score"] == "1/1", ev

    # context 在 dept 看得到 base 的規則與 dept 的指標
    ctx = td.context("11 月完成看診有幾次？")
    assert "dept.done_visits_nov" in ctx["objects"], ctx["objects"]
    assert "strftime" in ctx["markdown"]

    # query 漏了規則 → 警告；有寫 → 不警告
    w = td.query("SELECT COUNT(*) FROM appointments", source="clinic")["warnings"]
    assert any("exclude_cancelled" in x for x in w), w
    assert td.query("SELECT COUNT(*) FROM appointments WHERE status = 'D'", source="clinic")["warnings"] == []

    # 跨 Source 的 fanout：病歷號 → 預約（clinic）→ 帳單（billing）
    fo = td.fanout("patient_appts", {"p": ["P1", "P2"]})
    steps = {s["fn"]: s for s in fo["steps"]}
    assert steps["base.patient_appts"]["status"] == "ok" and steps["base.patient_appts"]["rows"] == 3
    assert steps["dept.appt_invoices"]["status"] == "ok" and steps["dept.appt_invoices"]["rows"] == 2, fo["steps"]

    # impact／history／update／revert／deprecate
    imp = gb.impact("appointments")
    assert {"base.appt_status", "dept.done_visits_nov"} <= {x["id"] for x in imp["impact"]}
    assert imp["questions"] == ["H01"] and imp["can_delete"] is False
    ok(ga.update("done_visits_nov", {"definition": "狀態 D（完成），預約日在 2026 年 11 月"}))
    assert ga.pending()["count"] == 1
    approve_all(ga, gbob, ["done_visits_nov"])
    h = ga.history("done_visits_nov")
    versions = [e["version"] for e in h["entries"]]
    assert versions == sorted(versions) and len(versions) >= 4
    first = h["entries"][0]["version"]
    ok(ga.revert("done_visits_nov", first))
    assert any(i["id"] == "dept.done_visits_nov" for i in ga.pending()["items"])

    # 全域 check（兩個語意包、沒有 SEMANTIC_PACKAGE；題目檔寫了 package／source）
    assert check_main(blank, blank.parent / "eval" / "questions.yaml") == 0


def test_stdio_mcp_with_two_packages(blank):
    """stdio MCP：SEMANTIC_PACKAGE=dept；沒設時 serve 應該啟動失敗並說明。"""
    build(blank)
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    base_env = {"SEMANTIC_ROOT": str(blank), "SEMANTIC_USER": "carol", "PATH": os.environ.get("PATH", ""),
                "PYTHONPATH": os.pathsep.join([str(SRC.parent), os.environ.get("PYTHONPATH", "")]),
           "SEMANTIC_ALLOW_DEV_URL": "1", "SEMANTIC_ALLOW_SUPERUSER": "1"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "semantic_mcp", "serve"],
                                   env={**base_env, "SEMANTIC_PACKAGE": "dept"}, cwd=str(blank.parent))

    async def go():
        async with stdio_client(params) as (read, write_), ClientSession(read, write_) as session:
            with anyio.fail_after(60):
                await session.initialize()
                out = {}
                for name, args in [("query", {"sql": "SELECT COUNT(*) FROM invoices", "source": "billing"}),
                                   ("query", {"sql": "SELECT 1"}),
                                   ("describe_source", {"source": "clinic", "table": "Visit Notes"}),
                                   ("profile", {"table": "waitlist", "source": "clinic"})]:
                    res = await session.call_tool(name, args)
                    out.setdefault(name, []).append(json.loads(res.content[0].text))
                return out
    out = anyio.run(go)
    assert out["query"][0]["rows"] == [[3]]
    assert "多個 Source" in out["query"][1]["error"]
    vn = out["describe_source"][0]["tables"][0]
    assert vn["physical"] == "Visit Notes" and {c["column"] for c in vn["columns"]} == {"note_id", "PatientID", "body"}
    assert out["profile"][0]["sampled_rows"] == 0

    import subprocess
    r = subprocess.run([sys.executable, "-m", "semantic_mcp", "serve"], env=base_env, cwd=str(blank.parent),
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode != 0 and "SEMANTIC_PACKAGE" in (r.stderr + r.stdout)


# ---------------------------------------------------------------- SQLite 特有

def test_sqlite_identifiers_and_empty_table(blank):
    td, gb, ga, _ = build(blank)
    # 大寫表名、含空白的表名與欄位名
    p = gb.profile(None, "Patients")
    assert p["sampled_rows"] == 3 and p["semantic_table"] == "base.patients"
    names = {c["column"]: c for c in p["columns"]}
    assert names["Full Name"]["field"] == "base.patient_name"
    assert names["dob"]["non_null_ratio"] == round(2 / 3, 4)
    assert gb.profile(None, "visit_notes")["sampled_rows"] == 2          # 語意表 id → 實體表 "Visit Notes"
    assert gb.profile(None, "Visit Notes", columns=["PatientID"])["columns"][0]["distinct"] == 2
    # 空表：不能除以零，統計是 None
    e = gb.profile(None, "waitlist")
    assert e["sampled_rows"] == 0 and all(c["non_null_ratio"] is None and c["min"] is None for c in e["columns"])
    assert "error" in gb.profile(None, "no_such_table")

    desc = td.describe_source(source="clinic", table="patients")
    cols = {c["column"]: c for c in desc["tables"][0]["columns"]}
    assert cols["Full Name"]["field"] == "base.patient_name" and cols["Full Name"]["sensitivity"] == "pii"
    und = {t["physical"] for t in td.describe_source(source="clinic")["undefined_tables"]}
    assert und == {"waitlist"}

    # 引號識別字、字串裡的冒號（時間、內文）不是參數、日期函式
    r = td.query('SELECT "PatientID" FROM "Patients" WHERE "Full Name" = \'王小明\'', source="clinic")
    assert r["rows"] == [["P1"]], r
    r = td.query('SELECT "Full Name" FROM "Patients" WHERE "PatientID" = \'P1\'', source="clinic")
    assert r["rows"] == [["***"]] and r["masked"] == ["Full Name"], r      # pii 欄位遮罩（T-010 R-03）
    r = td.query("SELECT COUNT(*) FROM appointments WHERE appt_time = '10:30' AND status <> 'C'", source="clinic")
    assert r["rows"] == [[1]], r
    r = td.query("SELECT body FROM \"Visit Notes\" WHERE body LIKE 'ok:%'", source="clinic")
    assert r["rows"] == [["ok: 追蹤"]], r
    r = td.query("SELECT COUNT(*) FROM appointments WHERE status = 'D' AND julianday('2026-12-05') - "
                 "julianday(appt_date) <= 30 AND date(appt_date, '+1 day') > '2026-11-05'", source="clinic")
    assert r["rows"] == [[1]], r
    # 規則警告也要認得引號／大小寫不同的實體表名
    w = td.query('SELECT COUNT(*) FROM "APPOINTMENTS"', source="clinic")["warnings"]
    assert any("exclude_cancelled" in x for x in w), w


def test_sqlite_bracket_and_backtick_identifiers(blank):
    """SQLite 也接受 [名稱] 與 `名稱`；不該被唯讀檢查誤擋。"""
    td, *_ = build(blank)
    r = td.query("SELECT [PatientID] FROM [Patients] WHERE [Full Name] = '李小華'", source="clinic")
    assert r.get("rows") == [["P2"]], r
    r = td.query("SELECT `PatientID` FROM `Patients` WHERE `Full Name` = '李小華'", source="clinic")
    assert r.get("rows") == [["P2"]], r
    r = td.query("SELECT [Full Name] FROM [Patients] ORDER BY 1 LIMIT 1", source="clinic")
    assert r.get("rows") == [["***"]], r                                     # pii 欄位遮罩（T-010 R-03）


def test_sqlite_is_still_read_only(blank):
    td, *_ = build(blank)
    for bad in ("DELETE FROM appointments", "ATTACH DATABASE 'x.db' AS x", "PRAGMA writable_schema=1",
                "SELECT 1; DELETE FROM appointments", "SELECT load_extension('x')"):
        r = td.query(bad, source="clinic")
        assert "error" in r, (bad, r)
    assert td.query("SELECT COUNT(*) FROM appointments", source="clinic")["rows"] == [[5]]


@pytest.mark.xfail(strict=True, reason="evaluation.schema_ddl 不加識別字引號：含空白的表名／欄位名匯出成不合法的 DDL")
def test_export_ddl_quotes_identifiers(blank):
    build(blank)
    store = Store(blank)
    url = url_for(store.objects["base.clinic"], blank.parent)
    ddl = schema_ddl(url)
    con = sqlite3.connect(":memory:")
    con.executescript(ddl.replace(",\n);", "\n);"))      # 去掉尾逗號後，應該是可執行的 DDL


@pytest.mark.xfail(strict=True, reason="describe_source／profile 回傳的實體表名被轉成小寫（sources.columns 以小寫為鍵），"
                                       "undefined_tables 顯示 'patients' 而非實際的 'Patients'")
def test_undefined_tables_keep_real_case(blank):
    store = Store(blank)
    Governance(blank, "base", user="a").propose("source", "clinic", {"name": "c", "type": "database",
                                                                     "dialect": "sqlite", "dev_url": "sqlite:///clinic.db"})
    Governance(blank, "base", user="a").approve("clinic")
    t = Tools(Store(blank), "base")
    und = {x["physical"] for x in t.describe_source()["undefined_tables"]}
    assert {"Patients", "Visit Notes"} <= und, und


def test_profile_ambiguity_even_when_table_knows_its_source(blank):
    """語意表本身已經寫了 source，profile 卻仍要求指定 source（多 Source 時）。記錄現況：不猜、回錯誤。"""
    _, _, ga, _ = build(blank)
    r = ga.profile(None, "invoices")
    assert "多個 Source" in r["error"]
    assert ga.profile("billing", "invoices")["sampled_rows"] == 3


def test_eval_without_source_in_multi_source_package_refuses_approve(blank):
    build(blank)
    data = {k: v for k, v in QUESTIONS.items() if k != "source"}
    (blank.parent / "eval" / "questions.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    g = Governance(blank, "dept", user="alice")
    ok(g.update("done_visits_nov", {"name": "11 月完成看診（改名）"}))
    r = g.approve("done_visits_nov")
    assert r["ok"] is False and "Source" in r["error"], r
    assert check_main(blank, blank.parent / "eval" / "questions.yaml") == 1


def test_eval_file_package_typo_is_reported_not_silently_ignored(blank):
    """題目檔 package 寫錯：check／approve 回錯誤（不悄悄改用 server 的語意包）。"""
    build(blank)
    data = dict(QUESTIONS, package="dpet")
    (blank.parent / "eval" / "questions.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    g = Governance(blank, "dept", user="alice")
    assert "dpet" in g._eval_unavailable()
    assert check_main(blank, blank.parent / "eval" / "questions.yaml") == 1


# ---------------------------------------------------------------- 程式碼掃描

DOMAIN_WORDS = ("erp", "coptg", "copma", "coptc", "鼎新", "營收", "客戶", "訂單", "出貨", "mock")


def _code_only(text: str) -> str:
    """去掉註解與 docstring／字串之外的說明；只留程式碼行（粗略：去掉 # 之後與三引號區塊）。"""
    text = re.sub(r'"""(.*?)"""', '""', text, flags=re.S)
    return "\n".join(ln.split("#", 1)[0] for ln in text.splitlines())


@pytest.mark.parametrize("path", sorted([*SRC.glob("*.py"), ROOT / "tools" / "mcp_call.py"]), ids=lambda p: p.name)
def test_no_domain_words_in_code(path):
    code = _code_only(path.read_text(encoding="utf-8")).lower()
    hits = [w for w in DOMAIN_WORDS if re.search(rf"(?<![a-z]){w}(?![a-z])", code)]
    assert not hits, hits
    assert not re.search(r"['\"]core['\"]", code)
    assert not re.search(r"\b20\d\d-\d\d-\d\d\b", code), "程式碼裡不該有寫死的日期"


def test_dialect_sql_only_in_sources():
    """information_schema／pragma／sqlite_master 只出現在 sources.py。"""
    for p in SRC.glob("*.py"):
        if p.name == "sources.py":
            continue
        code = _code_only(p.read_text(encoding="utf-8")).lower()
        for w in ("information_schema", "pragma_table_info", "sqlite_master", "current_schema", "pg_catalog."):
            assert w not in code, (p.name, w)


@pytest.mark.xfail(strict=True, reason="governance.profile 把實體表名轉小寫後才加引號（sample_sql(url, physical_name.lower(), …)）："
                                       "SQLite 不分大小寫所以沒事，但 PostgreSQL 的 \"Patients\"、\"Visit Notes\" 會變成不存在的 "
                                       "\"patients\"、\"visit notes\"（已在本機 PG 16 實測：relation \"patients\" does not exist）")
def test_profile_keeps_physical_case_for_quoting(blank, monkeypatch):
    import semantic_mcp.governance as gov_mod
    seen = []
    real = gov_mod.sample_sql
    monkeypatch.setattr(gov_mod, "sample_sql", lambda url, table, cols, n: seen.append(table) or real(url, table, cols, n))
    _, gb, _, _ = build(blank)
    gb.profile(None, "patients")          # 語意表 physical = "Patients"
    gb.profile(None, "Visit Notes")
    assert seen == ["Patients", "Visit Notes"], seen

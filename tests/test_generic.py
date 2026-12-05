"""T-007 通用化：換一個行業的資料庫與語意包，只改語意內容與環境變數。

用 SQLite 建一個圖書館借還書的小資料庫，從「只有 package.yaml 的空白語意根目錄」開始，
全程只經 Governance（propose／profile／gaps／approve）與 Tools（context／query／describe_source／fanout）建好語意並答題。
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
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools, build_server
from semantic_mcp.store import pick_package, pick_source

SRC = Path(__file__).resolve().parent.parent / "src" / "semantic_mcp"
PKG = "lib"


def library_db(path: Path):
    con = sqlite3.connect(path)
    con.executescript("""
        create table members(member_no text, name text, kind text);
        create table books(isbn text, title text, shelf text);
        create table loans(loan_id integer, member_no text, isbn text, out_on text, back_on text, lost text);
        insert into members values ('M1','甲','S'),('M2','乙','T'),('M3','丙','S');
        insert into books values ('B1','書一','A'),('B2','書二','A'),('B3','書三','B');
        insert into loans values (1,'M1','B1','2026-11-02','2026-11-10','N'),(2,'M1','B2','2026-11-05',null,'N'),
                                 (3,'M2','B3','2026-11-20',null,'Y'),(4,'M3','B1','2026-10-01','2026-10-09','N');
    """)
    con.commit()
    con.close()


QUESTIONS = {   # 沒寫 source／package：用唯一的 Source 與唯一的語意包
    "context": "圖書館",
    "questions": [
        {"id": "L01", "uses": ["active_loans"], "question": "還沒歸還、也不是遺失的借閱有幾筆？",
         "gold": "SELECT COUNT(*) FROM loans WHERE back_on IS NULL AND lost = 'N'",
         "naive": "SELECT COUNT(*) FROM loans WHERE back_on IS NULL"},
    ],
}


@pytest.fixture
def blank(tmp_path):
    library_db(tmp_path / "library.db")
    root = tmp_path / "semantics"
    (root / PKG).mkdir(parents=True)
    (root / PKG / "package.yaml").write_text(yaml.safe_dump({"description": "圖書館"}), encoding="utf-8")
    (tmp_path / "eval").mkdir()
    (tmp_path / "eval" / "questions.yaml").write_text(yaml.safe_dump(QUESTIONS, allow_unicode=True), encoding="utf-8")
    return root


def ok(r):
    assert r.get("ok") is True and "error" not in r, r
    return r


def test_blank_root_builds_and_answers(blank, monkeypatch):
    monkeypatch.delenv("SEMANTIC_PACKAGE", raising=False)
    tools = Tools(Store(blank), today="2026-11-30")                   # 不指定語意包：唯一的那個
    assert tools.package == PKG and tools.store.errors() == []
    g = Governance(blank, user="librarian", tools=tools)
    rev = Governance(blank, user="reviewer", tools=tools)              # 作者不可核可自己的提案（T-012）
    assert g.package == PKG
    server = build_server(tools, g)                                   # 空白目錄也能起 server
    names = {t.name for t in anyio.run(server.list_tools)}
    assert {"gaps", "profile", "propose", "approve", "query", "context"} <= names

    # 還沒有 Source：回錯誤，說要先建一個
    assert tools.gaps()["count"] == 0
    assert "Source" in tools.query("SELECT 1")["error"]
    assert "Source" in g.profile(None, "loans")["error"]

    # 1. 建 Source → 草稿 Source 不能連（T-010 R-04）→ 核可後才能 profile、describe_source
    ok(g.propose("source", "library", {"name": "借閱系統", "type": "database", "dialect": "sqlite",
                                       "dev_url": "sqlite:///library.db", "description": "日期是 YYYY-MM-DD 字串"}))
    assert "還沒核可" in g.profile(None, "loans")["error"]
    assert "還沒核可" in tools.query("SELECT 1")["error"]
    ok(rev.approve("library"))
    prof = g.profile(None, "loans")
    assert prof["sampled_rows"] == 4, prof
    lost = next(c for c in prof["columns"] if c["column"] == "lost")
    assert {t["value"] for t in lost["top"]} == {"N", "Y"}
    desc = tools.describe_source()
    assert {t["physical"] for t in desc["undefined_tables"]} == {"members", "books", "loans"}

    # 2. 表、欄位、型別、函式、指標（草稿）
    ok(g.propose("table", "loans", {"name": "借閱紀錄", "source": "library", "physical": "loans", "grain": "一次借出"}))
    ok(g.propose("table", "books", {"name": "館藏", "source": "library", "physical": "books", "grain": "一本書"}))
    assert any("loans" in x["where"] for x in tools.gaps()["gaps"]) is False      # 有 grain，沒有空格
    ok(g.propose("field", "loan_back", {"name": "歸還日", "table": "loans", "column": "back_on",
                                        "meaning": "空值代表還沒還"}))
    ok(g.propose("field", "loan_lost", {"name": "遺失註記", "table": "loans", "column": "lost",
                                        "meaning": "Y 代表遺失，不算借出中"}))
    ok(g.propose("semantic_type", "member_no", {"name": "讀者證號", "examples": ["M1"]}))
    ok(g.propose("semantic_type", "isbn", {"name": "書號", "examples": ["B1"]}))
    ok(g.propose("function", "member_books", {
        "name": "讀者借過的書", "source": "library", "params": [{"name": "m", "type": "member_no"}],
        "outputs": [{"column": "isbn", "type": "isbn"}],
        "sql": "SELECT DISTINCT member_no, isbn FROM loans WHERE member_no IN :m"}))
    ok(g.propose("function", "book_titles", {
        "name": "書名", "source": "library", "params": [{"name": "b", "type": "isbn"}],
        "outputs": [{"column": "title"}], "sql": "SELECT isbn, title FROM books WHERE isbn IN :b"}))
    r = ok(g.propose("metric", "active_loans", {
        "name": "借出中", "aliases": ["借出中冊數"], "source": "library", "definition": "還沒歸還且沒遺失的借閱",
        "not_": ["所有沒有歸還日的借閱（含遺失）"], "uses": ["loans"], "value_column": "loan_id", "aggregate": "count",
        "sql": "SELECT loan_id FROM loans WHERE back_on IS NULL AND lost = 'N'",
        "examples": [{"question": "借出中有幾本", "correct": "2", "wrong": "3"}]}))
    assert r["status"] == "draft"
    bad = g.propose("metric", "broken", {"name": "壞", "source": "library", "sql": "SELECT nope FROM loans"})
    assert bad["ok"] is False                                         # SQL 在 SQLite 上真的執行驗證

    # 3. 核可（approvals_required 預設 1；先跑驗收題）
    assert g.pending()["count"] == 9
    for oid in ("loans", "books", "loan_back", "loan_lost", "member_no", "isbn", "member_books",
                "book_titles", "active_loans"):
        ok(rev.approve(oid))
    assert g.pending()["count"] == 0
    ev = g.evaluate()
    assert ev["gold_ok"] and ev["score"] == "1/1", ev

    # 4. 經 Tools 答題
    ctx = tools.context("現在借出中的書有幾本？")
    assert "lib.active_loans" in ctx["objects"] and "lost = 'N'" in ctx["markdown"]
    ans = tools.query("SELECT COUNT(*) FROM loans WHERE back_on IS NULL AND lost = 'N'")
    assert ans["rows"] == [[1]] and "error" not in ans
    desc = tools.describe_source(table="loans")
    cols = {c["column"]: c for c in desc["tables"][0]["columns"]}
    assert cols["lost"]["field"] == "lib.loan_lost" and cols["out_on"]["meaning"] == "未定義"
    fo = tools.fanout("member_books", {"m": ["M1"]})
    assert fo["steps"][-1]["fn"].endswith("book_titles"), fo["steps"]
    assert all(s["status"] == "ok" for s in fo["steps"]), fo["steps"]

    # 5. fly check 的語意檢查（含驗收題）在這個語意根目錄也綠燈
    assert check_main(blank, blank.parent / "eval" / "questions.yaml") == 0


def test_eval_file_package_and_source_fields(blank, tmp_path):
    """題目檔的 package／source 欄位決定在哪解析 uses、連哪個 Source；多個 Source 又沒寫就回錯誤（不猜）。"""
    g = Governance(blank, PKG, user="a")
    for sid in ("one", "two"):
        ok(g.propose("source", sid, {"name": sid, "type": "database", "dialect": "sqlite",
                                     "dev_url": "sqlite:///library.db"}))
    store = Store(blank)
    with pytest.raises(ValueError, match="lib.one、lib.two"):
        pick_source(store, PKG)
    assert pick_source(store, PKG, "two") == "lib.two"
    assert "多個 Source" in g._eval_unavailable()
    data = dict(QUESTIONS, source="two", package=PKG)
    (blank.parent / "eval" / "questions.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    assert g._eval_unavailable() is None
    assert "多個 Source" in Tools(store, PKG).query("SELECT 1")["error"]
    assert "還沒核可" in Tools(store, PKG).query("SELECT 1", source="one")["error"]   # 草稿 Source 不能連（R-04）
    ok(Governance(blank, PKG, user="b").approve("one"))
    assert Tools(Store(blank), PKG).query("SELECT 1", source="one")["rows"] == [[1]]


def test_package_choice_never_guesses(tmp_path, monkeypatch):
    monkeypatch.delenv("SEMANTIC_PACKAGE", raising=False)
    for p in ("a", "b"):
        (tmp_path / p).mkdir()
    store = Store(tmp_path)
    with pytest.raises(ValueError, match="SEMANTIC_PACKAGE"):
        pick_package(store)
    monkeypatch.setenv("SEMANTIC_PACKAGE", "b")
    assert pick_package(store) == "b" and Tools(store).package == "b"
    with pytest.raises(ValueError, match="沒有語意包 zzz"):
        pick_package(store, "zzz")


def test_stdio_server_starts_on_blank_root(blank):
    """`python -m semantic_mcp serve` 對只有 package.yaml 的語意根目錄也能啟動，gaps 可用。"""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    env = {"SEMANTIC_ROOT": str(blank), "SEMANTIC_USER": "x",
           "PYTHONPATH": os.pathsep.join([str(SRC.parent), os.environ.get("PYTHONPATH", "")]),
           "SEMANTIC_ALLOW_DEV_URL": "1", "SEMANTIC_ALLOW_SUPERUSER": "1"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "semantic_mcp", "serve"], env=env,
                                   cwd=str(blank.parent))

    async def go():
        async with stdio_client(params) as (read, write_), ClientSession(read, write_) as session:
            with anyio.fail_after(60):
                await session.initialize()
                res = await session.call_tool("gaps", {})
                return json.loads(res.content[0].text)
    assert anyio.run(go)["count"] == 0


# ---------------------------------------------------------------- 程式碼裡沒有特定系統或行業的寫死字樣

FORBIDDEN = ("erp_pg", "鼎新")


def _code_lines(text: str):
    for ln in text.splitlines():
        code = ln.split("#", 1)[0] if not ln.lstrip().startswith("#") else ""
        yield code


@pytest.mark.parametrize("path", sorted(SRC.glob("*.py")), ids=lambda p: p.name)
def test_no_system_specific_hardcodes(path):
    hits = [(i, ln) for i, ln in enumerate(_code_lines(path.read_text(encoding="utf-8")), 1)
            if any(w in ln for w in FORBIDDEN)]
    assert not hits, hits


def test_tool_texts_are_industry_neutral():
    """MCP instructions 與工具說明不提特定行業用語、特定語意包或 Source 名稱。"""
    from semantic_mcp import server as srv
    texts = [srv.INSTRUCTIONS, srv.GOV_INSTRUCTIONS]
    words = ("erp", "鼎新", "營收", "客戶", "訂單", "出貨", "revenue", "core")
    src = (SRC / "server.py").read_text(encoding="utf-8")
    texts += re.findall(r'def \w+\([^)]*\)[^:]*:\n\s+"""(.*?)"""', src.split("def build_server")[1], re.S)
    assert len(texts) > 15
    bad = [(w, t[:40]) for t in texts for w in words if w in t.lower()]
    assert not bad, bad

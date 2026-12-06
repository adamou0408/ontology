"""T-046：同一個欄位經 query、compute group_by、get／profile 樣本值三條路徑，遮罩結果一致（masking.field_mask 單一來源）。

規則（docs/semantic-guide.md「機密／個資遮罩」）：宣告 confidential／pii 的欄位遮；同一個 Source 裡實體欄名相同
（不分大小寫）的欄位也遮（query 的遮罩在 SQL 名稱層級判斷，寧可多遮）。沒有依欄名字面猜的啟發式。
"""
import sqlite3
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import MASK, Computer
from semantic_mcp.governance import Governance
from semantic_mcp.masking import field_mask, sensitive_names
from semantic_mcp.server import Tools
from semantic_mcp.sources import clear_privilege_guards
from test_store import write

import os as _os  # T-079
_SFX = f"_{_os.getpid()}"   # T-079：PG 庫名／角色名加行程唯一後綴，多個 pytest 行程同時跑不互撞

OK = {"status": "approved"}
META = {"definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], **OK}
PG_ADMIN = "postgresql://dev:dev@localhost/postgres"
PG_DB = f"t046_mask{_SFX}"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _package(root: Path, url: str, dialect: str, names: dict) -> Store:
    """業務員表與被保險人表都有「姓名」欄；只有被保險人的標 pii；指標 保費 可依業務員姓名分組。"""
    n = names
    write(root, "p/package.yaml", {"description": "x"})
    write(root, "p/sources/db.yaml", {"name": "db", "type": "database", "dialect": dialect, "url_env": "T046_URL",
                                      "dev_url": url, **OK})
    write(root, "p/tables/agents.yaml", {"name": "業務員", "source": "db", "physical": n["agt"], "grain": "一位",
                                         "keys": [n["aid"]], **OK})
    write(root, "p/tables/insureds.yaml", {"name": "被保險人", "source": "db", "physical": n["ins"], "grain": "一位",
                                           "keys": [n["iid"]], **OK})
    write(root, "p/tables/pols.yaml", {"name": "保單", "source": "db", "physical": n["pol"], "grain": "一張",
                                       "keys": [n["pid"]], **OK})
    write(root, "p/types/agtid.yaml", {"name": "業務員代號", **OK})
    write(root, "p/fields/agt_id.yaml", {"name": "業務員代號", "table": "agents", "column": n["aid"], "meaning": "m",
                                         "semantic_type": "agtid", **OK})
    write(root, "p/fields/agt_name.yaml", {"name": "業務員姓名", "table": "agents", "column": n["name"],
                                           "meaning": "m", **OK})
    write(root, "p/fields/ins_name.yaml", {"name": "被保險人姓名", "table": "insureds", "column": n["name"],
                                           "meaning": "m", "sensitivity": "pii", **OK})
    write(root, "p/fields/agt_region.yaml", {"name": "業務員區域", "table": "agents", "column": n["region"],
                                             "meaning": "m", **OK})
    write(root, "p/metrics/premium.yaml", {
        "name": "保費", "source": "db", "uses": ["pols"],
        "sql": f"SELECT p.{n['pid']} AS pid, p.{n['aid']} AS {n['aid']}, p.{n['amt']} AS value FROM {n['pol']} p",
        "outputs": [{"column": "pid"}, {"column": n["aid"], "type": "agtid"}, {"column": "value"}], **META})
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


def _three_paths(s: Store, root: Path, n: dict) -> dict:
    """同一個欄位（業務員姓名）在 get、query、compute group_by、profile 樣本值的遮罩結果。"""
    t = Tools(s, "p", "2026-12-01")
    g = t.get("agt_name")
    q = t.query(f"SELECT {n['aid']}, {n['name']} FROM {n['agt']} ORDER BY {n['aid']}", source="db")
    assert "error" not in q, q
    c = Computer(s, "p", today="2026-12-01").compute("premium", group_by=["agt_name"])
    assert "error" not in c, c
    pr = Governance(root, "p", user="alice").profile("db", "agents", [n["name"], n["region"]])
    assert "error" not in pr, pr
    prof = {col["column"].lower(): col for col in pr["columns"]}
    return {
        "get": bool(g.get("masked")),
        "query": all(r[1] == MASK for r in q["rows"]) and bool(q["rows"]),
        "compute": all(r[0] == MASK for r in c["rows"]) and bool(c["rows"]),
        "profile": bool(prof[n["name"].lower()].get("masked")) and prof[n["name"].lower()]["samples"] == [],
        "_q": q, "_c": c, "_g": g,
        "_region_plain": prof[n["region"].lower()]["samples"] != [],
    }


SQLITE_NAMES = {"agt": "業務員", "ins": "被保險人", "pol": "保單", "aid": "業務員代號", "iid": "證號", "pid": "保單號碼",
                "name": "姓名", "region": "區域", "amt": "保費"}
PG_NAMES = {"agt": "agents", "ins": "insureds", "pol": "pols", "aid": "agt_id", "iid": "ins_id", "pid": "pol_no",
            "name": "nm", "region": "region", "amt": "prem"}


def _sqlite(tmp_path: Path) -> str:
    n = SQLITE_NAMES
    con = sqlite3.connect(tmp_path / "p.db")
    con.executescript(f"""
        create table {n['agt']}({n['aid']} text, {n['name']} text, {n['region']} text);
        insert into {n['agt']} values ('A1','周俊翰','北'),('A2','林雅婷','南');
        create table {n['ins']}({n['iid']} text, {n['name']} text);
        insert into {n['ins']} values ('I1','王小明');
        create table {n['pol']}({n['pid']} text, {n['aid']} text, {n['amt']} real);
        insert into {n['pol']} values ('P1','A1',100),('P2','A1',50),('P3','A2',70);
    """)
    con.commit()
    con.close()
    return f"sqlite:///{tmp_path / 'p.db'}"


def _pg() -> str:
    psycopg = pytest.importorskip("psycopg")
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            con.execute(f"DROP DATABASE IF EXISTS {PG_DB} WITH (FORCE)")      # 只動本測試自己的資料庫
            con.execute(f"CREATE DATABASE {PG_DB}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    url = f"postgresql://dev:dev@localhost/{PG_DB}"
    n = PG_NAMES
    with psycopg.connect(url, autocommit=True) as con:
        con.execute(f"create table {n['agt']}({n['aid']} text, {n['name']} text, {n['region']} text)")
        con.execute(f"insert into {n['agt']} values ('A1','Chou','N'),('A2','Lin','S')")
        con.execute(f"create table {n['ins']}({n['iid']} text, {n['name']} text)")
        con.execute(f"insert into {n['ins']} values ('I1','Wang')")
        con.execute(f"create table {n['pol']}({n['pid']} text, {n['aid']} text, {n['amt']} numeric)")
        con.execute(f"insert into {n['pol']} values ('P1','A1',100),('P2','A1',50),('P3','A2',70)")
    return url


@pytest.fixture
def sqlite_pkg(tmp_path):
    root = tmp_path / "sem"
    return _package(root, _sqlite(tmp_path), "sqlite", SQLITE_NAMES), root, SQLITE_NAMES


@pytest.fixture(scope="module")
def pg_url():
    return _pg()


@pytest.fixture
def pg_pkg(tmp_path, pg_url):
    root = tmp_path / "sem"
    return _package(root, pg_url, "postgresql", PG_NAMES), root, PG_NAMES


@pytest.mark.parametrize("pkg", ["sqlite_pkg", "pg_pkg"])
def test_same_name_column_masked_on_all_paths(request, pkg, monkeypatch):
    """被保險人.姓名 標 pii → 業務員.姓名（internal）在 get、query、compute、profile 一律遮（T-046 重現情境）。
    名稱層級（D-099）；D-120 起是預設，仍明確設 SEMANTIC_MASK_PRECISE=0。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "0")
    s, root, n = request.getfixturevalue(pkg)
    r = _three_paths(s, root, n)
    assert (r["get"], r["query"], r["compute"], r["profile"]) == (True, True, True, True), r
    assert r["_region_plain"]                                    # 沒撞名的欄位照常有樣本值
    assert r["_q"]["mask_basis"] == {n["name"]: "p.ins_name"}     # query 說明依據
    assert any("p.ins_name" in a for a in r["_c"]["applied"])     # compute 說明依據
    assert "p.ins_name" in r["_g"]["mask_note"]                   # get 說明依據
    assert [row[1] for row in r["_c"]["rows"]] and all(isinstance(row[1], (int, float)) or row[1] != MASK
                                                        for row in r["_c"]["rows"])   # 彙總值不遮


@pytest.mark.parametrize("pkg", ["sqlite_pkg", "pg_pkg"])
def test_precise_default_agent_name_plain_on_all_paths(request, pkg, monkeypatch):
    """T-055：依表精確遮罩（D-120 起預設關閉，明確開啟）業務員.姓名 在 get、query、compute、profile 都是明文；被保險人.姓名 照遮。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    s, root, n = request.getfixturevalue(pkg)
    r = _three_paths(s, root, n)
    assert (r["get"], r["query"], r["compute"], r["profile"]) == (False, False, False, False), r
    assert all(row[1] != MASK for row in r["_q"]["rows"]) and all(row[0] != MASK for row in r["_c"]["rows"])
    assert field_mask(s, "p.ins_name")["basis"] == "declared"
    q = Tools(s, "p", "2026-12-01").query(f"SELECT {n['name']} FROM {n['ins']}", source="db")
    assert q["masked"] == [n["name"]] and all(row[0] == MASK for row in q["rows"]), q


@pytest.mark.parametrize("pkg", ["sqlite_pkg", "pg_pkg"])
def test_no_declaration_no_mask_on_all_paths(request, pkg):
    """拿掉 pii 宣告後，同一個欄位在三條路徑都不遮（沒有依欄名字面猜的啟發式）。"""
    s, root, n = request.getfixturevalue(pkg)
    write(root, "p/fields/ins_name.yaml", {"name": "被保險人姓名", "table": "insureds", "column": n["name"],
                                           "meaning": "m", **OK})
    s = Store(root)
    r = _three_paths(s, root, n)
    assert not r["get"] and "masked" not in r["_q"]
    assert all(row[1] != MASK for row in r["_q"]["rows"])
    assert all(row[0] != MASK for row in r["_c"]["rows"])
    assert r["_region_plain"]


def test_field_mask_is_the_single_source(sqlite_pkg, monkeypatch):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "0")   # 名稱層級（D-099）；T-055 起預設是依表精確遮罩
    s, _, n = sqlite_pkg
    assert field_mask(s, "p.ins_name") == {"masked": True, "basis": "declared", "declared_by": "p.ins_name"}
    assert field_mask(s, "p.agt_name") == {"masked": True, "basis": "same_column_name", "declared_by": "p.ins_name"}
    assert field_mask(s, "p.agt_region") is None
    assert sensitive_names(s, "p.db") == {n["name"].lower(): "p.ins_name"}
    assert Tools(s, "p", "2026-12-01").sensitive_columns("p.db") == sensitive_names(s, "p.db")


def test_cannot_filter_by_same_name_column(sqlite_pkg, monkeypatch):
    """遮罩的維度不能當篩選（V-04）：撞名而遮的欄位同樣不能用來逐值試探（名稱層級，SEMANTIC_MASK_PRECISE=0）。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "0")
    s, _, _ = sqlite_pkg
    out = Computer(s, "p", today="2026-12-01").compute("premium", filters={"agt_name": "周俊翰"})
    assert "error" in out, out

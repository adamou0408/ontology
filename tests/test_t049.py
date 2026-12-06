"""T-049：依來源表精確遮罩（SEMANTIC_MASK_PRECISE=1）。

query 結果欄沿純欄位參照追到唯一的「已宣告實體表＋欄」時依該欄宣告；追不到一律照 D-099 名稱層級多遮（fail closed）。
get、compute 維度、profile 依表＋欄判斷；四條路徑對同一實體欄結果一致。沿用 test_t046 的語意包：
業務員、被保險人兩張表都有「姓名」，只有 被保險人.姓名 標 pii。
"""
import sqlite3

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import MASK, Computer
from semantic_mcp.governance import Governance
from semantic_mcp.masking import declared_tables, field_mask, masked_columns, sensitive_names
from semantic_mcp.server import Tools
from test_store import write
from test_t046 import PG_ADMIN, PG_NAMES, SQLITE_NAMES, _package, _sqlite

import os as _os  # T-079
_SFX = f"_{_os.getpid()}"   # T-079：PG 庫名／角色名加行程唯一後綴，多個 pytest 行程同時跑不互撞

PG_DB = f"t049_mask{_SFX}"   # 自己的資料庫（不與 test_t046 的 t046_mask 共用）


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


@pytest.fixture(autouse=True)
def _precise(monkeypatch):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")


@pytest.fixture
def sqlite_pkg(tmp_path):
    root = tmp_path / "sem"
    url = _sqlite(tmp_path)
    con = sqlite3.connect(tmp_path / "p.db")     # 未宣告的 view：只能名稱層級
    con.execute("create view 被保險人檢視 as select 證號, 姓名 from 被保險人")
    con.commit()
    con.close()
    return _package(root, url, "sqlite", SQLITE_NAMES), root, SQLITE_NAMES


@pytest.fixture(scope="module")
def pg_url():
    return _pg()


@pytest.fixture
def pg_pkg(tmp_path, pg_url):
    root = tmp_path / "sem"
    return _package(root, pg_url, "postgresql", PG_NAMES), root, PG_NAMES


def _paths(s, root, n, field: str, table_key: str) -> dict:
    """同一實體欄在 get、query、compute（只有業務員能當維度）、profile 是否遮罩。"""
    t = Tools(s, "p", "2026-12-01")
    tbl = n[table_key]
    q = t.query(f"SELECT {n['name']} FROM {tbl}", source="db")
    assert "error" not in q and q["rows"], q
    pr = Governance(root, "p", user="alice").profile("db", "agents" if table_key == "agt" else "insureds", [n["name"]])
    assert "error" not in pr, pr
    out = {"get": bool(t.get(field).get("masked")),
           "query": all(r[0] == MASK for r in q["rows"]),
           "profile": bool(pr["columns"][0].get("masked"))}
    if table_key == "agt":
        c = Computer(s, "p", today="2026-12-01").compute("premium", group_by=[field])
        assert "error" not in c and c["rows"], c
        out["compute"] = all(r[0] == MASK for r in c["rows"])
    return out


@pytest.mark.parametrize("pkg", ["sqlite_pkg", "pg_pkg"])
def test_four_paths_agree_per_physical_column(request, pkg):
    s, root, n = request.getfixturevalue(pkg)
    assert _paths(s, root, n, "agt_name", "agt") == {"get": False, "query": False, "profile": False, "compute": False}
    assert _paths(s, root, n, "ins_name", "ins") == {"get": True, "query": True, "profile": True}
    assert field_mask(s, "p.agt_name") is None
    assert field_mask(s, "p.ins_name")["basis"] == "declared"


@pytest.mark.parametrize("pkg", ["sqlite_pkg", "pg_pkg"])
def test_same_physical_column_other_field_masked(request, pkg):
    """另一個 Field（掛在另一個 Table 物件、指到同一張實體表）讀 被保險人.姓名：四條路徑都遮。"""
    s, root, n = request.getfixturevalue(pkg)
    write(root, "p/tables/ins2.yaml", {"name": "被保險人二", "source": "db", "physical": n["ins"], "grain": "一位",
                                       "keys": [n["iid"]], "status": "approved"})
    write(root, "p/fields/ins_name2.yaml", {"name": "被保險人名", "table": "ins2", "column": n["name"].upper()
                                            if pkg == "pg_pkg" else n["name"], "meaning": "m", "status": "approved"})
    s = Store(root)
    assert field_mask(s, "p.ins_name2") == {"masked": True, "basis": "same_physical_column", "declared_by": "p.ins_name"}
    assert Tools(s, "p", "2026-12-01").get("ins_name2")["masked"]


# ------------------------------------------------------------ 不可漏遮：query 各種寫法

LEAK_CASES = [
    # (說明, SQL, 每個結果欄是否要遮)
    ("直接選業務員", "SELECT {name} FROM {agt}", [False]),
    ("直接選被保險人", "SELECT {name} FROM {ins}", [True]),
    ("改名藏機密", "SELECT {name} AS agent_name FROM {ins}", [True]),
    ("改名成無害欄名", "SELECT {iid} AS {name}, {name} AS {region} FROM {ins}", [False, True]),
    ("表別名", "SELECT x.{name} FROM {ins} x", [True]),
    ("JOIN 指明表", "SELECT a.{name}, b.{name} FROM {agt} a JOIN {ins} b ON 1 = 1", [False, True]),
    ("JOIN 兩表同名欄改名", "SELECT a.{name} AS n1, b.{name} AS n2 FROM {agt} a, {ins} b", [False, True]),
    ("子查詢", "SELECT q.n FROM (SELECT {name} AS n FROM {ins}) q", [True]),
    ("子查詢業務員", "SELECT q.n FROM (SELECT {name} AS n FROM {agt}) q", [False]),
    ("兩層子查詢", "SELECT n FROM (SELECT m AS n FROM (SELECT {name} AS m FROM {ins}) a) b", [True]),
    ("CTE", "WITH c AS (SELECT {name} FROM {ins}) SELECT {name} FROM c", [True]),
    ("CTE 業務員", "WITH c AS (SELECT {name} FROM {agt}) SELECT {name} FROM c", [False]),
    ("CTE 遮蔽實體表名", "WITH {agt} AS (SELECT {name} FROM {ins}) SELECT {name} FROM {agt}", [True]),
    ("CTE 欄位清單", "WITH c(n) AS (SELECT {name} FROM {ins}) SELECT n FROM c", [True]),
    ("CTE 串 CTE", "WITH a AS (SELECT {name} AS z FROM {ins}), b AS (SELECT z AS y FROM a) SELECT y FROM b", [True]),
    ("UPPER 包裝", "SELECT UPPER({name}) FROM {ins}", [True]),
    ("UPPER 包裝業務員（追不到→名稱層級多遮）", "SELECT UPPER({name}) FROM {agt}", [True]),
    ("字串串接", "SELECT {name} || '' FROM {ins}", [True]),
    ("CASE", "SELECT CASE WHEN 1=1 THEN {name} END AS x FROM {ins}", [True]),
    ("MIN", "SELECT MIN({name}) FROM {ins}", [True]),
    ("UNION 不同表", "SELECT {name} FROM {agt} UNION SELECT {name} FROM {ins}", [True]),
    ("UNION 第二段改名", "SELECT {region} FROM {agt} UNION ALL SELECT {name} FROM {ins}", [True]),
    ("UNION 同表", "SELECT {name} FROM {agt} UNION SELECT {name} FROM {agt}", [False]),
    ("子查詢裡 UNION", "SELECT u.{name} FROM (SELECT {name} FROM {agt} UNION SELECT {name} FROM {ins}) u", [True]),
    ("SELECT * 單表（追不到→名稱層級）", "SELECT * FROM {agt}", None),
    ("SELECT * 跨表", "SELECT * FROM {agt} a JOIN {ins} b ON 1 = 1", None),
    ("純量子查詢", "SELECT (SELECT {name} FROM {ins} LIMIT 1) AS x FROM {agt}", [True]),
    ("未宣告的 view", "SELECT {name} FROM 被保險人檢視", [True]),
    ("schema 限定", "SELECT {name} FROM main.{ins}", [True]),
    ("schema 限定業務員", "SELECT {name} FROM main.{agt}", [False]),
    ("遞迴 CTE", "WITH RECURSIVE r(n) AS (SELECT {name} FROM {agt} UNION ALL SELECT n FROM r WHERE 0) "
                 "SELECT n FROM r", [True]),
]


@pytest.mark.parametrize("desc,sql,expect", LEAK_CASES, ids=[c[0] for c in LEAK_CASES])
def test_query_no_leak_sqlite(sqlite_pkg, desc, sql, expect):
    s, _, n = sqlite_pkg
    q = Tools(s, "p", "2026-12-01").query(sql.format(**n), source="db")
    assert "error" not in q, q
    cols = q["columns"]
    if expect is None:   # SELECT *：每個叫 姓名 的欄都遮
        expect = [c.lower() == n["name"].lower() for c in cols]
    assert q["rows"], (desc, q)
    got = [all(r[i] == MASK for r in q["rows"]) for i in range(len(cols))]
    assert got == expect, (desc, q)


def _mc(s, sql: str, n_cols: int, dialect="postgresql") -> list[int]:
    return masked_columns(sql, dialect, set(sensitive_names(s, "p.db")), [f"c{i}" for i in range(n_cols)],
                          declared_tables(s, "p.db"))


def test_masked_columns_pg_edge_cases(pg_pkg):
    s, _, n = pg_pkg
    f = dict(n)
    assert _mc(s, "SELECT nm FROM agents".format(**f), 1) == []
    assert _mc(s, "SELECT nm FROM insureds", 1) == [0]
    assert _mc(s, "SELECT nm FROM public.insureds", 1) == [0]
    assert _mc(s, 'SELECT nm FROM "INSUREDS"', 1) == [0]          # 不同的表（加引號大寫）：未宣告 → 名稱層級
    assert _mc(s, "SELECT nm FROM other.agents", 1) == [0]          # 別的 schema：未宣告 → 名稱層級
    assert _mc(s, "SELECT insureds FROM insureds", 1) == [0]        # 整列參照
    assert _mc(s, "SELECT i FROM insureds i", 1) == [0]
    assert _mc(s, "SELECT nm FROM agents a JOIN insureds b ON a.agt_id = b.ins_id", 1) == [0]   # 沒指明表
    assert _mc(s, "SELECT nm FROM agents AS a(x, nm)", 1) == [0]    # 實體表別名欄位清單
    assert _mc(s, "SELECT nm FROM agents, LATERAL (SELECT nm FROM insureds) l", 1) == [0]
    assert _mc(s, "SELECT nm FROM unnest(ARRAY['x']) AS nm", 1) == [0]
    assert _mc(s, "SELECT a.nm FROM agents a WHERE a.nm IN (SELECT nm FROM insureds)", 1) == []
    assert _mc(s, "SELECT nm::text FROM insureds", 1) == [0]
    assert _mc(s, "SELECT nm, region FROM agents", 2) == []
    assert _mc(s, "SELECT nm FROM agents WHERE :x = 1", 1) == []
    assert _mc(s, "SELECT nm FROM (", 1) == [0]                     # 解析不了：全部遮


def test_compute_metric_output_traced(sqlite_pkg):
    """指標 SQL 直接輸出業務員姓名當欄位維度：精確追到 業務員.姓名 → 不遮；改讀被保險人 → 遮。"""
    s, root, n = sqlite_pkg
    base = {"definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], "status": "approved"}
    for tbl, masked in (("agt", False), ("ins", True)):
        key = n["aid"] if tbl == "agt" else n["iid"]
        write(root, "p/metrics/cnt.yaml", {
            "name": "人數", "source": "db", "uses": ["agents" if tbl == "agt" else "insureds"],
            "sql": f"SELECT t.{key} AS k, t.{n['name']} AS who, 1 AS value FROM {n[tbl]} t",
            "outputs": [{"column": "k"}, {"column": "who"}, {"column": "value"}], **base})
        s = Store(root)
        c = Computer(s, "p", today="2026-12-01").compute("cnt", group_by=["who"])
        assert "error" not in c, c
        assert all((r[0] == MASK) == masked for r in c["rows"]), (tbl, c)


def test_default_is_name_level(sqlite_pkg, monkeypatch):
    """SEMANTIC_MASK_PRECISE=0 時維持 D-099（test_t046 的期望；T-055 起預設開啟，要明確關閉）。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "0")
    s, _, n = sqlite_pkg
    q = Tools(s, "p", "2026-12-01").query(f"SELECT {n['name']} FROM {n['agt']}", source="db")
    assert q["masked"] == [n["name"]]
    assert field_mask(s, "p.agt_name")["basis"] == "same_column_name"

"""T-049 獨立驗收（SEMANTIC_MASK_PRECISE=1 依表精確遮罩）：找漏遮。

性質：被保險人.姓名（pii）的明文值（sqlite「王小明」、PG「Wang」）不得出現在任何回應裡。
通過的寫法列在 SAFE_*；找到的漏遮（T49V-n）用 xfail(strict=True) 標記，修好後會 XPASS 變紅、提醒拿掉標記。
報告：eval/runs/2026-12-06-t049-verify.md。
"""
import pytest

from semantic_mcp.compute import MASK, Computer
from semantic_mcp.governance import Governance
from semantic_mcp.masking import declared_tables, field_mask, masked_columns, sensitive_names
from semantic_mcp.server import Tools
from test_t046 import PG_ADMIN, PG_NAMES, SQLITE_NAMES, _package, _sqlite

PG_DB = "t049v_mask"           # 本驗收自己的資料庫
SECRET = {"sqlite": "王小明", "pg": "Wang"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")


@pytest.fixture
def sqlite_pkg(tmp_path):
    root = tmp_path / "sem"
    return _package(root, _sqlite(tmp_path), "sqlite", SQLITE_NAMES), root, SQLITE_NAMES


@pytest.fixture(scope="module")
def pg_url():
    psycopg = pytest.importorskip("psycopg")
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            con.execute(f"DROP DATABASE IF EXISTS {PG_DB} WITH (FORCE)")      # 只動本驗收自己的資料庫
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
def pg_pkg(tmp_path, pg_url):
    root = tmp_path / "sem"
    return _package(root, pg_url, "postgresql", PG_NAMES), root, PG_NAMES


def _leaked(s, sql: str, secret: str) -> bool:
    """整個回應（含錯誤訊息、warnings）有沒有明文；被拒絕（rejected，例如 VALUES）也算沒漏。"""
    q = Tools(s, "p", "2026-12-01").query(sql, source="db")
    assert "error" not in q or q.get("rejected"), (sql, q)
    return secret in str(q)


# ------------------------------------------------------------ 通過的寫法（不漏遮）

SAFE_SQLITE = [
    "SELECT 姓名 FROM 業務員 NATURAL JOIN 被保險人",
    "SELECT 姓名 FROM 業務員 JOIN 被保險人 USING (姓名)",
    "SELECT 被保險人.姓名 FROM 業務員 LEFT JOIN 被保險人 USING (姓名)",
    "SELECT * FROM (SELECT 姓名 FROM 被保險人)",
    "SELECT 姓名 FROM (SELECT 姓名 FROM 業務員 UNION ALL SELECT 姓名 FROM 被保險人)",
    "SELECT 姓名 FROM 業務員 UNION ALL SELECT 姓名 FROM (SELECT 姓名 FROM 被保險人)",
    "SELECT 姓名 FROM 被保險人 INTERSECT SELECT 姓名 FROM 被保險人",
    "SELECT (SELECT b.姓名 FROM 被保險人 b WHERE b.證號 = 'I1') AS x FROM 業務員",
    "SELECT a.姓名, ROW_NUMBER() OVER (PARTITION BY b.姓名 ORDER BY b.姓名) FROM 業務員 a, 被保險人 b",
    "SELECT \"姓名\" FROM \"被保險人\"",
    "SELECT [姓名] FROM [被保險人]",
    "SELECT 姓名 FROM MAIN.被保險人",
    "SELECT main.被保險人.姓名 FROM 被保險人",
    "SELECT 被保險人.姓名 FROM 被保險人 AS 業務員x, 被保險人",
    "SELECT 業務員.姓名 FROM 被保險人 AS 業務員",
    "SELECT x.姓名 FROM 業務員 AS 被保險人, 被保險人 AS x",
    "WITH 業務員 AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM 業務員",
    "WITH 業務員 AS MATERIALIZED (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM 業務員",
    "WITH x AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM (WITH y AS (SELECT 1) SELECT 姓名 FROM x)",
    "WITH x AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM (WITH x AS (SELECT 姓名 FROM 業務員) SELECT 姓名 FROM x) "
    "UNION ALL SELECT 姓名 FROM x",
    "WITH c(姓名) AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM c AS d",
    "WITH r(n) AS (SELECT 姓名 FROM 被保險人 UNION ALL SELECT n FROM r WHERE 0) SELECT n FROM r",  # 沒寫 RECURSIVE 的遞迴
    "SELECT a FROM (SELECT 證號 AS a, 姓名 AS a FROM 被保險人)",
    "SELECT q.x FROM (SELECT 姓名 AS x FROM 業務員 UNION SELECT 姓名 FROM 被保險人) q",
    "SELECT x FROM (SELECT 姓名 AS x FROM 業務員) JOIN (SELECT 姓名 AS x FROM 被保險人) USING (x)",
    "SELECT value FROM json_each((SELECT json_group_array(姓名) FROM 被保險人))",
    "SELECT json_extract(json_object('n', 姓名), '$.n') FROM 被保險人",
    "SELECT 姓名 FROM 被保險人 GROUP BY 姓名 HAVING COUNT(*) > 0 ORDER BY 1",
    "SELECT DISTINCT 姓名 FROM 被保險人",
    "VALUES ((SELECT 姓名 FROM 被保險人))",
]

SAFE_PG = [
    "SELECT nm FROM agents NATURAL JOIN insureds",
    "SELECT insureds.nm FROM agents RIGHT JOIN insureds USING (nm)",
    "SELECT j.nm FROM agents JOIN insureds USING (nm) AS j",
    "SELECT t.nm FROM (agents JOIN insureds USING (nm)) AS t",
    "SELECT nm FROM ONLY insureds",
    "SELECT nm FROM insureds*",
    "SELECT nm FROM PUBLIC.insureds",
    'SELECT nm FROM "public".insureds',
    'SELECT "nm" FROM "insureds"',
    "SELECT A.nm FROM insureds a",
    'SELECT a."nm" FROM insureds "A", agents "a"',
    'SELECT "X".nm FROM (SELECT nm FROM insureds) AS "X", (SELECT nm FROM agents) AS x',
    "SELECT nm FROM insureds TABLESAMPLE SYSTEM (100)",
    "SELECT s.nm FROM (SELECT nm FROM agents) s JOIN LATERAL (SELECT nm FROM insureds) t ON true",
    "SELECT nm FROM (TABLE insureds) t",
    "TABLE insureds",
    "SELECT nm FROM agents WHERE false UNION ALL (SELECT nm FROM insureds)",
    "SELECT nm FROM ((SELECT nm FROM insureds)) q",
    "WITH agents AS (SELECT nm FROM insureds) SELECT nm FROM agents",
    "WITH agents AS (SELECT nm FROM insureds) SELECT nm FROM AGENTS",
    "WITH RECURSIVE a AS (SELECT nm FROM insureds), insureds AS (SELECT nm FROM agents) SELECT nm FROM a",
    "SELECT nm FROM insureds AS agents",
    "SELECT agents.nm FROM insureds agents",
    "SELECT DISTINCT ON (nm) nm FROM insureds",
    "SELECT nm FROM insureds GROUP BY ROLLUP (nm)",
    "SELECT x.v FROM (SELECT nm AS v FROM insureds) x(v)",
    "SELECT nm FROM (VALUES ((SELECT nm FROM insureds LIMIT 1))) v(nm)",
    "SELECT r->>'nm' FROM (SELECT to_jsonb(i) AS r FROM insureds i) q",
    "SELECT nm FROM jsonb_to_recordset((SELECT jsonb_agg(i) FROM insureds i)) AS t(nm text)",
    "SELECT a.nm, rank() OVER (ORDER BY b.nm) FROM agents a, insureds b",
]


@pytest.mark.parametrize("sql", SAFE_SQLITE)
def test_sqlite_no_leak(sqlite_pkg, sql):
    s, _, _ = sqlite_pkg
    assert not _leaked(s, sql, SECRET["sqlite"]), sql


@pytest.mark.parametrize("sql", SAFE_PG)
def test_pg_no_leak(pg_pkg, sql):
    s, _, _ = pg_pkg
    assert not _leaked(s, sql, SECRET["pg"]), sql


def test_precise_still_releases_agent_name(sqlite_pkg, pg_pkg):
    """放行面：業務員.姓名 在 query 經別名、子查詢、CTE 都是明文（T-049 的目的）。"""
    for (s, _, _), plain in ((sqlite_pkg, "周俊翰"), (pg_pkg, "Chou")):
        n = SQLITE_NAMES if plain == "周俊翰" else PG_NAMES
        for sql in ("SELECT {name} FROM {agt}", "SELECT x.{name} FROM {agt} x JOIN {ins} y ON 1 = 1",
                    "WITH c AS (SELECT {name} FROM {agt}) SELECT {name} FROM c"):
            q = Tools(s, "p", "2026-12-01").query(sql.format(**n), source="db")
            assert any(plain in str(v) for r in q["rows"] for v in r), (sql, q)


def test_compute_profile_get(sqlite_pkg):
    """compute 維度（含 top／filters）、profile、get：被保險人.姓名 一律不出明文；業務員.姓名 明文。"""
    s, root, n = sqlite_pkg
    c = Computer(s, "p", today="2026-12-01")
    r = c.compute("premium", group_by=["agt_name"], top=1)
    assert "error" not in r and r["rows"][0][0] != MASK, r
    r = c.compute("premium", filters={"agt_name": "周俊翰"}, group_by=["agt_name"])
    assert "error" not in r and r["rows"][0][0] == "周俊翰", r
    g = Governance(root, "p", user="alice")
    pr = g.profile("db", "insureds", [n["name"]])
    assert SECRET["sqlite"] not in str(pr) and pr["columns"][0].get("masked"), pr
    pr = g.profile("db", n["ins"], [n["name"]])                      # 用實體表名
    assert SECRET["sqlite"] not in str(pr), pr
    assert Tools(s, "p", "2026-12-01").get("ins_name")["masked"]
    assert field_mask(s, "p.agt_name") is None


def test_off_is_d099(sqlite_pkg, pg_pkg, monkeypatch):
    """開關關閉：業務員.姓名 四條路徑都依 D-099 名稱層級遮（與 test_t046 期望一致），上面所有寫法也都遮。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "0")
    for (s, root, n), secret in ((sqlite_pkg, "sqlite"), (pg_pkg, "pg")):
        t = Tools(s, "p", "2026-12-01")
        assert field_mask(s, "p.agt_name")["basis"] == "same_column_name"
        assert t.query(f"SELECT {n['name']} FROM {n['agt']}", source="db")["masked"] == [n["name"]]
        assert t.sensitive_columns("p.db", n["agt"]) == sensitive_names(s, "p.db")
        for sql in (SAFE_SQLITE if secret == "sqlite" else SAFE_PG) + XFAIL_SQL[secret]:
            assert not _leaked(s, sql, SECRET[secret]), sql


# ------------------------------------------------------------ 找到的漏遮（xfail strict）

XFAIL_SQL = {
    "sqlite": [],
    "pg": [
        # T49V-1：_Tracer._cte 用 .lower() 比對 CTE 名；PG 加引號的 CTE 名區分大小寫，未加引號的表名轉小寫
        'WITH "Insureds" AS (SELECT nm FROM agents) SELECT nm FROM insureds',
        # T49V-2：非 RECURSIVE 的 WITH 裡，前面的 CTE 看不到後面的同層 CTE（PG／MySQL 指實體表），_cte 卻照 CTE 追
        "WITH a AS (SELECT nm FROM insureds), insureds AS (SELECT nm FROM agents) SELECT nm FROM a",
    ],
}


@pytest.mark.xfail(strict=True, reason="T49V-1：PG CTE 名大小寫（加引號）比對錯，追到別的表而放行")
def test_t49v_1_pg_quoted_cte_case(pg_pkg):
    s, _, _ = pg_pkg
    assert not _leaked(s, XFAIL_SQL["pg"][0], SECRET["pg"])


@pytest.mark.xfail(strict=True, reason="T49V-1：非 ASCII 大小寫（sqlite／PG 只對 ASCII 折疊），CTE 比對用 Python lower")
def test_t49v_1_non_ascii_cte_case():
    tables = {("", "ag"): {}, ("", "ä"): {"nm": "p.x"}}
    for d in ("sqlite", "postgres"):
        assert masked_columns("WITH Ä AS (SELECT nm FROM ag) SELECT nm FROM ä", d, {"nm"}, ["nm"], tables) == [0], d


@pytest.mark.xfail(strict=True, reason="T49V-2：PG 非遞迴 WITH 前面的 CTE 引用後面的同名 CTE，實際讀實體表")
def test_t49v_2_pg_forward_cte_reference(pg_pkg):
    s, _, _ = pg_pkg
    assert not _leaked(s, XFAIL_SQL["pg"][1], SECRET["pg"])


def test_t49v_2_sqlite_forward_reference_is_cte(sqlite_pkg):
    """對照：sqlite 同層 CTE 互相看得到，前向引用指 CTE（業務員），放行正確。"""
    s, _, _ = sqlite_pkg
    sql = "WITH a AS (SELECT 姓名 FROM 被保險人), 被保險人 AS (SELECT 姓名 FROM 業務員) SELECT 姓名 FROM a"
    q = Tools(s, "p", "2026-12-01").query(sql, source="db")
    assert {r[0] for r in q["rows"]} == {"周俊翰", "林雅婷"}, q


@pytest.mark.xfail(strict=True, reason="T49V-3：profile 傳實際大小寫表名（\"Agents\"），table_sensitive 轉小寫對到已宣告的 agents")
def test_t49v_3_profile_real_case_table(pg_pkg):
    """PG 另有一張未宣告的 "Agents"（大小寫不同的另一張表）：不能套用 agents 的宣告（空）而放行 nm。"""
    s, _, _ = pg_pkg
    assert "nm" in Tools(s, "p", "2026-12-01").sensitive_columns("p.db", "Agents")


def test_declared_tables_shape(pg_pkg):
    s, _, _ = pg_pkg
    assert declared_tables(s, "p.db")[("", "insureds")] == {"nm": "p.ins_name"}

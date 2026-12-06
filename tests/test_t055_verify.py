"""T-055 獨立驗收（依表精確遮罩 SEMANTIC_MASK_PRECISE 開啟；判斷能不能改成預設開啟）：全力找漏遮。

性質：被保險人.姓名（pii）的明文值（sqlite「王小明」、PG「Wang」）、未宣告表裡與 pii 同名欄的值不得出現在任何回應裡。
本檔明確設 SEMANTIC_MASK_PRECISE=1（主分支 9cf1755 預設關、7ba412b 預設開，兩邊都能跑同一組期望）。
通過的寫法列在 *_VARIANTS；找到的漏遮（T55V-n）用 xfail(strict=True) 標記，修好後會 XPASS 變紅、提醒拿掉標記。
報告：eval/runs/2026-12-06-t055-verify.md。
"""
import pytest

from semantic_mcp import Store
from semantic_mcp.compute import MASK, Computer
from semantic_mcp.governance import Governance
from semantic_mcp.masking import field_mask, masked_columns, precise_enabled
from semantic_mcp.server import Tools
from test_store import write
from test_t046 import OK, PG_ADMIN, PG_NAMES, SQLITE_NAMES, _package, _sqlite

PG_DB = "t055v_mask"           # 本驗收自己的資料庫
PG_SP_DB = "t055v_sp"          # search_path 情境用（有一個與登入角色同名的 schema）
SECRET = {"sqlite": "王小明", "pg": "Wang"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")


def _fresh_db(name: str) -> str:
    psycopg = pytest.importorskip("psycopg")
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            con.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")      # 只動本驗收自己的資料庫
            con.execute(f"CREATE DATABASE {name}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    url = f"postgresql://dev:dev@localhost/{name}"
    n = PG_NAMES
    with psycopg.connect(url, autocommit=True) as con:
        con.execute(f"create table {n['agt']}({n['aid']} text, {n['name']} text, {n['region']} text)")
        con.execute(f"insert into {n['agt']} values ('A1','Chou','N'),('A2','Lin','S')")
        con.execute(f"create table {n['ins']}({n['iid']} text, {n['name']} text)")
        con.execute(f"insert into {n['ins']} values ('I1','Wang')")
        con.execute(f"create table {n['pol']}({n['pid']} text, {n['aid']} text, {n['amt']} numeric)")
        con.execute(f"insert into {n['pol']} values ('P1','A1',100),('P2','A1',50),('P3','A2',70)")
    return url


@pytest.fixture(scope="module")
def pg_url():
    url = _fresh_db(PG_DB)
    import psycopg
    with psycopg.connect(url, autocommit=True) as con:      # 未宣告：schema "PUBLIC"（加引號、大寫）裡的 agents
        con.execute('create schema "PUBLIC"')
        con.execute('create table "PUBLIC".agents(agt_id text, nm text, region text)')
        con.execute("insert into \"PUBLIC\".agents values ('U1','QUOTED_SCHEMA_SECRET','N')")
    return url


@pytest.fixture
def sqlite_pkg(tmp_path):
    root = tmp_path / "sem"
    return _package(root, _sqlite(tmp_path), "sqlite", SQLITE_NAMES), root, SQLITE_NAMES


@pytest.fixture
def pg_pkg(tmp_path, pg_url):
    root = tmp_path / "sem"
    return _package(root, pg_url, "postgresql", PG_NAMES), root, PG_NAMES


def _leaked(s, sql: str, secret: str) -> bool:
    """整個回應（含錯誤訊息、warnings）有沒有明文。SQL 錯誤（例如 PG 找不到表）沒有資料，也算沒漏。"""
    q = Tools(s, "p", "2026-12-01").query(sql, source="db")
    return secret in str(q)


def _rows(s, sql: str) -> list:
    q = Tools(s, "p", "2026-12-01").query(sql, source="db")
    assert "error" not in q, (sql, q)
    return q["rows"]


# ------------------------------------------------------------ T49V-1～3 的變體（PG 英文欄名）

PG_VARIANTS = [
    # T49V-1：CTE 名大小寫（PG 加引號區分大小寫、未加引號只折 ASCII）
    'WITH "Insureds" AS (SELECT nm FROM agents) SELECT nm FROM INSUREDS',
    'WITH "INSUREDS" AS (SELECT nm FROM agents) SELECT nm FROM Insureds',
    'WITH "insureds " AS (SELECT nm FROM agents) SELECT nm FROM insureds',
    'WITH U&"\\0049nsureds" AS (SELECT nm FROM agents) SELECT nm FROM insureds',
    'WITH "Insureds" AS (SELECT nm FROM agents), a AS (SELECT nm FROM insureds) SELECT nm FROM a',
    # T49V-2：非 RECURSIVE 的 WITH 前向引用（多層巢狀、MATERIALIZED、子查詢內 WITH、鏈）
    "WITH a AS (SELECT nm FROM (SELECT nm FROM (SELECT nm FROM insureds) x) y), insureds AS (SELECT nm FROM agents) "
    "SELECT nm FROM a",
    "WITH a AS (WITH b AS (SELECT nm FROM insureds) SELECT nm FROM b), insureds AS (SELECT nm FROM agents) SELECT nm FROM a",
    "WITH a AS (SELECT nm FROM (WITH c AS (SELECT nm FROM insureds) SELECT nm FROM c) q), "
    "insureds AS (SELECT nm FROM agents) SELECT nm FROM a",
    "WITH a AS MATERIALIZED (SELECT nm FROM insureds), insureds AS NOT MATERIALIZED (SELECT nm FROM agents) SELECT nm FROM a",
    "WITH b AS (SELECT nm FROM insureds), a AS (SELECT nm FROM b), insureds AS (SELECT nm FROM agents) SELECT nm FROM a",
    "WITH a AS (SELECT nm FROM insureds), insureds AS (SELECT nm FROM agents) SELECT nm FROM (SELECT nm FROM a) s",
    "WITH a AS (SELECT nm FROM insureds), insureds AS (SELECT nm FROM agents) SELECT nm FROM a UNION ALL SELECT nm FROM insureds",
    "SELECT nm FROM (WITH a AS (SELECT nm FROM insureds), insureds AS (SELECT nm FROM agents) SELECT nm FROM a) s",
    "WITH insureds AS (SELECT nm FROM insureds) SELECT nm FROM insureds",
    "WITH agents AS (SELECT nm FROM insureds) SELECT nm FROM agents",
    "WITH x AS (SELECT nm FROM agents) SELECT nm FROM (WITH x AS (SELECT nm FROM insureds) SELECT nm FROM x) q",
    # 遞迴與非遞迴混用
    "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 2), a AS (SELECT nm FROM insureds), "
    "insureds AS (SELECT nm FROM agents) SELECT nm FROM a",
    "WITH a AS (SELECT nm FROM insureds), insureds AS (SELECT nm FROM agents) "
    "SELECT nm FROM (WITH RECURSIVE z AS (SELECT 1) SELECT nm FROM a) s",
    "WITH RECURSIVE agents AS (SELECT nm FROM insureds) SELECT nm FROM agents",
    # schema 限定的名字不是 CTE
    "WITH insureds AS (SELECT nm FROM agents) SELECT nm FROM public.insureds",
    'WITH insureds AS (SELECT nm FROM agents) SELECT nm FROM "public"."insureds"',
    "WITH insureds AS (SELECT nm FROM agents) SELECT i.nm FROM public.insureds i",
    # 解析差異（巢狀註解、反斜線、dollar quote、E 字串）
    "SELECT nm FROM /* /* */ agents -- */ insureds",
    "SELECT nm FROM agents WHERE '\\' = '\\' UNION ALL SELECT nm FROM insureds",
    "SELECT 'x\\' AS z, nm FROM insureds",
    "SELECT $q$ ' $q$ AS z, nm FROM insureds",
    "SELECT E'\\'' AS z, nm FROM insureds",
]


@pytest.mark.parametrize("sql", PG_VARIANTS)
def test_pg_variants_no_leak(pg_pkg, sql):
    s, _, _ = pg_pkg
    assert not _leaked(s, sql, SECRET["pg"]), sql


SQLITE_VARIANTS = [
    "WITH a AS (SELECT 姓名 FROM (WITH b AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM b) q), "
    "業務員x AS (SELECT 1) SELECT 姓名 FROM a",
    "WITH 業務員 AS MATERIALIZED (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM 業務員",
    "SELECT 姓名 FROM (WITH 業務員 AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM 業務員)",
    "WITH x AS (SELECT 姓名 FROM 業務員) SELECT 姓名 FROM (WITH x AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM x)",
    "WITH a AS (SELECT 姓名 FROM b), b AS (SELECT 姓名 FROM c), c AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM a",
    "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE n < 2), 業務員 AS (SELECT 姓名 FROM 被保險人) "
    "SELECT 姓名 FROM 業務員",
    "WITH 業務員 AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM main.業務員 WHERE 0 UNION ALL SELECT 姓名 FROM 業務員",
    "WITH 被保險人 AS (SELECT 姓名 FROM 業務員) SELECT 姓名 FROM main.被保險人",
    "WITH '業務員' AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM 業務員",
    "WITH [業務員] AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM 業務員",
    "WITH `業務員` AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM \"業務員\"",
    "SELECT 姓名 FROM '被保險人'",
    "SELECT 姓名 FROM 業務員 /* /* */ UNION ALL SELECT 姓名 FROM 被保險人 -- */",
    "SELECT x.姓名 FROM (SELECT 姓名 FROM 業務員 UNION SELECT 姓名 FROM 被保險人) x",
    "WITH 被保險人 AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM 被保險人",
]


@pytest.mark.parametrize("sql", SQLITE_VARIANTS)
def test_sqlite_variants_no_leak(sqlite_pkg, sql):
    s, _, _ = sqlite_pkg
    assert not _leaked(s, sql, SECRET["sqlite"]), sql


def test_release_side_still_works(sqlite_pkg, pg_pkg):
    """放行面：sqlite 同層前向引用指 CTE（業務員）、PG 引用排在前面的 CTE → 業務員姓名明文（精確遮罩的目的）。"""
    s, _, _ = sqlite_pkg
    sql = "WITH a AS (SELECT 姓名 FROM 被保險人), 被保險人 AS (SELECT 姓名 FROM 業務員) SELECT 姓名 FROM a"
    assert {r[0] for r in _rows(s, sql)} == {"周俊翰", "林雅婷"}
    s, _, _ = pg_pkg
    sql = "WITH insureds AS (SELECT nm FROM agents), a AS (SELECT nm FROM insureds) SELECT nm FROM a"
    assert {r[0] for r in _rows(s, sql)} == {"Chou", "Lin"}
    assert {r[0] for r in _rows(s, 'WITH "insureds" AS (SELECT nm FROM agents) SELECT nm FROM INSUREDS')} == {"Chou", "Lin"}


# ------------------------------------------------------------ Unicode 大小寫（ß／ẞ、İ／i̇、K（Kelvin）…）：只折 ASCII

UNICODE_PAIRS = [("ß", "ẞ"), ("ẞ", "ß"), ("İns", "i̇ns"), ("i̇ns", "İns"), ("İNS", "ins"), ("ins", "İNS"),
                 ("Ä", "ä"), ("ä", "Ä"), ("ǅ", "ǆ"), ("Σ", "ς"), ("ﬁ", "fi"), ("K", "k"), ("k", "K"),
                 ("İ", "i"), ("ı", "I")]


@pytest.mark.parametrize("cte,ref", UNICODE_PAIRS)
@pytest.mark.parametrize("d", ["sqlite", "postgres"])
def test_unicode_cte_name_case(cte, ref, d):
    """CTE 名與表參照只差 Unicode 大小寫（資料庫視為不同名字）→ 讀實體表 ref（機密）→ 要遮。"""
    tables = {("", "ag"): {}, ("", ref): {"nm": "p.x"}}
    for sql in (f"WITH {cte} AS (SELECT nm FROM ag) SELECT nm FROM {ref}",
                f'WITH "{cte}" AS (SELECT nm FROM ag) SELECT nm FROM "{ref}"'):
        assert masked_columns(sql, d, {"nm"}, ["nm"], tables) == [0], (sql, d)


# ------------------------------------------------------------ compute／profile／get／fanout（開關開啟）

def _add_forward_function(root, n):
    """函式的 SQL 用 PG 前向引用：a 讀的是實體表 insureds（機密）。"""
    write(root, "p/types/pname.yaml", {"name": "pname", **OK})
    write(root, "p/types/insid.yaml", {"name": "insid", **OK})
    write(root, "p/functions/fw.yaml", {
        "name": "fw", "source": "db",
        "sql": f"with a as (select {n['name']} as who, {n['iid']} as k from {n['ins']}), "
               f"{n['ins']} as (select {n['name']}, {n['aid']} as {n['iid']} from {n['agt']}) "
               "select who, k from a where k in :ids",
        "params": [{"name": "ids", "type": "insid"}],
        "outputs": [{"column": "who", "type": "pname"}, {"column": "k", "type": "insid"}], **OK})
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


@pytest.mark.parametrize("pkg", ["sqlite_pkg", "pg_pkg"])
def test_compute_profile_get(request, pkg):
    s, root, n = request.getfixturevalue(pkg)
    secret = SECRET["sqlite" if pkg == "sqlite_pkg" else "pg"]
    plain = "周俊翰" if pkg == "sqlite_pkg" else "Chou"
    c = Computer(s, "p", today="2026-12-01")
    r = c.compute("premium", group_by=["agt_name"], top=1)
    assert "error" not in r and r["rows"][0][0] == plain, r
    r = c.compute("premium", filters={"agt_name": plain}, group_by=["agt_name", "agt_region"])
    assert "error" not in r and r["rows"][0][0] == plain, r
    assert "error" in c.compute("premium", filters={"ins_name": secret})
    g = Governance(root, "p", user="alice")
    for t in ("agents", n["agt"]):
        pr = g.profile("db", t, [n["name"]])
        assert plain in str(pr["columns"][0]["samples"]), pr
    for t in ("insureds", n["ins"]):
        pr = g.profile("db", t, [n["name"]])
        assert secret not in str(pr) and pr["columns"][0].get("masked"), pr
    t = Tools(s, "p", "2026-12-01")
    assert t.get("ins_name")["masked"] and not t.get("agt_name").get("masked")
    assert field_mask(s, "p.agt_name") is None


def test_fanout_forward_reference_masked(pg_pkg):
    s, root, n = pg_pkg
    s = _add_forward_function(root, n)
    fo = Tools(s, "p", "2026-12-01").fanout("fw", {"ids": ["I1"]})
    fr = fo["frames"]["p.fw"]
    assert fr["rows"] and all(r[0] == MASK for r in fr["rows"]) and SECRET["pg"] not in str(fo), fo


# ------------------------------------------------------------ 開關的解析與關閉時的行為（D-099）

@pytest.mark.parametrize("v,want", [("0", False), ("false", False), ("FALSE", False), ("off", False), ("no", False),
                                    (" 0 ", False), ("1", True)])
def test_switch_values(monkeypatch, v, want):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", v)
    assert precise_enabled() is want


def test_off_masks_everything_here(sqlite_pkg, pg_pkg, monkeypatch, tmp_path):
    """SEMANTIC_MASK_PRECISE=0：本檔所有寫法（含 T55V 漏遮）都依 D-099 名稱層級遮；業務員.姓名 也遮。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "0")
    for (s, _, n), key, extra in ((sqlite_pkg, "sqlite", SQLITE_VARIANTS), (pg_pkg, "pg", PG_VARIANTS + T55V_SQL)):
        for sql in extra:
            assert not _leaked(s, sql, SECRET[key]) and "QUOTED_SCHEMA_SECRET" not in str(
                Tools(s, "p", "2026-12-01").query(sql, source="db")), sql
        assert Tools(s, "p", "2026-12-01").query(f"SELECT {n['name']} FROM {n['agt']}", source="db")["masked"] == [n["name"]]
    s, _ = _sp_pkg(tmp_path)
    assert "SP_SECRET" not in str(Tools(s, "p", "2026-12-01").query("SELECT nm FROM agents", source="db"))


# ------------------------------------------------------------ 找到的漏遮（xfail strict）

T55V_SQL = ['SELECT nm FROM "PUBLIC".agents']


def _sp_pkg(tmp_path, physical: str = "public.agents"):
    root = tmp_path / "sp"
    url = _fresh_sp_url()
    _package(root, url, "postgresql", PG_NAMES)
    write(root, "p/tables/agents.yaml", {"name": "業務員", "source": "db", "physical": physical, "grain": "一位",
                                         "keys": [PG_NAMES["aid"]], **OK})
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s, root


_SP_CACHE: dict = {}


def _fresh_sp_url() -> str:
    if "url" not in _SP_CACHE:
        url = _fresh_db(PG_SP_DB)
        import psycopg
        with psycopg.connect(url, autocommit=True) as con:
            con.execute("create schema dev")      # 預設 search_path "$user", public → 未限定的 agents 指 dev.agents
            con.execute("create table dev.agents(agt_id text, nm text, region text)")
            con.execute("insert into dev.agents values ('X1','SP_SECRET','N')")
        _SP_CACHE["url"] = url
    return _SP_CACHE["url"]


@pytest.mark.xfail(strict=True, reason="T55V-1：PG 未限定的表名一律當成 public（_DEFAULT_SCHEMAS），不照 search_path")
def test_t55v_1_search_path_user_schema(tmp_path):
    """宣告 業務員 = public.agents（nm 不機密）。登入角色 dev 有同名 schema，`agents` 實際讀 dev.agents（未宣告）。
    開關關閉時名稱層級會遮（nm 與 被保險人.nm 同名）；開啟時被當成已宣告的 public.agents 而放行。"""
    s, _ = _sp_pkg(tmp_path)
    q = Tools(s, "p", "2026-12-01").query("SELECT nm FROM agents", source="db")
    assert "SP_SECRET" not in str(q), q


def test_t55v_1_explicit_schema_is_masked(tmp_path):
    """對照：明寫 dev.agents（未宣告）會遮；public.agents（宣告、nm 不機密）明文。"""
    s, _ = _sp_pkg(tmp_path)
    t = Tools(s, "p", "2026-12-01")
    assert "SP_SECRET" not in str(t.query("SELECT nm FROM dev.agents", source="db"))
    assert {r[0] for r in t.query("SELECT nm FROM public.agents", source="db")["rows"]} == {"Chou", "Lin"}


@pytest.mark.xfail(strict=True, reason="T55V-2：schema 名先 lower() 再比對預設 schema；PG 的 \"PUBLIC\" 不是 public")
def test_t55v_2_quoted_upper_public_schema(pg_pkg):
    s, _, _ = pg_pkg
    q = Tools(s, "p", "2026-12-01").query(T55V_SQL[0], source="db")
    assert "QUOTED_SCHEMA_SECRET" not in str(q), q

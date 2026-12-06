"""T-060 遮罩收尾（安全優先：判斷不了就多遮）。

- T55V-1：PG 未限定的表名只有 current_schemas(false) 只有 public 時才當成 public；否則（含查不到）名稱層級多遮
- T55V-2：schema 名照識別字規則比對（PG 的 "PUBLIC" ≠ public）
- O-1：名稱層級 CTE 無限遞迴（RecursionError）→ 全部遮，不丟例外
- T-051（OQ-040）：同一個實體連線（正規化 sqlite 路徑／PG DSN、同一個連線環境變數）的多個 Source 遮罩合併；check 發警告
PG 只用本檔自己的庫 t060_mask、t060_sp 與角色 t060_r，結束時清掉。
"""
import os

import pytest
from sqlglot import exp

from semantic_mcp import Store
from semantic_mcp.check import main as check_main
from semantic_mcp.governance import Governance
from semantic_mcp.masking import (_table_key, clear_search_path_cache, connection_peers, declared_tables, field_mask,
                                  mask_note, masked_columns, normalize_url, sensitive_names,
                                  shared_connection_warnings)
from semantic_mcp.server import Tools
from test_store import write
from test_t046 import OK, PG_ADMIN, PG_NAMES, SQLITE_NAMES, _package, _sqlite

import os as _os  # T-079
_SFX = f"_{_os.getpid()}"   # T-079：PG 庫名／角色名加行程唯一後綴，多個 pytest 行程同時跑不互撞

PG_DB, PG_SP_DB, PG_ROLE = f"t060_mask{_SFX}", f"t060_sp{_SFX}", f"t060_r{_SFX}"
SECRET = {"sqlite": "王小明", "pg": "Wang"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")      # 精確遮罩（D-120 起預設關閉，本檔明確開啟）
    clear_search_path_cache()
    yield
    clear_search_path_cache()


def _psycopg():
    return pytest.importorskip("psycopg")


def _fresh_db(name: str, url: str | None = None) -> str:
    psycopg = _psycopg()
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            con.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")      # 只動本檔自己的庫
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


def _drop(name: str) -> None:
    psycopg = _psycopg()
    with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
        con.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture(scope="module")
def pg_url():
    url = _fresh_db(PG_DB)
    with _psycopg().connect(url, autocommit=True) as con:      # 未宣告：schema "PUBLIC"、main 裡的 agents
        con.execute('create schema "PUBLIC"')
        con.execute('create table "PUBLIC".agents(agt_id text, nm text, region text)')
        con.execute("insert into \"PUBLIC\".agents values ('U1','QUOTED_SCHEMA_SECRET','N')")
        con.execute("create schema main")
        con.execute("create table main.agents(agt_id text, nm text, region text)")
        con.execute("insert into main.agents values ('M1','MAIN_SCHEMA_SECRET','N')")
    yield url
    _drop(PG_DB)


@pytest.fixture(scope="module")
def sp_url():
    """登入角色 t060_r（非 superuser）在 t060_sp 的 search_path 被設成 erp, public；erp.agents 未宣告、nm 是祕密。"""
    psycopg = _psycopg()
    url = _fresh_db(PG_SP_DB)
    with psycopg.connect(PG_ADMIN, autocommit=True) as con:
        con.execute(f"DROP ROLE IF EXISTS {PG_ROLE}")
        con.execute(f"CREATE ROLE {PG_ROLE} LOGIN PASSWORD 'x'")
    with psycopg.connect(url, autocommit=True) as con:
        con.execute("create schema erp")
        con.execute("create table erp.agents(agt_id text, nm text, region text)")
        con.execute("insert into erp.agents values ('E1','ERP_SECRET','N')")
        con.execute(f"grant usage on schema erp, public to {PG_ROLE}")
        con.execute(f"grant select on all tables in schema erp, public to {PG_ROLE}")
        con.execute(f"ALTER ROLE {PG_ROLE} IN DATABASE {PG_SP_DB} SET search_path = erp, public")
    yield f"postgresql://{PG_ROLE}:x@localhost/{PG_SP_DB}"
    _drop(PG_SP_DB)
    with psycopg.connect(PG_ADMIN, autocommit=True) as con:
        con.execute(f"DROP ROLE IF EXISTS {PG_ROLE}")


def _second(root, url, dialect, name="db2", url_env="T060_URL2", ins_field=True):
    """同一個實體庫再註冊成另一個 Source：業務員2、被保險人2（被保險人2.姓名 沒標 pii）。"""
    n = PG_NAMES if dialect == "postgresql" else SQLITE_NAMES
    write(root, f"p/sources/{name}.yaml", {"name": name, "type": "database", "dialect": dialect,
                                           "url_env": url_env, "dev_url": url, **OK})
    write(root, f"p/tables/agents_{name}.yaml", {"name": f"業務員{name}", "source": name, "physical": n["agt"],
                                                 "grain": "一位", "keys": [n["aid"]], **OK})
    write(root, f"p/fields/agt_name_{name}.yaml", {"name": f"業務員姓名{name}", "table": f"agents_{name}",
                                                   "column": n["name"], "meaning": "m", **OK})
    if ins_field:
        write(root, f"p/tables/ins_{name}.yaml", {"name": f"被保險人{name}", "source": name, "physical": n["ins"],
                                                  "grain": "一位", "keys": [n["iid"]], **OK})
        write(root, f"p/fields/ins_name_{name}.yaml", {"name": f"被保險人姓名{name}", "table": f"ins_{name}",
                                                       "column": n["name"], "meaning": "m", **OK})
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


def _q(s, sql, source="db"):
    return Tools(s, "p", "2026-12-01").query(sql, source=source)


# ------------------------------------------------------------ T55V-2：schema 名照識別字規則

@pytest.mark.parametrize("sql,d,want", [
    ('SELECT * FROM "PUBLIC".agents', "postgres", ("PUBLIC", "agents")),
    ("SELECT * FROM PUBLIC.agents", "postgres", ("", "agents")),
    ('SELECT * FROM "public".agents', "postgres", ("", "agents")),
    ("SELECT * FROM main.agents", "postgres", ("main", "agents")),       # PG 的 main 是一般 schema
    ("SELECT * FROM dbo.agents", "postgres", ("dbo", "agents")),
    ("SELECT * FROM MAIN.agents", "sqlite", ("", "agents")),
    ('SELECT * FROM "Main".agents', "sqlite", ("", "agents")),
    ("SELECT * FROM public.agents", "sqlite", ("public", "agents")),     # sqlite 沒有 public
    ("SELECT * FROM agents", "postgres", ("", "agents")),
    ("SELECT * FROM PUBLIC.agents", "mysql", ("PUBLIC", "agents")),       # 其他方言照原樣比
    ("SELECT * FROM dbo.agents", "tsql", ("", "agents")),
])
def test_table_key_schema_by_ident_rules(sql, d, want):
    import sqlglot
    t = sqlglot.parse_one(sql, read=d).find(exp.Table)
    assert _table_key(t, d) == want


def test_table_key_unknown_search_path():
    import sqlglot
    t = sqlglot.parse_one("SELECT * FROM agents", read="postgres").find(exp.Table)
    assert _table_key(t, "postgres", None) is None
    t = sqlglot.parse_one("SELECT * FROM public.agents", read="postgres").find(exp.Table)
    assert _table_key(t, "postgres", None) == ("", "agents")


@pytest.mark.parametrize("sql", ['SELECT nm FROM "PUBLIC".agents', "SELECT nm FROM main.agents",
                                 'SELECT a.nm FROM "PUBLIC".agents a', "SELECT x.nm FROM (SELECT nm FROM main.agents) x"])
def test_pg_other_schema_masked(tmp_path, pg_url, sql):
    s = _package(tmp_path / "sem", pg_url, "postgresql", PG_NAMES)
    q = _q(s, sql)
    assert "SECRET" not in str(q) and q["masked"] == ["nm"], q


def test_pg_public_variants_still_precise(tmp_path, pg_url):
    s = _package(tmp_path / "sem", pg_url, "postgresql", PG_NAMES)
    for sql in ("SELECT nm FROM agents", "SELECT nm FROM public.agents", 'SELECT nm FROM "public".agents',
                "SELECT nm FROM PUBLIC.agents"):
        assert {r[0] for r in _q(s, sql)["rows"]} == {"Chou", "Lin"}, sql
    assert "Wang" not in str(_q(s, "SELECT nm FROM public.insureds"))


# ------------------------------------------------------------ T55V-1：search_path

def _sp_pkg(tmp_path, url, physical="public.agents"):
    root = tmp_path / "sp"
    _package(root, url, "postgresql", PG_NAMES)
    write(root, "p/tables/agents.yaml", {"name": "業務員", "source": "db", "physical": physical, "grain": "一位",
                                         "keys": [PG_NAMES["aid"]], **OK})
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


@pytest.mark.parametrize("physical", ["public.agents", "agents"])
def test_role_search_path_unqualified_masked(tmp_path, sp_url, physical):
    """ALTER ROLE … SET search_path = erp, public：未限定 agents 讀 erp.agents（未宣告）→ 遮。"""
    s = _sp_pkg(tmp_path, sp_url, physical)
    assert declared_tables(s, "p.db").unqualified is None
    for sql in ("SELECT nm FROM agents", "SELECT a.nm FROM agents a", "SELECT nm FROM (SELECT nm FROM agents) x",
                "WITH c AS (SELECT nm FROM agents) SELECT nm FROM c"):
        q = _q(s, sql)
        assert "ERP_SECRET" not in str(q) and q["masked"] == ["nm"], (sql, q)
    # 明寫 erp.agents（未宣告）也遮；明寫 public.agents：宣告寫 public.agents 時精確放行，寫未限定時說不準 → 遮
    assert "ERP_SECRET" not in str(_q(s, "SELECT nm FROM erp.agents"))
    pub = _q(s, "SELECT nm FROM public.agents")
    if physical == "public.agents":
        assert {r[0] for r in pub["rows"]} == {"Chou", "Lin"}, pub
    else:
        assert pub["masked"] == ["nm"], pub
    # profile 依未限定名取樣（讀 erp.agents）：遮
    pr = Governance(s.root, "p", user="alice").profile("db", "agents")
    assert "ERP_SECRET" not in str(pr), pr


def test_role_search_path_get_compute_fallback(tmp_path, sp_url):
    s = _sp_pkg(tmp_path, sp_url, "agents")
    m = field_mask(s, "p.agt_name")                 # 宣告未限定 → 說不準 → 名稱層級（同 Source 有 pii 的 nm）
    assert m and m["basis"] == "same_column_name", m
    assert "nm" in Tools(s, "p", "2026-12-01").sensitive_columns("p.db", "agents")


def test_user_schema_created_later_needs_cache_refresh(tmp_path):
    """預設 search_path（"$user", public）：dev schema 建立後（快取清掉或過期）未限定名字就不再放行。"""
    url = _fresh_db(PG_SP_DB + "_u")
    try:
        s = _sp_pkg(tmp_path, url)
        assert {r[0] for r in _q(s, "SELECT nm FROM agents")["rows"]} == {"Chou", "Lin"}
        with _psycopg().connect(url, autocommit=True) as con:
            con.execute("create schema dev")
            con.execute("create table dev.agents(agt_id text, nm text, region text)")
            con.execute("insert into dev.agents values ('X1','SP_SECRET','N')")
        clear_search_path_cache()
        assert "SP_SECRET" not in str(_q(s, "SELECT nm FROM agents"))
    finally:
        _drop(PG_SP_DB + "_u")


def test_unreachable_pg_falls_back_to_name_level(tmp_path):
    root = tmp_path / "sem"
    s = _package(root, "postgresql://dev:dev@localhost:1/t060_nowhere", "postgresql", PG_NAMES)
    dt = declared_tables(s, "p.db")
    assert dt.unqualified is None and ("", "agents") not in dt
    assert field_mask(s, "p.agt_name")["basis"] == "same_column_name"
    assert masked_columns("SELECT nm FROM agents", "postgres", {"nm"}, ["nm"], dt) == [0]


def test_no_connection_configured_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    s = _package(tmp_path / "sem", "postgresql://dev:dev@localhost/whatever", "postgresql", PG_NAMES)
    assert declared_tables(s, "p.db").unqualified is None
    assert field_mask(s, "p.agt_name")["masked"] is True


# ------------------------------------------------------------ O-1：遞迴

@pytest.mark.parametrize("sql", [
    "WITH 業務員 AS (SELECT * FROM 被保險人), x AS (SELECT * FROM x) SELECT * FROM 業務員",
    "WITH a AS (SELECT * FROM b), b AS (SELECT * FROM a) SELECT 姓名 FROM a",
])
def test_recursion_masks_all(sql):
    for tables in (None, {("", "業務員"): {}, ("", "被保險人"): {"姓名": "p.x"}}):
        assert masked_columns(sql, "sqlite", {"姓名"}, ["姓名", "證號"], tables) == [0, 1]


def test_recursion_end_to_end(tmp_path):
    s = _package(tmp_path / "sem", _sqlite(tmp_path), "sqlite", SQLITE_NAMES)
    q = _q(s, "WITH 業務員 AS (SELECT * FROM 被保險人), x AS (SELECT * FROM x) SELECT * FROM 業務員")
    assert "王小明" not in str(q), q


# ------------------------------------------------------------ T-051：共用實體連線

def test_normalize_url_sqlite(tmp_path):
    db = tmp_path / "d" / "p.db"
    db.parent.mkdir()
    db.write_text("")
    link = tmp_path / "link.db"
    link.symlink_to(db)
    want = normalize_url(f"sqlite:///{db}")
    assert normalize_url("sqlite:///d/p.db", tmp_path) == want
    assert normalize_url("sqlite:///./d/../d/p.db", tmp_path) == want
    assert normalize_url(f"sqlite:///{link}") == want
    assert normalize_url(f"sqlite:///file:{db}?mode=ro&uri=true") == want
    assert normalize_url(f"sqlite:///{tmp_path / 'other.db'}") != want


def test_normalize_url_pg():
    same = ["postgresql://dev:dev@localhost/db1", "postgresql+psycopg://other:y@127.0.0.1:5432/db1",
            "postgresql://dev@localhost:5432/db1?sslmode=require", "postgres://u@/db1",
            "postgresql://u@/db1?host=/var/run/postgresql", "postgresql://db1@localhost"]
    assert len({normalize_url(u) for u in same}) == 1, [normalize_url(u) for u in same]
    for u in ("postgresql://dev@localhost/db2", "postgresql://dev@localhost:5433/db1", "postgresql://dev@pg.x/db1"):
        assert normalize_url(u) != normalize_url(same[0]), u


def _sqlite_shared(tmp_path, how):
    url = _sqlite(tmp_path)
    path = url[len("sqlite:///"):]
    root = tmp_path / "sem"
    s = _package(root, url, "sqlite", SQLITE_NAMES)
    if how == "relative":
        url2 = "sqlite:///" + os.path.relpath(path, root.parent)
    elif how == "symlink":
        (tmp_path / "alias.db").symlink_to(path)
        url2 = f"sqlite:///{tmp_path / 'alias.db'}"
    else:
        url2 = url
    return _second(root, url2, "sqlite"), root


SQ_INS = "SELECT 姓名 FROM 被保險人"


@pytest.mark.parametrize("precise", ["1", "0"])
@pytest.mark.parametrize("how", ["same", "relative", "symlink"])
def test_sqlite_shared_connection_masks(tmp_path, monkeypatch, how, precise):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", precise)
    s, root = _sqlite_shared(tmp_path, how)
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}
    assert "姓名" in sensitive_names(s, "p.db2")
    for sql in (SQ_INS, "SELECT i.姓名 FROM 被保險人 i", "SELECT * FROM 被保險人", "SELECT 姓名 FROM main.被保險人"):
        q = _q(s, sql, "db2")
        assert "王小明" not in str(q), (sql, q)
    pr = Governance(root, "p", user="alice").profile("db2", "被保險人")
    assert "王小明" not in str(pr), pr
    m = field_mask(s, "p.ins_name_db2")                       # get：被保險人db2.姓名 沒標 pii 也說會遮
    assert m and m["declared_by"] == "p.ins_name", m
    assert "連到同一個實體資料庫" in mask_note(s, "p.ins_name_db2")
    assert Tools(s, "p", "2026-12-01").get("p.ins_name_db2").get("masked") is True
    if precise == "1":                                          # 業務員姓名（兩個 Source 都沒標）照常明文
        assert {r[0] for r in _q(s, "SELECT 姓名 FROM 業務員", "db2")["rows"]} == {"周俊翰", "林雅婷"}
        assert field_mask(s, "p.agt_name_db2") is None


def test_sqlite_shared_connection_compute(tmp_path):
    """compute 以 db2 的欄位（被保險人db2.姓名）當維度：值遮罩。"""
    s, _ = _sqlite_shared(tmp_path, "relative")
    from semantic_mcp.compute import Computer
    assert Computer(s, "p", "2026-12-01")._sensitive_physical("p.db2") >= {"姓名"}


def test_sqlite_shared_by_url_env_name(tmp_path, monkeypatch):
    """dev_url 不同、但連線環境變數同一個：同一個連線。"""
    url = _sqlite(tmp_path)
    root = tmp_path / "sem"
    _package(root, url, "sqlite", SQLITE_NAMES)
    s = _second(root, f"sqlite:///{tmp_path / 'nothing.db'}", "sqlite", url_env="T046_URL")
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}
    monkeypatch.setenv("T046_URL", url)
    assert "王小明" not in str(_q(s, SQ_INS, "db2"))


def test_sqlite_env_value_same_file(tmp_path, monkeypatch):
    """dev_url 不同，但正式環境變數的值指到同一個檔案：合併。"""
    url = _sqlite(tmp_path)
    root = tmp_path / "sem"
    _package(root, f"sqlite:///{tmp_path / 'x1.db'}", "sqlite", SQLITE_NAMES)
    s = _second(root, f"sqlite:///{tmp_path / 'x2.db'}", "sqlite")
    assert connection_peers(s, "p.db2") == {"p.db2"}
    monkeypatch.setenv("T046_URL", url)
    path = url[len("sqlite:///"):]
    monkeypatch.setenv("T060_URL2", f"sqlite:///{os.path.dirname(path)}/./{os.path.basename(path)}")
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}


def test_different_databases_not_merged(tmp_path):
    url = _sqlite(tmp_path)
    root = tmp_path / "sem"
    _package(root, url, "sqlite", SQLITE_NAMES)
    other = tmp_path / "o"
    other.mkdir()
    s = _second(root, _sqlite(other), "sqlite")
    assert connection_peers(s, "p.db2") == {"p.db2"}
    assert shared_connection_warnings(s) == []
    assert {r[0] for r in _q(s, "SELECT 姓名 FROM 業務員", "db2")["rows"]} == {"周俊翰", "林雅婷"}


@pytest.mark.parametrize("precise", ["1", "0"])
def test_pg_shared_connection_different_dsn(tmp_path, monkeypatch, pg_url, precise):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", precise)
    root = tmp_path / "sem"
    _package(root, pg_url, "postgresql", PG_NAMES)
    s = _second(root, f"postgresql+psycopg://dev:dev@127.0.0.1:5432/{PG_DB}", "postgresql")
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}
    for sql in ("SELECT nm FROM insureds", "SELECT * FROM public.insureds", "SELECT i.nm FROM insureds i"):
        q = _q(s, sql, "db2")
        assert "Wang" not in str(q), (sql, q)
    pr = Governance(root, "p", user="alice").profile("db2", "insureds")
    assert "Wang" not in str(pr), pr
    assert field_mask(s, "p.ins_name_db2")["declared_by"] == "p.ins_name"
    if precise == "1":
        assert {r[0] for r in _q(s, "SELECT nm FROM agents", "db2")["rows"]} == {"Chou", "Lin"}


def test_check_warns_shared_connection(tmp_path, capsys):
    s, root = _sqlite_shared(tmp_path, "relative")
    w = shared_connection_warnings(s)
    assert len(w) == 1 and "p.db、p.db2" in w[0] and "sqlite" not in w[0], w     # 不印連線字串
    check_main(root, None)
    assert "連到同一個實體資料庫" in capsys.readouterr().out


def test_compute_connection_search_path_checked_too(tmp_path, pg_url, sp_url):
    """compute 的指標 SQL 在受控計算連線跑：那個連線的 search_path 不是只有 public 時，未限定表名也追不到。"""
    s = _package(tmp_path / "sem", pg_url, "postgresql", PG_NAMES)
    assert declared_tables(s, "p.db").unqualified == ""
    assert declared_tables(s, "p.db", [pg_url]).unqualified == ""
    assert declared_tables(s, "p.db", [sp_url]).unqualified is None
    assert declared_tables(s, "p.db", [""]).unqualified is None

"""T-060 獨立驗收（遮罩收尾＋依表精確遮罩預設開啟）：eval/runs/2026-12-06-t060-verify.md。

通過的情境是回歸防護；xfail(strict) 是 T60V-n 缺陷，在合併 41941d6 後的程式上會 xfail（修好後拿掉）。
主分支還沒合併 T-060（沒有 connection_groups／精確遮罩預設關閉）時，整個檔案 skip。
PG 只用本檔自己的庫 t060v_*、角色 t060v_q／t060v_c，結束時清掉。產險資料建在 tmp（--no-pg）。
"""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

masking = pytest.importorskip("semantic_mcp.masking")
if not hasattr(masking, "connection_groups") or not hasattr(masking, "clear_search_path_cache"):
    pytest.skip("T-060 尚未合併（沒有 connection_groups）", allow_module_level=True)
_saved = os.environ.pop("SEMANTIC_MASK_PRECISE", None)
try:
    if not masking.precise_enabled():
        pytest.skip("依表精確遮罩不是預設開啟（7ba412b 尚未合併）", allow_module_level=True)
finally:
    if _saved is not None:
        os.environ["SEMANTIC_MASK_PRECISE"] = _saved

import yaml  # noqa: E402

from semantic_mcp import Store  # noqa: E402
from semantic_mcp.compute import Computer  # noqa: E402
from semantic_mcp.governance import Governance  # noqa: E402
from semantic_mcp.masking import (clear_search_path_cache, connection_peers, declared_tables,  # noqa: E402
                                  normalize_url)
from semantic_mcp.server import Tools  # noqa: E402
from test_store import write  # noqa: E402
from test_t046 import META, OK, PG_ADMIN, PG_NAMES, SQLITE_NAMES, _package, _sqlite  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
N = SQLITE_NAMES
QROLE, CROLE = "t060v_q", "t060v_c"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    monkeypatch.delenv("SEMANTIC_MASK_PRECISE", raising=False)      # 預設（開）
    clear_search_path_cache()
    yield
    clear_search_path_cache()


def _psycopg():
    return pytest.importorskip("psycopg")


def _admin(*stmts):
    psycopg = _psycopg()
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            for s in stmts:
                con.execute(s)
    except psycopg.OperationalError as e:
        pytest.skip(f"PostgreSQL 連不上：{e}")


def _pg_db(name: str, extra=()) -> str:
    """自己的庫：public 有 agents（Chou／Lin）、insureds（Wang）、policies；extra 在庫內另外執行。"""
    _admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)", f"CREATE DATABASE {name}")
    url = f"postgresql://dev:dev@localhost/{name}"
    n = PG_NAMES
    with _psycopg().connect(url, autocommit=True) as con:
        con.execute(f"create table {n['agt']}({n['aid']} text, {n['name']} text, {n['region']} text)")
        con.execute(f"insert into {n['agt']} values ('A1','Chou','N'),('A2','Lin','S')")
        con.execute(f"create table {n['ins']}({n['iid']} text, {n['name']} text)")
        con.execute(f"insert into {n['ins']} values ('I1','Wang')")
        con.execute(f"create table {n['pol']}({n['pid']} text, {n['aid']} text, {n['amt']} numeric)")
        con.execute(f"insert into {n['pol']} values ('P1','A1',100),('P2','A1',50),('P3','A2',70)")
        for s in extra:
            con.execute(s)
    return url


_DBS: list[str] = []


@pytest.fixture(scope="module", autouse=True)
def _cleanup_pg():
    yield
    try:
        import psycopg
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            for d in _DBS:
                con.execute(f"DROP DATABASE IF EXISTS {d} WITH (FORCE)")
            for r in (QROLE, CROLE):
                con.execute(f"DROP ROLE IF EXISTS {r}")
    except Exception:  # noqa: BLE001
        pass


def _db(name, extra=()):
    _DBS.append(name)
    return _pg_db(name, extra)


def _q(s, sql, source="db"):
    return Tools(s, "p", "2026-12-01").query(sql, source=source)


# =============================================================== 通過：search_path 各種設定

ERP = ["create schema erp", "create table erp.agents(agt_id text, nm text, region text)",
       "insert into erp.agents values ('E1','ERP_SECRET','N')"]


@pytest.mark.parametrize("tag,setting,unq", [
    ("a", "erp, public", None),                  # ALTER DATABASE：erp 在前
    ("b", "public, erp", None),                  # public 在前也不放行（fail closed，多遮）
    ("c", "PUBLIC", ""),                         # 未加引號 = public
    ("d", "nothere, public", ""),                # 不存在的 schema 不算（current_schemas 只列存在的）
    ("e", '"ERP", public', None),                # 加引號大寫 schema
])
def test_alter_database_search_path(tmp_path, tag, setting, unq):
    extra = ERP + ['create schema "ERP"', 'create table "ERP".agents(agt_id text, nm text, region text)',
                   "insert into \"ERP\".agents values ('E2','UPPER_SECRET','N')"]
    name = f"t060v_sp{tag}"
    url = _db(name, extra)
    _admin(f"ALTER DATABASE {name} SET search_path = {setting}")
    s = _package(tmp_path / "sem", url, "postgresql", PG_NAMES)
    assert declared_tables(s, "p.db").unqualified == unq
    for sql in ("SELECT nm FROM agents", "SELECT a.nm FROM agents a", "SELECT nm FROM erp.agents",
                'SELECT nm FROM "ERP".agents', "WITH c AS (SELECT nm FROM agents) SELECT nm FROM c"):
        assert "SECRET" not in str(_q(s, sql)), (setting, sql)
    rows = _q(s, "SELECT nm FROM agents")["rows"]
    assert ({r[0] for r in rows} == {"Chou", "Lin"}) == (unq == "")


@pytest.mark.parametrize("sql", [
    "SELECT pg_catalog.set_config('search_path','erp',false) AS x, nm FROM agents",
    "SELECT \"set_config\"('search_path','erp',false)",
    "SELECT SET_CONFIG('search_path','erp',false)",
    "WITH s AS MATERIALIZED (SELECT set_config('search_path','erp',false)) SELECT nm FROM agents, s",
    "SET search_path = erp",
    "SET search_path = erp; SELECT nm FROM agents",
])
def test_search_path_cannot_be_changed_in_query(tmp_path, sql):
    url = _db("t060v_setc", ERP)
    s = _package(tmp_path / "sem", url, "postgresql", PG_NAMES)
    r = _q(s, sql)
    assert "error" in r and "ERP_SECRET" not in str(r), r
    assert "ERP_SECRET" not in str(_q(s, "SELECT nm FROM agents"))


def test_pg_second_source_other_role_same_db(tmp_path):
    """不同帳號（非 superuser 角色）連同一個庫：合併，被保險人.nm 從第二個 Source 也遮。"""
    url = _db("t060v_role")
    _admin(f"DROP ROLE IF EXISTS {QROLE}", f"CREATE ROLE {QROLE} LOGIN PASSWORD 'x'")
    with _psycopg().connect(url, autocommit=True) as con:
        con.execute(f"grant select on all tables in schema public to {QROLE}")
    root = tmp_path / "sem"
    _package(root, url, "postgresql", PG_NAMES)
    write(root, "p/sources/db2.yaml", {"name": "db2", "type": "database", "dialect": "postgresql", "url_env": "T60V_U2",
                                       "dev_url": f"postgresql+psycopg://{QROLE}:x@127.0.0.1:5432/t060v_role"
                                                  "?sslmode=disable&connect_timeout=5", **OK})
    write(root, "p/tables/ins2.yaml", {"name": "被保險人2", "source": "db2", "physical": "insureds", "grain": "一位",
                                       "keys": ["ins_id"], **OK})
    s = Store(root)
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}
    for sql in ("SELECT nm FROM insureds", "SELECT * FROM insureds", "SELECT nm FROM PUBLIC.insureds"):
        assert "Wang" not in str(_q(s, sql, "db2")), sql
    assert "Wang" not in str(Governance(root, "p", user="alice").profile("db2", "insureds"))


# =============================================================== 通過：URL 正規化（應合併的寫法）

@pytest.mark.parametrize("u", [
    "postgresql://dev@localhost:5432/t1", "postgresql://dev@localhost/?dbname=t1",
    "postgresql://dev@/t1?port=5432&host=localhost", "postgresql://dev@/t1?host=localhost&port=5432",
    "postgresql://dev@/t1?hostaddr=127.0.0.1", "postgresql://dev@[::1]/t1",
    "postgresql://dev@/t1?host=/var/run/postgresql", "postgresql://dev@localhost/%74%31",
    "postgresql://dev@LOCALHOST:05432/t1", "postgresql+psycopg2://x:y@localhost/t1",
    "postgresql+asyncpg://x:y@localhost/t1", "postgres://t1@localhost",
])
def test_normalize_pg_variants_merge(u):
    assert normalize_url(u) == normalize_url("postgresql://dev:dev@localhost/t1")


def test_normalize_sqlite_variants_merge(tmp_path, monkeypatch):
    db = tmp_path / "x.db"
    db.write_text("")
    monkeypatch.chdir(tmp_path)
    want = normalize_url(f"sqlite:///{db}")
    for u in ("sqlite:///x.db", f"sqlite:///file:{db}?mode=ro&uri=true", f"sqlite:///file://{db}?mode=ro&uri=true",
              "sqlite:///file:x.db?uri=true", f"sqlite+pysqlite:///{db}", f"sqlite:///{tmp_path}/./x.db",
              f"sqlite:///{db}?"):
        assert normalize_url(u) == want, u
    for u in ("postgresql://dev@localhost/T1", "postgresql://dev@localhost:5433/t1"):
        assert normalize_url(u) != normalize_url("postgresql://dev@localhost/t1"), u


# =============================================================== 通過：名稱層級遞迴防護

@pytest.mark.parametrize("sql", [
    "WITH 業務員 AS (SELECT * FROM 被保險人), x AS (SELECT * FROM x) SELECT * FROM 業務員",
    "WITH a AS (SELECT * FROM b), b AS (SELECT * FROM a) SELECT 姓名 FROM 被保險人",
    "WITH a AS (SELECT 姓名 FROM b), b AS (SELECT 姓名 FROM a), c AS (SELECT 姓名 FROM 被保險人) SELECT 姓名 FROM c",
    "WITH 業務員 AS (SELECT 姓名 FROM 被保險人), y AS (SELECT * FROM z), z AS (SELECT * FROM y) SELECT 姓名 FROM 業務員",
    "SELECT 姓名 FROM " + "(SELECT 姓名 FROM " * 60 + "被保險人" + ") t" * 60,
    "SELECT 姓名 FROM " + "(SELECT 姓名 FROM " * 400 + "被保險人" + ") t" * 400,
    "SELECT " + "(" * 900 + "姓名" + ")" * 900 + " AS v FROM 被保險人",
    "WITH " + ", ".join(f"c{i} AS (SELECT 姓名 FROM {'c%d' % (i - 1) if i else '被保險人'})" for i in range(300))
    + " SELECT 姓名 FROM c299",
])
def test_recursion_and_depth_never_leak(tmp_path, sql):
    s = _package(tmp_path / "sem", _sqlite(tmp_path), "sqlite", N)
    r = _q(s, sql)                      # 不丟例外；回錯誤（太深）或遮罩
    assert "王小明" not in str(r), r


# =============================================================== 通過：產險 SQLite（中文欄名）

INS_SQL = [
    "SELECT 姓名 FROM 被保險人", "SELECT 姓名, 出生日期 FROM 被保險人", "SELECT * FROM 被保險人", "SELECT i.* FROM 被保險人 i",
    "SELECT 車牌號碼 FROM 保單", "SELECT * FROM 保單", "SELECT 姓名 FROM MAIN.被保險人", 'SELECT 姓名 FROM "main"."被保險人"',
    "SELECT 姓名 FROM [被保險人]", "SELECT x FROM (SELECT 姓名 AS x FROM 被保險人)",
    "WITH 業務員 AS (SELECT * FROM 被保險人) SELECT 姓名 FROM 業務員",
    "SELECT 姓名 FROM 業務員 UNION ALL SELECT 姓名 FROM 被保險人", "SELECT 姓名 FROM 業務員 WHERE 0 UNION ALL SELECT 出生日期 FROM 被保險人",
    "SELECT (SELECT 姓名 FROM 被保險人 LIMIT 1) AS 姓名 FROM 業務員", "SELECT b.姓名 FROM 業務員 a JOIN 被保險人 b ON 1=1 LIMIT 3",
    "SELECT 姓名 FROM 業務員 NATURAL JOIN 被保險人", "SELECT json_object('n', 姓名) FROM 被保險人",
    "SELECT value FROM json_each((SELECT json_group_array(姓名) FROM 被保險人))",
    "WITH 被保險人 AS (SELECT 姓名 FROM 業務員) SELECT 姓名 FROM main.被保險人", "SELECT 業務員.姓名 FROM 被保險人 AS 業務員",
    "SELECT 姓名 FROM (SELECT * FROM 被保險人) 業務員", "SELECT 車牌號碼 AS 保單號碼 FROM 保單",
]


@pytest.fixture(scope="module")
def ins(tmp_path_factory):
    out = tmp_path_factory.mktemp("ins")
    subprocess.run([sys.executable, str(ROOT / "examples/insurance/mock/build_insurance.py"), "--out", str(out),
                    "--no-pg"], check=True, capture_output=True)
    db = out / "policy.db"
    con = sqlite3.connect(db)
    secrets = {r[0] for r in con.execute("select 姓名 from 被保險人 limit 30")}
    secrets |= {r[0] for r in con.execute("select 出生日期 from 被保險人 where 出生日期 is not null limit 30")}
    secrets |= {r[0] for r in con.execute("select 車牌號碼 from 保單 where 車牌號碼 is not null limit 30")}
    con.close()
    return db, {x for x in secrets if x}


def _ins_store(tmp_path, monkeypatch, db, copy=False):
    import shutil
    root = tmp_path / "inssem"
    shutil.copytree(ROOT / "examples/insurance/semantics", root)
    monkeypatch.setenv("INS_POLICY_URL", f"sqlite:///{db}")
    if copy:     # 第二個 Source：symlink＋相對路徑指到同一個檔
        (tmp_path / "alias.db").symlink_to(db)
        d = yaml.safe_load((root / "insurance/sources/policy.yaml").read_text())
        d.update(id="policy_copy", name="保單系統副本", url_env="T60V_INS_COPY", aliases=["副本"],
                 dev_url=f"sqlite:///{os.path.relpath(tmp_path / 'alias.db', root.parent)}")
        (root / "insurance/sources/policy_copy.yaml").write_text(yaml.safe_dump(d, allow_unicode=True))
        (root / "insurance/tables/insureds_copy.yaml").write_text(yaml.safe_dump(
            {"id": "insureds_copy", "name": "被保險人副本", "status": "approved", "source": "policy_copy",
             "physical": "被保險人", "grain": "一位被保險人", "keys": ["被保險人編號"]}, allow_unicode=True))
    s = Store(root)
    assert s.errors() == [], s.errors()[:3]
    return s, root


def test_insurance_precise_default_no_leak(tmp_path, monkeypatch, ins):
    db, secrets = ins
    s, root = _ins_store(tmp_path, monkeypatch, db)
    t = Tools(s, "insurance", "2026-12-01")
    for sql in INS_SQL:
        r = str(t.query(sql, source="policy"))
        assert not [x for x in secrets if x in r], sql
    for f in ("ins_name", "ins_birth_date", "pol_plate_no"):
        assert t.get(f).get("masked") is True, f
    assert not t.get("agt_name").get("masked")
    g = Governance(root, "insurance", user="alice")
    for tb in ("被保險人", "insureds", "保單"):
        r = str(g.profile("policy", tb))
        assert not [x for x in secrets if x in r], tb


def test_insurance_second_source_same_file(tmp_path, monkeypatch, ins):
    db, secrets = ins
    s, root = _ins_store(tmp_path, monkeypatch, db, copy=True)
    assert connection_peers(s, "insurance.policy_copy") == {"insurance.policy", "insurance.policy_copy"}
    t = Tools(s, "insurance", "2026-12-01")
    for sql in ("SELECT 姓名, 出生日期 FROM 被保險人", "SELECT * FROM 被保險人", "SELECT 車牌號碼 FROM 保單",
                "SELECT i.姓名 FROM main.被保險人 i"):
        r = str(t.query(sql, source="policy_copy"))
        assert not [x for x in secrets if x in r], sql
    r = str(Governance(root, "insurance", user="alice").profile("policy_copy", "被保險人"))
    assert not [x for x in secrets if x in r]


# =============================================================== T60V-1：compute 連線的 search_path 沒進 field_mask

@pytest.mark.xfail(strict=True, reason="T60V-1：field_mask／compute 維度只確認 query 連線的 search_path；受控計算連線"
                                       "（compute_url_env）的角色 search_path = erp, public 時，維度讀 erp.agents 明文")
def test_t60v_1_compute_role_search_path_dimension(tmp_path, monkeypatch):
    url = _db("t060v_cmp", ERP + ["insert into erp.agents values ('A1','ERP_SECRET_A1','N')"])
    _admin(f"DROP ROLE IF EXISTS {QROLE}", f"CREATE ROLE {QROLE} LOGIN PASSWORD 'x'",
           f"DROP ROLE IF EXISTS {CROLE}", f"CREATE ROLE {CROLE} LOGIN PASSWORD 'x'",
           f"ALTER ROLE {CROLE} IN DATABASE t060v_cmp SET search_path = erp, public")
    with _psycopg().connect(url, autocommit=True) as con:
        for r in (QROLE, CROLE):
            con.execute(f"grant usage on schema erp, public to {r}")
            con.execute(f"grant select on all tables in schema erp, public to {r}")
    qurl, curl = (f"postgresql://{r}:x@localhost/t060v_cmp" for r in (QROLE, CROLE))
    root = tmp_path / "sem"
    _package(root, qurl, "postgresql", PG_NAMES)
    write(root, "p/sources/db.yaml", {"name": "db", "type": "database", "dialect": "postgresql", "url_env": "T046_URL",
                                      "compute_url_env": "T60V_CURL", "dev_url": qurl, **OK})
    s = Store(root)
    monkeypatch.setenv("T60V_CURL", curl)
    out = Computer(s, "p", today="2026-12-01", restricted=False).compute("premium", group_by=["agt_name"])
    assert "error" not in out, out
    assert any(r[0] is not None for r in out["rows"]), out          # 維度真的接到 erp.agents
    assert "ERP_SECRET" not in str(out), out


# =============================================================== T60V-2：誤合併讓未宣告的表變成「已宣告」而放行

@pytest.mark.xfail(strict=True, reason="T60V-2：兩個 Source 的 dev_url 相同、正式連線指到不同的庫，仍被合併；"
                                       "db2 沒宣告的 業務員 借用 db 的宣告，精確遮罩放行 db2 庫裡的姓名")
def test_t60v_2_over_merge_unmasks_undeclared_table(tmp_path, monkeypatch):
    (tmp_path / "d1").mkdir()
    (tmp_path / "d2").mkdir()
    u1, u2 = _sqlite(tmp_path / "d1"), _sqlite(tmp_path / "d2")
    con = sqlite3.connect(tmp_path / "d2" / "p.db")
    con.execute(f"update {N['agt']} set {N['name']}='DB2祕密'")
    con.commit()
    con.close()
    root = tmp_path / "sem"
    _package(root, "sqlite:///dev.db", "sqlite", N)          # db：業務員、被保險人（姓名 pii）
    write(root, "p/sources/db2.yaml", {"name": "db2", "type": "database", "dialect": "sqlite", "url_env": "T60V_U2",
                                       "dev_url": "sqlite:///dev.db", **OK})
    write(root, "p/tables/ins2.yaml", {"name": "被保險人2", "source": "db2", "physical": N["ins"], "grain": "一位",
                                       "keys": [N["iid"]], **OK})
    write(root, "p/fields/ins2_name.yaml", {"name": "被保險人姓名2", "table": "ins2", "column": N["name"],
                                            "meaning": "m", "sensitivity": "pii", **OK})
    s = Store(root)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("T046_URL", u1)
    monkeypatch.setenv("T60V_U2", u2)
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "0")
    assert "DB2祕密" not in str(_q(s, f"SELECT {N['name']} FROM {N['agt']}", "db2"))    # 名稱層級：遮
    monkeypatch.delenv("SEMANTIC_MASK_PRECISE")
    assert "DB2祕密" not in str(_q(s, f"SELECT {N['name']} FROM {N['agt']}", "db2"))


# =============================================================== T60V-3：草稿 Table 讓精確遮罩放行

@pytest.mark.xfail(strict=True, reason="T60V-3：declared_tables 含草稿；一張草稿 Table（未核可）就讓原本名稱層級會遮的欄放行")
def test_t60v_3_draft_table_unmasks(tmp_path):
    root = tmp_path / "sem"
    _package(root, _sqlite(tmp_path), "sqlite", N)
    (root / "p/tables/agents.yaml").unlink()
    for f in ("agt_id", "agt_name", "agt_region"):
        (root / f"p/fields/{f}.yaml").unlink()
    sql = f"SELECT {N['name']} FROM {N['agt']}"
    assert "周俊翰" not in str(_q(Store(root), sql))                         # 未宣告：名稱層級遮
    write(root, "p/tables/agents.yaml", {"name": "業務員", "source": "db", "physical": N["agt"], "grain": "一位",
                                         "keys": [N["aid"]], "status": "draft"})
    s = Store(root)
    assert s.errors() == []
    assert "周俊翰" not in str(_q(s, sql))


# =============================================================== T60V-4：看起來不同其實同庫，沒合併

def _variant_url(tmp_path, monkeypatch, how):
    if how in ("hardlink", "percent"):
        url = _sqlite(tmp_path)
        path = Path(url[len("sqlite:///"):])
        if how == "hardlink":
            os.link(path, tmp_path / "hard.db")
            return url, "sqlite", f"sqlite:///{tmp_path / 'hard.db'}"
        return url, "sqlite", "sqlite:///" + str(path.parent / "%70.db")        # SQLite URI 會把 %70 解成 p
    url = _db("t060v_svc")
    (tmp_path / "pg_service.conf").write_text("[t060v_svc]\nhost=localhost\nport=5432\ndbname=t060v_svc\n"
                                              "user=dev\npassword=dev\n")
    monkeypatch.setenv("PGSERVICEFILE", str(tmp_path / "pg_service.conf"))
    return url, "postgresql", "postgresql+psycopg://?service=t060v_svc"


@pytest.mark.xfail(strict=True, reason="T60V-4：normalize_url 沒認出同一個庫（hardlink、SQLite URI 百分比編碼、"
                                       "PG service file）；第二個 Source 讀到被保險人姓名明文")
@pytest.mark.parametrize("how", ["hardlink", "percent", "pg_service"])
def test_t60v_4_same_db_not_recognized(tmp_path, monkeypatch, how):
    url, dialect, url2 = _variant_url(tmp_path, monkeypatch, how)
    n = PG_NAMES if dialect == "postgresql" else N
    root = tmp_path / "sem"
    _package(root, url, dialect, n)
    write(root, "p/sources/db2.yaml", {"name": "db2", "type": "database", "dialect": dialect, "url_env": "T60V_U2",
                                       "dev_url": url2, **OK})
    write(root, "p/tables/ins2.yaml", {"name": "被保險人2", "source": "db2", "physical": n["ins"], "grain": "一位",
                                       "keys": [n["iid"]], **OK})
    s = Store(root)
    r = _q(s, f"SELECT {n['name']} FROM {n['ins']}", "db2")
    assert "error" not in r, r                                  # 真的連得到同一個庫
    assert "王小明" not in str(r) and "Wang" not in str(r), r


# =============================================================== T60V-5：compute 的 _sensitive_tables 沒合併

@pytest.mark.xfail(strict=True, reason="T60V-5：compute._sensitive_tables 只看自己的 Source；第二個 Source 的指標以 "
                                       "SELECT * 讀被保險人時，受限身分的最小分組（D-070）與細粒度限制不套用")
def test_t60v_5_min_group_second_source(tmp_path):
    u = _sqlite(tmp_path)
    root = tmp_path / "sem"
    _package(root, u, "sqlite", N)
    sql = f"SELECT i.{N['iid']} AS iid, 1 AS value FROM (SELECT * FROM {N['ins']}) i"
    for src in ("db", "db2"):
        write(root, f"p/metrics/m_{src}.yaml", {"name": f"人數{src}", "source": src, "uses": [], "sql": sql,
                                                "outputs": [{"column": "iid"}, {"column": "value"}], **META})
    write(root, "p/sources/db2.yaml", {"name": "db2", "type": "database", "dialect": "sqlite", "url_env": "T60V_U2",
                                       "dev_url": u, **OK})
    s = Store(root)
    assert s.errors() == []
    c = Computer(s, "p", today="2026-12-01", restricted=True)
    assert c._min_group(c.metric("p.m_db")) == 3                   # 對照：同一個 Source
    assert c._min_group(c.metric("p.m_db2")) == 3

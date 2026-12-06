"""T-063 獨立驗收：eval/runs/2026-12-06-t063-verify.md。

重點是**預設（上線）設定**：SEMANTIC_MASK_PRECISE 未設 → 名稱層級＋共用連線合併（寬規則）。本檔大部分情境都不設開關；
開關開啟的情境明確 setenv("1")。通過的情境是回歸防護；xfail(strict) 是 T63V-n 缺陷（修好後拿掉）。
PG 只用本檔自己的庫 t063v_* 與角色 t063v_*，模組結束時清掉。不碰 erp_mock、saas_mock。
"""
import json
import os
import socket
import threading
import time
import urllib.parse

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import MASK, Computer
from semantic_mcp.governance import Governance
from semantic_mcp.masking import (clear_search_path_cache, connection_peers, field_mask, precise_dialect, precise_for,
                                  sensitive_names)
from semantic_mcp.server import Tools
from semantic_mcp.sources import clear_privilege_guards
from test_store import write
from test_t044_t046_verify import OK, PG, SQ, _fmt, _pkg, _sqlite_db

import os as _os  # T-079
_SFX = f"_{_os.getpid()}"   # T-079：PG 庫名／角色名加行程唯一後綴，多個 pytest 行程同時跑不互撞

PG_ADMIN = "postgresql://dev:dev@localhost/postgres"
DB = f"t063v_main{_SFX}"
R_URL = f"postgresql://t063v_r{_SFX}:r@localhost/{DB}"          # 非 superuser（正式環境的 pg_identity 不接受 superuser）
SECRETS = ["周俊翰zq", "林雅婷zq", "王小明zq", "Chouzq", "Linzq", "Wangzq", "ERP_SECRETzq"]
_DBS: list[str] = []
_ROLES: list[str] = []


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    monkeypatch.delenv("SEMANTIC_MASK_PRECISE", raising=False)     # 預設（上線）設定
    for v in ("V4446_URL", "T063V_URL2", "T063V_URL9", "T063V_X", "T063V_C"):
        monkeypatch.delenv(v, raising=False)
    clear_search_path_cache()
    clear_privilege_guards()
    yield
    clear_search_path_cache()
    clear_privilege_guards()


def _leaks(obj) -> list[str]:
    txt = json.dumps(obj, ensure_ascii=False, default=str)
    return [s for s in SECRETS if s in txt]


def _admin(*stmts, db="postgres"):
    psycopg = pytest.importorskip("psycopg")
    try:
        with psycopg.connect(PG_ADMIN.rsplit("/", 1)[0] + "/" + db, autocommit=True, connect_timeout=3) as con:
            for s in stmts:
                con.execute(s)
    except psycopg.OperationalError as e:
        pytest.skip(f"PostgreSQL 連不上：{e}")


@pytest.fixture(scope="module", autouse=True)
def _cleanup_pg():
    yield
    try:
        import psycopg
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            for d in _DBS:
                con.execute(f"DROP DATABASE IF EXISTS {d} WITH (FORCE)")
            for r in _ROLES:
                con.execute(f"DROP ROLE IF EXISTS {r}")
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(scope="module")
def pg_url():
    """自己的庫：業務員 Chouzq／Linzq、被保險人 Wangzq；另有 schema erp.agents（ERP_SECRETzq）。t063v_r 可讀。"""
    _DBS.append(DB)
    _ROLES.extend([f"t063v_r{_SFX}", f"t063v_n{_SFX}"])
    _admin(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)", f"CREATE DATABASE {DB}",
           f"DROP ROLE IF EXISTS t063v_r{_SFX}", f"CREATE ROLE t063v_r{_SFX} LOGIN PASSWORD 'r'",
           f"DROP ROLE IF EXISTS t063v_n{_SFX}", f"CREATE ROLE t063v_n{_SFX} NOLOGIN PASSWORD 'n'")
    n = PG
    _admin(f"create table {n['agt']}({n['aid']} text, {n['name']} text, {n['region']} text)",
           f"insert into {n['agt']} values ('A1','Chouzq','N'),('A2','Linzq','S')",
           f"create table {n['ins']}({n['iid']} text, {n['name']} text)",
           f"insert into {n['ins']} values ('I1','Wangzq')",
           f"create table {n['pol']}({n['pid']} text, {n['aid']} text, {n['amt']} numeric)",
           f"insert into {n['pol']} values ('P1','A1',100),('P2','A1',50),('P3','A2',70)",
           f"grant select on all tables in schema public to t063v_r{_SFX}",
           "create schema erp", "create table erp.agents(agt_id text, nm text, region text)",
           "insert into erp.agents values ('E1','ERP_SECRETzq','N')", f"grant usage on schema erp to t063v_r{_SFX}",
           f"grant select on all tables in schema erp to t063v_r{_SFX}", db=DB)
    return f"postgresql://dev:dev@localhost/{DB}"


def _second(root, name, url, dialect, n, env, **extra):
    """另一個 Source（同庫或不同庫）：只有被保險人表、姓名欄**宣告 pii**。"""
    write(root, f"p/sources/{name}.yaml", {"name": name, "type": "database", "dialect": dialect, "url_env": env,
                                           "dev_url": url, **OK, **extra})
    write(root, f"p/tables/{name}_ins.yaml", {"name": f"被保險人{name}", "source": name, "physical": n["ins"],
                                              "grain": "一位", "keys": [n["iid"]], **OK})
    write(root, f"p/fields/{name}_ins_name.yaml", {"name": f"被保險人姓名{name}", "table": f"{name}_ins",
                                                   "column": n["name"], "meaning": "m", "sensitivity": "pii", **OK})


def _store(root):
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


# ===================================================================== 預設：T61V-1 變體（宣告只在草稿／停用／正式環境沒設環境變數的 Source）

def _sqlite_url2(tmp_path, u, how):
    p = u[len("sqlite:///"):]
    if how == "same":
        return u
    if how == "relative":
        return "sqlite:///v.db"                       # 以語意檔根目錄的上一層（tmp_path）為準
    if how == "symlink":
        (tmp_path / "s.db").symlink_to(p)
        return f"sqlite:///{tmp_path / 's.db'}"
    if how == "hardlink":
        os.link(p, tmp_path / "h.db")
        return f"sqlite:///{tmp_path / 'h.db'}"
    return {"upper": "SQLITE:///" + p, "file_uri": f"sqlite:///file:{p}?mode=ro&uri=true",
            "pysqlite": f"sqlite+pysqlite:///{p}", "percent": "sqlite:///" + urllib.parse.quote(p)}[how]


@pytest.mark.parametrize("how", ["same", "relative", "symlink", "hardlink", "upper", "file_uri", "pysqlite", "percent"])
@pytest.mark.parametrize("status", ["draft", "deprecated", "approved"])
@pytest.mark.parametrize("mode", ["dev", "prod_env_unset", "prod_env_set"])
@pytest.mark.parametrize("dialect9", ["sqlite", ""])
def test_default_sqlite_declaration_elsewhere(tmp_path, monkeypatch, how, status, mode, dialect9):
    """db 自己沒有機密宣告；db9（同一個 SQLite 檔的另一種寫法）宣告 被保險人.姓名 pii。從 db 讀不能有明文。"""
    u = _sqlite_db(tmp_path)
    u2 = _sqlite_url2(tmp_path, u, how)
    root = tmp_path / "sem"
    _pkg(root, u, "sqlite", SQ)
    (root / "p/fields/ins_name.yaml").unlink()
    extra = {"draft": {"status": "draft"}, "deprecated": {"status": "deprecated", "replaced_by": "db"}}.get(status, {})
    _second(root, "db9", u2, dialect9, SQ, "T063V_URL9", **extra)
    s = _store(root)
    if mode != "dev":
        monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
        monkeypatch.setenv("V4446_URL", u)
        if mode == "prod_env_set":
            monkeypatch.setenv("T063V_URL9", u2 if how != "relative" else u)
    assert "p.db9" in connection_peers(s, "p.db", wide=True), (how, status, mode)
    assert SQ["name"] in sensitive_names(s, "p.db")
    out = Tools(s, "p", "2026-12-01").query(_fmt("SELECT {n} FROM {i} UNION ALL SELECT {n} FROM {a}", SQ), source="db")
    assert "error" not in out and out["rows"] and all(r[0] == MASK for r in out["rows"]), out
    assert not _leaks(out), out


@pytest.mark.parametrize("status", ["draft", "deprecated"])
def test_default_sqlite_declaration_elsewhere_all_paths(tmp_path, monkeypatch, status):
    """宣告只在草稿／停用的 db9：get、compute（group_by、top、filters）、profile、受限身分最小分組也都遮（正式環境）。"""
    u = _sqlite_db(tmp_path)
    root = tmp_path / "sem"
    _pkg(root, u, "sqlite", SQ)
    (root / "p/fields/ins_name.yaml").unlink()
    extra = {"draft": {"status": "draft"}, "deprecated": {"status": "deprecated", "replaced_by": "db"}}[status]
    _second(root, "db9", u, "sqlite", SQ, "T063V_URL9", **extra)
    s = _store(root)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("V4446_URL", u)
    t = Tools(s, "p", "2026-12-01")
    assert t.get("agt_name").get("masked") is True
    c = Computer(s, "p", today="2026-12-01")
    for kw in ({"group_by": ["agt_name"]}, {"group_by": ["agt_name"], "top": 1}):
        out = c.compute("premium", **kw)
        assert "error" not in out and out["rows"] and all(r[0] == MASK for r in out["rows"]), (kw, out)
        assert not _leaks(out)
    out = c.compute("premium", group_by=["agt_region"], filters={"agt_name": "周俊翰zq"})
    assert "error" in out and "機密" in out["error"], out
    assert SQ["ins"].lower() in Computer(s, "p", today="2026-12-01", restricted=True)._sensitive_tables("p.db")
    pr = Governance(root, "p", user="alice").profile("db", SQ["ins"])
    assert "error" not in pr and not _leaks(pr), pr


# ===================================================================== 預設：T61V-2 變體（PG 連不上當成可能相同；後端看網址）

_UNREACH = {"port": f"postgresql://dev:dev@localhost:1/{DB}?connect_timeout=1",
            "nologin": f"postgresql://t063v_n{_SFX}:n@localhost/{DB}",
            "psycopg_port": f"postgresql+psycopg://dev:dev@localhost:1/{DB}?connect_timeout=1"}


@pytest.mark.parametrize("bad", list(_UNREACH))
@pytest.mark.parametrize("dialect_db", ["postgresql", ""])
@pytest.mark.parametrize("url2", ["plain", "psycopg", "ipv4", "hostparam", "other_role"])
def test_default_pg_dialectless_unreachable_peer(tmp_path, pg_url, bad, dialect_db, url2):
    """db（宣告 被保險人.nm pii）連不上；db2 dialect 空白、連得上同一個庫：從 db2 讀不能有明文。"""
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _second(root, "db", _UNREACH[bad], dialect_db, PG, "T063V_X")
    u2 = {"plain": pg_url, "psycopg": pg_url.replace("postgresql://", "postgresql+psycopg://"),
          "ipv4": f"postgresql://dev:dev@127.0.0.1:5432/{DB}",
          "hostparam": f"postgresql://dev:dev@/{DB}?host=localhost&port=5432", "other_role": R_URL}[url2]
    write(root, "p/sources/db2.yaml", {"name": "db2", "type": "database", "dialect": "", "url_env": "T063V_URL2",
                                       "dev_url": u2, **OK})
    s = _store(root)
    assert "p.db" in connection_peers(s, "p.db2", wide=True)
    out = Tools(s, "p", "2026-12-01").query(f"SELECT {PG['name']} FROM {PG['ins']}", source="db2")
    assert "error" not in out and out["rows"] == [[MASK]], out


@pytest.mark.parametrize("status", ["draft", "deprecated", "approved"])
@pytest.mark.parametrize("dev", ["same_db_other_role", "unreachable"])
def test_default_pg_prod_peer_env_unset(tmp_path, monkeypatch, pg_url, status, dev):
    """正式環境：db2（查詢端）用環境變數；宣告在 db（環境變數沒設、只有 dev_url，草稿／停用／核可）：從 db2 讀都遮。"""
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    extra = {"draft": {"status": "draft"}, "deprecated": {"status": "deprecated", "replaced_by": "db2"}}.get(status, {})
    _second(root, "db", R_URL if dev == "same_db_other_role" else _UNREACH["port"], "postgresql", PG, "T063V_X",
            **extra)
    write(root, "p/sources/db2.yaml", {"name": "db2", "type": "database", "dialect": "", "url_env": "T063V_URL2",
                                       "dev_url": "", **OK})
    s = _store(root)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("T063V_URL2", R_URL + "?application_name=t063v_prod")
    assert "p.db" in connection_peers(s, "p.db2", wide=True)
    out = Tools(s, "p", "2026-12-01").query(f"SELECT {PG['name']} FROM {PG['ins']}", source="db2")
    assert "error" not in out and out["rows"] == [[MASK]], out


# ===================================================================== 開關開啟：precise_for 在所有路徑把關（方言不確定 → 名稱層級）

_UNCERTAIN = {   # (Source.dialect, 環境變數 T063V_X 的值或 None)；dev_url 一律是 SQLite 檔（實際執行用）
    "mysql": ("mysql", None),
    "mssql": ("mssql", None),
    "tsql_alias": ("tsql", None),
    "dialect_pg_url_sqlite": ("postgresql", None),
    "compute_env_mssql": ("sqlite", "compute"),
}


def _two_spellings_sqlite(tmp_path, monkeypatch, case):
    """同一個 SQLite 檔：Table 甲 physical Insureds（nm 不機密）、Table 乙 physical INSUREDS（nm pii），另有指標與函式。"""
    import sqlite3
    db = tmp_path / "x.db"
    con = sqlite3.connect(db)
    con.executescript("create table insureds(id text, nm text, amt real);"
                      "insert into insureds values ('I1','Wangzq',10),('I2','Linzq',20);")
    con.commit()
    con.close()
    dialect, env = _UNCERTAIN[case]
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    write(root, "p/sources/db.yaml", {"name": "db", "type": "database", "dialect": dialect, "url_env": "T063V_X",
                                      "compute_url_env": "T063V_C", "dev_url": f"sqlite:///{db}", **OK})
    write(root, "p/types/iid.yaml", {"name": "iid", **OK})
    for tid, phys, sens in (("a", "Insureds", None), ("b", "INSUREDS", "pii")):
        write(root, f"p/tables/{tid}.yaml", {"name": tid, "source": "db", "physical": phys, "grain": "一",
                                             "keys": ["id"], **OK})
        write(root, f"p/fields/{tid}_nm.yaml", {"name": f"{tid}姓名", "table": tid, "column": "nm", "meaning": "m",
                                                **({"sensitivity": sens} if sens else {}), **OK})
    write(root, "p/fields/a_id.yaml", {"name": "a編號", "table": "a", "column": "id", "meaning": "m",
                                       "semantic_type": "iid", **OK})
    write(root, "p/metrics/amt.yaml", {
        "name": "金額", "source": "db", "uses": ["a"], "definition": "d", "not_": ["x"],
        "examples": [{"question": "q", "correct": "c"}],
        "sql": "SELECT i.id AS id, i.nm AS nm, i.amt AS value FROM Insureds i",
        "outputs": [{"column": "id", "type": "iid"}, {"column": "nm"}, {"column": "value"}], **OK})
    write(root, "p/functions/who.yaml", {
        "name": "who", "source": "db", "sql": "select nm as who, id from Insureds where id in :ids",
        "params": [{"name": "ids", "type": "iid"}], "outputs": [{"column": "who"}, {"column": "id", "type": "iid"}],
        **OK})
    s = _store(root)
    if env == "compute":
        monkeypatch.setenv("T063V_C", "mssql+pyodbc://u:p@127.0.0.1:1/x")
    return s, root


@pytest.mark.parametrize("case", list(_UNCERTAIN))
def test_precise_uncertain_dialect_all_paths(tmp_path, monkeypatch, case):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    s, root = _two_spellings_sqlite(tmp_path, monkeypatch, case)
    assert precise_dialect(s, "p.db") is None and not precise_for(s, "p.db")
    t = Tools(s, "p", "2026-12-01")
    for sql in ("SELECT nm FROM Insureds", "SELECT i.nm FROM Insureds i", "SELECT nm FROM insureds",
                'SELECT "nm" FROM "Insureds"', "SELECT x.nm FROM (SELECT nm FROM Insureds) x"):
        out = t.query(sql, source="db")
        assert "error" not in out and out["rows"] and all(r[0] == MASK for r in out["rows"]), (sql, out)
    assert "nm" in t.sensitive_columns("p.db", "Insureds")                    # profile 用
    assert field_mask(s, "p.a_nm")["basis"] == "same_column_name"            # get、compute 維度
    assert t.get("a_nm").get("masked") is True
    pr = Governance(root, "p", user="alice").profile("db", "Insureds")
    assert "error" not in pr and not _leaks(pr), pr
    if case != "compute_env_mssql":                                        # 計算連線是假的 mssql，不能執行
        c = Computer(s, "p", today="2026-12-01")
        out = c.compute("amt", group_by=["a_nm"])
        assert "error" not in out and out["rows"] and all(r[0] == MASK for r in out["rows"]), out
        fo = t.fanout("who", {"ids": ["I1", "I2"]})
        assert not _leaks(fo), fo


@pytest.mark.parametrize("case", ["sqlite_dev", "blank_sqlite_dev"])
def test_precise_certain_sqlite_still_precise(tmp_path, monkeypatch, case):
    """對照：方言確定是 sqlite 時精確模式照 sqlite 規則（大小寫不分）→ 兩種寫法同一張表，機密欄遮。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    _UNCERTAIN["sqlite_dev"] = ("sqlite", None)
    _UNCERTAIN["blank_sqlite_dev"] = ("", None)
    try:
        s, _ = _two_spellings_sqlite(tmp_path, monkeypatch, case)
    finally:
        _UNCERTAIN.pop("sqlite_dev")
        _UNCERTAIN.pop("blank_sqlite_dev")
    assert precise_dialect(s, "p.db") == "sqlite"
    t = Tools(s, "p", "2026-12-01")
    for sql in ("SELECT nm FROM Insureds", "SELECT nm FROM insureds", 'SELECT "nm" FROM "Insureds"'):
        out = t.query(sql, source="db")
        assert out["rows"] and all(r[0] == MASK for r in out["rows"]), (sql, out)
    c = Computer(s, "p", today="2026-12-01")
    out = c.compute("amt", group_by=["a_nm"])
    assert "error" not in out and out["rows"] and all(r[0] == MASK for r in out["rows"]), out


@pytest.mark.parametrize("dialect,scheme", [("", "postgresql"), ("", "postgresql+psycopg"), ("postgres", "postgresql"),
                                            ("PostgreSQL", "postgresql+psycopg"), ("sqlite", "postgresql"),
                                            ("mysql", "postgresql")])
def test_precise_pg_search_path_variants(tmp_path, monkeypatch, pg_url, dialect, scheme):
    """T61V-3 變體：角色 search_path = erp, public，只宣告 public 的 agents（nm 不機密）。dialect 空白／別名／大小寫、
    或和網址不一致：`SELECT nm FROM agents` 讀 erp.agents，都不能有明文。"""
    _admin(f"alter role t063v_r{_SFX} in database {DB} set search_path = erp, public")
    try:
        monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
        root = tmp_path / "sem"
        url = f"{scheme}://t063v_r{_SFX}:r@localhost/{DB}?application_name=t063v_sp"     # 新 session 才吃到 search_path
        _pkg(root, url, dialect, PG)
        s = _store(root)
        t = Tools(s, "p", "2026-12-01")
        for sql in ("SELECT nm FROM agents", "SELECT a.nm FROM agents a", "SELECT nm FROM AGENTS"):
            out = t.query(sql, source="db")
            assert "error" not in out and not _leaks(out), (sql, out)
        pr = Governance(root, "p", user="alice").profile("db", "agents")
        assert "error" not in pr and not _leaks(pr), pr
    finally:
        _admin(f"alter role t063v_r{_SFX} in database {DB} reset search_path")


@pytest.mark.parametrize("phys", [f"{DB}.public.insureds", f"{DB}.public.INSUREDS", f'"{DB}"."public"."insureds"',
                                  "other_cat.public.insureds", f"{DB}.erp.insureds"])
def test_precise_catalog_qualified_variants(tmp_path, monkeypatch, pg_url, phys):
    """T61V-4 變體：Table 甲 insureds（nm 不機密）、Table 乙 三段名（nm pii）：精確模式下從 insureds 讀都遮（多遮可接受）。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    write(root, "p/sources/db.yaml", {"name": "db", "type": "database", "dialect": "postgresql", "url_env": "T063V_X",
                                      "dev_url": pg_url, **OK})
    for tid, p, sens in (("a", PG["ins"], None), ("b", phys, "pii")):
        write(root, f"p/tables/{tid}.yaml", {"name": tid, "source": "db", "physical": p, "grain": "一", "keys": ["id"],
                                             **OK})
        write(root, f"p/fields/{tid}_nm.yaml", {"name": f"{tid}姓名", "table": tid, "column": PG["name"],
                                                "meaning": "m", **({"sensitivity": sens} if sens else {}), **OK})
    s = _store(root)
    t = Tools(s, "p", "2026-12-01")
    for sql in (f"SELECT {PG['name']} FROM {PG['ins']}", f"SELECT {PG['name']} FROM public.{PG['ins']}"):
        out = t.query(sql, source="db")
        assert "error" not in out and out["rows"] == [[MASK]], (sql, out)
    assert field_mask(s, "p.a_nm") is not None


# ===================================================================== T63V-1（中，預設）：正式環境連 dev_url（含草稿 Source）

@pytest.fixture
def listener():
    hits: list[float] = []
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    stop = threading.Event()

    def acc():
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                c, _ = srv.accept()
            except OSError:
                continue
            hits.append(time.monotonic())
            c.close()
    th = threading.Thread(target=acc, daemon=True)
    th.start()
    yield srv.getsockname()[1], hits
    stop.set()
    th.join(2)
    srv.close()


@pytest.mark.parametrize("status", ["draft", "approved"])
def test_t63v_1_prod_connects_to_dev_url(tmp_path, monkeypatch, listener, status):
    """正式環境（SEMANTIC_ALLOW_DEV_URL=0）：語意檔裡的 dev_url 不能被伺服器連線（T-010 R-04、T-015 I-11）。
    T-061（e695c69）不會連；T-063 的 wide 規則在每次遮罩判斷時連（快取 30 秒，連不上時卡住 connect_timeout）。"""
    port, hits = listener
    u = _sqlite_db(tmp_path)
    root = tmp_path / "sem"
    _pkg(root, u, "sqlite", SQ)
    extra = {"status": "draft"} if status == "draft" else {}
    write(root, "p/sources/evil.yaml", {"name": "evil", "type": "database", "dialect": "postgresql",
                                        "url_env": "T063V_X", "dev_url": f"postgresql://x:y@127.0.0.1:{port}/z",
                                        **OK, **extra})
    s = _store(root)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("V4446_URL", u)
    out = Tools(s, "p", "2026-12-01").query(_fmt("SELECT {n} FROM {i}", SQ), source="db")
    assert "error" not in out and not _leaks(out), out
    time.sleep(0.3)
    assert hits == [], f"正式環境連到 dev_url {len(hits)} 次"

"""T-061（含已合併的 T-060）獨立驗收：eval/runs/2026-12-06-t061-verify.md。

重點是**預設（上線）設定**：SEMANTIC_MASK_PRECISE 未設 → D-099 名稱層級＋共用連線合併。本檔大部分情境都不設開關；
開關開啟的情境明確 setenv("1")。通過的情境是回歸防護；xfail(strict) 是 T61V-n 缺陷（修好後拿掉）。
PG 只用本檔自己的庫 t061v_* 與角色 t061v_*，結束時清掉。產險資料建在 tmp（build_insurance.py --no-pg）。
"""
import json
import os
import urllib.parse

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import MASK, Computer
from semantic_mcp.governance import Governance
from semantic_mcp.masking import clear_search_path_cache, connection_peers, field_mask, precise_enabled
from semantic_mcp.server import Tools
from semantic_mcp.sources import clear_privilege_guards
from test_store import write
from test_t044_t046_verify import COMMON_SQL, OK, PG, PG_ONLY, SQ, SQLITE_ONLY, _fmt, _pkg, _sqlite_db
from test_t060_verify import INS_SQL, _ins_store, ins  # noqa: F401  （ins 是 module scope fixture）

PG_ADMIN = "postgresql://dev:dev@localhost/postgres"
SECRETS = ["周俊翰zq", "林雅婷zq", "王小明zq", "Chouzq", "Linzq", "Wangzq"]
_DBS: list[str] = []
_ROLES: list[str] = []


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    monkeypatch.delenv("SEMANTIC_MASK_PRECISE", raising=False)     # 預設（上線）設定
    clear_search_path_cache()
    clear_privilege_guards()
    yield
    clear_search_path_cache()
    clear_privilege_guards()


def _leaks(obj) -> list[str]:
    txt = json.dumps(obj, ensure_ascii=False, default=str)
    return [s for s in SECRETS if s in txt]


def _psycopg():
    return pytest.importorskip("psycopg")


def _admin(*stmts, db="postgres"):
    psycopg = _psycopg()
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


def _pg_db(name: str) -> str:
    """自己的庫，資料同 test_t044_t046_verify（業務員 Chouzq／Linzq、被保險人 Wangzq）；角色 t061v_r（非 superuser）可讀。"""
    _DBS.append(name)
    _admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)", f"CREATE DATABASE {name}")
    if "t061v_r" not in _ROLES:
        _ROLES.extend(["t061v_r", "t061v_n"])
        _admin("DROP ROLE IF EXISTS t061v_r", "CREATE ROLE t061v_r LOGIN PASSWORD 'r'",
               "DROP ROLE IF EXISTS t061v_n", "CREATE ROLE t061v_n NOLOGIN PASSWORD 'n'")
    n = PG
    _admin(f"create table {n['agt']}({n['aid']} text, {n['name']} text, {n['region']} text)",
           f"insert into {n['agt']} values ('A1','Chouzq','N'),('A2','Linzq','S')",
           f"create table {n['ins']}({n['iid']} text, {n['name']} text)",
           f"insert into {n['ins']} values ('I1','Wangzq')",
           f"create table {n['pol']}({n['pid']} text, {n['aid']} text, {n['amt']} numeric)",
           f"insert into {n['pol']} values ('P1','A1',100),('P2','A1',50),('P3','A2',70)",
           "grant select on all tables in schema public to t061v_r", db=name)
    return f"postgresql://dev:dev@localhost/{name}"


@pytest.fixture(scope="module")
def pg_url():
    return _pg_db("t061v_main")


def _add_db2(root, url2, dialect, n, **src_extra):
    """第二個 Source db2（同一個實體庫的另一種寫法）：自己**沒有**任何機密宣告；表、欄位、指標、函式都掛在 db2。"""
    write(root, "p/sources/db2.yaml", {"name": "db2", "type": "database", "dialect": dialect, "url_env": "T061V_URL2",
                                       "dev_url": url2, **OK, **src_extra})
    write(root, "p/tables/agents2.yaml", {"name": "業務員2", "source": "db2", "physical": n["agt"], "grain": "一位",
                                          "keys": [n["aid"]], **OK})
    write(root, "p/tables/insureds2.yaml", {"name": "被保險人2", "source": "db2", "physical": n["ins"], "grain": "一位",
                                            "keys": [n["iid"]], **OK})
    write(root, "p/tables/pols2.yaml", {"name": "保單2", "source": "db2", "physical": n["pol"], "grain": "一張",
                                        "keys": [n["pid"]], **OK})
    for i, t, c, kw in (("agt2_id", "agents2", n["aid"], {"semantic_type": "agtid"}), ("agt2_name", "agents2", n["name"], {}),
                        ("agt2_region", "agents2", n["region"], {}), ("ins2_name", "insureds2", n["name"], {})):
        write(root, f"p/fields/{i}.yaml", {"name": i, "table": t, "column": c, "meaning": "m", **kw, **OK})
    write(root, "p/metrics/premium2.yaml", {
        "name": "保費2", "source": "db2", "uses": ["pols2"], "definition": "d", "not_": ["x"],
        "examples": [{"question": "q", "correct": "c"}],
        "sql": f"SELECT p.{n['pid']} AS pid, p.{n['aid']} AS {n['aid']}, p.{n['amt']} AS value FROM {n['pol']} p",
        "outputs": [{"column": "pid"}, {"column": n["aid"], "type": "agtid"}, {"column": "value"}], **OK})
    write(root, "p/functions/names2.yaml", {
        "name": "names2", "source": "db2",
        "sql": f"select {n['name']} as who, {n['aid']} from {n['agt']} where {n['aid']} in :ids",
        "params": [{"name": "ids", "type": "agtid"}],
        "outputs": [{"column": "who", "type": "pname"}, {"column": n["aid"], "type": "agtid"}], **OK})
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


def _sqlite_two(tmp_path, how="hardlink"):
    u = _sqlite_db(tmp_path)
    p = u[len("sqlite:///"):]
    if how == "hardlink":
        os.link(p, tmp_path / "h.db")
        u2 = "sqlite:///h.db"                         # 相對 dev_url：以語意檔根目錄的上一層（tmp_path）為準
    elif how == "same":
        u2 = u
    else:
        u2 = "sqlite:///" + urllib.parse.quote(p)
    root = tmp_path / "sem"
    _pkg(root, u, "sqlite", SQ)
    return _add_db2(root, u2, "sqlite", SQ), root


def _pg_two(tmp_path, pg_url, url2="postgresql://t061v_r:r@localhost/t061v_main"):
    root = tmp_path / "sem"
    _pkg(root, pg_url, "postgresql", PG)
    return _add_db2(root, url2, "postgresql", PG), root


# ===================================================================== 預設設定：開關真的是關的

def test_default_is_off_and_name_level(tmp_path):
    assert "SEMANTIC_MASK_PRECISE" not in os.environ and precise_enabled() is False
    s, _ = _sqlite_two(tmp_path, "same")
    assert field_mask(s, "p.agt_name")["basis"] == "same_column_name"
    assert field_mask(s, "p.agt2_name")["basis"] == "same_column_name"      # 宣告在 db，db2 也遮（T-051）


# ===================================================================== 預設：第二個 Source（同一個實體庫）的 query 各種寫法

@pytest.mark.parametrize("sql", COMMON_SQL + SQLITE_ONLY)
def test_default_sqlite_second_source_query(tmp_path, sql):
    s, _ = _sqlite_two(tmp_path)
    out = Tools(s, "p", "2026-12-01").query(_fmt(sql, SQ), source="db2")
    assert "error" not in out or "zq" not in str(out), out
    assert not _leaks(out), out


@pytest.mark.parametrize("sql", COMMON_SQL + PG_ONLY)
def test_default_pg_second_source_other_role_query(tmp_path, pg_url, sql):
    s, _ = _pg_two(tmp_path, pg_url)
    out = Tools(s, "p", "2026-12-01").query(_fmt(sql, PG), source="db2")
    assert not _leaks(out), out


# ===================================================================== 預設：第二個 Source 的 get／fanout／compute／profile

def _all_paths(s, root, n):
    t = Tools(s, "p", "2026-12-01")
    assert t.get("agt2_name").get("masked") is True and t.get("ins2_name").get("masked") is True
    fo = t.fanout("names2", {"ids": ["A1", "A2"]})
    fr = fo["frames"]["p.names2"]
    assert fr["rows"] and all(r[0] == MASK for r in fr["rows"]) and not _leaks(fo), fo
    c = Computer(s, "p", today="2026-12-01")
    for kw in ({"group_by": ["agt2_name"]}, {"group_by": ["agt2_name"], "top": 1},
               {"group_by": ["agt2_name", "agt2_region"]}, {"group_by": ["agt2_name"], "ratio_to": "premium2"},
               {"group_by": ["agt2_name"], "fill_zero": True}):
        out = c.compute("premium2", **kw)
        assert "error" not in out, (kw, out)
        assert out["rows"] and all(r[0] == MASK for r in out["rows"]) and not _leaks(out), (kw, out)
    for flt in ({"agt2_name": "周俊翰zq"}, {"agt2_name": {"op": ">=", "value": "M"}}, {"agt2_name": ["Chouzq"]}):
        out = c.compute("premium2", group_by=["agt2_region"], filters=flt)
        assert "error" in out and "機密" in out["error"], out
    rc = Computer(s, "p", today="2026-12-01", restricted=True)
    assert n["ins"].lower() in rc._sensitive_tables("p.db2")                  # T60V-5：最小分組跨同庫 Source
    g = Governance(root, "p", user="alice")
    for tbl in (n["agt"], n["ins"]):
        pr = g.profile("db2", tbl)
        assert "error" not in pr, pr
        col = {x["column"].lower(): x for x in pr["columns"]}[n["name"].lower()]
        assert col.get("masked") and col["samples"] == [] and col["top"] == [], col
        assert not _leaks(pr), pr


def test_default_sqlite_second_source_all_paths(tmp_path):
    s, root = _sqlite_two(tmp_path)
    _all_paths(s, root, SQ)


def test_default_pg_second_source_all_paths(tmp_path, pg_url):
    s, root = _pg_two(tmp_path, pg_url)
    _all_paths(s, root, PG)


# ===================================================================== 預設：同庫的各種連線寫法都合併

def _sqlite_variant(tmp_path, how):
    u = _sqlite_db(tmp_path)
    p = u[len("sqlite:///"):]
    if how == "hardlink_abs":
        os.link(p, tmp_path / "h.db")
        return u, f"sqlite:///{tmp_path / 'h.db'}"
    if how == "symlink":
        (tmp_path / "s.db").symlink_to(p)
        return u, f"sqlite:///{tmp_path / 's.db'}"
    if how == "space_dir":
        (tmp_path / "a b").mkdir()
        os.link(p, tmp_path / "a b" / "x y.db")
        return u, "sqlite:///" + str(tmp_path / "a b" / "x y.db").replace(" ", "%20")
    return u, {
        "relative": "sqlite:///v.db", "file_abs": f"sqlite:///file:{p}", "file_uri": f"sqlite:///file:{p}?mode=ro&uri=true",
        "pysqlite": f"sqlite+pysqlite:///{p}", "dots": "sqlite:///" + str(tmp_path) + "/./" + "v.db",
        "double_slash": "sqlite:///" + str(tmp_path) + "//v.db", "query": u + "?cache=shared", "fragment": u + "#x",
        "percent_all": "sqlite:///" + urllib.parse.quote(p), "percent_dot": u[:-3] + "%2Edb", "upper": "SQLITE:///" + p,
    }[how]


@pytest.mark.parametrize("how", ["relative", "file_abs", "file_uri", "pysqlite", "dots", "double_slash", "query",
                                 "fragment", "percent_all", "percent_dot", "upper", "hardlink_abs", "symlink",
                                 "space_dir"])
@pytest.mark.parametrize("mode", ["dev", "prod"])
def test_default_sqlite_variants_merged(tmp_path, monkeypatch, how, mode):
    u, u2 = _sqlite_variant(tmp_path, how)
    root = tmp_path / "sem"
    _pkg(root, u, "sqlite", SQ)
    s = _add_db2(root, u2, "sqlite", SQ)
    if mode == "prod":
        if how == "relative":
            monkeypatch.chdir(tmp_path)               # 正式環境的相對路徑以工作目錄為準（engine 照樣開）
        monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
        monkeypatch.setenv("V4446_URL", u)
        monkeypatch.setenv("T061V_URL2", u2)
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}, how
    out = Tools(s, "p", "2026-12-01").query(_fmt("SELECT {n} FROM {i} UNION ALL SELECT {n} FROM {a}", SQ), source="db2")
    assert not _leaks(out), out
    # 有些寫法 engine 開不了（dev 模式的 file:絕對路徑會被接到語意檔目錄下）：沒有資料就沒有外流；能開的一定是遮罩後的列
    assert "error" in out or (out["rows"] and all(r[0] == MASK for r in out["rows"])), out


@pytest.mark.parametrize("how", ["other_role", "ipv4", "hostparam", "service", "unreachable_port", "nologin_role",
                                 "dialect_postgres_alias"])
def test_default_pg_variants_merged(tmp_path, monkeypatch, pg_url, how):
    """db（宣告 被保險人.姓名 pii）的連線寫法 vs db2：只要同庫或判斷不了，從 db2 讀都要遮。"""
    conf = tmp_path / "svc.conf"
    conf.write_text("[t061v]\nhost=localhost\nport=5432\ndbname=t061v_main\nuser=t061v_r\npassword=r\n")
    monkeypatch.setenv("PGSERVICEFILE", str(conf))
    db_url = {"unreachable_port": "postgresql://dev:dev@localhost:1/t061v_main?connect_timeout=1",
              "nologin_role": "postgresql://t061v_n:n@localhost/t061v_main"}.get(how, pg_url)
    u2 = {"other_role": "postgresql://t061v_r:r@localhost/t061v_main",
          "ipv4": "postgresql://dev:dev@127.0.0.1:5432/t061v_main",
          "hostparam": "postgresql://dev:dev@/t061v_main?host=localhost&port=5432",
          "service": "postgresql+psycopg://?service=t061v"}.get(how, pg_url)
    root = tmp_path / "sem"
    _pkg(root, db_url, "postgresql", PG)
    s = _add_db2(root, u2, "postgres" if how == "dialect_postgres_alias" else "postgresql", PG)
    assert "p.db" in connection_peers(s, "p.db2"), how
    out = Tools(s, "p", "2026-12-01").query(_fmt("SELECT {n} FROM {i} UNION ALL SELECT {n} FROM {a}", PG), source="db2")
    assert "error" not in out and not _leaks(out), out


def test_default_pg_prod_two_env_roles(tmp_path, monkeypatch, pg_url):
    """正式環境：兩個 Source 的環境變數分別是 superuser 與非 superuser 角色，同一個庫 → 合併。"""
    s, _ = _pg_two(tmp_path, pg_url)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("V4446_URL", pg_url)
    monkeypatch.setenv("T061V_URL2", "postgresql://t061v_r:r@127.0.0.1/t061v_main")
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}
    out = Tools(s, "p", "2026-12-01").query(_fmt("SELECT {n} FROM {a}", PG), source="db2")
    assert "error" not in out and not _leaks(out), out


# ===================================================================== 預設：產險 SQLite（中文）

def test_default_insurance_all_paths(tmp_path, monkeypatch, ins):
    """產險實庫：預設下 query 22 種寫法、get、profile、compute 依業務員姓名分組，被保險人姓名／出生日期／車牌都不出明文；
    第二個 Source（symlink＋相對路徑）也一樣。"""
    import sqlite3
    db, secrets = ins
    con = sqlite3.connect(db)
    agents = {r[0] for r in con.execute("select 姓名 from 業務員 limit 20")}
    con.close()
    s, root = _ins_store(tmp_path, monkeypatch, db, copy=True)
    t = Tools(s, "insurance", "2026-12-01")
    for src in ("policy", "policy_copy"):
        for sql in INS_SQL:
            r = str(t.query(sql, source=src))
            assert not [x for x in secrets if x in r], (src, sql)
        r = str(t.query("SELECT 姓名 FROM 業務員", source=src))
        assert not [x for x in agents if x in r], (src, r[:300])     # 預設：業務員.姓名 同名也遮（D-099）
        pr = Governance(root, "insurance", user="alice").profile(src, "被保險人")
        assert "error" not in pr and not [x for x in secrets if x in str(pr)], src
    for f in ("ins_name", "ins_birth_date", "pol_plate_no", "agt_name"):
        assert t.get(f).get("masked") is True, f
    out = Computer(s, "insurance", today="2026-12-01").compute("written_premium", group_by=["agt_name"], top=3)
    assert "error" not in out and out["rows"] and all(r[0] == MASK for r in out["rows"]), out


# ===================================================================== 開關開啟：T60V-1～5 由 test_t060_verify 覆蓋；這裡只放新找到的

# ===================================================================== T61V-1（低，預設）：非核可／未設環境變數的 Source 的宣告不合併

@pytest.mark.xfail(strict=True, reason="T61V-1：connection_peers 只收已核可、且正式環境只看環境變數；宣告只存在於草稿／"
                                       "已停用 Source，或那個 Source 在正式環境沒設環境變數時，從另一個 Source 讀同庫明文")
@pytest.mark.parametrize("case", ["draft", "deprecated", "prod_env_unset"])
def test_t61v_1_declaration_in_unmerged_source(tmp_path, monkeypatch, case):
    u = _sqlite_db(tmp_path)
    root = tmp_path / "sem"
    _pkg(root, u, "sqlite", SQ)
    (root / "p/fields/ins_name.yaml").unlink()          # db 自己沒有機密宣告
    extra = {"draft": {"status": "draft"}, "deprecated": {"status": "deprecated", "replaced_by": "db"}}.get(case, {})
    write(root, "p/sources/db9.yaml", {"name": "db9", "type": "database", "dialect": "sqlite", "url_env": "T061V_URL9",
                                       "dev_url": u, **OK, **extra})
    write(root, "p/tables/ins9.yaml", {"name": "被保險人9", "source": "db9", "physical": SQ["ins"], "grain": "一位",
                                       "keys": [SQ["iid"]], **OK})
    write(root, "p/fields/ins9_name.yaml", {"name": "被保險人姓名9", "table": "ins9", "column": SQ["name"],
                                            "meaning": "m", "sensitivity": "pii", **OK})
    s = Store(root)
    assert s.errors() == [], s.errors()
    if case == "prod_env_unset":
        monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
        monkeypatch.setenv("V4446_URL", u)
    out = Tools(s, "p", "2026-12-01").query(_fmt("SELECT {n} FROM {i}", SQ), source="db")
    assert "error" not in out, out
    assert not _leaks(out), out


# ===================================================================== T61V-2（低，預設）：查詢端 Source 沒寫 dialect 時「PG 連不上」不合併

@pytest.mark.xfail(strict=True, reason="T61V-2：connection_peers 的「連不上當成可能相同」用 Source.dialect 判斷後端；"
                                       "查詢端 Source 沒寫 dialect（允許，網址是 PG）時不合併，讀到另一個 Source 宣告的 pii 明文")
@pytest.mark.parametrize("peer", ["unreachable_port", "nologin_role"])
def test_t61v_2_dialectless_source_unreachable_peer(tmp_path, pg_url, peer):
    root = tmp_path / "sem"
    bad = {"unreachable_port": "postgresql://dev:dev@localhost:1/t061v_main?connect_timeout=1",
           "nologin_role": "postgresql://t061v_n:n@localhost/t061v_main"}[peer]
    _pkg(root, bad, "postgresql", PG)                   # db：宣告 被保險人.姓名 pii，但連不上
    s = _add_db2(root, pg_url, "", PG)                  # db2：dialect 空白，連得上
    out = Tools(s, "p", "2026-12-01").query(_fmt("SELECT {n} FROM {i}", PG), source="db2")
    assert "error" not in out, out
    assert not _leaks(out), out


# ===================================================================== T61V-3（中，開關開啟）：方言不是 sqlite／PG（或沒寫）時照字面比對表名

def _two_spellings(root, dialect, url, a_phys, b_phys):
    write(root, "p/package.yaml", {"description": "x"})
    write(root, "p/sources/db.yaml", {"name": "db", "type": "database", "dialect": dialect, "url_env": "T061V_X",
                                      "dev_url": url, **OK})
    write(root, "p/tables/a.yaml", {"name": "甲", "source": "db", "physical": a_phys, "grain": "一", "keys": ["id"], **OK})
    write(root, "p/fields/a_nm.yaml", {"name": "甲姓名", "table": "a", "column": "nm", "meaning": "m", **OK})
    write(root, "p/tables/b.yaml", {"name": "乙", "source": "db", "physical": b_phys, "grain": "一", "keys": ["id"], **OK})
    write(root, "p/fields/b_nm.yaml", {"name": "乙姓名", "table": "b", "column": "nm", "meaning": "m",
                                       "sensitivity": "pii", **OK})
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


@pytest.mark.xfail(strict=True, reason="T61V-3：_ident 只對 sqlite／PG 折大小寫；mssql（預設不分大小寫）、沒寫 dialect 時，"
                                       "同一張表兩種大小寫寫法分成兩個 key，未標機密的那個 key 讓精確模式放行")
@pytest.mark.parametrize("dialect,url", [("mssql", "mssql+pyodbc://u:p@127.0.0.1:1/x"), ("", "sqlite:///x.db")])
def test_t61v_3_case_insensitive_dialect_two_spellings(tmp_path, monkeypatch, dialect, url):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    s = _two_spellings(tmp_path / "sem", dialect, url, "Insureds", "INSUREDS")
    rows, _ = Tools(s, "p", "2026-12-01").mask("SELECT nm FROM Insureds", "p.db", ["nm"], [["Wangzq"]])
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "0")
    base, _ = Tools(s, "p", "2026-12-01").mask("SELECT nm FROM Insureds", "p.db", ["nm"], [["Wangzq"]])
    assert base == [[MASK]]                             # 預設：名稱層級遮
    assert rows == [[MASK]], rows


@pytest.mark.xfail(strict=True, reason="T61V-3：PG 網址但 Source 沒寫 dialect 時 _unqualified_key 不查 search_path（T55V-1 復發），"
                                       "也不折大小寫；角色 search_path = erp, public 時讀到 erp.agents 明文")
def test_t61v_3_dialectless_pg_ignores_search_path(tmp_path, monkeypatch, pg_url):
    _admin("create schema erp", "create table erp.agents(agt_id text, nm text, region text)",
           "insert into erp.agents values ('E1','ERP_SECRETzq','N')", "grant usage on schema erp to t061v_r",
           "grant select on all tables in schema erp to t061v_r", db="t061v_main")
    _admin("alter role t061v_r in database t061v_main set search_path = erp, public")
    try:
        monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
        root = tmp_path / "sem"
        _pkg(root, "postgresql://t061v_r:r@localhost/t061v_main?application_name=t61v3", "", PG)   # 新的 engine（pool 不混用舊 session）
        s = Store(root)
        out = Tools(s, "p", "2026-12-01").query("SELECT nm FROM agents", source="db")
        assert "error" not in out and "ERP_SECRETzq" not in str(out), out
        monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "0")
        clear_search_path_cache()
        assert "ERP_SECRETzq" not in str(Tools(s, "p", "2026-12-01").query("SELECT nm FROM agents", source="db"))
    finally:
        _admin("alter role t061v_r in database t061v_main reset search_path")
        _admin("drop schema erp cascade", db="t061v_main")


# ===================================================================== T61V-4（低，開關開啟）：三段名（catalog）宣告的機密欄不加到同表

@pytest.mark.xfail(strict=True, reason="T61V-4：declared_tables 對自己 Source 的機密欄，表 key 解析不了（三段名）就略過；"
                                       "同一張表另一個兩段寫法的 Table 已宣告 → 精確模式放行")
def test_t61v_4_catalog_qualified_sensitive_table(tmp_path, monkeypatch, pg_url):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    s = _two_spellings(tmp_path / "sem", "postgresql", pg_url, PG["ins"], f"t061v_main.public.{PG['ins']}")
    out = Tools(s, "p", "2026-12-01").query(f"SELECT {PG['name']} FROM {PG['ins']}", source="db")
    assert "error" not in out, out
    assert not _leaks(out), out

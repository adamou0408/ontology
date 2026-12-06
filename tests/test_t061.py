"""T-061：精確遮罩維持預設關閉（D-120）＋修 T60V-1～5 的補充情境（主要重現在 test_t060_verify.py）。

PG 只用本檔自己的庫 t061_*，結束時清掉。
"""
import os

import pytest

from semantic_mcp import Store
from semantic_mcp import masking
from semantic_mcp.compute import Computer
from semantic_mcp.masking import (clear_search_path_cache, connection_peers, declared_tables, field_mask,
                                  precise_enabled, shared_connection_warnings)
from semantic_mcp.server import Tools
from test_store import write
from test_t046 import OK, PG_ADMIN, PG_NAMES, SQLITE_NAMES, _package, _sqlite

import os as _os  # T-079
_SFX = f"_{_os.getpid()}"   # T-079：PG 庫名／角色名加行程唯一後綴，多個 pytest 行程同時跑不互撞

N = SQLITE_NAMES
AGT = f"SELECT {N['name']} FROM {N['agt']}"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    monkeypatch.delenv("SEMANTIC_MASK_PRECISE", raising=False)
    clear_search_path_cache()
    yield
    clear_search_path_cache()


def _q(s, sql, source="db"):
    return Tools(s, "p", "2026-12-01").query(sql, source=source)


def _src(root, name, url, dialect="sqlite", url_env=None, **extra):
    write(root, f"p/sources/{name}.yaml", {"name": name, "type": "database", "dialect": dialect,
                                           "url_env": url_env or f"T061_{name.upper()}", "dev_url": url,
                                           **{"status": "approved", **extra}})


# ------------------------------------------------------------ D-120：預設關閉

@pytest.mark.parametrize("val,on", [(None, False), ("", False), ("0", False), ("off", False), ("x", False),
                                    ("1", True), ("true", True), ("YES", True), (" on ", True)])
def test_precise_default_off(monkeypatch, val, on):
    if val is not None:
        monkeypatch.setenv("SEMANTIC_MASK_PRECISE", val)
    assert precise_enabled() is on


def test_default_is_name_level(tmp_path, monkeypatch):
    """沒設開關：業務員.姓名 因 被保險人.姓名 標 pii 而遮（D-099）；開啟才明文。"""
    s = _package(tmp_path / "sem", _sqlite(tmp_path), "sqlite", N)
    assert "周俊翰" not in str(_q(s, AGT))
    assert field_mask(s, "p.agt_name")["basis"] == "same_column_name"
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    assert "周俊翰" in str(_q(s, AGT))


# ------------------------------------------------------------ T60V-3：草稿 Table 不算已宣告

def test_draft_table_with_draft_field_not_declared(tmp_path, monkeypatch):
    """草稿 Table 帶一個草稿機密欄：其他欄不能因此放行；已核可的同表 Table 收草稿機密欄（只多遮）。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    root = tmp_path / "sem"
    _package(root, _sqlite(tmp_path), "sqlite", N)
    (root / "p/tables/agents.yaml").unlink()
    for f in ("agt_id", "agt_name", "agt_region"):
        (root / f"p/fields/{f}.yaml").unlink()
    write(root, "p/tables/agents.yaml", {"name": "業務員", "source": "db", "physical": N["agt"], "grain": "一位",
                                         "keys": [N["aid"]], "status": "draft"})
    write(root, "p/fields/agt_region.yaml", {"name": "區域", "table": "agents", "column": N["region"],
                                             "meaning": "m", "sensitivity": "confidential", "status": "draft"})
    s = Store(root)
    assert ("", N["agt"]) not in declared_tables(s, "p.db")
    r = _q(s, f"SELECT {N['name']}, {N['aid']} FROM {N['agt']}")
    assert "周俊翰" not in str(r), r                                   # 名稱層級：姓名 遮


def test_draft_field_on_approved_table_still_masks(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    root = tmp_path / "sem"
    _package(root, _sqlite(tmp_path), "sqlite", N)
    write(root, "p/fields/agt_name.yaml", {"name": "業務員姓名", "table": "agents", "column": N["name"],
                                           "meaning": "m", "sensitivity": "pii", "status": "draft"})
    s = Store(root)
    assert declared_tables(s, "p.db")[("", N["agt"])] == {N["name"]: "p.agt_name"}
    assert "周俊翰" not in str(_q(s, AGT))


# ------------------------------------------------------------ T60V-2：合併只加機密欄、不借表宣告

def test_true_peer_does_not_lend_table_declaration(tmp_path, monkeypatch):
    """真的同庫：db2 沒宣告 業務員，db 宣告了（姓名不機密）→ 從 db2 讀 業務員.姓名 仍名稱層級遮。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    u = _sqlite(tmp_path)
    root = tmp_path / "sem"
    _package(root, u, "sqlite", N)
    _src(root, "db2", u)
    s = Store(root)
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}
    assert declared_tables(s, "p.db2") == {}
    assert "周俊翰" not in str(_q(s, AGT, "db2"))
    assert "周俊翰" in str(_q(s, AGT, "db"))                             # db 自己宣告過：照精確放行


def test_peer_sensitive_added_across_schema_spelling(tmp_path, monkeypatch):
    """同庫 peer 宣告 main.被保險人.姓名 pii；本 Source 宣告 被保險人（未寫 schema）→ 同表名的 key 都加上。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    u = _sqlite(tmp_path)
    root = tmp_path / "sem"
    _package(root, u, "sqlite", N)
    (root / "p/fields/ins_name.yaml").unlink()
    _src(root, "db2", u)
    write(root, "p/tables/ins2.yaml", {"name": "被保險人2", "source": "db2", "physical": "main." + N["ins"],
                                       "grain": "一位", "keys": [N["iid"]], **OK})
    write(root, "p/fields/ins2_name.yaml", {"name": "被保險人姓名2", "table": "ins2", "column": N["name"],
                                            "meaning": "m", "sensitivity": "pii", **OK})
    s = Store(root)
    assert declared_tables(s, "p.db")[("", N["ins"])] == {N["name"]: "p.ins2_name"}
    assert "王小明" not in str(_q(s, f"SELECT {N['name']} FROM {N['ins']}"))


def test_production_ignores_dev_url(tmp_path, monkeypatch):
    """正式環境：dev_url 一樣（複製範本）但連線環境變數不同、沒設 → 不合併；開發環境照舊合併。"""
    u = _sqlite(tmp_path)
    root = tmp_path / "sem"
    _package(root, u, "sqlite", N)
    _src(root, "db2", u)
    s = Store(root)
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    assert connection_peers(s, "p.db2") == {"p.db2"}
    monkeypatch.setenv("T046_URL", u)
    monkeypatch.setenv("T061_DB2", u)
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}


def test_draft_source_does_not_bridge(tmp_path):
    """db（d1）、db3（d2）不同庫；草稿 db2 的 url_env 同 db、dev_url 指 d2：db 與 db3 不能因此合併。
    草稿 db2 自己查詢時仍收兩邊的宣告（只多遮）。"""
    (tmp_path / "d1").mkdir()
    (tmp_path / "d2").mkdir()
    u1, u2 = _sqlite(tmp_path / "d1"), _sqlite(tmp_path / "d2")
    root = tmp_path / "sem"
    _package(root, u1, "sqlite", N)
    _src(root, "db3", u2)
    _src(root, "db2", u2, url_env="T046_URL", status="draft")
    s = Store(root)
    assert connection_peers(s, "p.db") == {"p.db"}
    assert connection_peers(s, "p.db3") == {"p.db3"}
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2", "p.db3"}
    assert shared_connection_warnings(s) == []


# ------------------------------------------------------------ T60V-4：同一個檔案的其他寫法

@pytest.mark.parametrize("how", ["fragment", "query", "hardlink_relative"])
def test_sqlite_same_file_variants(tmp_path, how):
    u = _sqlite(tmp_path)
    path = u[len("sqlite:///"):]
    if how == "fragment":
        u2 = f"sqlite:///{path}#x"
    elif how == "query":
        u2 = f"sqlite:///{path}?cache=shared"
    else:
        os.link(path, tmp_path / "h.db")
        u2 = "sqlite:///h.db"                      # 相對 dev_url：以語意檔根目錄的上一層（tmp_path）為準
    root = tmp_path / "sem"
    _package(root, u, "sqlite", N)
    _src(root, "db2", u2)
    s = Store(root)
    assert connection_peers(s, "p.db2") == {"p.db", "p.db2"}, how


def test_sqlite_other_file_not_merged(tmp_path):
    (tmp_path / "o").mkdir()
    u, u2 = _sqlite(tmp_path), _sqlite(tmp_path / "o")
    root = tmp_path / "sem"
    _package(root, u, "sqlite", N)
    _src(root, "db2", u2)
    assert connection_peers(Store(root), "p.db2") == {"p.db2"}


# ------------------------------------------------------------ PG：連上比對實際的庫；連不上當成可能相同

def _psycopg():
    return pytest.importorskip("psycopg")


_DBS: list[str] = []


def _pg(name):
    psycopg = _psycopg()
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            con.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
            con.execute(f"CREATE DATABASE {name}")
    except psycopg.OperationalError as e:
        pytest.skip(f"PostgreSQL 連不上：{e}")
    _DBS.append(name)
    url = f"postgresql://dev:dev@localhost/{name}"
    n = PG_NAMES
    with psycopg.connect(url, autocommit=True) as con:
        con.execute(f"create table {n['agt']}({n['aid']} text, {n['name']} text, {n['region']} text)")
        con.execute(f"insert into {n['agt']} values ('A1','Chou','N')")
        con.execute(f"create table {n['ins']}({n['iid']} text, {n['name']} text)")
        con.execute(f"insert into {n['ins']} values ('I1','Wang')")
        con.execute(f"create table {n['pol']}({n['pid']} text, {n['aid']} text, {n['amt']} numeric)")
    return url


@pytest.fixture(scope="module", autouse=True)
def _cleanup_pg():
    yield
    try:
        import psycopg
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            for d in _DBS:
                con.execute(f"DROP DATABASE IF EXISTS {d} WITH (FORCE)")
    except Exception:  # noqa: BLE001
        pass


def test_pg_service_urls_to_different_dbs_not_merged(tmp_path, monkeypatch):
    """T60V-2 (b)：兩個 ?service= 連線字串（正規化後一樣）連到不同庫 → 依實際的庫，不合併。"""
    _pg(f"t061_a{_SFX}")
    _pg(f"t061_b{_SFX}")
    conf = tmp_path / "pg_service.conf"
    conf.write_text("".join(f"[{d}]\nhost=localhost\nport=5432\ndbname={d}\nuser=dev\npassword=dev\n"
                            for d in (f"t061_a{_SFX}", f"t061_b{_SFX}")))
    monkeypatch.setenv("PGSERVICEFILE", str(conf))
    root = tmp_path / "sem"
    _package(root, f"postgresql+psycopg://?service=t061_a{_SFX}", "postgresql", PG_NAMES)
    _src(root, "db2", f"postgresql+psycopg://?service=t061_b{_SFX}", "postgresql")
    s = Store(root)
    assert masking.normalize_url(f"postgresql+psycopg://?service=t061_a{_SFX}") == \
        masking.normalize_url(f"postgresql+psycopg://?service=t061_b{_SFX}")
    assert connection_peers(s, "p.db2") == {"p.db2"}
    _src(root, "db3", f"postgresql://dev:dev@127.0.0.1:5432/t061_b{_SFX}", "postgresql")
    assert connection_peers(Store(root), "p.db2") == {"p.db2", "p.db3"}


def test_pg_unreachable_treated_as_possibly_same(tmp_path):
    """連不上（判斷不了是哪個庫）→ 當成可能和每個 PG Source 同庫（多遮），fly check 警告；不遞移。"""
    url = _pg(f"t061_c{_SFX}")
    root = tmp_path / "sem"
    _package(root, url, "postgresql", PG_NAMES)
    _src(root, "dbx", "postgresql://dev:dev@localhost:1/nowhere?connect_timeout=1", "postgresql")
    _src(root, "dbs", f"sqlite:///{tmp_path / 'none.db'}")
    s = Store(root)
    assert connection_peers(s, "p.dbx") == {"p.db", "p.dbx"}
    assert connection_peers(s, "p.db") == {"p.db", "p.dbx"}
    assert connection_peers(s, "p.dbs") == {"p.dbs"}
    assert any("p.dbx" in w and "判斷不了" in w for w in shared_connection_warnings(s))


# ------------------------------------------------------------ T60V-1：compute 維度也確認受控計算連線的 search_path

def test_field_mask_checks_compute_url(tmp_path, monkeypatch):
    """query 路徑不碰受控計算連線（D-065）；compute 把它傳進 field_mask。"""
    root = tmp_path / "sem"
    _package(root, "postgresql://q@localhost/x", "postgresql", PG_NAMES)
    write(root, "p/sources/db.yaml", {"name": "db", "type": "database", "dialect": "postgresql", "url_env": "T046_URL",
                                      "compute_url_env": "T061_CURL", "dev_url": "postgresql://q@localhost/x", **OK})
    paths = {"postgresql://q@localhost/x": ("public",), "postgresql://c@localhost/x": ("erp", "public")}
    monkeypatch.setattr(masking, "pg_search_schemas", lambda u: paths.get(u))
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    write(root, "p/tables/agents.yaml", {"name": "業務員", "source": "db", "physical": PG_NAMES["agt"],
                                         "grain": "一位", "keys": [PG_NAMES["aid"]], **OK})
    s = Store(root)
    assert declared_tables(s, "p.db").unqualified == ""
    assert field_mask(s, "p.agt_name") is None                                   # query 連線只有 public：精確放行
    curl = "postgresql://c@localhost/x"
    assert declared_tables(s, "p.db", [curl]).unqualified is None
    assert field_mask(s, "p.agt_name", [curl])["basis"] == "same_column_name"    # 計算角色 erp 在前：名稱層級遮


# ------------------------------------------------------------ T60V-5：受限身分最小分組跨同庫 Source

def test_sensitive_tables_merged_across_peers(tmp_path):
    u = _sqlite(tmp_path)
    root = tmp_path / "sem"
    _package(root, u, "sqlite", N)
    _src(root, "db2", u)
    s = Store(root)
    c = Computer(s, "p", today="2026-12-01", restricted=True)
    assert N["ins"] in c._sensitive_tables("p.db2")
    (tmp_path / "o").mkdir()
    _src(root, "db2", _sqlite(tmp_path / "o"))
    c = Computer(Store(root), "p", today="2026-12-01", restricted=True)
    assert c._sensitive_tables("p.db2") == set()

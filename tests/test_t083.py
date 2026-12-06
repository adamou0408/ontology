"""T-083：遮罩同庫判斷補強＋身分查詢逾時（T-070 驗收 T70V-1～4，D-157：寬規則寧可多遮；身分查詢一律有讀取逾時）。

- T70V-4：查身分有讀取逾時（MySQL read_timeout／write_timeout、PG statement_timeout），而且 _live_id 有總時限：
  任何 Source 查身分卡住都不拖住其他 Source 的查詢（逾時＝身分未知）。
- T70V-1：(a) 查到的身分補「後端-db:庫名」鍵；(b) 寬規則下連線字串看不出庫名 →「?後端」萬用（多遮）。
- T70V-2：開發環境只對 url_for 實際會用的連線查身分（url_env 有設就不碰 dev_url）。
- T70V-3：寬規則下 MySQL／MariaDB 以伺服器（@@hostname＋@@port）為同庫單位。

不需要資料庫的部分用假的 db_identity；真 PG 只連 postgres 庫查身分（不建庫）；MySQL 用不回應的 listener。
"""
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

from semantic_mcp import Store, masking, sources
from semantic_mcp.compute import MASK
from semantic_mcp.masking import _conn_ids, _url_ids, clear_search_path_cache, connection_peers, sensitive_names
from semantic_mcp.server import Tools
from test_store import write

OK = {"status": "approved"}
ENVS = ("T083_A", "T083_B")
_PYLIB = Path("/tmp/claude-0/s/631035345649/scratchpad/t064/pylib")
if _PYLIB.is_dir() and str(_PYLIB) not in sys.path:
    sys.path.append(str(_PYLIB))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.delenv("SEMANTIC_MASK_PRECISE", raising=False)
    for v in ENVS:
        monkeypatch.delenv(v, raising=False)
    clear_search_path_cache()
    yield
    clear_search_path_cache()


@pytest.fixture
def hung_port():
    """只收連線、從不回應的 port。"""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(16)
    srv.settimeout(0.05)
    held, stop = [], threading.Event()

    def acc():
        while not stop.is_set():
            try:
                held.append(srv.accept()[0])
            except OSError:
                continue
    th = threading.Thread(target=acc, daemon=True)
    th.start()
    yield srv.getsockname()[1]
    stop.set()
    th.join(2)
    for c in held:
        c.close()
    srv.close()


def _src(root, name, url_env="", dev_url="", dialect="", **extra):
    write(root, f"p/sources/{name}.yaml", {"name": name, "type": "database", "dialect": dialect, "url_env": url_env,
                                           "dev_url": dev_url, **OK, **extra})


def _table(root, tid, src, physical, col="nm", sens=None):
    write(root, f"p/tables/{tid}.yaml", {"name": tid, "source": src, "physical": physical, "grain": "一",
                                         "keys": ["id"], **OK})
    write(root, f"p/fields/{tid}_{col}.yaml", {"name": f"{tid}欄{col}", "table": tid, "column": col, "meaning": "m",
                                               **OK, **({"sensitivity": sens} if sens else {})})


def _sqlite(tmp_path, name="x.db") -> str:
    p = tmp_path / name
    con = sqlite3.connect(p)
    con.execute("create table ins(id text, nm text)")
    con.execute("insert into ins values ('1', 'Wang')")
    con.commit()
    con.close()
    return f"sqlite:///{p}"


def _pair(tmp_path, monkeypatch, a, b, backend, b_extra=None, b_where="dev"):
    """a：已核可、環境變數（查詢端，沒宣告機密）；b：宣告 ins.nm 是 pii。"""
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T083_A", dialect=backend)
    _table(root, "ta", "a", "ins")
    if b_where == "dev":
        _src(root, "b", "T083_B", b, backend, **(b_extra or {}))
    else:
        _src(root, "b", "T083_B", "", backend, **(b_extra or {}))
        monkeypatch.setenv("T083_B", b)
    _table(root, "tb", "b", "ins", sens="pii")
    monkeypatch.setenv("T083_A", a)
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


# ===================================================================== T70V-1 (a)：身分裡的庫名 → 後端-db 鍵

@pytest.mark.parametrize("url,ident,key", [
    ("postgresql+psycopg:///?service=x", "pgid:2026-01-01|5432|maindb", "postgresql-db:maindb"),
    ("mysql+pymysql://r:p@h/?database=sales", "myid:vm|3306|sales", "mysql-db:sales"),
    ("mssql+pyodbc://r:p@erp_dsn", "msid:sql1|erp", "mssql-db:erp"),
])
def test_identity_db_name_becomes_db_key(monkeypatch, url, ident, key):
    monkeypatch.setattr(masking, "db_identity", lambda u: ident)
    ids = _url_ids(url, None, live=True, wide=True)
    assert ident in ids and key in ids
    assert not any(x.startswith("?") for x in ids)                 # 身分查到了：不需要萬用
    assert key not in _url_ids(url, None, live=True, wide=False)   # 嚴格規則不加


def test_query_side_service_identity_merges_with_offline_dev_url(tmp_path, monkeypatch):
    """查詢端 service（字串沒有庫名）查到身分 → 和宣告端草稿 dev_url（同庫名）合併、遮。"""
    monkeypatch.setattr(masking, "db_identity",
                        lambda u: "pgid:t|5432|maindb" if "service" in u else None)
    s = _pair(tmp_path, monkeypatch, "postgresql+psycopg:///?service=x", "postgresql://x:y@devbox/maindb",
              "postgresql", {"status": "draft"})
    assert "p.b" in connection_peers(s, "p.a", wide=True)
    assert "nm" in sensitive_names(s, "p.a")


# ===================================================================== T70V-1 (b)：離線字串看不出庫名 → 萬用（寬規則）

@pytest.mark.parametrize("url,backend", [
    ("postgresql+psycopg:///?service=x", "postgresql"),
    ("mysql+pymysql://r:p@10.0.0.5/?database=sales", "mysql"),
    ("mssql+pyodbc://r:p@erp_dsn", "mssql"),
    ("mssql+pyodbc:///?odbc_connect=SERVER%3Dsql1%3BDATABASE%3Derp", "mssql"),
])
def test_offline_url_without_db_name_is_wildcard_in_wide(url, backend):
    assert "?" + backend in _url_ids(url, None, live=False, wide=True)
    assert not any(x.startswith("?") for x in _url_ids(url, None, live=False, wide=False))


def test_offline_url_with_db_name_not_wildcard():
    ids = _url_ids("postgresql://u@db.internal/main", None, live=False, wide=True)
    assert "postgresql-db:main" in ids and not any(x.startswith("?") for x in ids)


def test_declaring_side_service_merges_other_db_still_plain(tmp_path, monkeypatch):
    """宣告端草稿 dev_url 是 service（看不出庫名）→ 寬規則當成同後端任一庫：合併、遮；精確（嚴格）規則不受影響。"""
    monkeypatch.setattr(masking, "db_identity", lambda u: "pgid:t|5432|maindb")
    s = _pair(tmp_path, monkeypatch, "postgresql://u@db.internal/maindb", "postgresql+psycopg:///?service=x",
              "postgresql", {"status": "draft"})
    assert "p.b" in connection_peers(s, "p.a", wide=True)
    assert connection_peers(s, "p.a") == {"p.a"}
    assert "nm" in sensitive_names(s, "p.a")


# ===================================================================== T70V-3：MySQL 寬規則以伺服器為單位

def test_mysql_same_server_other_db_merges_in_wide_only(tmp_path, monkeypatch):
    ident = {"mysql+pymysql://r:p@127.0.0.1:3307/sales": "myid:vm|3307|sales",
             "mysql+pymysql://r:p@vm:3307/t064": "myid:vm|3307|t064"}
    monkeypatch.setattr(masking, "db_identity", lambda u: ident.get(u))
    s = _pair(tmp_path, monkeypatch, "mysql+pymysql://r:p@127.0.0.1:3307/sales", "mysql+pymysql://r:p@vm:3307/t064",
              "mysql", b_where="env")
    assert connection_peers(s, "p.a") == {"p.a"}                       # 嚴格規則：庫不同不合併
    assert connection_peers(s, "p.a", wide=True) == {"p.a", "p.b"}     # 寬規則：同一台伺服器 → 合併（多遮）
    assert "nm" in sensitive_names(s, "p.a")


def test_mysql_other_server_other_db_not_merged(tmp_path, monkeypatch):
    ident = {"mysql+pymysql://r:p@127.0.0.1:3307/sales": "myid:vm|3307|sales",
             "mysql+pymysql://r:p@vm:3308/t064": "myid:vm|3308|t064"}
    monkeypatch.setattr(masking, "db_identity", lambda u: ident.get(u))
    s = _pair(tmp_path, monkeypatch, "mysql+pymysql://r:p@127.0.0.1:3307/sales", "mysql+pymysql://r:p@vm:3308/t064",
              "mysql", b_where="env")
    assert connection_peers(s, "p.a", wide=True) == {"p.a"}


# ===================================================================== T70V-2：開發環境只查 url_for 會用的連線

def test_dev_mode_env_set_dev_url_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    calls: list[str] = []
    monkeypatch.setattr(masking, "db_identity", lambda u: calls.append(u))
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "b", "T083_B", "postgresql://x:y@devbox/main", "postgresql")
    monkeypatch.setenv("T083_B", "postgresql://x:y@prod/main")
    s = Store(root)
    ids = _conn_ids(s, "p.b", wide=True)
    assert calls == ["postgresql://x:y@prod/main"]
    assert "postgresql://devbox:5432/main" in ids                      # dev_url 仍離線比對（只會多合併）


def test_dev_mode_env_unset_dev_url_live(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    calls: list[str] = []
    monkeypatch.setattr(masking, "db_identity", lambda u: calls.append(u))
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "b", "T083_B", "postgresql://x:y@devbox/main", "postgresql")
    s = Store(root)
    _conn_ids(s, "p.b", wide=True)
    assert calls == ["postgresql://x:y@devbox/main"]


# ===================================================================== T70V-4：查身分有時限

def test_live_id_deadline_when_identity_hangs(monkeypatch):
    """db_identity 卡住（任何驅動）→ _live_id 在 connect＋read 逾時內回 None；同一個連線之後直接用快取，不再等。"""
    monkeypatch.setenv("SEMANTIC_CONNECT_TIMEOUT_S", "1")
    gate = threading.Event()
    monkeypatch.setattr(masking, "db_identity", lambda u: gate.wait(30) and None)
    try:
        t0 = time.monotonic()
        assert masking._live_id("mssql+pymssql://r:p@h/erp") is None
        assert time.monotonic() - t0 < 4
        t1 = time.monotonic()
        assert masking._live_id("mssql+pymssql://r:p@h/erp") is None
        assert time.monotonic() - t1 < 0.5
    finally:
        gate.set()


def test_hung_identity_does_not_block_other_source_query(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_CONNECT_TIMEOUT_S", "1")
    gate = threading.Event()
    monkeypatch.setattr(masking, "db_identity", lambda u: gate.wait(30) and None)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "db", "T083_A", dialect="sqlite")
    _table(root, "t", "db", "ins", sens="pii")
    monkeypatch.setenv("T083_A", _sqlite(tmp_path))
    _src(root, "m", "T083_B", "", "mysql")
    monkeypatch.setenv("T083_B", "mysql+pymysql://x:y@127.0.0.1:1/z")
    s = Store(root)
    try:
        t0 = time.monotonic()
        out = Tools(s, "p", "2026-12-01").query("SELECT nm FROM ins", source="db")
        assert out["rows"] == [[MASK]], out
        assert time.monotonic() - t0 < 6
    finally:
        gate.set()


@pytest.mark.parametrize("scheme", ["mysql+pymysql", "mariadb+pymysql"])
def test_mysql_identity_read_timeout(monkeypatch, hung_port, scheme):
    """收了連線卻不回應的 MySQL：db_identity 本身在 connect＋read 逾時內丟例外（不是永遠卡住）。"""
    pytest.importorskip("pymysql")
    monkeypatch.setenv("SEMANTIC_CONNECT_TIMEOUT_S", "1")
    box = {}

    def run():
        try:
            box["v"] = sources.db_identity(f"{scheme}://x:y@127.0.0.1:{hung_port}/z")
        except Exception as e:  # noqa: BLE001
            box["e"] = e
    th = threading.Thread(target=run, daemon=True)
    t0 = time.monotonic()
    th.start()
    th.join(8)
    assert not th.is_alive(), "db_identity 卡住"
    assert "e" in box and time.monotonic() - t0 < 4


def test_pg_identity_still_works():
    """PG 查身分加了語句時限後照常回身分（本機 PG 的 postgres 庫，只讀查詢；連不上就 skip）。"""
    pytest.importorskip("psycopg")
    url = "postgresql://dev:dev@localhost/postgres"
    try:
        ident = sources.db_identity(url)
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    assert ident and ident.startswith("pgid:") and ident.endswith("|postgres")

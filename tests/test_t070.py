"""T-070：遮罩的同庫判斷只對「伺服器本來就會連的連線」實際連線查身分（T63V-1）；dev_url（正式環境）與草稿 Source
一律離線比對；「連不上＝可能任何一個庫」只限正式連線（T63V-2）；MySQL／MariaDB、SQL Server 以伺服器身分判同庫（O-1）。"""
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

from semantic_mcp import Store, masking
from semantic_mcp.compute import MASK
from semantic_mcp.masking import (_backends, _conn_ids, clear_search_path_cache, connection_peers, sensitive_names,
                                  shared_connection_warnings)
from semantic_mcp.server import Tools
from test_store import write

OK = {"status": "approved"}
ENVS = ("T070_A", "T070_B", "T070_C")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")          # 預設正式環境；開發環境的例子明確 setenv("1")
    monkeypatch.delenv("SEMANTIC_MASK_PRECISE", raising=False)
    for v in ENVS:
        monkeypatch.delenv(v, raising=False)
    clear_search_path_cache()
    yield
    clear_search_path_cache()


@pytest.fixture
def listener():
    """只收連線、從不回應（像不回應的主機）：記錄被連幾次。"""
    hits: list[float] = []
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(16)
    stop = threading.Event()
    held = []

    def acc():
        srv.settimeout(0.1)
        while not stop.is_set():
            try:
                c, _ = srv.accept()
            except OSError:
                continue
            hits.append(time.monotonic())
            held.append(c)
    th = threading.Thread(target=acc, daemon=True)
    th.start()
    yield srv.getsockname()[1], hits
    stop.set()
    th.join(2)
    for c in held:
        c.close()
    srv.close()


def _src(root, name, url_env, dev_url="", dialect="", **extra):
    write(root, f"p/sources/{name}.yaml", {"name": name, "type": "database", "dialect": dialect, "url_env": url_env,
                                           "dev_url": dev_url, **OK, **extra})


def _table(root, tid, src, physical, sens=None):
    write(root, f"p/tables/{tid}.yaml", {"name": tid, "source": src, "physical": physical, "grain": "一",
                                         "keys": ["id"], **OK})
    write(root, f"p/fields/{tid}_nm.yaml", {"name": f"{tid}姓名", "table": tid, "column": "nm", "meaning": "m", **OK,
                                            **({"sensitivity": sens} if sens else {})})


def _store(root):
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


def _sqlite(tmp_path) -> str:
    p = tmp_path / "x.db"
    con = sqlite3.connect(p)
    con.execute("create table ins(id text, nm text)")
    con.execute("insert into ins values ('1', 'Wang')")
    con.commit()
    con.close()
    return f"sqlite:///{p}"


# ===================================================================== T63V-1：正式環境不連語意檔裡的連線設定

@pytest.mark.parametrize("case", ["draft_dev_url", "approved_dev_url", "deprecated_dev_url", "draft_env",
                                  "draft_dev_url_psycopg"])
def test_prod_never_connects_semantic_urls(tmp_path, monkeypatch, listener, case):
    """正式環境：db（環境變數、SQLite）查詢；evil 的 dev_url（或草稿 Source 的環境變數）指到不回應的主機 → 0 次連線、不拖慢。"""
    port, hits = listener
    u = _sqlite(tmp_path)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "db", "T070_A", dialect="sqlite")
    _table(root, "t", "db", "ins", "pii")
    target = f"postgresql://x:y@127.0.0.1:{port}/z?connect_timeout=5"
    if case == "draft_dev_url_psycopg":
        target = target.replace("postgresql://", "postgresql+psycopg://")
    extra = {"approved_dev_url": {}, "deprecated_dev_url": {"status": "deprecated", "replaced_by": "db"}}.get(
        case, {"status": "draft"})
    if case == "draft_env":
        _src(root, "evil", "T070_B", "", "postgresql", **extra)
        monkeypatch.setenv("T070_B", target)
    else:
        _src(root, "evil", "T070_B", target, "postgresql", **extra)
    s = _store(root)
    monkeypatch.setenv("T070_A", u)
    t0 = time.monotonic()
    out = Tools(s, "p", "2026-12-01").query("SELECT nm FROM ins", source="db")
    sensitive_names(s, "p.db")
    connection_peers(s, "p.db", wide=True)
    shared_connection_warnings(s)
    took = time.monotonic() - t0
    assert "error" not in out and out["rows"] == [[MASK]], out
    time.sleep(0.3)
    assert hits == [], f"{case}：正式環境連線 {len(hits)} 次"
    assert took < 3, took


def test_prod_identity_only_for_approved_env(tmp_path, monkeypatch):
    """實際查身分（db_identity）只對已核可 Source 的環境變數呼叫；dev_url、草稿 Source 的環境變數一律不呼叫。"""
    calls = []
    monkeypatch.setattr(masking, "db_identity", lambda u: calls.append(u) or None)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070_A", "postgresql://u@dev-a/a1", "postgresql")
    _src(root, "b", "T070_B", "mysql+pymysql://u@dev-b/b1", "mysql", status="draft")
    _src(root, "c", "T070_C", "mssql+pyodbc://u@dev-c/c1", "mssql")
    monkeypatch.setenv("T070_A", "postgresql://u@prod-a/a1")
    monkeypatch.setenv("T070_B", "mysql+pymysql://u@prod-b/b1")
    s = _store(root)
    for f in ("p.a", "p.b", "p.c"):
        connection_peers(s, f, wide=True)
        connection_peers(s, f)
    shared_connection_warnings(s)
    assert set(calls) == {"postgresql://u@prod-a/a1"}, calls


def test_dev_mode_draft_dev_url_not_connected(tmp_path, monkeypatch):
    """開發環境：已核可 Source 的 dev_url（url_for 本來就用它）照舊查身分；草稿 Source 的 dev_url 不查。"""
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    calls = []
    monkeypatch.setattr(masking, "db_identity", lambda u: calls.append(u) or None)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070_A", "postgresql://u@dev-a/a1", "postgresql")
    _src(root, "b", "T070_B", "postgresql://u@dev-b/b1", "postgresql", status="draft")
    s = _store(root)
    connection_peers(s, "p.a", wide=True)
    connection_peers(s, "p.b", wide=True)
    assert set(calls) == {"postgresql://u@dev-a/a1"}, calls


# ===================================================================== T63V-2：萬用「?postgresql」只限正式連線

def test_prod_unreachable_dev_url_not_wildcard(tmp_path, monkeypatch):
    """正式環境：c 的 dev_url 連不上（也不會去連）→ 不是「可能任何一個 PG 庫」；庫名不同就不合併。"""
    monkeypatch.setattr(masking, "db_identity", lambda u: "pgid:t|5432|" + u.rsplit("/", 1)[-1])
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070_A", "", "postgresql")
    _src(root, "c", "T070_C", "postgresql://u@localhost:1/other", "postgresql")
    monkeypatch.setenv("T070_A", "postgresql://u@db.internal/main")
    s = _store(root)
    assert not any(x.startswith("?") for x in _conn_ids(s, "p.c", wide=True))
    assert connection_peers(s, "p.a", wide=True) == {"p.a"}
    assert connection_peers(s, "p.c", wide=True) == {"p.c"}


def test_prod_dev_url_same_db_name_merges_offline(tmp_path, monkeypatch):
    """正式環境：c 只有 dev_url（範本主機、埠寫法不同）但庫名相同 → 離線也合併（寧可多遮）。"""
    monkeypatch.setattr(masking, "db_identity", lambda u: "pgid:t|5432|main")
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070_A", "", "postgresql")
    _table(root, "ta", "a", "ins")
    _src(root, "c", "T070_C", "postgresql://u@localhost:1/main", "postgresql", status="draft")
    _table(root, "tc", "c", "ins", "pii")
    monkeypatch.setenv("T070_A", "postgresql://u@db.internal/main")
    s = _store(root)
    assert connection_peers(s, "p.a", wide=True) == {"p.a", "p.c"}
    assert "nm" in sensitive_names(s, "p.a")


def test_prod_formal_unreachable_still_wildcard(tmp_path, monkeypatch):
    """正式連線（已核可、環境變數）的 PG 連不上 → 照舊當成可能任何一個 PG 庫（多遮），fly check 警告。"""
    monkeypatch.setattr(masking, "db_identity", lambda u: (_ for _ in ()).throw(OSError("down")) if ":1/" in u
                        else "pgid:t|5432|" + u.rsplit("/", 1)[-1])
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070_A", "", "postgresql")
    _src(root, "b", "T070_B", "", "postgresql")
    monkeypatch.setenv("T070_A", "postgresql://u@db.internal/main")
    monkeypatch.setenv("T070_B", "postgresql://u@localhost:1/zzz")
    s = _store(root)
    assert connection_peers(s, "p.a", wide=True) == {"p.a", "p.b"}
    assert connection_peers(s, "p.a") == {"p.a", "p.b"}
    assert any("p.b" in w and "判斷不了" in w for w in shared_connection_warnings(s))


# ===================================================================== O-1：MySQL／MariaDB、SQL Server 以伺服器身分判同庫

@pytest.mark.parametrize("backend,u1,u2,ident", [
    ("mysql", "mysql+pymysql://r:p@db.internal/sales", "mysql+pymysql://r:p@10.0.0.5:3306/sales", "myid:h|3306|sales"),
    ("mysql", "mariadb+pymysql://r:p@db.internal/sales", "mysql+pymysql://r:p@10.0.0.5/sales", "myid:h|3306|sales"),
    ("mssql", "mssql+pyodbc://r:p@sql1/erp?driver=x", "mssql+pyodbc://r:p@sql1.corp.local/erp?driver=x",
     "msid:sql1|erp")])
def test_same_server_other_hostname_merged(tmp_path, monkeypatch, backend, u1, u2, ident):
    monkeypatch.setattr(masking, "db_identity", lambda u: ident)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070_A", "", backend)
    _table(root, "ta", "a", "ins", "pii")
    _src(root, "b", "T070_B", "", backend)
    _table(root, "tb", "b", "ins")
    monkeypatch.setenv("T070_A", u1)
    monkeypatch.setenv("T070_B", u2)
    s = _store(root)
    assert connection_peers(s, "p.b") == {"p.a", "p.b"}
    assert connection_peers(s, "p.b", wide=True) == {"p.a", "p.b"}
    assert "nm" in sensitive_names(s, "p.b")
    assert _backends(s, "p.b", {ident}) == {backend}
    assert any("同一個實體資料庫" in w for w in shared_connection_warnings(s))


def test_mysql_identity_failure_falls_back_to_string_and_warns(tmp_path, monkeypatch):
    def boom(u):
        raise OSError("no route")
    monkeypatch.setattr(masking, "db_identity", boom)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070_A", "", "mysql")
    _src(root, "b", "T070_B", "", "mysql")
    _src(root, "c", "T070_C", "", "mysql")
    monkeypatch.setenv("T070_A", "mysql+pymysql://r:p@db.internal/sales")
    monkeypatch.setenv("T070_B", "mysql+pymysql://q:p@DB.internal:3306/sales")    # 字串正規化後相同
    monkeypatch.setenv("T070_C", "mysql+pymysql://r:p@db.internal/other")
    s = _store(root)
    assert connection_peers(s, "p.a") == {"p.a", "p.b"}                 # 不是萬用：c 不合併
    assert connection_peers(s, "p.c") == {"p.c"}
    w = shared_connection_warnings(s)
    assert any("p.c" in x and "查不到資料庫伺服器身分" in x for x in w), w


def test_mysql_other_db_same_server_not_merged(tmp_path, monkeypatch):
    monkeypatch.setattr(masking, "db_identity", lambda u: "myid:h|3306|" + u.rsplit("/", 1)[-1])
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070_A", "", "mysql")
    _src(root, "b", "T070_B", "", "mysql")
    monkeypatch.setenv("T070_A", "mysql+pymysql://r:p@db.internal/sales")
    monkeypatch.setenv("T070_B", "mysql+pymysql://r:p@10.0.0.5/t064")
    s = _store(root)
    assert connection_peers(s, "p.a") == {"p.a"}
    assert not any("查不到" in w for w in shared_connection_warnings(s))


# ------------------------------------------------------------ 真的 MySQL 8／MariaDB（沒有伺服器或 pymysql 就 skip）

_PYLIB = Path("/tmp/claude-0/s/631035345649/scratchpad/t064/pylib")
_SERVERS = {"mysql8": 3307, "mariadb": 3308}


def _mysql_up(port: int) -> bool:
    try:
        if _PYLIB.is_dir() and str(_PYLIB) not in sys.path:
            sys.path.append(str(_PYLIB))
        import pymysql
        pymysql.connect(host="127.0.0.1", port=port, user="t064ro", password="t064ro-pw", database="t064",
                        connect_timeout=2).close()
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.mark.parametrize("server", list(_SERVERS))
def test_real_mysql_identity(tmp_path, monkeypatch, server):
    port = _SERVERS[server]
    if not _mysql_up(port):
        pytest.skip(f"{server}（127.0.0.1:{port}）連不上或沒有 pymysql")
    try:
        vm = socket.gethostbyname("vm")
    except OSError:
        vm = None
    if vm != "127.0.0.1":
        pytest.skip("沒有指到 127.0.0.1 的第二個主機名")
    from semantic_mcp.sources import db_identity
    u1 = f"mysql+pymysql://t064ro:t064ro-pw@127.0.0.1:{port}/t064"
    u2 = f"mysql+pymysql://t064ro:t064ro-pw@vm:{port}/t064"
    u3 = f"mysql+pymysql://t064ro:t064ro-pw@vm:{port}/sales"
    assert masking.normalize_url(u1) != masking.normalize_url(u2)
    i1, i2, i3 = db_identity(u1), db_identity(u2), db_identity(u3)
    assert i1 and i1.startswith("myid:") and i1 == i2 and i1 != i3, (i1, i2, i3)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070_A", "", "mysql")
    _table(root, "ta", "a", "ins", "pii")
    _src(root, "b", "T070_B", "", "mysql")
    _table(root, "tb", "b", "ins")
    _src(root, "c", "T070_C", "", "mysql")
    monkeypatch.setenv("T070_A", u1)
    monkeypatch.setenv("T070_B", u2)
    monkeypatch.setenv("T070_C", u3)
    s = _store(root)
    assert connection_peers(s, "p.b") == {"p.a", "p.b"}
    assert connection_peers(s, "p.c") == {"p.c"}
    assert "nm" in sensitive_names(s, "p.b")

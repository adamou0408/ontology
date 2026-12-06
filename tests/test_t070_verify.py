"""T-070 獨立驗收：正式環境遮罩判斷不連語意檔裡的連線設定（T63V-1）、上線設定（SEMANTIC_MASK_PRECISE 未設）下
共用連線的各種寫法仍合併、MySQL／MariaDB 伺服器身分判同庫、開發環境偏離只限已核可 Source。

PG 只用本檔自己的庫 t070v_main_<字尾>／t070v_other_<字尾> 與角色 t070v_r_<字尾>，模組結束清掉；不碰 erp_mock、saas_mock。
MySQL 8（127.0.0.1:3307）／MariaDB 10.11（3308）用 T-064 既有的測試庫（唯讀帳號 t064ro），沒有就 skip；不啟停伺服器。
T70V-n 是驗收找到、還沒修的問題：寫成 xfail(strict)，修好後拿掉標記。
"""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from semantic_mcp import Store, masking, sources
from semantic_mcp.compute import MASK
from semantic_mcp.masking import (_conn_ids, clear_search_path_cache, connection_peers, declared_tables,
                                  sensitive_names, shared_connection_warnings)
from semantic_mcp.server import Tools
from test_store import write

ROOT = Path(__file__).resolve().parents[1]
OK = {"status": "approved"}
ENVS = ("T070V_A", "T070V_B", "T070V_C", "T070V_D")
PG_ADMIN = "postgresql://dev:dev@localhost/postgres"
_SUF = f"{os.getpid()}_{int(time.time()) % 100000}"     # T-079：PG 名稱帶唯一字尾，不和同時跑的 session 撞
DB, DB2, ROLE = f"t070v_main_{_SUF}", f"t070v_other_{_SUF}", f"t070v_r_{_SUF}"
R = f"{ROLE}:r"
_PYLIB = Path("/tmp/claude-0/s/631035345649/scratchpad/t064/pylib")
if _PYLIB.is_dir() and str(_PYLIB) not in sys.path:
    sys.path.append(str(_PYLIB))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")          # 正式環境；開發環境的例子明確 setenv("1")
    monkeypatch.delenv("SEMANTIC_MASK_PRECISE", raising=False)  # 上線設定
    monkeypatch.delenv("SEMANTIC_ALLOW_SUPERUSER", raising=False)
    for v in ENVS:
        monkeypatch.delenv(v, raising=False)
    clear_search_path_cache()
    yield
    clear_search_path_cache()


# ------------------------------------------------------------------ 記錄連線：多個 port 的 listener＋engine 建立

@pytest.fixture
def listeners():
    """4 個只收連線、從不回應的 port；hits[port] 記錄被連的次數。"""
    socks, hits, held = [], {}, []
    stop = threading.Event()
    for _ in range(4):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(64)
        s.settimeout(0.05)
        socks.append(s)
        hits[s.getsockname()[1]] = 0

    def acc():
        while not stop.is_set():
            for s in socks:
                try:
                    c, _ = s.accept()
                except OSError:
                    continue
                hits[s.getsockname()[1]] += 1
                held.append(c)
    th = threading.Thread(target=acc, daemon=True)
    th.start()
    yield [s.getsockname()[1] for s in socks], hits
    stop.set()
    th.join(2)
    for c in held:
        c.close()
    for s in socks:
        s.close()


@pytest.fixture
def engines(monkeypatch):
    """sources.engine 被呼叫的連線字串（db_identity、search_schemas、run 都經過它）。"""
    seen: list[str] = []
    orig = sources.engine

    def rec(url):
        seen.append(url)
        return orig(url)
    monkeypatch.setattr(sources, "engine", rec)
    return seen


def _bg(fn, timeout=10.0):
    """在背景執行緒跑 fn，等 timeout 秒；回 (是否跑完, 結果)。卡住的執行緒是 daemon，listener 關掉時會收到 EOF 結束。"""
    box = {}

    def run():
        box["v"] = fn()
    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(timeout)
    return not th.is_alive(), box.get("v")


def _src(root, name, url_env="", dev_url="", dialect="", **extra):
    d = {"name": name, "type": "database", "dialect": dialect, "url_env": url_env, "dev_url": dev_url, **OK}
    d.update(extra)
    write(root, f"p/sources/{name}.yaml", d)


def _table(root, tid, src, physical, col="nm", sens=None):
    write(root, f"p/tables/{tid}.yaml", {"name": tid, "source": src, "physical": physical, "grain": "一",
                                         "keys": ["id"], **OK})
    write(root, f"p/fields/{tid}_{col}.yaml", {"name": f"{tid}欄{col}", "table": tid, "column": col, "meaning": "m",
                                               **OK, **({"sensitivity": sens} if sens else {})})


def _store(root):
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


def _sqlite(tmp_path, name="x.db") -> str:
    p = tmp_path / name
    con = sqlite3.connect(p)
    con.execute("create table ins(id text, nm text)")
    con.execute("insert into ins values ('1', 'Wang')")
    con.commit()
    con.close()
    return f"sqlite:///{p}"


# ===================================================================== (1) 正式環境：語意檔內容的主機／埠／路徑不連線

def _forms(ports, tmp_path):
    p1, p2, p3, p4 = ports
    svc = tmp_path / "pg_service.conf"
    svc.write_text(f"[t070v_evil]\nhost=127.0.0.1\nport={p4}\ndbname=z\nuser=x\npassword=y\nconnect_timeout=5\n")
    trap = tmp_path / "trap.db"
    trap.write_bytes(b"")
    return {
        "pg": f"postgresql://x:y@127.0.0.1:{p1}/z?connect_timeout=5",
        "pg_psycopg": f"postgresql+psycopg://x:y@127.0.0.1:{p1}/z?connect_timeout=5",
        "pg_hostparam": f"postgresql://x:y@/z?host=127.0.0.1&port={p2}&connect_timeout=5",
        "pg_hostaddr": f"postgresql+psycopg://x:y@evil.invalid:{p2}/z?hostaddr=127.0.0.1&connect_timeout=5",
        "pg_multihost": f"postgresql+psycopg://x:y@/z?host=127.0.0.1:{p3}&host=127.0.0.1:{p4}&connect_timeout=5",
        "pg_service": "postgresql+psycopg:///?service=t070v_evil",
        "mysql": f"mysql+pymysql://x:y@127.0.0.1:{p1}/z?connect_timeout=5",
        "mariadb": f"mariadb+pymysql://x:y@127.0.0.1:{p2}/z?connect_timeout=5",
        "mysql_query_db": f"mysql+pymysql://x:y@127.0.0.1:{p3}/?database=z&connect_timeout=5",
        "mssql": f"mssql+pymssql://x:y@127.0.0.1:{p3}/z",
        "sqlite_path": f"sqlite:///{trap}",
    }, svc


_STATES = {
    "draft_dev": ({"status": "draft"}, "dev"),
    "deprecated_dev": ({"status": "deprecated", "replaced_by": "db"}, "dev"),
    "approved_env_unset": ({}, "dev"),            # 已核可但 url_env 沒設：正式環境只有 dev_url
    "approved_no_url_env": ({"url_env": ""}, "dev"),
    "draft_env_set": ({"status": "draft"}, "env"),
    "deprecated_env_set": ({"status": "deprecated", "replaced_by": "db"}, "env"),
    "draft_compute_env_set": ({"status": "draft", "compute_url_env": "T070V_D"}, "compute"),
}
_FORMS = ["pg", "pg_psycopg", "pg_hostparam", "pg_hostaddr", "pg_multihost", "pg_service", "mysql", "mariadb",
          "mysql_query_db", "mssql", "sqlite_path"]


def _evil_pkg(tmp_path, monkeypatch, target, state, with_db=True):
    extra, where = _STATES[state] if state in _STATES else ({}, state)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    if with_db:
        u = _sqlite(tmp_path)
        _src(root, "db", "T070V_A", dialect="sqlite")
        _table(root, "t", "db", "ins", sens="pii")
        monkeypatch.setenv("T070V_A", u)
    backend = target.split(":", 1)[0].split("+", 1)[0]
    extra = dict(extra)
    ue = extra.pop("url_env", "T070V_B")
    if where == "dev":
        _src(root, "evil", ue, target, backend, **extra)
    elif where == "env":
        _src(root, "evil", ue, "", backend, **extra)
        monkeypatch.setenv("T070V_B", target)
    else:  # compute
        _src(root, "evil", "T070V_B", "", backend, **extra)
        monkeypatch.setenv("T070V_D", target)
    _table(root, "te", "evil", "ins", sens="pii")
    return root


def _exercise(s, tmp_path):
    """遮罩判斷的所有入口：query、describe_source（profile）、sensitive_names、connection_peers 兩種、
    declared_tables、shared_connection_warnings；上線設定與精確模式各一次。"""
    for precise in ("0", "1"):
        os.environ["SEMANTIC_MASK_PRECISE"] = precise
        try:
            clear_search_path_cache()
            out = Tools(s, "p", "2026-12-01").query("SELECT nm FROM ins", source="db")
            assert "error" not in out and out["rows"] == [[MASK]], out
            Tools(s, "p", "2026-12-01").describe_source("db", "ins")
            sensitive_names(s, "p.db")
            sensitive_names(s, "p.evil")
            for f in ("p.db", "p.evil"):
                connection_peers(s, f, wide=True)
                connection_peers(s, f)
            declared_tables(s, "p.db")
            shared_connection_warnings(s)
        finally:
            os.environ.pop("SEMANTIC_MASK_PRECISE", None)


@pytest.mark.parametrize("form", _FORMS)
@pytest.mark.parametrize("state", list(_STATES))
def test_prod_semantic_urls_never_connected(tmp_path, monkeypatch, listeners, engines, state, form):
    ports, hits = listeners
    forms, svc = _forms(ports, tmp_path)
    monkeypatch.setenv("PGSERVICEFILE", str(svc))
    root = _evil_pkg(tmp_path, monkeypatch, forms[form], state)
    s = _store(root)
    t0 = time.monotonic()
    _exercise(s, tmp_path)
    took = time.monotonic() - t0
    time.sleep(0.2)
    assert sum(hits.values()) == 0, f"{state}/{form}：listener 收到 {hits}"
    bad = [u for u in engines if any(str(p) in u for p in ports) or "service=" in u or "trap.db" in u]
    assert bad == [], bad
    assert took < 5, took


def _driver_ok(form):
    mod = {"mysql": "pymysql", "mariadb": "pymysql", "mysql_query_db": "pymysql", "mssql": "pymssql"}.get(form, "psycopg")
    try:
        __import__(mod)
        return True
    except ImportError:
        return False


@pytest.mark.parametrize("form", [f for f in _FORMS if f != "sqlite_path"])
def test_control_approved_env_does_connect(tmp_path, monkeypatch, listeners, engines, form):
    """對照組：已核可＋正式環境變數指到 listener → 會查身分（證明上面的 0 次不是量測失效）。"""
    ports, hits = listeners
    forms, svc = _forms(ports, tmp_path)
    monkeypatch.setenv("PGSERVICEFILE", str(svc))
    monkeypatch.setenv("SEMANTIC_CONNECT_TIMEOUT_S", "1")
    root = _evil_pkg(tmp_path, monkeypatch, forms[form], "env")
    s = _store(root)
    _bg(lambda: connection_peers(s, "p.db", wide=True), 4)        # MySQL 不回應時會卡住（T70V-4），這裡只看有沒有連
    time.sleep(0.3)
    assert any(forms[form] == u for u in engines), engines        # 走到 db_identity → engine
    if _driver_ok(form) and form != "mssql":
        assert sum(hits.values()) >= 1, hits


def test_prod_fly_check_cli_never_connects(tmp_path, listeners):
    """`semantic_mcp check`（fly check 的語意檢查）在正式環境：草稿／停用／未設環境變數的 Source 都不連。"""
    ports, hits = listeners
    forms, svc = _forms(ports, tmp_path)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    u = _sqlite(tmp_path)
    _src(root, "db", "T070V_A", dialect="sqlite")
    _table(root, "t", "db", "ins", sens="pii")
    for i, (form, state) in enumerate([("pg", "draft"), ("pg_hostparam", "deprecated"), ("mysql", "approved"),
                                       ("pg_service", "draft"), ("pg_multihost", "approved")]):
        extra = {"draft": {"status": "draft"}, "deprecated": {"status": "deprecated", "replaced_by": "db"}}.get(state, {})
        _src(root, f"e{i}", f"T070V_E{i}", forms[form], form.split("_")[0].replace("pg", "postgresql"), **extra)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SEMANTIC_", "T070V"))}
    env.update({"T070V_A": u, "PGSERVICEFILE": str(svc), "SEMANTIC_ALLOW_DEV_URL": "0",
                "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(_PYLIB)])})
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, "-m", "semantic_mcp", "check", "--semantics", str(root)], env=env,
                       capture_output=True, text=True, timeout=120)
    took = time.monotonic() - t0
    time.sleep(0.2)
    assert sum(hits.values()) == 0, (hits, r.stdout[-2000:], r.stderr[-2000:])
    assert took < 30, took


@pytest.mark.xfail(strict=True, reason="T70V-4：已核可 MySQL Source 的伺服器收連線但不回應（停住、半掛）時，db_identity 的 "
                                       "pymysql 握手沒有讀取逾時 → 永遠卡住；sensitive_names 對所有 Source 算身分，"
                                       "其他 Source（這裡是 SQLite）的查詢也一起卡住")
@pytest.mark.parametrize("scheme", ["mysql+pymysql", "mariadb+pymysql"])
def test_t70v_4_hung_mysql_peer_does_not_block_other_sources(tmp_path, monkeypatch, listeners, scheme):
    pytest.importorskip("pymysql")
    ports, hits = listeners
    root = _evil_pkg(tmp_path, monkeypatch, f"{scheme}://x:y@127.0.0.1:{ports[0]}/z", "env")
    s = _store(root)
    t0 = time.monotonic()
    done, out = _bg(lambda: Tools(s, "p", "2026-12-01").query("SELECT nm FROM ins", source="db"), 12)
    assert done, f"其他 Source 的查詢卡住 {time.monotonic() - t0:.0f} 秒以上（listener {hits}）"
    assert out["rows"] == [[MASK]]


# ===================================================================== (4) 開發環境偏離只限已核可 Source

@pytest.mark.parametrize("state", ["draft_dev", "deprecated_dev", "draft_env_set", "deprecated_env_set"])
@pytest.mark.parametrize("form", ["pg", "pg_hostparam", "pg_service", "mysql"])
def test_dev_mode_unapproved_never_connected(tmp_path, monkeypatch, listeners, engines, state, form):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    ports, hits = listeners
    forms, svc = _forms(ports, tmp_path)
    monkeypatch.setenv("PGSERVICEFILE", str(svc))
    root = _evil_pkg(tmp_path, monkeypatch, forms[form], state)
    s = _store(root)
    for f in ("p.db", "p.evil"):
        connection_peers(s, f, wide=True)
        connection_peers(s, f)
    sensitive_names(s, "p.db")
    shared_connection_warnings(s)
    time.sleep(0.2)
    assert sum(hits.values()) == 0, f"{state}/{form}：{hits}"


@pytest.mark.parametrize("form", ["pg", "mysql"])
def test_dev_mode_approved_dev_url_is_the_used_connection(tmp_path, monkeypatch, listeners, engines, form):
    """偏離本身：開發環境、已核可、url_env 沒設 → url_for 用的就是 dev_url，會查身分（預期行為）。"""
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_CONNECT_TIMEOUT_S", "1")
    ports, hits = listeners
    forms, _ = _forms(ports, tmp_path)
    root = _evil_pkg(tmp_path, monkeypatch, forms[form], "approved_env_unset")
    s = _store(root)
    _bg(lambda: connection_peers(s, "p.db", wide=True), 4)
    assert forms[form] in engines


@pytest.mark.xfail(strict=True, reason="T70V-2：開發環境已核可 Source 設了 url_env 時，url_for 不用 dev_url，"
                                       "_conn_ids 仍對 dev_url 實際查身分")
@pytest.mark.parametrize("form", ["pg", "mysql"])
def test_t70v_2_dev_mode_env_set_dev_url_not_connected(tmp_path, monkeypatch, listeners, engines, form):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_CONNECT_TIMEOUT_S", "1")
    ports, hits = listeners
    forms, _ = _forms(ports, tmp_path)
    root = _evil_pkg(tmp_path, monkeypatch, forms[form], "approved_env_unset")
    monkeypatch.setenv("T070V_B", _sqlite(tmp_path, "evil_real.db"))     # 已核可、環境變數有設：url_for 不看 dev_url
    s = _store(root)
    assert sources.url_for(s.objects["p.evil"], s.root.parent) != forms[form]
    _bg(lambda: connection_peers(s, "p.db", wide=True), 4)
    time.sleep(0.2)
    assert forms[form] not in engines and sum(hits.values()) == 0, (engines, hits)


# ===================================================================== (2) 上線設定：共用連線的各種寫法仍合併（PG 實庫）

_DBS: list[str] = []
_ROLES: list[str] = []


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
def pg():
    _DBS.extend([DB, DB2])
    _ROLES.append(ROLE)
    _admin(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)", f"DROP DATABASE IF EXISTS {DB2} WITH (FORCE)",
           f"CREATE DATABASE {DB}", f"CREATE DATABASE {DB2}",
           f"DROP ROLE IF EXISTS {ROLE}", f"CREATE ROLE {ROLE} LOGIN PASSWORD 'r'")
    for d in (DB, DB2):
        _admin("create table ins(id text, nm text)", "insert into ins values ('1', 'WangT070V')",
               f"grant select on all tables in schema public to {ROLE}", db=d)
    return f"postgresql://{R}@localhost/{DB}"


def _pg_forms(tmp_path, db=DB):
    svc = tmp_path / "pg_service_ok.conf"
    svc.write_text(f"[t070v_ok]\nhost=localhost\nport=5432\ndbname={db}\nuser={ROLE}\npassword=r\n")
    return {
        "plain": f"postgresql://{R}@localhost/{db}",
        "ipv4_port": f"postgresql://{R}@127.0.0.1:5432/{db}",
        "psycopg": f"postgresql+psycopg://{R}@localhost/{db}",
        "upper_host": f"postgresql://{R}@LOCALHOST/{db}",
        "hostparam": f"postgresql://{R}@/{db}?host=localhost&port=5432",
        "hostaddr": f"postgresql+psycopg://{R}@db.example.invalid/{db}?hostaddr=127.0.0.1",
        "socket": f"postgresql+psycopg://{R}@/{db}?host=/var/run/postgresql",
        "multihost": f"postgresql+psycopg://{R}@/{db}?host=localhost:5432&host=127.0.0.1:5432",
        "dbname_param": f"postgresql+psycopg://{R}@localhost/?dbname={db}",
        "other_role": f"postgresql://dev:dev@localhost/{db}",
        "service": "postgresql+psycopg:///?service=t070v_ok",
    }, svc


def _pair(tmp_path, monkeypatch, a_url, b_url, b_state, b_dialect="postgresql"):
    """a：已核可、正式環境變數（查詢端，表沒宣告機密）；b：宣告 ins.nm 是 pii，連線照 b_state 給。"""
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070V_A", dialect="postgresql")
    _table(root, "ta", "a", "ins")
    extra, where = _STATES[b_state]
    if "replaced_by" in extra:
        extra = {**extra, "replaced_by": "a"}
    if where == "dev":
        _src(root, "b", "T070V_B", b_url, b_dialect, **extra)
    else:
        _src(root, "b", "T070V_B", "", b_dialect, **extra)
        monkeypatch.setenv("T070V_B", b_url)
    _table(root, "tb", "b", "ins", sens="pii")
    monkeypatch.setenv("T070V_A", a_url)
    return _store(root)


_PG_FORM_NAMES = ["plain", "ipv4_port", "psycopg", "upper_host", "hostparam", "hostaddr", "socket", "multihost",
                  "dbname_param", "other_role", "service"]
_B_STATES = ["draft_dev", "approved_env_unset", "deprecated_dev", "draft_env_set"]
_MISS_B = {"service"}     # T70V-1：離線那一方的連線字串看不出庫名


@pytest.mark.parametrize("b_state", _B_STATES)
@pytest.mark.parametrize("b_form", [f for f in _PG_FORM_NAMES if f not in _MISS_B])
def test_wide_pg_same_db_forms_merge(tmp_path, monkeypatch, pg, b_state, b_form):
    forms, svc = _pg_forms(tmp_path)
    monkeypatch.setenv("PGSERVICEFILE", str(svc))
    s = _pair(tmp_path, monkeypatch, pg, forms[b_form], b_state)
    assert "p.b" in connection_peers(s, "p.a", wide=True)
    out = Tools(s, "p", "2026-12-01").query("SELECT nm FROM ins", source="a")
    assert "error" not in out and out["rows"] == [[MASK]], out


@pytest.mark.parametrize("a_form", [f for f in _PG_FORM_NAMES if f not in {"service", "other_role", "socket"}])
def test_wide_pg_query_side_forms_merge(tmp_path, monkeypatch, pg, a_form):
    """查詢端（已核可、環境變數）的各種寫法 × 宣告端草稿 dev_url 寫法 plain：合併。"""
    forms, svc = _pg_forms(tmp_path)
    monkeypatch.setenv("PGSERVICEFILE", str(svc))
    s = _pair(tmp_path, monkeypatch, forms[a_form], forms["plain"].replace(R, "x:y"), "draft_dev")
    assert "p.b" in connection_peers(s, "p.a", wide=True)
    out = Tools(s, "p", "2026-12-01").query("SELECT nm FROM ins", source="a")
    assert out["rows"] == [[MASK]], out


@pytest.mark.xfail(strict=True, reason="T70V-1：查詢端正式連線用 service（或 ?database= 等字串看不出庫名的寫法），"
                                       "宣告端只有離線的 dev_url／草稿：查到的身分沒有轉成「後端-db:庫名」鍵 → 漏判、明文")
@pytest.mark.parametrize("b_state", ["draft_dev", "approved_env_unset"])
def test_t70v_1_query_side_service_merges(tmp_path, monkeypatch, pg, b_state):
    forms, svc = _pg_forms(tmp_path)
    monkeypatch.setenv("PGSERVICEFILE", str(svc))
    s = _pair(tmp_path, monkeypatch, forms["service"], forms["plain"].replace(R, "x:y"), b_state)
    out = Tools(s, "p", "2026-12-01").query("SELECT nm FROM ins", source="a")
    assert out["rows"] == [[MASK]], out


@pytest.mark.xfail(strict=True, reason="T70V-1：宣告端離線連線字串看不出庫名（service）→ 沒有任何可比對的鍵，"
                                       "建議當成同後端萬用（多遮）")
@pytest.mark.parametrize("b_state", ["draft_dev", "approved_env_unset", "draft_env_set"])
def test_t70v_1_declaring_side_service_merges(tmp_path, monkeypatch, pg, b_state):
    forms, svc = _pg_forms(tmp_path)
    monkeypatch.setenv("PGSERVICEFILE", str(svc))
    s = _pair(tmp_path, monkeypatch, pg, forms["service"], b_state)
    out = Tools(s, "p", "2026-12-01").query("SELECT nm FROM ins", source="a")
    assert out["rows"] == [[MASK]], out


def test_wide_pg_both_live_service_vs_plain_merge(tmp_path, monkeypatch, pg):
    """兩方都是已核可正式連線：service 與 plain 以 pg_identity 合併（O-1 前就有，確認沒退步）。"""
    forms, svc = _pg_forms(tmp_path)
    monkeypatch.setenv("PGSERVICEFILE", str(svc))
    s = _pair(tmp_path, monkeypatch, pg, forms["service"], "draft_env_set")
    s.objects["p.b"].status = "approved"
    assert "p.b" in connection_peers(s, "p.a", wide=True) and "p.b" in connection_peers(s, "p.a")


def test_wide_pg_other_db_not_merged(tmp_path, monkeypatch, pg):
    """對照：宣告端連另一個庫（t070v_other）→ 不合併、明文（只有同名庫才合併）。"""
    forms, svc = _pg_forms(tmp_path, DB2)
    s = _pair(tmp_path, monkeypatch, pg, forms["plain"], "draft_dev")
    assert connection_peers(s, "p.a", wide=True) == {"p.a"}
    out = Tools(s, "p", "2026-12-01").query("SELECT nm FROM ins", source="a")
    assert out["rows"] == [["WangT070V"]], out


def test_prod_live_query_not_slowed(tmp_path, monkeypatch, pg, listeners):
    """正式環境：已核可 PG 查詢，旁邊 3 個草稿 Source 的 dev_url 指到不回應的 port → 不拖慢、0 次連線。"""
    ports, hits = listeners
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070V_A", dialect="postgresql")
    _table(root, "ta", "a", "ins", sens="pii")
    for i, p in enumerate(ports[:3]):
        _src(root, f"e{i}", f"T070V_E{i}", f"postgresql://x:y@127.0.0.1:{p}/{DB}", "postgresql", status="draft")
    monkeypatch.setenv("T070V_A", pg)
    s = _store(root)
    t0 = time.monotonic()
    for _ in range(3):
        clear_search_path_cache()
        out = Tools(s, "p", "2026-12-01").query("SELECT nm FROM ins", source="a")
        assert out["rows"] == [[MASK]], out
    assert time.monotonic() - t0 < 5
    time.sleep(0.2)
    assert sum(hits.values()) == 0, hits


# ------------------------------------------------------------------ 「後端-db:庫名」鍵：離線比對（不需要伺服器）

@pytest.mark.parametrize("a,b", [
    ("mysql+pymysql://r:p@db.internal/sales", "mysql+pymysql://r:p@10.0.0.5/?database=sales"),
    ("mssql+pyodbc://r:p@sql1/erp?driver=x", "mssql+pyodbc://r:p@erp_dsn"),
    ("mssql+pyodbc://r:p@sql1/erp?driver=x", "mssql+pyodbc:///?odbc_connect=SERVER%3Dsql1%3BDATABASE%3Derp"),
])
@pytest.mark.xfail(strict=True, reason="T70V-1：離線那一方的庫名寫在 query／DSN 裡，normalize_url 取不到 → 沒有 -db 鍵、"
                                       "也不萬用 → 漏判")
def test_t70v_1_offline_db_name_not_in_path(tmp_path, monkeypatch, a, b):
    monkeypatch.setattr(masking, "db_identity", lambda u: None)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    backend = a.split("+", 1)[0]
    _src(root, "a", "T070V_A", dialect=backend)
    _table(root, "ta", "a", "ins")
    _src(root, "b", "T070V_B", b, backend, status="draft")
    _table(root, "tb", "b", "ins", sens="pii")
    monkeypatch.setenv("T070V_A", a)
    s = _store(root)
    assert "nm" in sensitive_names(s, "p.a")


@pytest.mark.parametrize("a,b", [
    ("postgresql://u@db.internal/main", "postgresql://u@localhost:1/main"),
    ("postgresql://u@db.internal/main", "postgresql+psycopg://u@/main?host=other&port=9"),
    ("postgresql://u@db.internal/main", "postgresql://main@devbox"),                       # 庫名預設＝使用者名稱
    ("mysql+pymysql://r:p@db.internal/sales", "mariadb+pymysql://r:p@devbox:3399/sales"),
    ("mssql+pyodbc://r:p@sql1/erp?driver=x", "mssql+pymssql://r:p@sql1.corp.local/erp"),
])
def test_wide_offline_same_db_name_merges(tmp_path, monkeypatch, a, b):
    monkeypatch.setattr(masking, "db_identity", lambda u: None)
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    backend = a.split("+", 1)[0].split(":")[0]
    _src(root, "a", "T070V_A", dialect=backend)
    _table(root, "ta", "a", "ins")
    _src(root, "b", "T070V_B", b, backend, status="draft")
    _table(root, "tb", "b", "ins", sens="pii")
    monkeypatch.setenv("T070V_A", a)
    s = _store(root)
    assert "nm" in sensitive_names(s, "p.a")


def test_db_key_does_not_remove_identity_keys(tmp_path, monkeypatch):
    """-db 鍵只是多加：查到身分的連線仍保留身分鍵；萬用「?postgresql」仍在（多遮方向不變）。"""
    monkeypatch.setattr(masking, "db_identity", lambda u: (_ for _ in ()).throw(OSError("x")))
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070V_A", dialect="postgresql")
    monkeypatch.setenv("T070V_A", "postgresql://u@db.internal/main")
    s = _store(root)
    ids = _conn_ids(s, "p.a", wide=True)
    assert "?postgresql" in ids and "postgresql-db:main" in ids and "env:T070V_A" in ids


# ===================================================================== (3) MySQL 8／MariaDB 真伺服器

_SERVERS = {"mysql8": 3307, "mariadb": 3308}
MY = "t064ro:t064ro-pw"


def _mysql_up(port):
    try:
        import pymysql
        pymysql.connect(host="127.0.0.1", port=port, user="t064ro", password="t064ro-pw", database="t064",
                        connect_timeout=2).close()
        return True
    except Exception:  # noqa: BLE001
        return False


def _need(server):
    port = _SERVERS[server]
    if not _mysql_up(port):
        pytest.skip(f"{server}（127.0.0.1:{port}）連不上或沒有 pymysql")
    try:
        if socket.gethostbyname("vm") != "127.0.0.1":
            raise OSError
    except OSError:
        pytest.skip("沒有指到 127.0.0.1 的主機名 vm")
    return port


def _my_pair(tmp_path, monkeypatch, a_url, b_url, b_state="approved_env", col="region"):
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "T070V_A", dialect="mysql")
    _table(root, "ta", "a", "customers", col=col)
    if b_state == "approved_env":
        _src(root, "b", "T070V_B", "", "mysql")
        monkeypatch.setenv("T070V_B", b_url)
    else:
        extra, where = _STATES[b_state]
        if "replaced_by" in extra:
            extra = {**extra, "replaced_by": "a"}
        if where == "dev":
            _src(root, "b", "T070V_B", b_url, "mysql", **extra)
        else:
            _src(root, "b", "T070V_B", "", "mysql", **extra)
            monkeypatch.setenv("T070V_B", b_url)
    _table(root, "tb", "b", "customers", col=col, sens="pii")
    monkeypatch.setenv("T070V_A", a_url)
    return _store(root)


@pytest.mark.parametrize("server", list(_SERVERS))
@pytest.mark.parametrize("variant", ["vm", "localhost", "mariadb_scheme", "charset", "explicit_default_port_alias",
                                     "query_database"])
def test_mysql_same_db_other_spelling_merged(tmp_path, monkeypatch, server, variant):
    port = _need(server)
    if variant == "mariadb_scheme" and server != "mariadb":
        pytest.skip("mariadb+ 方言只接受 MariaDB 伺服器（對 MySQL 8 連線本身就失敗，退字串比對＋警告）")
    a = f"mysql+pymysql://{MY}@127.0.0.1:{port}/t064"
    b = {"vm": f"mysql+pymysql://{MY}@vm:{port}/t064",
         "localhost": f"mysql+pymysql://{MY}@localhost:{port}/t064",
         "mariadb_scheme": f"mariadb+pymysql://{MY}@vm:{port}/t064",
         "charset": f"mysql+pymysql://{MY}@vm:{port}/t064?charset=utf8mb4",
         "explicit_default_port_alias": f"mysql+pymysql://{MY}@VM:{port}/t064",
         "query_database": f"mysql+pymysql://{MY}@vm:{port}/?database=t064"}[variant]
    s = _my_pair(tmp_path, monkeypatch, a, b)
    assert connection_peers(s, "p.a") == {"p.a", "p.b"}, (_conn_ids(s, "p.a"), _conn_ids(s, "p.b"))
    assert connection_peers(s, "p.a", wide=True) == {"p.a", "p.b"}
    out = Tools(s, "p", "2026-12-01").query("SELECT region FROM customers ORDER BY id", source="a")
    assert "error" not in out and out["rows"][0] == [MASK], out
    assert not any("查不到資料庫伺服器身分" in w for w in shared_connection_warnings(s))


def test_mysql8_vs_mariadb_same_hostname_not_merged(tmp_path, monkeypatch):
    """兩台伺服器 @@hostname 都是 vm、庫名都是 t064，只差埠 → 不合併（埠在身分裡）。"""
    _need("mysql8")
    _need("mariadb")
    s = _my_pair(tmp_path, monkeypatch, f"mysql+pymysql://{MY}@127.0.0.1:3307/t064",
                 f"mysql+pymysql://{MY}@vm:3308/t064")
    assert connection_peers(s, "p.a") == {"p.a"}
    assert connection_peers(s, "p.a", wide=True) == {"p.a", "p.b"}    # 寬規則：同庫名鍵 → 多遮（可接受）


@pytest.mark.parametrize("b_state", ["draft_dev", "approved_env_unset", "draft_env_set"])
def test_mysql_prod_offline_peer_same_db_name_merged(tmp_path, monkeypatch, b_state):
    """正式環境：宣告端是草稿／沒設環境變數（離線，不連）但同庫名 → 寬規則合併、遮。"""
    _need("mysql8")
    s = _my_pair(tmp_path, monkeypatch, f"mysql+pymysql://{MY}@127.0.0.1:3307/t064",
                 f"mysql+pymysql://x:y@vm:3307/t064", b_state)
    out = Tools(s, "p", "2026-12-01").query("SELECT region FROM customers ORDER BY id", source="a")
    assert out["rows"][0] == [MASK], out


def test_mysql_identity_wrong_password_falls_back_and_warns(tmp_path, monkeypatch):
    _need("mysql8")
    s = _my_pair(tmp_path, monkeypatch, f"mysql+pymysql://{MY}@127.0.0.1:3307/t064",
                 "mysql+pymysql://t064ro:wrong@vm:3307/t064?connect_timeout=2")
    assert connection_peers(s, "p.a") == {"p.a"}                     # 字串不同、身分查不到 → 嚴格規則不合併
    assert "p.b" in connection_peers(s, "p.a", wide=True)             # 寬規則：同庫名鍵 → 合併
    assert any("p.b" in w and "查不到資料庫伺服器身分" in w for w in shared_connection_warnings(s))


@pytest.mark.xfail(strict=True, reason="T70V-3：MySQL 身分含 DATABASE()；同一台伺服器、預設庫不同的 Source，"
                                       "帳號可用 庫.表 跨庫讀 → 宣告在另一個庫的 pii 欄名不遮（T-051 起的邊界，O-1 沒涵蓋）")
@pytest.mark.parametrize("server", list(_SERVERS))
def test_t70v_3_mysql_cross_database_same_server(tmp_path, monkeypatch, server):
    port = _need(server)
    s = _my_pair(tmp_path, monkeypatch, f"mysql+pymysql://{MY}@127.0.0.1:{port}/sales",
                 f"mysql+pymysql://{MY}@vm:{port}/t064")
    out = Tools(s, "p", "2026-12-01").query("SELECT region FROM t064.customers ORDER BY id", source="a")
    assert "error" not in out, out
    assert out["rows"][0] == [MASK], out

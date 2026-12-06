"""T-022：上線審查第二輪（N-3～N-11）的程式修正與實體快照表宣告。

資料庫權限的檢查（has_column_privilege）在 SQLite 沒有，這裡以替身（monkeypatch readable_columns）驗兩個角色分開檢查；
PostgreSQL erp_mock 只讀（連不上就 skip），不建立任何角色或物件。
"""
import asyncio
import json
import sqlite3
from pathlib import Path

import pytest

from semantic_mcp import Store, sources
from semantic_mcp.auth import AuthTable, RateLimiter, ToolHook, fine_grain_restricted, hash_token
from semantic_mcp.compute import Computer
from semantic_mcp.deploy import HealthCheck, check_sensitive_reads, host_warning, register_guards
from semantic_mcp.governance import Governance
from semantic_mcp.matching import log_unmatched
from semantic_mcp.server import Tools, check_roles, redact_pii
from semantic_mcp.sources import (Readable, SensitiveReadable, clear_privilege_guards, compute_url_for, mark_stale,
                                  register_privilege_guard, run, url_for)
from test_governance import NEW_CONCEPT, as_user, gov, setup
from test_store import write
from test_t012_verify import _auth

ROOT = Path(__file__).resolve().parent.parent
OK = {"status": "approved"}
META = {"definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], **OK}


@pytest.fixture(autouse=True)
def _no_guards():
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _db(path: Path, script: str) -> str:
    con = sqlite3.connect(path)
    con.executescript(script)
    con.commit()
    con.close()
    return f"sqlite:///{path}"


LINES = """
    create table hdr(ono text, region text);
    insert into hdr values ('O1','N'),('O2','S');
    create table ln(ono text, lno text, qty real, price real, cat text);
    insert into ln values ('O1','1',2,{p},'A'),('O1','2',1,{p},'B'),('O2','1',4,{p},'A');
"""


def _store(tmp_path: Path, compute_env: str = "") -> Path:
    """訂單單頭 hdr（主鍵 ono）、單身 ln（主鍵 ono＋lno；price 機密）；指標 amount 讀 price、line_count 不讀。"""
    _db(tmp_path / "r.db", LINES.format(p=10))
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "url_env": "T22_URL",
                                   "dev_url": f"sqlite:///{tmp_path / 'r.db'}",
                                   **({"compute_url_env": compute_env} if compute_env else {}), **OK})
    write(r, "s/types/oid.yaml", {"name": "單號", **OK})
    write(r, "s/tables/hdr.yaml", {"name": "單頭", "source": "db", "physical": "hdr", "grain": "一張", "keys": ["ono"],
                                   **OK})
    write(r, "s/tables/ln.yaml", {"name": "單身", "source": "db", "physical": "ln", "grain": "一行",
                                  "keys": ["ono", "lno"], **OK})
    write(r, "s/fields/hdr_ono.yaml", {"name": "單頭單號", "table": "hdr", "column": "ono", "meaning": "m",
                                       "semantic_type": "oid", **OK})
    write(r, "s/fields/hdr_region.yaml", {"name": "區域", "table": "hdr", "column": "region", "meaning": "m", **OK})
    write(r, "s/fields/ln_price.yaml", {"name": "單價", "table": "ln", "column": "price", "meaning": "m",
                                        "sensitivity": "confidential", **OK})
    write(r, "s/fields/ln_cat.yaml", {"name": "類別", "table": "ln", "column": "cat", "meaning": "m", **OK})
    write(r, "s/metrics/amount.yaml", {
        "name": "金額", "source": "db", "uses": ["ln"],
        "sql": "SELECT l.ono, l.lno, l.cat, l.qty * l.price AS value FROM ln l",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "lno"}, {"column": "cat"}, {"column": "value"}],
        **META})
    write(r, "s/metrics/line_count.yaml", {
        "name": "行數", "source": "db", "uses": ["ln"], "aggregate": "count",
        "sql": "SELECT l.ono, l.cat FROM ln l",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "cat"}], **META})
    s = Store(r)
    assert s.errors() == [], s.errors()
    return r


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def rows(r):
    assert "error" not in r, r
    return r["rows"]


# ====================================================================== N-3／D-065 compute_url

def test_compute_uses_compute_url_and_query_does_not(tmp_path, dev, monkeypatch):
    r = _store(tmp_path, compute_env="T22_COMPUTE_URL")
    monkeypatch.setenv("T22_COMPUTE_URL", _db(tmp_path / "c.db", LINES.format(p=100)))
    s = Store(r)
    src = s.objects["s.db"]
    assert compute_url_for(src, r.parent) != url_for(src, r.parent)
    c = Computer(s, "s", today="2026-12-01", restricted=False)
    assert rows(c.compute("amount")) == [[700.0]]                       # compute 角色的資料庫（單價 100）
    t = Tools(s, "s", today="2026-12-01")
    q = t.query("SELECT SUM(qty * price) AS v FROM ln")
    assert q["rows"] == [[70.0]]                                         # query 用受限連線（單價 10）
    g = Governance(r, "s", user="x")
    assert g.profile(None, "ln", ["qty"])["table"]                       # profile 也走受限連線（不報錯即可）


def test_compute_url_falls_back_to_normal_connection(tmp_path, dev, monkeypatch):
    r = _store(tmp_path, compute_env="T22_COMPUTE_URL")
    monkeypatch.delenv("T22_COMPUTE_URL", raising=False)
    s = Store(r)
    assert compute_url_for(s.objects["s.db"], r.parent) == url_for(s.objects["s.db"], r.parent)
    assert rows(Computer(s, "s", today="2026-12-01", restricted=False).compute("amount")) == [[70.0]]


def test_check_roles_requires_compute_env_in_production(tmp_path, monkeypatch):
    r = _store(tmp_path, compute_env="T22_COMPUTE_URL")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("T22_URL", f"sqlite:///{tmp_path / 'r.db'}")
    monkeypatch.delenv("T22_COMPUTE_URL", raising=False)
    bad = check_roles(Tools(Store(r), "s"))
    assert bad and "T22_COMPUTE_URL" in bad[0]
    monkeypatch.setenv("T22_COMPUTE_URL", f"sqlite:///{tmp_path / 'r.db'}")
    assert check_roles(Tools(Store(r), "s")) == []


# ====================================================================== N-3／D-065 細粒度維度

@pytest.mark.parametrize("group_by", [["ono"], ["hdr_ono"], ["lno", "ono"]])
def test_restricted_role_cannot_group_confidential_metric_by_fine_dims(tmp_path, dev, group_by):
    s = Store(_store(tmp_path))
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute("amount", group_by=group_by)
    assert "error" in out and out["fine_grained"], out
    assert "D-065" in out["error"]


def test_restricted_role_cannot_filter_by_fine_dims(tmp_path, dev):
    s = Store(_store(tmp_path))
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute("amount", filters={"ono": "O1"})
    assert out["fine_grained"] == ["ono"]


def test_restricted_role_coarse_dims_and_non_sensitive_metric_ok(tmp_path, dev):
    # D-065 本身只限細粒度維度；最小分組（D-070，預設 3）另測於 test_t023，這裡關掉以免這組小資料全被遮
    r = _store(tmp_path)
    import yaml as _y
    src = r / "s/sources/db.yaml"
    d = _y.safe_load(src.read_text(encoding="utf-8")); d["min_group_rows"] = 1
    src.write_text(_y.safe_dump(d, allow_unicode=True), encoding="utf-8")
    s = Store(r)
    c = Computer(s, "s", today="2026-12-01", restricted=True)
    assert rows(c.compute("amount", group_by=["cat"])) == [["A", 60.0], ["B", 10.0]]
    assert rows(c.compute("amount", group_by=["hdr_region"])) == [["N", 30.0], ["S", 40.0]]
    assert rows(c.compute("line_count", group_by=["ono"])) == [["O1", 2], ["O2", 1]]   # 沒讀機密欄位：不限


def test_unrestricted_role_may_use_fine_dims(tmp_path, dev):
    s = Store(_store(tmp_path))
    assert rows(Computer(s, "s", today="2026-12-01", restricted=False).compute("amount", group_by=["ono"])) == [
        ["O1", 30.0], ["O2", 40.0]]


def test_grain_row_field_is_fine(tmp_path, dev):
    r = _store(tmp_path)
    write(r, "s/fields/hdr_region.yaml", {"name": "區域", "table": "hdr", "column": "region", "meaning": "m",
                                          "grain": "row", **OK})
    out = Computer(Store(r), "s", today="2026-12-01", restricted=True).compute("amount", group_by=["hdr_region"])
    assert out["fine_grained"] == ["hdr_region"]


def test_ratio_to_metric_also_checked(tmp_path, dev):
    s = Store(_store(tmp_path))
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute("line_count", group_by=["ono"],
                                                                        ratio_to="amount")
    assert out.get("fine_grained") == ["ono"], out


def _hook(tmp_path, r: Path):
    p = _auth(tmp_path / "auth.yaml", [
        {"name": "biz", "token_sha256": hash_token("t-biz"), "role": "business", "read": ["*"]},
        {"name": "ana", "token_sha256": hash_token("t-ana"), "role": "analyst", "read": ["*"]},
        {"name": "bot", "token_sha256": hash_token("t-bot"), "tools": ["compute", "gaps"], "read": ["*"]},
        {"name": "old", "token_sha256": hash_token("t-old"), "read": ["*"]}])
    return ToolHook("s", None, AuthTable.load(p), Governance(r, "s", user=None))


@pytest.mark.parametrize("who, want", [("biz", True), ("bot", True), ("ana", False), ("old", False)])
def test_tool_hook_sets_restriction_per_identity(tmp_path, dev, who, want):
    h = _hook(tmp_path, _store(tmp_path))
    h.identity = lambda: who

    def compute():
        return {"restricted": fine_grain_restricted()}
    assert h(compute)() == {"restricted": want}
    assert fine_grain_restricted() is False                              # 呼叫結束就還原


def test_stdio_is_not_restricted(tmp_path, dev):
    r = _store(tmp_path)
    h = ToolHook("s", None, None, Governance(r, "s", user="dev"))

    def compute():
        return {"restricted": fine_grain_restricted()}
    assert h(compute)() == {"restricted": False}


# ====================================================================== N-3／D-058：兩個角色分開驗

def _prod(tmp_path, monkeypatch, compute_env="T22_COMPUTE_URL"):
    r = _store(tmp_path, compute_env=compute_env)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.delenv("SEMANTIC_ALLOW_SENSITIVE_READ", raising=False)
    monkeypatch.setenv("T22_URL", "sqlite:///restricted")
    if compute_env:
        monkeypatch.setenv(compute_env, "sqlite:///compute")
    return Tools(Store(r), "s")


def _fake_privs(monkeypatch, readable: dict[str, set]):
    """readable：{url: 讀得到的實體欄名}；其他欄都讀不到。"""
    def fake(url, cols):
        ok = [(t, c) for t, c in cols if c.lower() in readable.get(url, set())]
        return Readable(ok, [])
    monkeypatch.setattr(sources, "readable_columns", fake)


def test_restricted_cannot_read_and_compute_can_passes(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    _fake_privs(monkeypatch, {"sqlite:///compute": {"price"}})
    assert check_sensitive_reads(tools) == []


def test_restricted_role_reading_confidential_fails(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    _fake_privs(monkeypatch, {"sqlite:///restricted": {"price"}, "sqlite:///compute": {"price"}})
    bad = check_sensitive_reads(tools)
    assert len(bad) == 1 and "ln.price" in bad[0] and "REVOKE" in bad[0]


def test_compute_role_not_reading_confidential_fails(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    _fake_privs(monkeypatch, {})
    bad = check_sensitive_reads(tools)
    assert len(bad) == 1 and "compute 角色" in bad[0] and "ln.price" in bad[0]


def test_without_compute_url_only_warns(tmp_path, monkeypatch, capsys):
    tools = _prod(tmp_path, monkeypatch, compute_env="")
    _fake_privs(monkeypatch, {})
    assert check_sensitive_reads(tools) == []
    assert "compute_url_env" in capsys.readouterr().err


def test_dev_mode_skip_is_announced(tmp_path, dev, capsys):
    assert check_sensitive_reads(Tools(Store(_store(tmp_path)), "s")) == []
    assert "略過機密" in capsys.readouterr().err


# ====================================================================== N-4 持續檢查

def test_guard_fails_closed_and_recovers(tmp_path, monkeypatch):
    url = _db(tmp_path / "g.db", "create table ln(price real);")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.delenv("SEMANTIC_ALLOW_SENSITIVE_READ", raising=False)
    calls = []
    state = {"readable": True}

    def fake(u, cols):
        calls.append(u)
        return Readable(list(cols) if state["readable"] else [], [])
    monkeypatch.setattr(sources, "readable_columns", fake)
    register_privilege_guard(url, lambda: [("ln", "price", "s.ln_price")], "Source s.db")
    with pytest.raises(SensitiveReadable):
        run(url, "SELECT 1")
    with pytest.raises(SensitiveReadable):                               # 還是讀得到：每次都重查、都拒絕
        run(url, "SELECT 1")
    state["readable"] = False                                            # REVOKE 之後自動恢復
    assert run(url, "SELECT 1")[1] == [(1,)]
    n = len(calls)
    run(url, "SELECT 1")
    assert len(calls) == n                                               # 沒到期不重查
    state["readable"] = True
    mark_stale(url)                                                      # 連線重建 → 重查
    with pytest.raises(SensitiveReadable):
        run(url, "SELECT 1")


def test_guard_rechecks_periodically(tmp_path, monkeypatch):
    url = _db(tmp_path / "g.db", "create table ln(price real);")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("SEMANTIC_PRIV_RECHECK_MIN", "5")
    calls = []
    monkeypatch.setattr(sources, "readable_columns", lambda u, cols: calls.append(u) or Readable([], []))
    register_privilege_guard(url, lambda: [("ln", "price", "s.ln_price")])
    run(url, "SELECT 1")
    run(url, "SELECT 1")
    assert len(calls) == 1
    sources._GUARDS[url].checked_at -= 301                                # 過了 5 分鐘
    run(url, "SELECT 1")
    assert len(calls) == 2
    monkeypatch.setenv("SEMANTIC_PRIV_RECHECK_MIN", "0")                 # 0＝只在連線重建時檢查
    sources._GUARDS[url].checked_at -= 10_000
    run(url, "SELECT 1")
    assert len(calls) == 2


def test_guard_skipped_in_dev_mode_and_allow_flag_only_warns(tmp_path, monkeypatch, capsys):
    url = _db(tmp_path / "g.db", "create table ln(price real);")
    monkeypatch.setattr(sources, "readable_columns", lambda u, cols: Readable(list(cols), []))
    register_privilege_guard(url, lambda: [("ln", "price", "s.ln_price")])
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    assert run(url, "SELECT 1")[1] == [(1,)]
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("SEMANTIC_ALLOW_SENSITIVE_READ", "1")
    assert run(url, "SELECT 1")[1] == [(1,)]
    assert "SEMANTIC_ALLOW_SENSITIVE_READ=1" in capsys.readouterr().err


def test_register_guards_uses_restricted_url_and_current_fields(tmp_path, monkeypatch):
    tools = _prod(tmp_path, monkeypatch)
    register_guards(tools)
    assert set(sources._GUARDS) == {"sqlite:///restricted"}             # compute 角色不登記（它本來就要讀得到）
    assert [f[1] for f in sources._GUARDS["sqlite:///restricted"].fields()] == ["price"]


def test_compute_url_not_blocked_by_guard(tmp_path, monkeypatch):
    r = _store(tmp_path, compute_env="T22_COMPUTE_URL")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.delenv("SEMANTIC_ALLOW_SENSITIVE_READ", raising=False)
    monkeypatch.setenv("T22_URL", f"sqlite:///{tmp_path / 'r.db'}")
    monkeypatch.setenv("T22_COMPUTE_URL", _db(tmp_path / "c.db", LINES.format(p=100)))
    monkeypatch.setattr(sources, "readable_columns", lambda u, cols: Readable(list(cols), []))
    tools = Tools(Store(r), "s", today="2026-12-01")
    register_guards(tools)
    assert "error" in tools.query("SELECT cat FROM ln")                  # 受限連線讀得到機密欄位：fail closed
    assert rows(Computer(tools.store, "s", today="2026-12-01", restricted=False).compute("amount")) == [[700.0]]


PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"


def _pg_ok() -> bool:
    try:
        run(PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.mark.skipif(not _pg_ok(), reason="PostgreSQL mock 沒有啟動")
def test_pg_invalidated_connection_marks_guard_stale(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("SEMANTIC_PRIV_RECHECK_MIN", "0")
    calls = []
    monkeypatch.setattr(sources, "readable_columns", lambda u, cols: calls.append(u) or Readable([], []))
    register_privilege_guard(PG, lambda: [("coptd", "td011", "core.order_line_price")])
    run(PG, "SELECT 1")
    run(PG, "SELECT 1")
    assert len(calls) == 1
    with sources.engine(PG).connect() as con:
        con.invalidate()                                                 # 連線失效（例如資料庫重啟）
    run(PG, "SELECT 1")
    assert len(calls) == 2


# ====================================================================== N-5 gaps

def test_redact_pii_patterns():
    s = redact_pii("王小明 身分證 A123456789 手機 0912-345-678 市話 (02)2345-6789 信箱 wang.x@corp.com.tw")
    for raw in ("A123456789", "0912-345-678", "2345-6789", "wang.x@corp.com.tw"):
        assert raw not in s, s
    assert "王小明" in s and "［身分證］" in s and "［Email］" in s
    assert redact_pii("202611 營收 3 億") == "202611 營收 3 億"              # 一般數字不動


def test_gaps_questions_redacted_and_filtered_by_package(tmp_path, dev):
    r = _store(tmp_path)
    log_unmatched(r, "A123456789 的訂單", "s", [])
    log_unmatched(r, "別包的問題", "other", [])
    out = Tools(Store(r), "s").gaps()
    qs = [q["question"] for q in out["unmatched_questions"]]
    assert qs == ["［身分證］ 的訂單"]


@pytest.mark.parametrize("who, sees", [("biz", False), ("bot", False), ("old", False), ("ana", True)])
def test_gaps_questions_only_for_analyst_and_steward(tmp_path, dev, who, sees):
    r = _store(tmp_path)
    log_unmatched(r, "問句", "s", [])
    h = _hook(tmp_path, r)
    h.identity = lambda: who
    tools = Tools(Store(r), "s")

    def gaps():
        return tools.gaps()
    out = h(gaps)()
    assert ("unmatched_questions" in out) is sees, out


# ====================================================================== N-6 綁定位址

def test_host_warning():
    assert host_warning("127.0.0.1") is None and host_warning("localhost") is None
    assert "TLS" in host_warning("0.0.0.0")


def test_deploy_doc_binds_loopback():
    doc = (ROOT / "docs/deploy.md").read_text(encoding="utf-8")
    assert "serve --http --host 0.0.0.0" not in doc and "serve --http --host 127.0.0.1" in doc
    assert not [ln for ln in doc.splitlines() if ln.startswith("ALTER DEFAULT PRIVILEGES")]


# ====================================================================== N-7 approve expected_version

def test_approve_expected_version(tmp_path):
    root = setup(tmp_path)
    a = gov(root, "alice")
    assert a.propose("concept", "vip", NEW_CONCEPT)["ok"]
    v1 = next(i["version"] for i in a.pending()["items"] if i["id"] == "core.vip")
    assert a.update("vip", {"definition": "改過的定義"})["ok"]            # 核可人審完之後作者又改
    b = as_user(a, "bob")
    out = b.approve("vip", expected_version=v1)
    assert out["ok"] is False and out["stale"] and out["version"] == v1 + 1
    assert b.approve("vip", expected_version="x")["ok"] is False
    assert b.approve("vip", expected_version=True)["ok"] is False
    assert b.approve("vip", expected_version=v1 + 1)["ok"]
    assert as_user(a, "carol").approve("vip")["ok"]                     # 不給 expected_version：照舊


# ====================================================================== N-8 token 範本

def test_token_template_defaults_to_business(capsys):
    from semantic_mcp.__main__ import main
    assert main(["token", "amy"]) == 0
    assert "role: business" in capsys.readouterr().out


def test_missing_role_warned_at_startup(tmp_path, dev, monkeypatch, capsys):
    from semantic_mcp.deploy import prepare
    r = _store(tmp_path)
    p = _auth(tmp_path / "auth.yaml", [{"name": "old", "token_sha256": hash_token("t-old"), "read": ["s"]}])
    monkeypatch.setenv("SEMANTIC_ROOT", str(r))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "s")
    monkeypatch.setenv("SEMANTIC_AUTH_FILE", str(p))
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / "a.jsonl"))
    prepare(http=True)
    assert "old 沒有寫 role" in capsys.readouterr().err


# ====================================================================== N-9 健康檢查與呼叫上限

def _asgi(app, method, path):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(m):
        sent.append(m)
    asyncio.run(app({"type": "http", "method": method, "path": path, "headers": []}, receive, send))
    return sent


def test_healthz_needs_no_token_and_leaks_nothing():
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 401, "headers": []})
        await send({"type": "http.response.body", "body": b""})
    app = HealthCheck(inner)
    got = _asgi(app, "GET", "/healthz")
    assert got[0]["status"] == 200 and json.loads(got[1]["body"]) == {"status": "ok"}
    assert _asgi(app, "POST", "/healthz")[0]["status"] == 405
    assert _asgi(app, "GET", "/mcp")[0]["status"] == 401                 # 其他路徑照常要 token


def test_http_app_serves_healthz(tmp_path, dev, monkeypatch):
    from starlette.testclient import TestClient

    from semantic_mcp.deploy import build_http_app, prepare
    r = _store(tmp_path)
    p = _auth(tmp_path / "auth.yaml", [{"name": "biz", "token_sha256": hash_token("t-biz"), "role": "business",
                                        "read": ["s"]}])
    monkeypatch.setenv("SEMANTIC_ROOT", str(r))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "s")
    monkeypatch.setenv("SEMANTIC_AUTH_FILE", str(p))
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / "a.jsonl"))
    app = build_http_app(*prepare(http=True))
    with TestClient(app, base_url="http://127.0.0.1") as c:
        h = c.get("/healthz")
        assert h.status_code == 200 and h.json() == {"status": "ok"}
        assert "s" not in h.text.replace("status", "")
        assert c.post("/mcp", json={}).status_code == 401


def test_rate_limiter_window():
    now = [0.0]
    rl = RateLimiter(3, clock=lambda: now[0])
    assert [rl.allow("a") for _ in range(4)] == [True, True, True, False]
    assert rl.allow("b")                                                 # 每個身分各自計算
    now[0] = 60.5
    assert rl.allow("a")


def test_tool_hook_rate_limit(tmp_path, dev, monkeypatch):
    monkeypatch.setenv("SEMANTIC_RATE_LIMIT_PER_MIN", "2")
    h = _hook(tmp_path, _store(tmp_path))
    assert h.check("search", {}, "ana") is None
    assert h.check("search", {}, "ana") is None
    out = h.check("search", {}, "ana")
    assert out["denied"] and out["rate_limited"]
    assert h.check("search", {}, "biz") is None
    monkeypatch.setenv("SEMANTIC_RATE_LIMIT_PER_MIN", "0")               # 0＝不限制
    assert h.check("search", {}, "ana") is None


# ====================================================================== N-11 文件

def test_deploy_doc_audit_retention_and_new_env_vars():
    doc = (ROOT / "docs/deploy.md").read_text(encoding="utf-8")
    audit = doc.split("## 4. 稽核紀錄")[1].split("## 5.")[0]
    assert "保存" in audit and "個資" in audit
    for v in ("SEMANTIC_PRIV_RECHECK_MIN", "SEMANTIC_RATE_LIMIT_PER_MIN", "compute_url_env", "/healthz"):
        assert v in doc, v


# ====================================================================== 實體快照表 snapshot_field

def _snap_table(tmp_path: Path, extra: dict) -> Store:
    db = _db(tmp_path / "s.db", """
        create table bal(snap text, cust text, amt real);
        insert into bal values ('2026-07-31','A',10),('2026-07-31','B',20),('2026-08-31','A',11),
          ('2026-08-31','B',21),('2026-09-30','A',12),('2026-09-30','B',22),('2026-10-31','A',13);
    """)
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": "sqlite", "dev_url": db, **OK})
    write(r, "s/types/ymd.yaml", {"name": "日", "format": "YYYY-MM-DD", **OK})
    write(r, "s/tables/bal.yaml", {"name": "月底餘額", "source": "db", "physical": "bal", "grain": "一筆",
                                   "keys": ["snap", "cust"], **OK})
    write(r, "s/fields/bal_snap.yaml", {"name": "快照日", "table": "bal", "column": "snap", "meaning": "m",
                                        "semantic_type": "ymd", **OK})
    write(r, "s/metrics/balance.yaml", {
        "name": "餘額", "source": "db", "uses": ["bal"], "additivity": "snapshot",
        "sql": "SELECT b.snap, b.cust, b.amt AS value FROM bal b",
        "outputs": [{"column": "snap", "type": "ymd"}, {"column": "cust"}, {"column": "value"}], **META, **extra})
    s = Store(r)
    assert s.errors() == [], s.errors()
    return s


def test_snapshot_field_takes_last_snapshot_in_period(tmp_path, dev):
    s = _snap_table(tmp_path, {"time_field": "bal_snap", "snapshot_field": "bal_snap"})
    c = Computer(s, "s", today="2026-12-01")
    q = c.compute("balance", period="2026Q3")
    assert rows(q) == [[34.0]]                                           # 9/30 一天，不是三個月底相加
    assert any("最後一個快照日" in a for a in q["applied"])
    assert rows(c.compute("balance", period="2026-07-01..2026-08-15", group_by=["cust"])) == [["A", 10.0],
                                                                                               ["B", 20.0]]


def test_snapshot_field_alone_serves_as_time_field(tmp_path, dev):
    s = _snap_table(tmp_path, {"snapshot_field": "bal_snap"})
    assert rows(Computer(s, "s", today="2026-12-01").compute("balance", period="2026Q3")) == [[34.0]]


def test_physical_snapshot_inferred_from_composite_key(tmp_path, dev):
    """沒宣告 snapshot_field：time_field 的實體欄在複合主鍵裡（snap＋cust）→ 推論為快照日（T21V-2）。"""
    s = _snap_table(tmp_path, {"time_field": "bal_snap", "snapshot_mode": "last"})   # T-053：宣告＝原本推斷值
    q = Computer(s, "s", today="2026-12-01").compute("balance", period="2026Q3")
    assert rows(q) == [[34.0]] and not any(":as_of" in a for a in q["applied"])   # SQL 沒有 :as_of：不說綁期末


def test_without_declaration_or_key_event_date_sums(tmp_path, dev):
    """對照：主鍵不含時間欄、也沒宣告 → 當成事件日（D-067 "event"），期間內的列相加。"""
    s = _snap_table(tmp_path, {"time_field": "bal_snap", "snapshot_mode": "event"})   # T-053：宣告＝原本推斷值
    write(s.root, "s/tables/bal.yaml", {"name": "月底餘額", "source": "db", "physical": "bal", "grain": "一筆",
                                        "keys": ["cust"], **OK})
    assert rows(Computer(Store(s.root), "s", today="2026-12-01").compute("balance", period="2026Q3")) == [[96.0]]


def test_snapshot_without_period_takes_latest(tmp_path, dev):
    s = _snap_table(tmp_path, {"snapshot_field": "bal_snap"})
    q = Computer(s, "s", today="2026-12-01").compute("balance")
    assert rows(q) == [[13.0]] and q["period"] is None and any("沒有給 period" in a for a in q["applied"])
    assert rows(Computer(s, "s", today="2026-09-15").compute("balance")) == [[32.0]]        # 今天以前最後一個（8/31）
    assert "之後" in Computer(s, "s", today="2026-12-01").compute("balance", period="2027")["error"]


def test_snapshot_field_validation(tmp_path, dev):
    s = _snap_table(tmp_path, {"time_field": "bal_snap", "snapshot_field": "bal_snap", "additivity": "additive"})
    assert "additivity" in Computer(s, "s", today="2026-12-01").compute("balance")["error"]

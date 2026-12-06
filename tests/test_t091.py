"""T-091：遮罩政策落實（D-198～D-200）。

1. 正式模式（SEMANTIC_ALLOW_DEV_URL 不是 1）下，SQLite Source 有已生效的 pii／confidential 欄位 → 啟動拒絕（D-199）；
   SEMANTIC_ALLOW_SENSITIVE_READ=1 明確放行（stderr 警告）；沒有機密欄位照常；開發模式照舊略過。
2. list_dimensions：受細粒度限制的身分（D-065）也不列 compute 會依細粒度規則拒絕的維度（D-200）；不受限身分不變。
3. query 工具說明寫明「遮罩只遮輸出值；條件推論靠資料庫欄位級權限」（D-198）。

資料：tmp_path 小語意＋SQLite（test_query_safety.sem_masked）；examples/clinic、factory 語意只讀（list_dimensions 不連資料庫）。
"""
from pathlib import Path

import anyio
import pytest
import yaml

from semantic_mcp import Store, auth, deploy
from semantic_mcp.compute import Computer, ComputeError
from semantic_mcp.server import Tools, build_server
from test_query_safety import sem_masked
from test_server import sem
from test_store import write

ROOT = Path(__file__).resolve().parent.parent
OK = {"status": "approved"}


# ---------------------------------------------------------------- 1. 正式模式＋SQLite＋機密欄位（D-199）

def _sqlite_tools(tmp_path, monkeypatch, sensitivity: str | None):
    """sem 的小語意，Source 改用 url_env 指向 SQLite 檔；sensitivity 給了就加一個該等級的欄位（orders.amt）。"""
    r = sem(tmp_path)
    if sensitivity:
        write(r, "core/fields/order_amt.yaml", {"name": "訂單金額", "table": "orders", "column": "amt",
                                               "meaning": "未稅金額", "sensitivity": sensitivity, **OK})
    f = r / "core" / "sources" / "db.yaml"
    f.write_text(yaml.safe_dump({**yaml.safe_load(f.read_text(encoding="utf-8")), "url_env": "T091_DB_URL"},
                                allow_unicode=True), encoding="utf-8")
    monkeypatch.setenv("T091_DB_URL", f"sqlite:///{tmp_path / 'erp.db'}")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("SEMANTIC_ALLOW_SENSITIVE_READ", "0")
    store = Store(r)
    assert store.errors() == [], store.errors()
    return Tools(store, "core", today="2026-12-01")


@pytest.mark.parametrize("sensitivity", ["pii", "confidential"])
def test_production_sqlite_with_sensitive_field_refused(tmp_path, monkeypatch, sensitivity):
    t = _sqlite_tools(tmp_path, monkeypatch, sensitivity)
    bad = deploy.check_sensitive_reads(t)
    assert len(bad) == 1, bad
    msg = bad[0]
    assert "core.db" in msg                                # 哪個 Source
    assert "orders.amt" in msg and "core.order_amt" in msg  # 哪些欄位
    assert "SEMANTIC_ALLOW_SENSITIVE_READ=1" in msg         # 怎麼覆寫
    assert "SQLite" in msg


def test_production_sqlite_override_starts_with_warning(tmp_path, monkeypatch, capsys):
    t = _sqlite_tools(tmp_path, monkeypatch, "pii")
    monkeypatch.setenv("SEMANTIC_ALLOW_SENSITIVE_READ", "1")
    capsys.readouterr()
    assert deploy.check_sensitive_reads(t) == []
    err = capsys.readouterr().err
    assert "core.db" in err and "SEMANTIC_ALLOW_SENSITIVE_READ=1" in err and "orders.amt" in err


def test_production_sqlite_without_sensitive_field_starts(tmp_path, monkeypatch):
    t = _sqlite_tools(tmp_path, monkeypatch, None)
    assert deploy.check_sensitive_reads(t) == []


def test_production_sqlite_draft_sensitive_field_not_counted(tmp_path, monkeypatch):
    """與 PG 檢查同一份欄位清單（sensitive_fields）：草稿欄位不讓 Source fail closed（T22V-7）。"""
    t = _sqlite_tools(tmp_path, monkeypatch, None)
    write(t.store.root, "core/fields/order_amt.yaml", {"name": "訂單金額", "table": "orders", "column": "amt",
                                                      "meaning": "未稅金額", "sensitivity": "pii", "status": "draft"})
    assert deploy.check_sensitive_reads(Tools(Store(t.store.root), "core")) == []


def test_dev_mode_sqlite_unchanged(tmp_path, monkeypatch, capsys):
    t = _sqlite_tools(tmp_path, monkeypatch, "pii")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    capsys.readouterr()
    assert deploy.check_sensitive_reads(t) == []
    assert "開發模式" in capsys.readouterr().err


def test_startup_refused_end_to_end(tmp_path, monkeypatch):
    """deploy.prepare 把拒絕變成 StartupError（結束碼 2）。"""
    t = _sqlite_tools(tmp_path, monkeypatch, "confidential")
    monkeypatch.setenv("SEMANTIC_ROOT", str(t.store.root))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "core")
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    with pytest.raises(deploy.StartupError, match="SQLite"):
        deploy.prepare()
    monkeypatch.setenv("SEMANTIC_ALLOW_SENSITIVE_READ", "1")
    deploy.prepare()


# ---------------------------------------------------------------- 2. list_dimensions 不列細粒度會被拒的維度（D-200）

def _world(pkg: str) -> Tools:
    return Tools(Store(ROOT / "examples" / pkg / "semantics"), pkg, today="2026-12-01")


def _ids(tools: Tools, metric: str, restricted: bool) -> list[str]:
    tok = auth._FINE_RESTRICTED.set(restricted)
    try:
        out = tools.list_dimensions(metric)
    finally:
        auth._FINE_RESTRICTED.reset(tok)
    assert "error" not in out, out
    return [d["id"] for d in out["dimensions"]]


def _compute_rejects(c: Computer, mi, ds) -> bool:
    """compute 對這個維度（任一條路徑）分組會不會拒絕：與 compute 同一組檢查。"""
    for d in ds:
        try:
            c._check_sensitive_dims(mi, [d])
            c._check_fine(mi, [d])
        except ComputeError:
            return True
    return False


FINE = {"clinic": ("clinic.child_visit_count",
                   {"patients_ptno", "registrations_rgno", "branches_brcd", "departments_dpcd", "doctors_drid"}),
        "factory": ("factory.fqc_lot_count", {"inspection_no", "insp_no"})}


@pytest.mark.parametrize("pkg", sorted(FINE))
def test_restricted_list_dimensions_hides_fine_grained(pkg):
    tools = _world(pkg)
    metric, fine = FINE[pkg]
    open_ids = _ids(tools, metric, restricted=False)
    closed_ids = _ids(tools, metric, restricted=True)
    assert fine <= set(open_ids)            # 不受限身分照舊列出
    assert not fine & set(closed_ids)       # 受限身分不列
    tok = auth._FINE_RESTRICTED.set(True)
    try:
        for d in sorted(fine):
            r = tools.compute(metric, period="2026", group_by=[d])
            paths = [set(p["via"]) for p in r.get("paths", [])]
            for i, p in enumerate(paths):         # 多條路徑：每一條都要被拒（via 取交集比對，只給這條獨有的節點）
                only = p - set().union(*(q for j, q in enumerate(paths) if j != i))
                r = tools.compute(metric, period="2026", group_by=[d], via=sorted(only))
                assert d in r.get("fine_grained", []) or d in r.get("sensitive_dimensions", []), r
            assert "error" in r and (d in r.get("fine_grained", []) or d in r.get("sensitive_dimensions", [])), r
    finally:
        auth._FINE_RESTRICTED.reset(tok)


@pytest.mark.parametrize("pkg", ["clinic", "factory"])
def test_restricted_list_matches_compute(pkg):
    """受限身分：列出的每個維度 compute 都接受；沒列出的 compute 都拒絕。不受限身分＝Computer.list_dimensions 原樣。"""
    tools = _world(pkg)
    store = tools.store
    for full in sorted(store.of_kind("metric")):
        if store.package_of(full) != pkg:
            continue
        c = Computer(store, pkg, "2026-12-01", restricted=True)
        try:
            mi = c.metric(full)
        except Exception:  # noqa: BLE001  壞指標兩邊都回錯誤，不在本測試範圍
            continue
        dims = c.dimensions(mi)
        tok = auth._FINE_RESTRICTED.set(False)
        try:
            raw = Computer(store, pkg, "2026-12-01", restricted=False).list_dimensions(full)
            assert tools.list_dimensions(full) == raw, full
        finally:
            auth._FINE_RESTRICTED.reset(tok)
        listed = set(_ids(tools, full, restricted=True))
        for i, ds in dims.items():
            assert (i in listed) == (not _compute_rejects(c, mi, ds)), (full, i)


# ---------------------------------------------------------------- 3. query 工具說明（D-198）

def test_query_tool_description_states_mask_scope(tmp_path):
    server = build_server(Tools(Store(sem_masked(tmp_path)), "core"))
    desc = {x.name: x for x in anyio.run(server.list_tools)}["query"].description
    assert "遮罩只遮輸出值" in desc and "資料庫" in desc

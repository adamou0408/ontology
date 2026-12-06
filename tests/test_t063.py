"""T-063：預設（名稱層級）的共用連線合併用寬規則（T61V-1、T61V-2）；精確遮罩只在方言確定是 sqlite／PG 時啟用（T61V-3）；
三段名宣告的機密表加到同表名（T61V-4）。不連 PG（PG 情境在 test_t061_verify）。"""
import pytest

from semantic_mcp import Store
from semantic_mcp.compute import MASK
from semantic_mcp.masking import (_backends, clear_search_path_cache, connection_peers, declared_tables, field_mask,
                                  precise_dialect, precise_for, sensitive_names)
from semantic_mcp.server import Tools
from test_store import write

OK = {"status": "approved"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.delenv("SEMANTIC_MASK_PRECISE", raising=False)
    for v in ("T063_A", "T063_B", "T063_X"):
        monkeypatch.delenv(v, raising=False)
    clear_search_path_cache()
    yield
    clear_search_path_cache()


def _src(root, name, dialect, url, env, **extra):
    write(root, f"p/sources/{name}.yaml", {"name": name, "type": "database", "dialect": dialect, "url_env": env,
                                           "dev_url": url, **OK, **extra})


def _table(root, tid, src, physical, nm_sens=None):
    write(root, f"p/tables/{tid}.yaml", {"name": tid, "source": src, "physical": physical, "grain": "一", "keys": ["id"],
                                         **OK})
    write(root, f"p/fields/{tid}_nm.yaml", {"name": f"{tid}姓名", "table": tid, "column": "nm", "meaning": "m", **OK,
                                            **({"sensitivity": nm_sens} if nm_sens else {})})


def _store(root):
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


def _two_sources(tmp_path, **b_extra):
    """a、b 指到同一個 SQLite 檔；只有 b 宣告 nm 為 pii。"""
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    url = f"sqlite:///{tmp_path / 'x.db'}"
    _src(root, "a", "sqlite", url, "T063_A")
    _src(root, "b", "sqlite", url, "T063_B", **b_extra)
    _table(root, "ta", "a", "ins")
    _table(root, "tb", "b", "ins", "pii")
    return _store(root), url


# ----------------------------------------------------------------- T61V-1：名稱層級用寬規則，精確模式維持嚴格

@pytest.mark.parametrize("extra", [{"status": "draft"}, {"status": "deprecated", "replaced_by": "a"}])
def test_wide_peers_include_draft_and_deprecated(tmp_path, extra):
    s, _ = _two_sources(tmp_path, **extra)
    assert connection_peers(s, "p.a") == {"p.a"}                       # 嚴格（精確模式的 declared_tables 用）
    assert connection_peers(s, "p.a", wide=True) == {"p.a", "p.b"}
    assert "nm" in sensitive_names(s, "p.a")
    assert field_mask(s, "p.ta_nm")["basis"] == "same_column_name"


def test_wide_peers_compare_dev_url_in_prod(tmp_path, monkeypatch):
    s, url = _two_sources(tmp_path)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("T063_A", url)                                   # b 在正式環境沒設環境變數
    assert connection_peers(s, "p.a") == {"p.a"}
    assert connection_peers(s, "p.a", wide=True) == {"p.a", "p.b"}
    assert "nm" in sensitive_names(s, "p.a")


def test_precise_keeps_strict_peers(tmp_path, monkeypatch):
    """精確模式：草稿 Source 的宣告不讓自己 Source 已宣告表的同欄「借」到（嚴格），但表沒宣告時名稱層級照寬規則遮。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    s, _ = _two_sources(tmp_path, status="draft")
    assert precise_for(s, "p.a")
    assert declared_tables(s, "p.a") == {("", "ins"): {}}
    assert field_mask(s, "p.ta_nm") is None


# ----------------------------------------------------------------- T61V-2：後端看實際網址

def test_backend_from_url_ids(tmp_path):
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "", "postgresql://u@localhost:1/x", "T063_A")
    s = _store(root)
    assert _backends(s, "p.a", {"pgid:1|5432|x"}) == {"postgresql"}
    assert _backends(s, "p.a", {"?postgresql"}) == {"postgresql"}
    assert _backends(s, "p.a", {"sqlite-ino:1:2"}) == {"sqlite"}
    assert _backends(s, "p.a", {"mysql://local:3306/x"}) == {"mysql"}


# ----------------------------------------------------------------- T61V-3：精確模式只限確定的 sqlite／PG

@pytest.mark.parametrize("dialect,url,want", [
    ("postgresql", "postgresql://u@localhost/x", "postgresql"),
    ("", "postgresql+psycopg://u@localhost/x", "postgresql"),
    ("", "sqlite:///x.db", "sqlite"),
    ("SQLite", "", "sqlite"),
    ("", "", None),
    ("mssql", "mssql+pyodbc://u:p@h/x", None),
    ("mysql", "mysql://u@h/x", None),
    ("", "mysql+pymysql://u@h/x", None),
    ("sqlite", "postgresql://u@localhost/x", None),                    # 不一致：名稱層級
])
def test_precise_dialect(tmp_path, dialect, url, want):
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", dialect, url, "T063_A")
    s = _store(root)
    assert precise_dialect(s, "p.a") == want


def test_precise_dialect_env_url_conflict(tmp_path, monkeypatch):
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "", "sqlite:///x.db", "T063_A")
    s = _store(root)
    monkeypatch.setenv("T063_A", "mssql+pyodbc://u:p@h/x")
    assert precise_dialect(s, "p.a") is None


@pytest.mark.parametrize("dialect,url", [("mysql", "mysql://u@127.0.0.1:1/x"), ("", "")])
def test_uncertain_dialect_falls_back_to_name_level(tmp_path, monkeypatch, dialect, url):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", dialect, url, "T063_A")
    _table(root, "t1", "a", "Insureds")
    _table(root, "t2", "a", "INSUREDS", "pii")
    s = _store(root)
    assert not precise_for(s, "p.a")
    rows, _ = Tools(s, "p", "2026-12-01").mask("SELECT nm FROM Insureds", "p.a", ["nm"], [["Wangzq"]])
    assert rows == [[MASK]]
    assert field_mask(s, "p.t1_nm")["basis"] == "same_column_name"


def test_dialectless_sqlite_url_is_precise(tmp_path, monkeypatch):
    """沒寫 dialect、網址是 sqlite：精確模式照 sqlite 規則（大小寫不分）→ 兩種寫法同一張表，機密欄遮；別的欄放行。"""
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "", f"sqlite:///{tmp_path / 'x.db'}", "T063_A")
    _table(root, "t1", "a", "Insureds")
    _table(root, "t2", "a", "INSUREDS", "pii")
    write(root, "p/tables/t3.yaml", {"name": "t3", "source": "a", "physical": "other", "grain": "一", "keys": ["id"],
                                     **OK})
    write(root, "p/fields/t3_nm.yaml", {"name": "t3姓名", "table": "t3", "column": "nm", "meaning": "m", **OK})
    s = _store(root)
    assert precise_for(s, "p.a")
    t = Tools(s, "p", "2026-12-01")
    assert t.mask("SELECT nm FROM Insureds", "p.a", ["nm"], [["Wangzq"]])[0] == [[MASK]]
    assert t.mask("SELECT nm FROM other", "p.a", ["nm"], [["ok"]])[0] == [["ok"]]


# ----------------------------------------------------------------- T61V-4：三段名的機密表

def test_catalog_qualified_sensitive_table(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")
    root = tmp_path / "sem"
    write(root, "p/package.yaml", {"description": "x"})
    _src(root, "a", "sqlite", f"sqlite:///{tmp_path / 'x.db'}", "T063_A")
    _table(root, "t1", "a", "ins")
    _table(root, "t2", "a", "cat.main.ins", "pii")
    s = _store(root)
    assert declared_tables(s, "p.a")[("", "ins")] == {"nm": "p.t2_nm"}
    rows, _ = Tools(s, "p", "2026-12-01").mask("SELECT nm FROM ins", "p.a", ["nm"], [["Wangzq"]])
    assert rows == [[MASK]]
    assert field_mask(s, "p.t1_nm")["basis"] == "same_physical_column"

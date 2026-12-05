"""T-019：遮罩第三輪（過度遮罩、star 展開表函式）、資料類錯誤去數字、位元組計算、啟動時檢查資料庫欄位權限、
驗收題不連草稿 Source。VM／VE／VB／VT／VD／VC 的對抗測試在 test_t015_t016_verify.py（已拿掉 xfail）。

PostgreSQL mock（erp_mock）只讀：欄位權限的真實檢查用開發帳號（superuser，讀得到每個欄位），不建角色、不改權限；
「讀不到」的情況用替身（monkeypatch readable_columns）。
"""
import pathlib
from decimal import Decimal

import pytest
import yaml

from semantic_mcp import Store, deploy, sources
from semantic_mcp.governance import Governance
from semantic_mcp.masking import masked_columns
from semantic_mcp.server import Tools
from semantic_mcp.sources import _row_bytes, readable_columns, run, safe_error
from test_generic import PKG, QUESTIONS, library_db
from test_query_safety import sem_masked
from test_t015_safety import _PgErr, _wrapped

ROOT = pathlib.Path(__file__).resolve().parent.parent
PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"


def _pg_ok() -> bool:
    try:
        run(PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


pg = pytest.mark.skipif(not _pg_ok(), reason="PostgreSQL mock 沒有啟動")


# ---------------------------------------------------------------- 過度遮罩（L 題組 C3 run2）

@pytest.mark.parametrize("sql,cols", [
    ("SELECT substr(r.ti003, 1, 6) AS month, SUM(r.ti010) AS amt FROM copti r GROUP BY 1", ["month", "amt"]),
    ("SELECT to_char(to_date(ti003, 'YYYYMMDD'), 'YYYY-MM') AS 月份, SUM(ti010) AS 金額 FROM copti GROUP BY 1",
     ["月份", "金額"]),
    ("SELECT to_char(m, 'YYYYMM') AS month FROM generate_series('2026-06-01'::date, '2026-11-01', '1 month') m",
     ["month"]),
    ("SELECT to_char(m, 'YYYYMM') AS month, COALESCE(SUM(r.ti010), 0) AS amt "
     "FROM generate_series('2026-06-01'::date, '2026-11-01', '1 month') m "
     "LEFT JOIN copti r ON substr(r.ti003, 1, 6) = to_char(m, 'YYYYMM') GROUP BY 1", ["month", "amt"]),
    ("WITH r AS (SELECT substr(ti003, 1, 6) AS month, SUM(ti010) AS amt FROM copti GROUP BY 1), "
     "o AS (SELECT substr(tc003, 1, 6) AS month, SUM(td011 * td008) AS amt FROM coptd JOIN coptc ON tc001 = td001 "
     "GROUP BY 1) SELECT r.month, r.amt, o.amt AS o_amt FROM r JOIN o ON o.month = r.month",
     ["month", "amt", "o_amt"]),
    ("SELECT x, n FROM unnest(ARRAY['202611']) AS u(x), LATERAL (SELECT COUNT(*) AS n FROM copti) c", ["x", "n"]),
])
def test_month_from_non_sensitive_date_not_masked(sql, cols):
    assert masked_columns(sql, "postgresql", {"td011"}, cols) == []


@pytest.mark.parametrize("sql,cols,want", [
    # * 展開了沒欄位清單的受污染表函式：表函式那段全部遮
    ("SELECT * FROM orders, json_each(json_array(amt))", ["doc", "amt", "key", "value", "type"], {1, 2, 3, 4}),
    ("SELECT m.* FROM orders o, generate_series(1, o.amt::int) m", ["m"], {0}),
])
def test_tainted_table_function_star(sql, cols, want):
    assert want <= set(masked_columns(sql, "postgresql", {"amt"}, cols))


def test_month_query_not_masked_on_core(tmp_path):
    if not _pg_ok():
        pytest.skip("PostgreSQL mock 沒有啟動")
    t = Tools(Store(ROOT / "semantics"), "core", today="2026-12-01")
    r = t.query("SELECT substr(ti003, 1, 6) AS month, SUM(ti010) AS amt FROM copti GROUP BY 1 ORDER BY 1")
    assert "error" not in r and "masked" not in r, r
    assert all(str(row[0]).isdigit() for row in r["rows"]), r


# ---------------------------------------------------------------- VE-1：資料類錯誤去數字

@pytest.mark.parametrize("msg,state", [
    ("requested character too large for encoding: 2002080", "54000"),
    ('date field value out of range: 2020-2080-01', "22008"),
    ("index 2080 out of valid range, 0..0", "2202E"),
    ('duplicate key value violates unique constraint "k": Key (id)=(17710.5)', "23505"),
])
def test_data_errors_carry_no_numbers(msg, state):
    out = safe_error(_wrapped(_PgErr(msg, state), "SELECT chr(td011::int + 2000000) FROM coptd"))
    assert f"SQLSTATE {state}" in out
    body = out.split("（SQLSTATE")[0]
    assert not any(ch.isdigit() for ch in body), out


def test_non_data_errors_keep_numbers():
    out = safe_error(_wrapped(_PgErr("function chr(text, integer) does not exist", "42883"), "SELECT 1"))
    assert "42883" in out


# ---------------------------------------------------------------- VB-1：位元組計算

def test_row_bytes_counts_big_values():
    assert _row_bytes([Decimal("9" * 1000)]) >= 1000
    assert _row_bytes([object()]) >= 16
    assert _row_bytes([1, 2.0, None, True]) == 64


# ---------------------------------------------------------------- VT-1：SQLite 字串上限不影響一般查詢、會還原

def test_sqlite_length_limit_restored(tmp_path, monkeypatch):
    import sqlite3
    db = tmp_path / "t.db"
    sqlite3.connect(db).execute("create table t(x int)").connection.commit()
    url = f"sqlite:///{db}"
    monkeypatch.setenv("SEMANTIC_MAX_RESULT_BYTES", "2000000")
    with pytest.raises(sources.QueryTimeout):
        run(url, "SELECT length(hex(zeroblob(3000000)))")
    assert run(url, "SELECT length(hex(zeroblob(10)))")[1] == [(20,)]
    with sources.engine(url).connect() as con:   # 連線回到池子時上限已還原
        raw = con.connection.driver_connection
        assert raw.getlimit(sqlite3.SQLITE_LIMIT_LENGTH) > 2_000_000


# ---------------------------------------------------------------- 驗收題不連草稿 Source（VI-2）

def test_eval_unavailable_checks_may_execute(tmp_path, monkeypatch):
    library_db(tmp_path / "library.db")
    root = tmp_path / "semantics"
    (root / PKG).mkdir(parents=True)
    (root / PKG / "package.yaml").write_text(yaml.safe_dump({"description": "圖書館"}), encoding="utf-8")
    (tmp_path / "eval").mkdir()
    (tmp_path / "eval" / "questions.yaml").write_text(yaml.safe_dump(QUESTIONS, allow_unicode=True), encoding="utf-8")
    g = Governance(root, PKG, user="a")
    r = g.propose("source", "lib_db", {"name": "lib", "type": "database", "dialect": "sqlite",
                                       "url_env": "T019_LIB_URL", "dev_url": "sqlite:///library.db"})
    assert r.get("ok"), r
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("T019_LIB_URL", f"sqlite:///{tmp_path / 'library.db'}")
    called = []
    monkeypatch.setattr("semantic_mcp.governance.run", lambda *a, **k: called.append(a) or ([], []))
    why = g._eval_unavailable()
    assert why and "還沒核可" in why and not called, why
    assert g._eval_unavailable(f"{PKG}.lib_db") is None and called   # 正在核可的那個 Source 可以連


# ---------------------------------------------------------------- 啟動時檢查資料庫欄位權限

def _masked_tools(tmp_path, url_env: str | None = None):
    r = sem_masked(tmp_path)
    if url_env:
        f = r / "core" / "sources" / "db.yaml"
        f.write_text(yaml.safe_dump({**yaml.safe_load(f.read_text(encoding="utf-8")), "url_env": url_env},
                                    allow_unicode=True), encoding="utf-8")
    return Tools(Store(r), "core")


def test_sensitive_fields_lists_physical_columns(tmp_path):
    t = _masked_tools(tmp_path)
    assert deploy.sensitive_fields(t.store, "core.db") == [("orders", "amt", "core.order_amt")]


def test_sensitive_read_check_fails_when_role_can_read(tmp_path, monkeypatch, capsys):
    t = _masked_tools(tmp_path, "T019_DB_URL")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("SEMANTIC_ALLOW_SENSITIVE_READ", "0")
    monkeypatch.setenv("T019_DB_URL", "postgresql+psycopg://x@nowhere/db")
    seen = []

    def fake(url, cols):
        seen.append((url, cols))
        return [("ORDERS", "AMT")]
    monkeypatch.setattr(sources, "readable_columns", fake)
    bad = deploy.check_sensitive_reads(t)
    assert len(bad) == 1 and "orders.amt" in bad[0] and "core.order_amt" in bad[0] and "REVOKE" in bad[0], bad
    assert seen == [("postgresql+psycopg://x@nowhere/db", [("orders", "amt")])]
    monkeypatch.setenv("SEMANTIC_ALLOW_SENSITIVE_READ", "1")      # 明確放行：只警告
    assert deploy.check_sensitive_reads(t) == []
    assert "SEMANTIC_ALLOW_SENSITIVE_READ=1" in capsys.readouterr().err
    monkeypatch.setenv("SEMANTIC_ALLOW_SENSITIVE_READ", "0")
    monkeypatch.setattr(sources, "readable_columns", lambda url, cols: [])   # REVOKE 過：通過
    assert deploy.check_sensitive_reads(t) == []
    monkeypatch.setattr(sources, "readable_columns", lambda url, cols: None)  # SQLite：沒有欄位權限，只警告
    assert deploy.check_sensitive_reads(t) == []
    assert "沒有欄位權限" in capsys.readouterr().err


def test_sensitive_read_check_skipped_in_dev_mode(tmp_path, monkeypatch):
    t = _masked_tools(tmp_path)
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setattr(sources, "readable_columns", lambda url, cols: pytest.fail("開發模式不檢查"))
    assert deploy.check_sensitive_reads(t) == []


def test_sqlite_has_no_column_privileges(tmp_path):
    import sqlite3
    db = tmp_path / "t.db"
    sqlite3.connect(db).execute("create table t(x int)").connection.commit()
    assert readable_columns(f"sqlite:///{db}", [("t", "x")]) is None


@pg
def test_readable_columns_on_postgres():
    got = readable_columns(PG, [("coptd", "td011"), ("coptd", "no_such_col"), ("no_such_table", "x")])
    assert got == [("coptd", "td011")]       # 開發帳號是 superuser：讀得到；不存在的表、欄位不報錯也不列


@pg
def test_startup_refuses_role_that_reads_confidential_columns(tmp_path, monkeypatch):
    """正式模式啟動：core 的 coptd.td011（confidential）開發帳號讀得到 → prepare 失敗、serve 結束碼 2。"""
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    monkeypatch.delenv("SEMANTIC_ALLOW_SENSITIVE_READ", raising=False)
    monkeypatch.setenv("ERP_PG_URL", PG)
    monkeypatch.setenv("SEMANTIC_ROOT", str(ROOT / "semantics"))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "core")
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    with pytest.raises(deploy.StartupError, match="coptd.td011"):
        deploy.prepare(http=False)
    assert deploy.serve(http=False) == deploy.EXIT_CONFIG
    monkeypatch.setenv("SEMANTIC_ALLOW_SENSITIVE_READ", "1")
    tools, *_ = deploy.prepare(http=False)
    assert tools.package == "core"

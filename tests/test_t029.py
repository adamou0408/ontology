"""T-029：T-028 驗收問題修正（T28V-1～3）與方言名稱正規化。只用 SQLite／記憶體 fixture，不連 PG／MySQL。"""
import pytest

from semantic_mcp import Store
from semantic_mcp.entities import Source
from semantic_mcp.server import Tools
from semantic_mcp.sources import clear_privilege_guards, guard, parse_dialect
from semantic_mcp.store import canonical_dialect, norm_sql, source_dialect, sql_comments_ambiguous
from test_store import write
from test_t022 import META, OK
from test_t023 import _rule_store


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _store(tmp_path, src: dict, sql: str | None = None) -> Store:
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", **src, **OK})
    if sql is not None:
        write(r, "s/metrics/ship_qty.yaml", {"name": "出貨量", "source": "a", "uses": ["ship"], "sql": sql, **META})
    return Store(r)


def _tools(tmp_path, src: dict) -> Tools:
    return Tools(_store(tmp_path, src), "s", today="2026-12-01")


def _bound(s: Store) -> bool:
    return any("ship_qty" in str(e) and "no_sample" in str(e) for e in s.errors())


# ---------------------------------------------------------------- T28V-1：自由查詢的規則警告

@pytest.mark.parametrize("sql", ["SELECT ch_qty FROM ch_dan WHERE 1=1 # AND ch_lx = 'N'",
                                 "SELECT 1--1 AS z, ch_qty FROM ch_dan",
                                 "SELECT ch_qty FROM x /*! JOIN ch_dan ON 1=1 */",
                                 "SELECT ch_qty FROM x /*M! JOIN ch_dan ON 1=1 */"])
@pytest.mark.parametrize("src", [{"dev_url": "mysql+pymysql://u:p@h/erp"}, {"dialect": "mysql", "dev_url": "sqlite://"},
                                 {"dialect": " MariaDB ", "dev_url": "sqlite://"}])
def test_rule_warnings_mysql_hidden_table(tmp_path, src, sql):
    assert _tools(tmp_path, src).rule_warnings(sql, "s.a")


def test_tables_in_sql_unparsable_falls_back_to_text(tmp_path):
    t = _tools(tmp_path, {"dev_url": "sqlite://"})
    assert t.tables_in_sql("SELECT ch_qty FROM ch_dan WHERE ((", "s.a") == ["s.ship"]


@pytest.mark.parametrize("src", [{"dev_url": "mysql://h/erp"}, {"dev_url": "sqlite://"},
                                 {"dialect": "postgresql", "dev_url": "sqlite://"}])
def test_rule_warnings_plain_sql(tmp_path, src):
    """一般寫法、條件有寫：不警告；條件沒寫：警告（fallback 不改變正常結果）。"""
    t = _tools(tmp_path, src)
    assert t.rule_warnings("SELECT ch_qty FROM ch_dan WHERE ch_lx = 'N' -- 註解", "s.a") == []
    assert t.rule_warnings("SELECT ch_qty FROM ch_dan", "s.a")


def test_tables_in_sql_string_literal_not_table(tmp_path):
    """解析成功又不歧義時，字串裡的表名照舊不算。"""
    t = _tools(tmp_path, {"dev_url": "sqlite://"})
    assert t.tables_in_sql("SELECT 'ch_dan' AS x FROM y -- ch_dan", "s.a") == []
    assert t.tables_in_sql("SELECT 'x' AS x FROM ch_dan", "s.a") == ["s.ship"]


# ---------------------------------------------------------------- T28V-2：MariaDB /*M!

@pytest.mark.parametrize("dialect", ["mysql", None])
@pytest.mark.parametrize("c", ["/*M! OR 1=1 */", "/*M!100100 OR 1=1 */", "/*!50000 OR 1=1 */"])
def test_executable_comment_ambiguous(dialect, c):
    assert sql_comments_ambiguous(f"SELECT a FROM t WHERE ok = 'Y' {c}", dialect)


@pytest.mark.parametrize("sql", ["SELECT a FROM t /* M! 普通註解 */ WHERE b = 1", "SELECT a FROM t WHERE m = '/*M!x'",
                                 "SELECT a FROM t -- /*M! 在註解裡\nWHERE b = 1"])
def test_mariadb_marker_not_false_positive(sql):
    assert not sql_comments_ambiguous(sql, None)


# ---------------------------------------------------------------- T28V-3：反斜線改變字串邊界

@pytest.mark.parametrize("sql", ["SELECT a FROM x WHERE a = 'p\\' -- ' UNION SELECT b FROM t -- '",
                                 "SELECT a FROM x WHERE a = 'p\\' /* ' UNION SELECT b FROM t /* '",
                                 "SELECT a FROM x WHERE a = \"p\\\" -- \" OR 1=1"])
def test_unknown_dialect_backslash_boundary_ambiguous(sql):
    assert sql_comments_ambiguous(sql, None)
    assert norm_sql("a = 'p'", None) not in norm_sql(sql, None)


@pytest.mark.parametrize("sql", ["SELECT a FROM t WHERE p = 'C:\\dir' AND b = 1", "SELECT a FROM t WHERE p = 'a\\nb' -- 註解",
                                 "SELECT a FROM t WHERE p LIKE 'C:\\temp\\%' AND b = 1", "SELECT a FROM t WHERE p = 'x\\\\y'",
                                 "SELECT a FROM t -- C:\\dir\nWHERE b = 1", "SELECT a FROM t /* 'C:\\' */ WHERE b = 1"])
def test_unknown_dialect_ordinary_backslash_not_ambiguous(sql):
    assert not sql_comments_ambiguous(sql, None)


@pytest.mark.parametrize("dialect", ["sqlite", "postgresql", "mssql"])
def test_explicit_non_mysql_backslash_not_affected(dialect):
    assert not sql_comments_ambiguous("SELECT a FROM t WHERE p = 'C:\\' AND b = 1 -- 註解", dialect)


# ---------------------------------------------------------------- 方言名稱正規化

@pytest.mark.parametrize("raw,want", [("mariadb", "mysql"), ("MySQL", "mysql"), (" mysql ", "mysql"), ("MariaDB", "mysql"),
                                      (" PostgreSQL", "postgresql"), ("SQLite ", "sqlite"), ("", None), ("  ", None),
                                      (None, None)])
def test_canonical_dialect(raw, want):
    assert canonical_dialect(raw) == want


def test_source_dialect_explicit_normalized():
    assert source_dialect(Source(id="a", name="a", type="database", dialect=" MariaDB ", dev_url="sqlite://")) == "mysql"
    assert source_dialect(Source(id="a", name="a", type="database", dialect="  ", dev_url="mysql://h")) == "mysql"


@pytest.mark.parametrize("d", ["mariadb", "MySQL", "mysql "])
def test_explicit_mysql_variants_ambiguity_and_guard(tmp_path, d):
    """寫成 mariadb／MySQL／結尾空白：物件路徑照 mysql 判歧義，guard 也能用（sqlglot 認得）。"""
    assert parse_dialect(d) == "mysql"
    assert guard("SELECT a FROM t WHERE b = 1", d)
    sql = "SELECT ch_qty AS value FROM x # \n JOIN ch_dan c ON 1=1"
    assert _bound(_store(tmp_path, {"dialect": d, "dev_url": "sqlite://"}, sql))

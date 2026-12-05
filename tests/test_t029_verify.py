"""T-029 獨立驗收（verifier）：T28V-1（自由查詢警告用推斷方言、解析失敗／歧義改比原文）、T28V-2（/*M!）、
T28V-3（方言不明時反斜線改變字串邊界才算歧義）、方言名稱正規化是否真的修好，以及剩下的缺口（T29V-n）。
確認未修的問題以 xfail(strict=True) 標記，reason 寫 finding id。只用 SQLite／記憶體 fixture，不碰 PG、不連 MySQL。
"""
import sqlite3
import time

import pytest

from semantic_mcp import Store
from semantic_mcp.entities import Source
from semantic_mcp.server import Tools
from semantic_mcp.sources import clear_privilege_guards, parse_dialect
from semantic_mcp.store import _skeleton, canonical_dialect, norm_sql, source_dialect, sql_comments_ambiguous
from test_store import write
from test_t022 import META, OK
from test_t023 import _rule_store


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _root(tmp_path, src: dict, sql: str | None = None, physical: str | None = None):
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", **src, **OK})
    if physical:
        write(r, "s/tables/ship.yaml", {"name": "出貨", "source": "a", "physical": physical, "grain": "一張", **OK})
    if sql is not None:
        write(r, "s/metrics/ship_qty.yaml", {"name": "出貨量", "source": "a", "uses": ["ship"], "sql": sql, **META})
    return r


def _tools(tmp_path, src: dict, physical: str | None = None) -> Tools:
    return Tools(Store(_root(tmp_path, src, physical=physical)), "s", today="2026-12-01")


def _bound(tmp_path, src: dict, sql: str, physical: str | None = None) -> bool:
    s = Store(_root(tmp_path, src, sql, physical))
    return any("ship_qty" in str(e) and "no_sample" in str(e) for e in s.errors())


MYSQL_URL = {"dev_url": "mysql+pymysql://u:p@h/erp"}
UNKNOWN = {"dev_url": "sqlite://"}


# ====================================================================== T28V-1：自由查詢的規則警告

def test_inferred_mysql_via_url_env_warns(tmp_path, monkeypatch):
    """方言沒寫、url_env 是 MariaDB（dev_url 是 sqlite）：`#` 與 `--1` 藏的表都要警告。"""
    monkeypatch.setenv("T029V_URL", "MariaDB+PyMySQL://u:p@h/erp")
    t = _tools(tmp_path, {"url_env": "T029V_URL", "dev_url": "sqlite://"})
    assert t.rule_warnings("SELECT ch_qty FROM ch_dan WHERE 1=1 # AND ch_lx = 'N'", "s.a")
    assert t.rule_warnings("SELECT 1--1 AS z, ch_qty FROM ch_dan", "s.a")


@pytest.mark.parametrize("src", [MYSQL_URL, {"dialect": "MySQL", "dev_url": "sqlite://"}, UNKNOWN])
@pytest.mark.parametrize("sql", ["SELECT ch_qty FROM x /*!50000 JOIN ch_dan ON 1=1 */",
                                 "SELECT ch_qty FROM x /*M!100100 JOIN ch_dan ON 1=1 */",
                                 "SELECT ch_qty FROM x /*!JOIN ch_dan ON 1=1*/",
                                 "SELECT ch_qty FROM ch_dan WHERE ok = 'Y' /*! OR ch_lx = 'N' */"])
def test_executable_comment_free_query_warns(tmp_path, src, sql):
    assert _tools(tmp_path, src).rule_warnings(sql, "s.a")


@pytest.mark.parametrize("src", [MYSQL_URL, UNKNOWN, {"dialect": "sqlite", "dev_url": "sqlite://"},
                                 {"dialect": "mssql", "dev_url": "sqlite://"}])
def test_unparsable_sql_still_finds_table(tmp_path, src):
    """解析失敗不再回空清單：原文比對表名（fail closed）。"""
    t = _tools(tmp_path, src)
    assert t.tables_in_sql("SELECT ch_qty FROM ch_dan WHERE ((", "s.a") == ["s.ship"]
    assert t.rule_warnings("SELECT ch_qty FROM ch_dan WHERE ((", "s.a")


def test_fallback_only_when_needed(tmp_path):
    """可解析又不歧義：字串、註解、CTE 名稱裡的表名照舊不算（B3）。"""
    t = _tools(tmp_path, MYSQL_URL)
    assert t.tables_in_sql("SELECT 'ch_dan' AS x FROM y -- ch_dan\n", "s.a") == []
    assert t.tables_in_sql("WITH ch_dan AS (SELECT 1 AS ch_qty) SELECT ch_qty FROM ch_dan", "s.a") == []


# ---------------------------------------------------------------------- 正常 SQL 不誤判（各方言）

@pytest.mark.parametrize("src,sql", [
    (MYSQL_URL, "SELECT `c`.ch_qty FROM `ch_dan` AS `c` WHERE ch_lx = 'N' AND d >= '2026-01-01' LIMIT 10, 20"),
    (MYSQL_URL, "SELECT ch_qty FROM ch_dan WHERE ch_lx = 'N' -- 期間\n AND a - -1 > 0"),
    ({"dialect": "postgresql", "dev_url": "sqlite://"},
     "SELECT ch_qty::int FROM erp_x JOIN ch_dan ON true WHERE ch_lx = 'N' AND p = E'a\\'b' AND q = $$x$$"),
    ({"dialect": "sqlite", "dev_url": "sqlite://"}, "SELECT ch_qty FROM ch_dan WHERE ch_lx = 'N' AND p = 'C:\\' -- 註解"),
    ({"dialect": "mssql", "dev_url": "sqlite://"},
     "SELECT TOP 5 [ch_qty] FROM [ch_dan] WITH (NOLOCK) WHERE ch_lx = 'N' AND p = N'C:\\'"),
    (UNKNOWN, "SELECT ch_qty FROM ch_dan WHERE ch_lx = 'N' AND j = '{\"a\":\"b\\\"c\"}' AND p LIKE '%\\_%'"),
    (UNKNOWN, "SELECT ch_qty FROM ch_dan WHERE ch_lx = 'N' AND p = 'x\\\\' -- 結尾是跳脫過的反斜線"),
])
def test_legit_sql_with_condition_no_warning(tmp_path, src, sql):
    t = _tools(tmp_path, src)
    assert t.tables_in_sql(sql, "s.a") == ["s.ship"]
    assert t.rule_warnings(sql, "s.a") == []
    assert t.rule_warnings(sql.replace("ch_lx = 'N'", "ch_lx = 'S'"), "s.a")


# ====================================================================== T28V-2：/*M!

@pytest.mark.parametrize("src", [{"dev_url": "mariadb://h/erp"}, UNKNOWN])
@pytest.mark.parametrize("sql", ["SELECT ch_qty AS value FROM /*M! ch_dan */ x",
                                 "SELECT ch_qty AS value FROM ch_dan WHERE ok = 'Y' /*M!100100 OR 1=1 */ AND ch_lx = 'N'"])
def test_mariadb_exec_comment_object_path(tmp_path, src, sql):
    if "ch_lx" in sql:   # 條件看起來有寫，但 /*M! 讓判斷不了 → 歧義
        assert sql_comments_ambiguous(sql, source_dialect(Source(id="a", name="a", type="database", **src)))
    else:
        assert _bound(tmp_path, src, sql)


@pytest.mark.parametrize("sql", ["SELECT a FROM t WHERE m = `/*M!`", "SELECT a FROM t WHERE m = \"/*M! x\"",
                                 "SELECT a FROM t -- /*M! 在一般註解裡\nWHERE b = 1"])
def test_mariadb_marker_in_quotes_or_comment_not_ambiguous(sql):
    assert not sql_comments_ambiguous(sql, None)


# ====================================================================== T28V-3：反斜線改變字串邊界

@pytest.mark.parametrize("sql", [
    "SELECT ch_qty FROM x WHERE a = 'p\\' -- ' UNION SELECT ch_qty FROM ch_dan -- '",
    "SELECT ch_qty FROM x WHERE a = 'p\\''' UNION SELECT ch_qty FROM ch_dan WHERE 'x' = '",
    "SELECT ch_qty FROM x WHERE a = \"p\\\" /* \" UNION SELECT ch_qty FROM ch_dan /* \"",
])
def test_unknown_dialect_backslash_boundary_binds(tmp_path, sql):
    assert _bound(tmp_path, UNKNOWN, sql.replace("SELECT ch_qty FROM x", "SELECT ch_qty AS value FROM x"))
    assert _tools(tmp_path / "t", UNKNOWN).rule_warnings(sql, "s.a")


@pytest.mark.parametrize("sql", ["SELECT a FROM t WHERE p = 'x\\\\' AND b = 1", "SELECT a FROM t WHERE p = '\\%' AND b = 1",
                                 "SELECT a FROM t WHERE j = '{\"k\":\"v\\\"w\"}'", "SELECT a FROM t WHERE p = '\\\\\\\\server\\share'",
                                 "SELECT `a\\` FROM t WHERE b = 1"])
def test_unknown_dialect_ordinary_backslash_not_ambiguous(sql):
    assert not sql_comments_ambiguous(sql, None)


def test_accepted_tradeoff_trailing_backslash_unknown_only():
    """D-082 接受：方言不明時 'C:\\' 算歧義；明寫非 MySQL 方言不受影響。"""
    sql = "SELECT a FROM t WHERE p = 'C:\\' AND b = 1"
    assert sql_comments_ambiguous(sql, None)
    assert not any(sql_comments_ambiguous(sql, d) for d in ("sqlite", "postgresql", "mssql"))


# ====================================================================== 方言名稱正規化

@pytest.mark.parametrize("raw,want", [("\tMariaDB\n", "mysql"), ("MYSQL", "mysql"), (" PostgreSQL ", "postgresql")])
def test_canonical_whitespace_variants(raw, want):
    assert canonical_dialect(raw) == want


def test_normalized_postgresql_uses_pg_scan():
    """寫成 ' PostgreSQL ' 時照 postgresql 處理（E'' 不算歧義），parse_dialect 也對應到 sqlglot 的 postgres。"""
    d = source_dialect(Source(id="a", name="a", type="database", dialect=" PostgreSQL ", dev_url="sqlite://"))
    assert d == "postgresql" and parse_dialect(" PostgreSQL ") == "postgres"
    sql = "SELECT a FROM t WHERE p = E'x\\'y' AND ch_lx = 'N'"
    assert not sql_comments_ambiguous(sql, d)
    assert norm_sql("ch_lx = 'N'", d) in norm_sql(sql, d)


# ====================================================================== 效能

@pytest.mark.parametrize("sql", ["\\" * 100_000, "'\\" * 50_000, "/*" * 50_000, "--" * 50_000, "'" * 100_000,
                                 ("a = 'C:\\dir' AND " * 7000)[:100_000], ("x\\'y -- \n" * 11_000)[:100_000],
                                 ("/*M!" + "'\\" * 10) * 4000])
def test_skeleton_linear_100k(sql):
    t = time.perf_counter()
    _skeleton(sql, True), _skeleton(sql, False)
    sql_comments_ambiguous(sql, None), sql_comments_ambiguous(sql, "mysql")
    assert time.perf_counter() - t < 1.0


# ====================================================================== 新發現

@pytest.mark.xfail(strict=True, reason="T29V-1：tables_in_sql 用 t.physical 原字串比 sqlglot 的表名，含 schema 或引號的 physical 永遠比不到")
@pytest.mark.parametrize("dialect,physical,sql", [
    ("postgresql", "erp.ch_dan", "SELECT ch_qty FROM erp.ch_dan"),
    ("postgresql", '"erp"."ch_dan"', 'SELECT ch_qty FROM "erp"."ch_dan"'),
    ("mssql", "dbo.ch_dan", "SELECT ch_qty FROM dbo.ch_dan"),
    ("mssql", "[ch_dan]", "SELECT ch_qty FROM [ch_dan]"),
])
def test_schema_qualified_physical_free_query_warns(tmp_path, dialect, physical, sql):
    t = _tools(tmp_path, {"dialect": dialect, "dev_url": "sqlite://"}, physical=physical)
    assert t.tables_in_sql(sql, "s.a") == ["s.ship"]
    assert t.rule_warnings(sql, "s.a")


def test_schema_qualified_physical_object_path_ok(tmp_path):
    """對照組：物件路徑用 _physical_name，同樣的設定會要求規則條件。"""
    assert _bound(tmp_path, {"dialect": "postgresql", "dev_url": "sqlite://"},
                  "SELECT ch_qty AS value FROM erp.ch_dan", physical="erp.ch_dan")


def _sqlite_rows(sql: str):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE ch_dan(ch_qty, ch_lx)")
    c.execute('CREATE TABLE "a--"(x)')
    c.execute("INSERT INTO ch_dan VALUES (1, 'S')")      # 樣品列
    c.execute('INSERT INTO "a--" VALUES (1)')
    return c.execute(sql).fetchall()


@pytest.mark.xfail(strict=True, reason="T29V-2：_scan 不認 [..] 與反引號識別字，裡面的 -- 讓後面的表被當成註解")
@pytest.mark.parametrize("src,sql", [
    ({"dialect": "sqlite", "dev_url": "sqlite://"}, "SELECT ch_qty AS value FROM [a--] JOIN ch_dan c ON 1=1"),
    ({"dialect": "mssql", "dev_url": "sqlite://"}, "SELECT ch_qty AS value FROM [a--] JOIN ch_dan c ON 1=1"),
    ({"dialect": "sqlite", "dev_url": "sqlite://"}, "SELECT ch_qty AS value FROM `a--` JOIN ch_dan c ON 1=1"),
    (UNKNOWN, "SELECT ch_qty AS value FROM `a--` JOIN ch_dan c ON 1=1"),
])
def test_bracket_backtick_ident_hides_table_object_path(tmp_path, src, sql):
    assert _sqlite_rows(sql.replace(" AS value", "")) == [(1,)]       # 真的 SQLite 會讀到 ch_dan（含樣品）
    assert _bound(tmp_path, src, sql)


@pytest.mark.xfail(strict=True, reason="T29V-2：[..]／反引號識別字（別名）裡的文字被當成條件，規則看起來有寫")
@pytest.mark.parametrize("src,sql", [
    ({"dialect": "sqlite", "dev_url": "sqlite://"}, "SELECT ch_qty FROM ch_dan AS [ch_lx = 'N']"),
    ({"dialect": "sqlite", "dev_url": "sqlite://"}, "SELECT ch_qty FROM ch_dan AS `ch_lx = 'N'`"),
    (MYSQL_URL, "SELECT ch_qty FROM ch_dan AS `ch_lx = 'N'`"),
    (UNKNOWN, "SELECT ch_qty FROM ch_dan AS `ch_lx = 'N'`"),
])
def test_quoted_alias_fakes_condition(tmp_path, src, sql):
    assert _sqlite_rows(sql) == [(1,)]                                 # 沒有過濾，樣品列照樣回來
    assert _tools(tmp_path, src).rule_warnings(sql, "s.a")

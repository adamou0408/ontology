"""T-028 獨立驗收（verifier）：T25V-3（方言推斷與方言不明 fail closed）、T25V-4（更多手機寫法）是否真的修好，
以及修法留下的缺口（T28V-n）。確認未修的問題以 xfail(strict=True) 標記，reason 寫 finding id。

只用 SQLite／記憶體 fixture，不碰 PG，不連真的 MySQL（只用 dev_url 字串做推斷）。
"""
import time

import pytest

from semantic_mcp import Store
from semantic_mcp.entities import Source
from semantic_mcp.server import Tools, redact_pii
from semantic_mcp.sources import clear_privilege_guards
from semantic_mcp.store import norm_sql, source_dialect, sql_comments_ambiguous
from test_store import write
from test_t022 import META, OK
from test_t023 import _rule_store


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _src(**kw) -> Source:
    return Source(id="a", name="a", type="database", **kw)


def _store(tmp_path, src: dict, sql: str | None = None) -> Store:
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", **src, **OK})
    if sql is not None:
        write(r, "s/metrics/ship_qty.yaml", {"name": "出貨量", "source": "a", "uses": ["ship"], "sql": sql, **META})
    return Store(r)


def _bound(s: Store) -> bool:
    return any("ship_qty" in str(e) and "no_sample" in str(e) for e in s.errors())


# ====================================================================== T25V-3：方言推斷

@pytest.mark.parametrize("url", ["MYSQL://u:p@h/db", " mysql://h/db", "mysql+aiomysql://h/db", "mysql+mysqldb://h/db",
                                 "MariaDB+PyMySQL://h/db", "mariadb://h"])
def test_infer_mysql_family_case_and_driver(url):
    assert source_dialect(_src(dev_url=url)) == "mysql"


def test_url_env_uppercase_scheme_and_env_beats_sqlite_dev_url(monkeypatch):
    monkeypatch.setenv("T028V_URL", "MySQL+PyMySQL://u:p@h/db")
    assert source_dialect(_src(url_env="T028V_URL", dev_url="sqlite://")) == "mysql"
    monkeypatch.setenv("T028V_URL", "")
    assert source_dialect(_src(url_env="T028V_URL", dev_url="sqlite://")) is None


@pytest.mark.parametrize("url", ["mysqlx://h", "sqlite:///mysql.db", "postgresql://mysql:pw@mysql/mysql",
                                 "mssql+pyodbc://h/db"])
def test_non_mysql_scheme_not_inferred(url):
    """路徑、帳號、主機名裡出現 mysql 都不算；只看 scheme。"""
    assert source_dialect(_src(dev_url=url)) is None


@pytest.mark.parametrize("sql", ["SELECT ch_qty AS value FROM /*! ch_dan */ x",
                                 "SELECT 1--1 AS z, ch_qty AS value FROM ch_dan",
                                 "SELECT ch_qty AS value FROM x # \n JOIN ch_dan c ON 1=1",
                                 "SELECT ch_qty AS value FROM x WHERE a = 'it\\'s' --\nUNION SELECT ch_qty FROM ch_dan"])
@pytest.mark.parametrize("url", ["MYSQL://u:p@h/erp", "mariadb+mariadbconnector://h/erp"])
def test_object_path_inferred_mysql_binds_rule(tmp_path, url, sql):
    """方言沒寫、dev_url 是 MySQL 系（含大寫、驅動寫法）：T24V-2 的四種藏表寫法都要求規則條件。"""
    assert _bound(_store(tmp_path, {"dev_url": url}, sql))


def test_object_path_inferred_mysql_plain_sql_ok(tmp_path):
    s = _store(tmp_path, {"dev_url": "mysql://h/erp"}, "SELECT ch_qty AS value FROM ch_dan WHERE ch_lx = 'N' -- 註解")
    assert s.errors() == [], s.errors()


@pytest.mark.parametrize("sql", ["SELECT a FROM t WHERE ok = 'Y' --1 OR 1=1", "SELECT a FROM t WHERE ok = 'Y' --\tx--y",
                                 "SELECT a FROM t WHERE ok = 'Y' /*!50000 OR 1=1 */"])
def test_unknown_dialect_condition_cannot_be_faked(sql):
    """方言不明：--1、/*!版本號 之後的條件不能讓規則成立；但 `--<tab>` 是真註解，後面的 --y 不影響。"""
    got = norm_sql(sql, None)
    if "\t" in sql:
        assert norm_sql("ok = 'Y'", None) in got
    else:
        assert norm_sql("ok = 'Y'", None) not in got


@pytest.mark.parametrize("sql", ["SELECT a - -1 FROM t", "SELECT a - - 1 FROM t", "SELECT a FROM t WHERE m = 'x--y'",
                                 "SELECT a FROM t WHERE m LIKE '%--%'", "SELECT `a--b` FROM t", "SELECT \"x/*!y\" FROM t",
                                 "SELECT a FROM t -- 註解 --1 /*! x */\nWHERE b = 1", "SELECT a FROM t --\r\nWHERE b = 1",
                                 "SELECT a FROM t --\tx", "SELECT a FROM t /* --1 */ WHERE b = 1",
                                 "SELECT a FROM t WHERE p = 'C:\\dir' AND b = 1", "SELECT a FROM #tmp WHERE b = 1",
                                 "SELECT a FROM t WHERE d = '2026-01-01' -- 日期"])
def test_unknown_dialect_legit_sql_not_ambiguous(sql):
    assert not sql_comments_ambiguous(sql, None)


@pytest.mark.parametrize("dialect", ["sqlite", "postgresql", "mssql"])
def test_explicit_non_mysql_dialect_not_affected(dialect):
    assert not sql_comments_ambiguous("SELECT a FROM t --TODO 之後再改\nWHERE b = 1", dialect)
    assert not sql_comments_ambiguous("SELECT a FROM t /*! hint */", dialect if dialect != "mssql" else "postgresql")


# ---------------------------------------------------------------- T28V-1：自由查詢的規則警告沒用推斷出的方言

def _tools(tmp_path, src: dict) -> Tools:
    return Tools(_store(tmp_path, src), "s", today="2026-12-01")


@pytest.mark.parametrize("sql", ["SELECT ch_qty FROM ch_dan WHERE 1=1 # AND ch_lx = 'N'",
                                 "SELECT 1--1 AS z, ch_qty FROM ch_dan"])
def test_rule_warnings_explicit_mysql_warns(tmp_path, sql):
    """對照組：Source 明寫 mysql 時，自由查詢會警告漏了規則。"""
    assert _tools(tmp_path, {"dialect": "mysql", "dev_url": "sqlite://"}).rule_warnings(sql, "s.a")


@pytest.mark.xfail(strict=True, reason="T28V-1：tables_in_sql 仍只看 Source.dialect，推斷成 mysql 時 # 解析失敗、--1 被當註解，"
                                       "找不到表就不警告")
@pytest.mark.parametrize("sql", ["SELECT ch_qty FROM ch_dan WHERE 1=1 # AND ch_lx = 'N'",
                                 "SELECT 1--1 AS z, ch_qty FROM ch_dan"])
def test_rule_warnings_inferred_mysql_warns(tmp_path, sql):
    assert _tools(tmp_path, {"dev_url": "mysql+pymysql://u:p@h/erp"}).rule_warnings(sql, "s.a")


# ---------------------------------------------------------------- T28V-2：MariaDB 的 /*M! 可執行註解

@pytest.mark.xfail(strict=True, reason="T28V-2：MariaDB 的 /*M! … */ 會執行，但只認 /*!，藏在裡面的表不要求規則條件")
@pytest.mark.parametrize("sql", ["SELECT ch_qty AS value FROM /*M! ch_dan */ x",
                                 "SELECT ch_qty AS value FROM /*M!100100 ch_dan */ x"])
def test_mariadb_executable_comment_binds_rule(tmp_path, sql):
    assert _bound(_store(tmp_path, {"dev_url": "mariadb://h/erp"}, sql))


@pytest.mark.xfail(strict=True, reason="T28V-2：/*M! 在 mysql 與方言不明時都不算歧義")
@pytest.mark.parametrize("dialect", ["mysql", None])
def test_mariadb_executable_comment_ambiguous(dialect):
    assert sql_comments_ambiguous("SELECT a FROM t WHERE ok = 'Y' /*M! OR 1=1 */", dialect)


# ---------------------------------------------------------------- T28V-3：方言不明時反斜線改變字串邊界

def test_backslash_hidden_table_binds_rule_when_mysql_known(tmp_path):
    """對照組：網址看得出是 MySQL 時，同一段 SQL 會要求規則條件。"""
    sql = "SELECT ch_qty AS value FROM x WHERE a = 'p\\' -- ' UNION SELECT ch_qty FROM ch_dan -- '"
    assert _bound(_store(tmp_path, {"dev_url": "mysql://h/erp"}, sql))


@pytest.mark.xfail(strict=True, reason="T28V-3：方言不明且網址看不出是 MySQL 時，'p\\' 讓 MySQL 與標準的字串邊界不同，"
                                       "標準解讀當成 -- 註解的那段在 MySQL 會執行，藏表不算歧義")
def test_unknown_dialect_backslash_hidden_table_binds_rule(tmp_path):
    sql = "SELECT ch_qty AS value FROM x WHERE a = 'p\\' -- ' UNION SELECT ch_qty FROM ch_dan -- '"
    assert _bound(_store(tmp_path, {"dev_url": "sqlite://"}, sql))


# ====================================================================== T25V-4：手機

@pytest.mark.parametrize("text", ["0912−345−678", "手機:0912.345.678。", "+886−912−345−678", "886-9-1234-5678",
                                  "+886.9.1234.5678", "09１２.３４５.６７８", "電話 0912‐345‐678", "+886 9-1234-5678"])
def test_mobile_formats_masked(text):
    out = redact_pii(text)
    assert "［電話］" in out and "345" not in out and "1234" not in out, out


@pytest.mark.parametrize("text", ["10.0.0.1", "192.168.0.912", "IP 10.9.123.45", "v1.09.123.456", "版本 09.12.345",
                                  "金額 0.912.345.678", "2009.12.31", "2026.09.12−2026.10.12", "9.123.456.789",
                                  "1.234.567.890", "單號 SO20260912345678", "價格 912.345.678", "經緯 25.0912345,121.5678",
                                  "0912.34567", "PO-0912-345", "2009.123.456", "時間 09:12:34.567", "886.912.345",
                                  "+886 9 1234 567", "比率 0.912 0.345 0.678", "數量 0912 件", "20260912.345.678",
                                  "區間 20261101−20261130", "IP 0.9.12.34"])
def test_no_false_positive_amount_date_ip_version(text):
    assert redact_pii(text) == text


@pytest.mark.parametrize("unit", ["886 ", "886 9 ", "+886.", "09.", "0912−", "..", "0.9", "+8869", "1.2.3.4.", "−9"])
def test_redact_linear_time_adversarial(unit):
    text = (unit * (500_000 // len(unit) + 1))[:500_000]
    t0 = time.perf_counter()
    redact_pii(text)
    assert time.perf_counter() - t0 < 2.0

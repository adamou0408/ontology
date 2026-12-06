"""T-082（T69-1，D-154）：MySQL 系方言下，欄位也計入運算式巢狀上限（200 層）。
MariaDB 10.11 上 DECIMAL 欄位的 price+price+…（約 450 項）會讓伺服器當掉；guard 看不出欄位型別，
所以欄位與常數都計入上限，只保留「純整數常數串」不受限。PostgreSQL、SQLite、MSSQL 不走這個檢查（不變）。
"""
import pytest
import sqlglot

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

MARIA_DEFAULT = "STRICT_TRANS_TABLES,ERROR_FOR_DIVISION_BY_ZERO,NO_AUTO_CREATE_USER,NO_ENGINE_SUBSTITUTION"
MYSQLISH = [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"), ("mysql", "ANSI"),
            ("mysql", MARIA_DEFAULT), ("mysql", None), ("mariadb", ""), (None, None)]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _res(sql, dialect="mysql", mode=""):
    try:
        guard(sql, dialect, mode)
        return "PASS"
    except RejectedSQL as e:
        return str(e)


@pytest.fixture
def full_parses(monkeypatch):
    calls = []
    plain = sqlglot.parse
    monkeypatch.setattr(sources.sqlglot, "parse", lambda *a, **k: calls.append(1) or plain(*a, **k))
    return calls


# T-069 實測會當機的 DECIMAL 欄位長串（450、500 項）與同形狀的變體
COLUMN_CRASHERS = [
    "SELECT " + "+".join(["price"] * 450) + " AS v FROM t069_dec",
    "SELECT " + "+".join(["price"] * 500) + " AS v FROM t069_dec",
    "SELECT " + "-".join(["price"] * 450) + " AS v FROM t069_dec",
    "SELECT " + "*".join(["price"] * 450) + " AS v FROM t069_dec",
    "SELECT 1" + "+price" * 449 + " AS v FROM t069_dec",
    "SELECT " + "+".join(["t.price"] * 450) + " FROM t069_dec t",
    "SELECT 1 FROM t069_dec WHERE price = " + "+".join(["price"] * 300),
    "SELECT " + " - ".join(["x"] * 3_000) + " FROM t",
    "SELECT 1 - -a" + " - - b" * 2_000 + " FROM t",
]


@pytest.mark.parametrize("sql", COLUMN_CRASHERS)
@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_column_chain_rejected(sql, dialect, mode):
    assert "運算式過長" in _res(sql, dialect, mode)


def test_backquoted_column_chain_rejected():
    sql = "SELECT `localtime`" + " + `localtime`" * 450 + " FROM t"
    assert all("運算式過長" in _res(sql, d, m) for d, m in MYSQLISH if d)


@pytest.mark.parametrize("sql", ["SELECT " + "+".join(["1"] * 450), "SELECT " + "*".join(["1"] * 450),
                                 "SELECT " + "-".join(["7"] * 3_000), "SELECT 1" + " - -2" * 2_000,
                                 "SELECT " + "+".join(["1"] * 450) + " FROM t"])
@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_pure_integer_chain_still_passes(sql, dialect, mode):
    assert _res(sql, dialect, mode) == "PASS"


@pytest.mark.parametrize("sql", ["SELECT " + "+".join(["price"] * 190) + " FROM t",       # 200 層以內照常
                                 "SELECT " + "+".join(["(" + "+".join(["price"] * 100) + ")"] * 4) + " FROM t",
                                 "SELECT 1 FROM t WHERE " + " OR ".join(f"a = b{i}" for i in range(400)),
                                 "SELECT " + ", ".join(f"c{i}" for i in range(2_000)) + " FROM t"])
@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_short_or_flat_column_expressions_pass(sql, dialect, mode):
    assert _res(sql, dialect, mode) == "PASS"


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite", "mssql"])
def test_other_dialects_unchanged(dialect):
    assert _res("SELECT " + "+".join(["price"] * 450) + " FROM t", dialect, None) == "PASS"


@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), ("mariadb", "")])
def test_long_column_chain_rejected_without_full_parse(full_parses, dialect, mode):
    """T-042 快速路徑認得的長欄位串（MySQL 把 SELECT 1 --x\\n×25000 讀成 1 - -x - -x …）直接拒絕，不建整棵語法樹，
    訊息和整段解析相同。"""
    sql = ("SELECT 1 " + "--x\n" * 25_000)[:100_000]
    assert "運算式過長" in _res(sql, dialect, mode)
    assert full_parses == []


@pytest.mark.parametrize("sql", ["SELECT 1 " + "--x\n" * 24_000, "SELECT " + "x-" * 49_996 + "x",
                                 "SELECT - -a" + " - - +b" * 12_000, "SELECT 1" + " + x - 2" * 12_000])
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), (None, None)])
def test_fast_path_rejection_same_as_full_parse(monkeypatch, sql, dialect, mode):
    fast = _res(sql, dialect, mode)
    with monkeypatch.context() as m:
        m.setattr(sources, "_plain_chain", lambda toks, dia: False)
        slow = _res(sql, dialect, mode)
    assert fast == slow
    assert fast != "PASS"


def test_comment_lines_in_postgres_still_pass():
    """PostgreSQL 把 --x 讀成註解：不是運算串，照常放行。"""
    sql = "SELECT 1 " + "--x\n" * 24_000
    assert _res(sql, "postgresql", None) == "PASS"


@pytest.mark.parametrize("n,want,parsed", [(196, "PASS", False),     # 最多 195 + 4 層：快速路徑放行
                                           (198, "REJ", True),       # 197 層＋最多 4 個負號：不確定，整段解析判定（201 層）
                                           (203, "REJ", False)])     # 至少 202 層：快速路徑直接拒絕
def test_fast_path_boundary_with_unary_signs(monkeypatch, full_parses, n, want, parsed):
    """快速路徑（≥ 1000 個 token）上的邊界：每個運算元前有 4 個負號，n 個運算元最深 n-1+4 層。"""
    sql = "SELECT - - - -x" + " - - - - -x" * (n - 1)
    fast = _res(sql, "mysql", "")
    assert (fast == "PASS") == (want == "PASS") and bool(full_parses) is parsed
    with monkeypatch.context() as m:
        m.setattr(sources, "_plain_chain", lambda toks, dia: False)
        assert _res(sql, "mysql", "") == fast

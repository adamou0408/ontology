"""T-087（T82V-1，D-169）：MySQL 系方言下，「純整數常數串」不受 200 層上限的例外只給 18 位數以內的整數
（BIGINT 範圍內）。超過 18 位的整數（例如 23 位數）MySQL 當成 DECIMAL 運算，和 DECIMAL 欄位長串同樣會讓伺服器當掉，
所以當成非整數、計入上限。PostgreSQL、SQLite、MSSQL 不走這個檢查（不變）。
另補非 MySQL 方言的欄位長串邊界例（T82V-3）。
"""
import pytest
import sqlglot

from semantic_mcp import sources
from semantic_mcp.sources import RejectedSQL, guard

MARIA_DEFAULT = "STRICT_TRANS_TABLES,ERROR_FOR_DIVISION_BY_ZERO,NO_AUTO_CREATE_USER,NO_ENGINE_SUBSTITUTION"
MYSQLISH = [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"), ("mysql", "ANSI"),
            ("mysql", MARIA_DEFAULT), ("mysql", None), ("mariadb", ""), (None, None)]
OTHERS = ["postgresql", "sqlite", "mssql"]

D18 = "9" * 18                     # BIGINT 範圍內最長的位數
D19 = "1" + "0" * 18               # 19 位數：超出白名單
D23 = "12345678901234567890123"    # T82V-1 的 23 位數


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


def _chains(num):
    return ["SELECT " + "+".join([num] * 450),                   # 整段解析（_mysql_depth_check）
            "SELECT " + "*".join([num] * 450) + " FROM t",
            "SELECT 1" + f"+{num}" * 449,                        # 混一個短整數
            "SELECT " + " - ".join([num] * 3_000),               # 快速路徑（_chain_depth）
            "SELECT 1" + f" - -{num}" * 2_000]


@pytest.mark.parametrize("sql", _chains(D23) + _chains(D19))
@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_big_integer_chain_rejected(sql, dialect, mode):
    assert "運算式過長" in _res(sql, dialect, mode)


@pytest.mark.parametrize("sql", _chains(D18) + _chains("1"))
@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_bigint_range_integer_chain_still_passes(sql, dialect, mode):
    assert _res(sql, dialect, mode) == "PASS"


@pytest.mark.parametrize("sql", ["SELECT " + "+".join([D23] * 190),             # 200 層以內照常
                                 "SELECT " + "+".join([D23] * 5) + "+" + "+".join(["1"] * 445)])
@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_few_big_integers_depth(sql, dialect, mode):
    """大整數只有少數幾個時：深度由它們所在的子樹決定。第二例左結合，前 5 項在最深處，整串仍超過上限 → 拒絕。"""
    want_reject = sql.count(D23) == 5
    assert ("運算式過長" in _res(sql, dialect, mode)) is want_reject


@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), ("mariadb", "")])
def test_long_big_integer_chain_rejected_without_full_parse(full_parses, dialect, mode):
    assert "運算式過長" in _res("SELECT " + " - ".join([D23] * 3_000), dialect, mode)
    assert full_parses == []


@pytest.mark.parametrize("num", [D23, D18])
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), (None, None)])
def test_fast_path_same_as_full_parse(monkeypatch, num, dialect, mode):
    sql = "SELECT " + " - ".join([num] * 3_000)
    fast = _res(sql, dialect, mode)
    with monkeypatch.context() as m:
        m.setattr(sources, "_plain_chain", lambda toks, dia: False)
        assert _res(sql, dialect, mode) == fast


@pytest.mark.parametrize("sql", _chains(D23))
@pytest.mark.parametrize("dialect", OTHERS)
def test_big_integer_chain_other_dialects_unchanged(sql, dialect):
    assert _res(sql, dialect, None) == "PASS"


# T82V-3：非 MySQL 方言的欄位長串邊界（200 層上下、快速路徑與整段解析）都照舊放行
@pytest.mark.parametrize("n", [200, 201, 202, 450, 3_000])
@pytest.mark.parametrize("dialect", OTHERS)
def test_column_chain_boundary_other_dialects(n, dialect):
    assert _res("SELECT " + "+".join(["price"] * n) + " FROM t", dialect, None) == "PASS"
    assert _res("SELECT " + " - ".join(["t.price"] * n) + " FROM t", dialect, None) == "PASS"


@pytest.mark.parametrize("n,want", [(201, "PASS"), (202, "REJ")])
@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mariadb", "")])
def test_column_chain_boundary_mysqlish_contrast(n, want, dialect, mode):
    """對照組：同一串在 MySQL 系方言的 200 層邊界（n 項 → n-1 層）。"""
    got = _res("SELECT " + "+".join(["price"] * n) + " FROM t", dialect, mode)
    assert (got == "PASS") == (want == "PASS")

"""T-037 獨立驗收：T36V-1（NUL）、T36V-2（系統 schema 名稱的 Unicode 把戲）、T36V-3，以及 T-037 新增的兩條快捷路徑
（讀法不明時沒有反斜線／雙引號就合併讀法；SQL 全是 ASCII 時跳過非 ASCII 檢查）不會改變判定。"""
import inspect
import random
import time

import pytest

import semantic_mcp.sources as S
from semantic_mcp.sources import RejectedSQL, guard

MYSQLISH = [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"), ("mysql", "ANSI"),
            ("mysql", "NO_BACKSLASH_ESCAPES,ANSI_QUOTES"), ("mysql", None), ("mysql", "ORACLE"),
            ("mariadb", ""), ("mariadb", None), (None, None)]
OTHERS = [("postgresql", None), ("mssql", None), ("sqlite", None)]
ALL = MYSQLISH + OTHERS
UNKNOWN_READING = [("mysql", None), ("mysql", "ORACLE"), ("mariadb", None)]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _rejected(sql, dialect, mode=None) -> bool:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL:
        return True
    return False


# ====================================================================== T36V-1 NUL：任何位置、任何方言

NUL_SQL = [
    "\x00", "SELECT 1\x00", "SELECT 1 \x00 ", "SELECT\x00 1", "SELECT `a\x00b` FROM t", "SELECT N'a\x00' FROM t",
    "SELECT _utf8mb4'\x00' FROM t", "SELECT 1 FROM t # \x00\n", "SELECT /*+ \x00 */ 1 FROM t", "SELECT \"a\x00\" FROM t",
    "SELECT [a\x00] FROM t", "SELECT 1 FROM t WHERE a = :p\x00", "SELECT 1 FROM information_schema.processlist\x00 p",
    "SELECT 1 FROM mysql.user\x00", "SELECT 'a\\'\x00' FROM t", "SELECT 1 FROM t;\x00", "SELECT 1\n\n\x00\n",
]


@pytest.mark.parametrize("sql", NUL_SQL)
@pytest.mark.parametrize("dialect,mode", ALL)
def test_nul_anywhere_rejected(sql, dialect, mode):
    assert _rejected(sql, dialect, mode), (sql, dialect, mode)


def test_nul_line_number_and_long_input():
    with pytest.raises(RejectedSQL, match="第 3 行含 NUL"):
        guard("SELECT 1\n\n\x00\n", "mysql", "")
    assert _rejected("SELECT 1 FROM t WHERE a IN (" + "1," * 49_000 + "1)\x00", "mysql", None)


# ====================================================================== T36V-2 Unicode 把戲 × mysqlish 全讀法

SPOOF_REFS = [
    "information_schema.prócesslist", "information_schema.processlist‍", "information_schema.​processlist",
    "information_schema.ｐｒｏｃｅｓｓｌｉｓｔ", "information_schema.processli̇st", "information_schema.proceﬆlist",
    "information_schema.prоcesslist", "information_schema.innodb_trx ", "information_schema.innodb_trx　x",
    "information_schema.innodb_Krx", "information_schema.ﬁles", "information_schema.İNNODB_LOCK_WAITS",
    "information_schema.connection_control_faıled_login_attempts", "İNFORMATION_SCHEMA.PROCESSLIST",
    "informatıon_schema.processlist", "ınformation_schema.innodb_trx", "INFORMATİON_SCHEMA.USER_PRİVILEGES",
    "myſql.user", "ſys.session", "performance_ſchema.threads", "`ınformation_schema`.`processlist`",
    "information_schema . processlıst", "information_schema/**/.processlıst", "information_schema -- c\n.processlıst",
    "mysql.ｕｓｅｒ", "sys.x$processlist​", "performance_schema.threadś",
]
FORMS = ["SELECT * FROM {}", "SELECT 1 FROM t JOIN {} ON 1 = 1", "SELECT * FROM (SELECT * FROM {}) d",
         "SELECT 1 FROM t WHERE EXISTS (SELECT 1 FROM {})", "SELECT 1 UNION ALL SELECT 1 FROM {}"]


@pytest.mark.parametrize("ref", SPOOF_REFS)
@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_unicode_spoofed_system_names_rejected(ref, dialect, mode):
    for form in FORMS:
        sql = form.format(ref)
        if "-- c" in sql and dialect is None:
            continue   # 通用方言的 -- 註解斷行不影響結論，其他讀法已涵蓋
        assert _rejected(sql, dialect, mode), (sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_three_part_column_spoofs_rejected(dialect, mode):
    # 註：全 ASCII 的三段欄名 mysql.user.host（FROM 沒有那張表）放行，T-037 之前就如此；欄位參照要表在 FROM 裡，不是存取途徑
    for sql in ("SELECT information_schema.processlist.ınfo FROM t", "SELECT myſql.user.hoſt FROM t",
                "SELECT x FROM t WHERE ſys.session.conn_id​ = 1", "SELECT information_schema.prócesslist.info FROM t"):
        assert _rejected(sql, dialect, mode), (sql, dialect, mode)


# ====================================================================== T36V-3

@pytest.mark.parametrize("dialect,mode", MYSQLISH)
def test_connection_control_more_forms(dialect, mode):
    for sql in ("SELECT 1 FROM t JOIN information_schema.connection_control_failed_login_attempts c ON 1 = 1",
                "SELECT * FROM (SELECT * FROM INFORMATION_SCHEMA.Connection_Control_Failed_Login_Attempts) d",
                "SELECT 1 FROM t WHERE EXISTS (SELECT 1 FROM information_schema . connection_control_failed_login_attempts)"):
        assert _rejected(sql, dialect, mode), (sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", UNKNOWN_READING)
def test_connection_control_hidden_by_backslash_reading(dialect, mode):
    assert _rejected("SELECT '\\' FROM information_schema.connection_control_failed_login_attempts -- '", dialect, mode)


# ====================================================================== 快捷路徑：判定和「每種讀法都掃、一律折疊」完全相同

def _variant(old: str, new: str, name: str):
    src = inspect.getsource(S._guard)
    assert old in src, f"_guard 原始碼變了，找不到 {old!r}；請更新本測試"
    ns = dict(S.__dict__)
    exec(compile(src.replace(old, new).replace("def _guard(", f"def {name}("), name, "exec"), ns)
    return ns[name]


_READINGS_OLD = """readings = [known] if known else list(dict.fromkeys(
            (bs if "\\\\" in body else True, ansi if '"' in body else False) for bs, ansi in _ALL_READINGS))"""
FRAGS = ["SELECT", " ", "1", "a", "t", "`", "``", "'", "''", "N'x'", "_utf8mb4'x'", "_binary'x'", "X'41'", "b'1'",
         "#", "--", "-- ", "--x", "/*", "*/", "/*+", "/*!", "\n", "sleep(1)", "FROM", "mysql.user", "processlist",
         "information_schema.innodb_trx", "for update", "INTO OUTFILE '/x'", ";", ",", "(", ")", "1.e1FROM", ".5x",
         "-", "sys.", "q'[x]'", "$$", "[", "]", "@", "?", ":p", "e'x'", "U&'x'", "\r", "\t", "\x0b", "　",
         " ", "ı", "ſ", "İ", "K", "訂單", "`客戶`"]


def _corpus(seed: int, n: int):
    rng = random.Random(seed)
    for _ in range(n):
        sql = "SELECT " + "".join(rng.choice(FRAGS) for _ in range(rng.randint(1, 12)))
        if rng.random() < 0.3:
            sql += " FROM " + rng.choice(["t", "mysql.user", "information_schema.innodb_trx", "`a#b`", "t -- x\n"])
        yield sql


def _verdict(fn, sql, dialect, mode):
    try:
        fn(sql, dialect, mode)
        return "PASS"
    except Exception:  # noqa: BLE001  guard() 把所有錯誤都當拒絕
        return "REJ"


def test_merged_readings_equal_all_readings_without_backslash_or_dquote():
    full = _variant(_READINGS_OLD, "readings = [known] if known else list(_ALL_READINGS)", "_guard_all_readings")
    diffs = [(sql, d, m) for sql in _corpus(3701, 2500) for d, m in UNKNOWN_READING + [(None, None)]
             if _verdict(S._guard, sql, d, m) != _verdict(full, sql, d, m)]
    assert not diffs, diffs[:5]


def test_ascii_fast_path_equal_always_fold():
    fold = _variant("fold = mysqlish and not body.isascii()", "fold = mysqlish", "_guard_always_fold")
    diffs = []
    for sql in _corpus(3702, 2500):
        sql = sql.encode("ascii", "ignore").decode()
        for d, m in MYSQLISH:
            if _verdict(S._guard, sql, d, m) != _verdict(fold, sql, d, m):
                diffs.append((sql, d, m))
    assert not diffs, diffs[:5]


@pytest.mark.parametrize("sql", list(_corpus(3703, 400)))
def test_scan_identical_across_readings_without_backslash_or_dquote(sql):
    # 快捷路徑的前提：沒有 \ 與 " 時，三種讀法的掃描、數字黏字、-- 黏字結果都一樣
    outs = [(S._mysql_scan(sql, bs, ansi), S._num_glue(sql, bs, ansi), S._dash_glued(sql, bs, ansi))
            for bs, ansi in S._ALL_READINGS]
    assert all(o == outs[0] for o in outs), outs


# ====================================================================== 合法查詢（含中文）不誤擋

LEGIT = [
    "SELECT 欄.column_name FROM information_schema.columns AS 欄 WHERE 欄.table_name = '訂單'",
    "SELECT information_schema.columns.column_name FROM information_schema.columns WHERE table_name = '客戶'",
    "SELECT 名稱 FROM 客戶 WHERE 備註 = 'information_schema.processlıst'",
    "SELECT 名稱 FROM 客戶 WHERE 備註 LIKE '%\\_%' AND 名稱 <> '王'",
    "SELECT k.名稱 FROM 銷售.客戶 k JOIN 銷售.訂單 d ON d.客戶編號 = k.編號",
    "SELECT 銷售.客戶.名稱 FROM 銷售.客戶",
    "SELECT mysql.名稱, sys.金額 FROM 帳號 mysql JOIN 金流 sys ON mysql.id = sys.id",
    "SELECT 名稱 FROM 客戶 /* 說明：information_schema.表 */",
    "SELECT 'İstanbul' AS 城市, 'Kelvin' AS 單位 FROM 客戶",
    "SELECT ınfo FROM ſys_log",
    "SELECT * FROM 銷售.information_schema_備份",
    "SELECT 報表.sys.名稱 FROM 報表.sys",
]


@pytest.mark.parametrize("sql", LEGIT)
@pytest.mark.parametrize("dialect,mode", MYSQLISH + OTHERS)
def test_legit_non_ascii_not_blocked(sql, dialect, mode):
    assert not _rejected(sql, dialect, mode), (sql, dialect, mode)


@pytest.mark.parametrize("dialect,mode", [("mysql", ""), ("mysql", None), ("mariadb", None), ("postgresql", None),
                                          ("sqlite", None), ("mssql", None)])
def test_legit_with_double_quotes(dialect, mode):
    # 雙引號讓讀法不明時要分 ANSI_QUOTES：中文欄名照樣放行
    assert not _rejected('SELECT 名稱 AS "客戶名稱" FROM 客戶 WHERE 備註 = \'王小明\'', dialect, mode)


# ====================================================================== 效能：反斜線＋非 ASCII（三種讀法＋折疊都走到）

SLOW = ["SELECT '\\\\' AS a, " + "o.金額 + " * 11_000 + "1 FROM 銷售.訂單 o",
        "SELECT \"x\", " + "information_schema.名稱," * 3_000 + "1",
        "SELECT " + "`欄\\\\`," * 14_000 + "1 FROM t"]


@pytest.mark.parametrize("sql", SLOW)
@pytest.mark.parametrize("dialect,mode", [("mysql", None), ("mariadb", None), (None, None)])
def test_backslash_non_ascii_100k_under_two_seconds(sql, dialect, mode):
    t = time.perf_counter()
    _rejected(sql[:100_000], dialect, mode)
    assert time.perf_counter() - t < 2.0


# ====================================================================== 新發現

@pytest.mark.xfail(strict=True, reason="T37V-1：讀法不明時，另一種讀法（反斜線／ANSI_QUOTES）下字串外的系統 schema "
                                       "非 ASCII 名稱只靠 _RISKY_PHRASES 正規式（re.I 只等同 ı／ſ／İ／K），"
                                       "T36V-2 的「非 ASCII 一律拒絕」沒有套用")
@pytest.mark.parametrize("sql,dialect,mode", [
    ("SELECT '\\' FROM information_schema.prócesslist -- '", "mysql", None),
    ("SELECT '\\' FROM information_schema.ínnodb_trx -- '", "mariadb", None),
    ('SELECT "\\" FROM information_schema.usér_privileges -- "', "mysql", "ORACLE"),
])
def test_t37v1_alternate_reading_non_ascii_system_name(sql, dialect, mode):
    assert _rejected(sql, dialect, mode)

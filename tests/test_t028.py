"""T-028：T25V-3（方言沒寫時從網址推斷、推斷不到就把 MySQL 特有註解算歧義）與 T25V-4（更多手機寫法）。

只用 SQLite／記憶體 fixture，不碰 PG。redact_pii 的改動用上一版做 10 萬筆以上隨機差異比對（KNOWHOW 2026-12-05）。
"""
import random
import re
import time
import unicodedata

import pytest

from semantic_mcp import Store
from semantic_mcp import server as server_mod
from semantic_mcp.entities import Source
from semantic_mcp.server import redact_pii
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


# ====================================================================== T25V-3：方言推斷

def _src(**kw) -> Source:
    return Source(id="a", name="a", type="database", **kw)


@pytest.mark.parametrize("url", ["mysql://u:p@h/db", "mysql+pymysql://u:p@h/db", "mariadb://h/db",
                                 "MariaDB+mariadbconnector://h/db"])
def test_source_dialect_from_dev_url_mysql_family(url):
    assert source_dialect(_src(dev_url=url)) == "mysql"


def test_source_dialect_from_url_env(monkeypatch):
    monkeypatch.setenv("T028_DB_URL", "mysql+pymysql://u:p@h/db")
    assert source_dialect(_src(url_env="T028_DB_URL", dev_url="sqlite://")) == "mysql"


@pytest.mark.parametrize("url", ["sqlite://", "sqlite:///x.db", "postgresql://h/db", "", "not a url"])
def test_source_dialect_other_urls_not_inferred(url):
    """非 MySQL 系的網址不推斷（dev_url 與正式庫可能不同種），回 None，走「方言不明」的 fail closed。"""
    assert source_dialect(_src(dev_url=url)) is None


def test_source_dialect_explicit_wins():
    assert source_dialect(_src(dialect="postgresql", dev_url="mysql://h/db")) == "postgresql"
    assert source_dialect(None) is None


@pytest.mark.parametrize("sql", ["SELECT a FROM /*! t */ x", "SELECT 1--1 FROM t", "SELECT a FROM t WHERE b = 1 --"])
def test_unknown_dialect_mysql_constructs_ambiguous(sql):
    assert sql_comments_ambiguous(sql, None)
    assert sql_comments_ambiguous(sql, "")


@pytest.mark.parametrize("sql", ["SELECT a FROM t -- 註解\nWHERE b = 1", "SELECT a FROM t /* 一般註解 */",
                                 "SELECT a - -1 FROM t", "SELECT '#' FROM t", "SELECT a FROM t WHERE m <> '--'",
                                 "SELECT a FROM t WHERE m = '/*! x */'", "SELECT \"a--b\" FROM t",
                                 "SELECT a FROM t /* 1--1 */ WHERE b = 1"])
def test_unknown_dialect_plain_sql_not_ambiguous(sql):
    assert not sql_comments_ambiguous(sql, None)


def test_unknown_dialect_backslash_string_then_double_dash():
    """MySQL 把 'it\\'s' 當一個字串，之後的 --1 不是註解；兩種字串解讀都要試。"""
    assert sql_comments_ambiguous("SELECT a FROM t WHERE m = 'it\\'s' --1 OR 1=1", None)


def test_known_non_mysql_dialect_unchanged():
    """有寫方言（sqlite／postgresql）時，--1 照該方言是註解，不因這次修改變成歧義。"""
    assert not sql_comments_ambiguous("SELECT 1--1 FROM t", "sqlite")
    assert not sql_comments_ambiguous("SELECT 1--1 FROM t", "postgresql")


def test_unknown_dialect_rule_condition_after_double_dash_not_counted():
    sql = "SELECT a FROM t WHERE ok = 'Y' --1 OR 1=1"
    assert norm_sql("ok = 'Y'", None) not in norm_sql(sql, None)
    assert norm_sql("ok = 'Y'", "sqlite") in norm_sql(sql, "sqlite")      # 明寫 sqlite 時 --1 是註解，條件確實在


def _mysql_url_store(tmp_path, sql: str):
    r = _rule_store(tmp_path, "SELECT th_qty FROM kh_th")
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", "dev_url": "mysql+pymysql://u:p@h/erp", **OK})
    write(r, "s/metrics/ship_qty.yaml", {"name": "出貨量", "source": "a", "uses": ["ship"], "sql": sql, **META})
    return Store(r)


def test_store_dialect_of_infers_mysql(tmp_path):
    s = _mysql_url_store(tmp_path, "SELECT ch_qty AS value FROM ch_dan WHERE ch_lx = 'N'")
    assert s.dialect_of("s.ship_qty") == "mysql"
    assert s.errors() == [], s.errors()


@pytest.mark.parametrize("sql", ["SELECT ch_qty AS value FROM x # \n JOIN ch_dan c ON 1=1",
                                 "SELECT ch_qty AS value FROM /*! ch_dan */ x"])
def test_mysql_url_without_dialect_hidden_table_binds_rule(tmp_path, sql):
    """Source 沒寫方言但 dev_url 是 MySQL：# 與 /*! 也照 MySQL 算歧義，規則條件照樣要求。"""
    s = _mysql_url_store(tmp_path, sql)
    assert any("ship_qty" in str(e) and "no_sample" in str(e) for e in s.errors()), s.errors()


# ====================================================================== T25V-4：手機寫法

@pytest.mark.parametrize("text", ["手機 0912−345−678", "手機 0912.345.678", "+886 9 1234 5678", "+886-9-1234-5678",
                                  "+886.912.345.678", "886 9 1234 5678", "手機0912−345678", "+886 9.1234.5678"])
def test_more_phone_formats_masked(text):
    out = redact_pii(text)
    assert "［電話］" in out and "1234" not in out and "345" not in out, out


@pytest.mark.parametrize("text", ["金額 1.234.567", "日期 2026.12.05", "2026.09.12", "版本 0.912.345", "v09.123.456.789",
                                  "單號 PO0912.345", "09.1234.5678", "0912.34", "期間 2026.11.01−2026.11.30",
                                  "+886 9 123 4567", "1−234−567−890", "3.14159265358979"])
def test_dot_and_minus_no_new_false_positive(text):
    assert redact_pii(text) == text


# ---------------------------------------------------------------- 與上一版的隨機差異比對

_OLD_SEP = r"[-\s‐-―]"
_OLD_MOBILE = re.compile(rf"(?<!\d)(?:\+?886{_OLD_SEP}?|0)9\d{{2}}{_OLD_SEP}?\d{{3}}{_OLD_SEP}?\d{{3}}(?!\d)")
_OLD_PATTERNS = tuple((_OLD_MOBILE, tag) if pat is server_mod._MOBILE else (pat, tag)
                      for pat, tag in server_mod._PII_PATTERNS)


def _old_redact(text: str) -> str:
    """T-028 之前的 redact_pii：只有手機樣式不同，其他規則與這一版共用。"""
    norm = unicodedata.normalize("NFKC", text)
    out = norm
    for pat, tag in _OLD_PATTERNS:
        if pat is server_mod._EMAIL and "@" not in out:
            continue
        out = pat.sub(tag, out)
    return text if out == norm else out


def test_old_patterns_really_differ():
    assert any(p is server_mod._MOBILE for p, _ in server_mod._PII_PATTERNS)
    assert _old_redact("手機 0912.345.678") == "手機 0912.345.678"
    assert _old_redact("手機 0912-345-678") == redact_pii("手機 0912-345-678")


# 手機樣式的寬鬆超集（獨立於實作）：+886／886／0 之後接 9 與 8 位數字，數字之間最多夾一個任意非數字字元
_PHONE_LIKE = re.compile(r"(?:886|0)\D?9(?:\D?\d){8}")

_ALPHABET = ("0123456789" * 6 + "0099" * 3 + "..--  −−+~,/" + "‐―" + "ABPOSaeo" + "()@:" + "金額號期")


def _rand_text(rng: random.Random) -> str:
    kind = rng.random()
    if kind < 0.5:
        return "".join(rng.choice(_ALPHABET) for _ in range(rng.randint(1, 40)))
    if kind < 0.65:   # 金額（千分位用 . 或 ,）
        sep = rng.choice(".,")
        return sep.join(str(rng.randint(0, 999)).zfill(3 if i else 1) for i in range(rng.randint(1, 6)))
    if kind < 0.8:    # 日期、日期區間
        d = f"{rng.randint(1990, 2030)}{rng.choice('.-/')}{rng.randint(1, 12):02d}{rng.choice('.-/')}{rng.randint(1, 31):02d}"
        return d + (rng.choice(["−", "~", "-", " "]) + d if rng.random() < 0.4 else "")
    if kind < 0.9:    # 單號：前綴加 8～16 位數字，中間可能有點或空白
        digits = "".join(rng.choice("0123456789") for _ in range(rng.randint(8, 16)))
        cut = rng.randint(1, len(digits) - 1)
        return rng.choice(["PO", "SO", "單號 ", ""]) + digits[:cut] + rng.choice([".", " ", "−", ""]) + digits[cut:]
    # 長得像手機但位數或開頭不對
    head = rng.choice(["09", "08", "9", "+886", "886", "+885", "0"])
    groups = [str(rng.randint(0, 99999)).zfill(rng.randint(1, 5)) for _ in range(rng.randint(1, 4))]
    return head + "".join(rng.choice(".−- ") + g for g in groups)


def test_randomized_differential_against_previous_version():
    """不含手機樣式的字串：新舊版輸出完全相同（沒有新增的誤遮）。含手機樣式的字串：差異只會是多遮了［電話］。"""
    rng = random.Random(20261205)
    clean = changed = 0
    while clean < 120_000:
        s = _rand_text(rng)
        old, new = _old_redact(s), redact_pii(s)
        if not _PHONE_LIKE.search(unicodedata.normalize("NFKC", s)):
            clean += 1
            assert new == old, (s, old, new)
        elif new != old:
            changed += 1
            assert new.count("［電話］") > old.count("［電話］"), (s, old, new)
    assert changed > 0                       # 隨機產生器確實碰到了新寫法


# ---------------------------------------------------------------- 線性時間

@pytest.mark.parametrize("unit", ["0912.345.678 ", "9" * 50 + ".", "0.9.1.2.", "+886 9 1234 ", "1−2−3−4−",
                                  "4111 1111 1111 1111 ", "a1.", "0" * 1000])
def test_redact_pii_linear_time(unit):
    text = (unit * (500_000 // len(unit) + 1))[:500_000]
    t0 = time.perf_counter()
    redact_pii(text)
    assert time.perf_counter() - t0 < 2.0

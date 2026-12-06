"""T-055：T-049 驗收問題 T49V-1～3 的修正（依表精確遮罩）。安全優先：追不到就照名稱層級多遮。

- T49V-1：CTE 名依方言識別字規則比對（PG 加引號區分大小寫；sqlite／PG 只對 ASCII 轉小寫）
- T49V-2：非 RECURSIVE 的 WITH 中，引用自己或同層排在後面的 CTE：PG 指實體表；sqlite 同層可見
- T49V-3：profile 依資料庫實際表名（等同加引號）對宣告；小寫撞名的表回錯誤、不混在一起取樣
"""
import pytest

from semantic_mcp.governance import Governance
from semantic_mcp.masking import _ident, declared_tables, masked_columns
from semantic_mcp.server import Tools
from semantic_mcp.sources import Tables
from sqlglot import exp
from test_t046 import PG_ADMIN, PG_NAMES, _package

import os as _os  # T-079
_SFX = f"_{_os.getpid()}"   # T-079：PG 庫名／角色名加行程唯一後綴，多個 pytest 行程同時跑不互撞

PG_DB = f"t055_case{_SFX}"   # 本測試自己的資料庫
AG, INS = ("", "ag"), ("", "ins")
TABLES = {AG: {}, INS: {"nm": "p.ins_nm"}}   # ag.nm 不機密、ins.nm 機密


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")
    monkeypatch.setenv("SEMANTIC_MASK_PRECISE", "1")


def _m(sql, d, tables=TABLES, cols=("nm",)):
    return masked_columns(sql, d, {"nm"}, list(cols), tables)


# ------------------------------------------------------------ T49V-1

def test_ident_folds_ascii_only():
    assert _ident(exp.to_identifier("Agents"), "sqlite") == "agents"
    assert _ident(exp.to_identifier("Ägents"), "sqlite") == "Ägents"          # sqlite 不折非 ASCII
    assert _ident(exp.to_identifier("Ägents"), "postgres") == "Ägents"
    assert _ident(exp.to_identifier("Agents", quoted=True), "postgres") == "Agents"
    assert _ident(exp.to_identifier("Agents", quoted=True), "sqlite") == "agents"


@pytest.mark.parametrize("sql,d,want", [
    ('WITH "Ins" AS (SELECT nm FROM ag) SELECT nm FROM ins', "postgres", [0]),     # 引號 CTE ≠ 未加引號表
    ('WITH "ins" AS (SELECT nm FROM ag) SELECT nm FROM INS', "postgres", []),      # 未加引號轉小寫 = "ins"
    ('WITH Ins AS (SELECT nm FROM ag) SELECT nm FROM "ins"', "postgres", []),
    ('WITH "Ins" AS (SELECT nm FROM ag) SELECT nm FROM "Ins"', "postgres", []),
    ('WITH Ins AS (SELECT nm FROM ag) SELECT nm FROM ins', "sqlite", []),          # sqlite ASCII 不分大小寫
    ('WITH "Ins" AS (SELECT nm FROM ag) SELECT nm FROM ins', "sqlite", []),
    ('WITH Ins AS (SELECT nm FROM ag) SELECT nm FROM ins', "mysql", [0]),          # 其他方言大小寫不同：說不準 → 遮
    ('WITH ins AS (SELECT nm FROM ag) SELECT nm FROM ins', "mysql", []),
])
def test_cte_name_case_by_dialect(sql, d, want):
    assert _m(sql, d) == want, (sql, d)


def test_non_ascii_declared_tables_are_distinct():
    t = {("", "Ä"): {}, ("", "ä"): {"nm": "p.x"}}
    for d in ("sqlite", "postgres"):
        assert _m("SELECT nm FROM Ä", d, t) == [], d
        assert _m("SELECT nm FROM ä", d, t) == [0], d


def test_name_level_whole_row_case_mismatch():
    """名稱層級（開關關閉）也照方言判斷 CTE：PG 讀實體表 insureds 的整列，不能當成乾淨的 CTE。"""
    sql = 'WITH "Insureds" AS (SELECT 1 AS x) SELECT i FROM insureds i'
    assert masked_columns(sql, "postgres", {"nm"}, ["i"]) == [0]
    assert masked_columns('WITH insureds AS (SELECT 1 AS x) SELECT i FROM insureds i', "postgres", {"nm"}, ["i"]) == []


# ------------------------------------------------------------ T49V-2

@pytest.mark.parametrize("sql,d,want", [
    # 前面的 CTE 引用同層排在後面的同名 CTE：PG 指實體表 ag（不機密）；sqlite 指 CTE → ins（機密）
    ("WITH a AS (SELECT nm FROM ag), ag AS (SELECT nm FROM ins) SELECT nm FROM a", "postgres", []),
    ("WITH a AS (SELECT nm FROM ag), ag AS (SELECT nm FROM ins) SELECT nm FROM a", "sqlite", [0]),
    ("WITH a AS (SELECT nm FROM ins), ins AS (SELECT nm FROM ag) SELECT nm FROM a", "postgres", [0]),   # 驗收重現
    ("WITH a AS (SELECT nm FROM ins), ins AS (SELECT nm FROM ag) SELECT nm FROM a", "sqlite", []),
    ("WITH a AS (SELECT nm FROM ins), ins AS (SELECT nm FROM ag) SELECT nm FROM a", "mysql", [0]),
    # 引用排在前面的：各方言都是 CTE
    ("WITH ins AS (SELECT nm FROM ag), a AS (SELECT nm FROM ins) SELECT nm FROM a", "postgres", []),
    # 引用自己（沒寫 RECURSIVE）：PG 指實體表；sqlite 是遞迴 → 說不準 → 遮
    ("WITH ins AS (SELECT nm FROM ins) SELECT nm FROM ins", "postgres", [0]),
    ("WITH ag AS (SELECT nm FROM ag) SELECT nm FROM ag", "postgres", []),
    ("WITH ag AS (SELECT nm FROM ag) SELECT nm FROM ag", "sqlite", [0]),
    # 巢狀子查詢裡的前向引用一樣照規則
    ("WITH a AS (SELECT nm FROM (SELECT nm FROM ins) q), ins AS (SELECT nm FROM ag) SELECT nm FROM a",
     "postgres", [0]),
])
def test_same_with_visibility(sql, d, want):
    assert _m(sql, d) == want, (sql, d)


def test_name_level_whole_row_forward_reference():
    sql = "WITH a AS (SELECT i FROM insureds i), insureds AS (SELECT 1 AS x) SELECT i FROM a"
    assert masked_columns(sql, "postgres", {"nm"}, ["i"]) == [0]


# ------------------------------------------------------------ T49V-3

def test_tables_case_clash_recorded():
    t = Tables()
    t.add("agents", "nm", "text")
    t.add("Agents", "nm", "text")
    t.add("pols", "x", "text")
    assert t.clash == {"agents"} and t.real["agents"] == "agents"


@pytest.fixture(scope="module")
def pg_case_url():
    psycopg = pytest.importorskip("psycopg")
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            con.execute(f"DROP DATABASE IF EXISTS {PG_DB} WITH (FORCE)")      # 只動本測試自己的資料庫
            con.execute(f"CREATE DATABASE {PG_DB}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    url = f"postgresql://dev:dev@localhost/{PG_DB}"
    n = PG_NAMES
    with psycopg.connect(url, autocommit=True) as con:
        con.execute(f"create table {n['agt']}({n['aid']} text, {n['name']} text, {n['region']} text)")
        con.execute(f"insert into {n['agt']} values ('A1','Chou','N')")
        con.execute(f"create table {n['ins']}({n['iid']} text, {n['name']} text)")
        con.execute(f"insert into {n['ins']} values ('I1','Wang')")
        con.execute(f"create table {n['pol']}({n['pid']} text, {n['aid']} text, {n['amt']} numeric)")
        con.execute('create table "Extra"(nm text)')                  # 未宣告、名字有大寫（不撞名）
        con.execute("insert into \"Extra\" values ('SECRET_ONLY')")
    return url


def test_profile_real_case_table_not_declared(tmp_path, pg_case_url):
    s = _package(tmp_path / "sem", pg_case_url, "postgresql", PG_NAMES)
    t = Tools(s, "p", "2026-12-01")
    assert "nm" in t.sensitive_columns("p.db", "Agents")             # 實際名 "Agents" ≠ 宣告的 agents
    assert t.sensitive_columns("p.db", "agents") == {}                # 宣告的 agents：nm 不機密
    assert declared_tables(s, "p.db")[("", "insureds")] == {"nm": "p.ins_name"}


def test_profile_case_clash_is_error(tmp_path, pg_case_url):
    psycopg = pytest.importorskip("psycopg")
    with psycopg.connect(pg_case_url, autocommit=True) as con:
        con.execute('create table if not exists "Agents"(nm text)')
        con.execute("delete from \"Agents\"")
        con.execute("insert into \"Agents\" values ('SECRET_UPPER')")
    try:
        root = tmp_path / "sem"
        _package(root, pg_case_url, "postgresql", PG_NAMES)
        g = Governance(root, "p", user="alice")
        for name in ("Agents", "agents"):
            pr = g.profile("db", name, ["nm"])
            assert "error" in pr and "SECRET_UPPER" not in str(pr), (name, pr)
        pr = g.profile("db", "Extra", ["nm"])                    # 沒撞名：可以 profile，但依名稱層級遮
        assert "error" not in pr and "SECRET_ONLY" not in str(pr) and pr["columns"][0]["masked"], pr
    finally:
        with psycopg.connect(pg_case_url, autocommit=True) as con:
            con.execute('drop table if exists "Agents"')

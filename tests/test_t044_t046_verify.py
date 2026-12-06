"""T-044／T-046 獨立驗收（eval/runs/2026-12-06-t044-t046-verify.md）。所有寫入都在 tmp_path；PG 只動自建的 v4446_verify 庫。

T-044：expect 不符一定紅、不能被繞過、容差邊界、鑑別力訊息。
T-046：同一實體欄經 get、query、fanout、compute（group_by／filters／top）、profile 遮罩一致；query 各種繞法（SQLite 中文欄名、
PG 英文欄名）都遮。

xfail(strict=True) 的是驗收發現的缺陷（T44V-n／T46V-n）：修好後會 XPASS 變紅，提醒拿掉標記。
"""
import copy
import json
import sqlite3
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import MASK, Computer
from semantic_mcp.evaluation import expect_problem, match, no_discrimination
from semantic_mcp.governance import Governance
from semantic_mcp.masking import field_mask
from semantic_mcp.server import Tools
from semantic_mcp.sources import clear_privilege_guards
from test_governance import QUESTIONS, gov, setup
from test_store import write

# ====================================================================== T-044


@pytest.fixture
def root(tmp_path):
    r = setup(tmp_path)
    assert Store(r).errors() == []
    return r


def _one(tmp_path, gold: str, expect, naive: str = "SELECT 424242"):
    """只有一題的題目檔：gold 用常數 SQL，精確控制 gold 的結果形狀。"""
    qs = copy.deepcopy(QUESTIONS)
    q = qs["questions"][0]
    q.update({"gold": gold, "naive": naive})
    if expect is not ...:
        q["expect"] = expect
    qs["questions"] = [q]
    write(tmp_path, "eval/questions.yaml", qs)


def _red(root) -> bool:
    ev = gov(root).evaluate()
    return ev["gold_ok"] is False and ev["score"] == "0/1"


@pytest.mark.parametrize("gold,expect", [
    ("SELECT 130", "1"),                                   # 數字
    ("SELECT 130", 131),                                   # 數字（YAML int），0.76%
    ("SELECT 52, -73225.25", "52 / 73225.25"),             # 多值、負號
    ("SELECT -5", "5"),                                    # 負數
    ("SELECT 'APAC'", "EMEA"),                             # 文字
    ("SELECT '2026-01-01'", "2026-01-02"),                 # 日期（文字）
    ("SELECT NULL", "0"),                                  # NULL 不等於 0
    ("SELECT 0.125", "12.5"),                              # 百分比 vs 小數
    ("SELECT 1300", "1.3e2"),                              # 科學記號
    ("SELECT 'A', 1 UNION ALL SELECT 'B', 3", "A / 1 / B / 2"),   # 多列其中一值錯
    ("SELECT 1 UNION ALL SELECT 2", "1 / 2 / 3"),          # 個數不同
])
def test_wrong_expect_is_red(root, tmp_path, gold, expect):
    _one(tmp_path, gold, expect)
    assert _red(root)


@pytest.mark.parametrize("gold,expect", [
    ("SELECT 130", "130"), ("SELECT 130", 130), ("SELECT 1300", "1.3e3"), ("SELECT -73225.25", "-73225.25"),
    ("SELECT 81931.00", "81,931"), ("SELECT 'APAC', 3", "APAC / 3"),
    ("SELECT 'A', 1 UNION ALL SELECT 'B', 2", "B / 2 / A / 1"),        # 多列不計順序
    ("SELECT '2026-01-01'", "2026-01-01"),
])
def test_right_expect_is_green(root, tmp_path, gold, expect):
    _one(tmp_path, gold, expect)
    ev = gov(root).evaluate()
    assert ev["gold_ok"] and ev["score"] == "1/1", ev


def test_yaml_date_expect_matches(root, tmp_path):
    """expect 寫成 YAML 日期（不加引號，載入成 date 物件）仍可比對。"""
    import datetime
    _one(tmp_path, "SELECT '2026-01-01'", datetime.date(2026, 1, 1))
    assert gov(root).evaluate()["score"] == "1/1"


@pytest.mark.parametrize("expect", ["", "   ", [], {"a": 130}, True, " / "])
def test_expect_cannot_be_bypassed(root, tmp_path, expect):
    """空字串、只有空白、空清單、型別不同都不能讓錯的 gold 被當成相符。"""
    _one(tmp_path, "SELECT 130", expect)
    assert _red(root)


def test_no_expect_key_is_not_checked(root, tmp_path):
    _one(tmp_path, "SELECT 130", ...)
    assert gov(root).evaluate()["score"] == "1/1"


@pytest.mark.parametrize("expect,ok", [
    ("199", True),      # |199-200|/200 = 0.5% 正好在邊界（<=）
    ("201", True),      # 1/201 = 0.4975%
    ("198.9", False),   # 0.55%
    ("201.1", False),   # 0.547%
    ("-199", False),    # 號不同
])
def test_tolerance_boundary(root, tmp_path, expect, ok):
    _one(tmp_path, "SELECT 200", expect)
    assert (gov(root).evaluate()["score"] == "1/1") is ok


def test_discrimination_message_within_tolerance(root, tmp_path):
    _one(tmp_path, "SELECT 1000", "1000", naive="SELECT 1002.4")
    ev = gov(root).evaluate()
    (p,) = ev["gold_problems"]
    assert "差距 0.24% 小於容差 0.5%" in p and "結果相同" not in p, p
    _one(tmp_path, "SELECT 1000", "1000", naive="SELECT 1000")
    (p,) = gov(root).evaluate()["gold_problems"]
    assert "結果相同" in p


# ---------------------------------------------------------------- T-044 缺陷（xfail strict）

@pytest.mark.xfail(strict=True, reason="T44V-1：多列不計順序時把整個結果攤平成一袋值比對，列內配對（哪個區域配哪個數）不見了")
def test_t44v1_swapped_pairs_must_be_red(root, tmp_path):
    _one(tmp_path, "SELECT 'A', 1 UNION ALL SELECT 'B', 2", "A / 2 / B / 1")   # A 配 2、B 配 1：答案錯
    assert _red(root)


@pytest.mark.xfail(strict=True, reason="T44V-2：文字結果看起來像數字時轉成 float 比，代碼 '007' 與 expect 7 被當成相符")
def test_t44v2_code_text_with_leading_zero():
    assert expect_problem("7", [("007",)]) is not None


@pytest.mark.xfail(strict=True, reason="T44V-3：_gap 依位置比，欄序／列序不同或接近 0 時算出 50%、100% 卻寫「小於容差 0.5%」")
@pytest.mark.parametrize("gold,naive", [
    ([(1, 2)], [(2, 1)]),                           # 同一列欄序不同（match 不看欄序）
    ([(100,), (200,)], [(200.5,), (100,)]),         # 列序不同
    ([(0.0,)], [(0.0000004,)]),                     # 接近 0：落在 1e-6 絕對下限
])
def test_t44v3_gap_message_never_exceeds_tolerance(gold, naive):
    assert match(gold, naive)
    msg = no_discrimination(gold, naive)
    pct = float(msg.split("差距 ")[1].split("%")[0]) if "差距 " in msg else 0.0
    assert pct <= 0.5, msg


@pytest.mark.xfail(strict=True, reason="T44V-3：列序不同又有文字欄時 _gap 回 None，容差內的差異被說成「結果相同」")
def test_t44v3_reordered_within_tolerance_not_called_identical():
    gold, naive = [("A", 100), ("B", 200)], [("B", 200.5), ("A", 100)]
    assert match(gold, naive)
    assert "結果相同" not in no_discrimination(gold, naive)


# ====================================================================== T-046

OK = {"status": "approved"}
META = {"definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], **OK}
PG_ADMIN = "postgresql://dev:dev@localhost/postgres"
PG_DB = "v4446_verify"

SQ = {"agt": "業務員", "ins": "被保險人", "pol": "保單", "aid": "業務員代號", "iid": "證號", "pid": "保單號碼",
      "name": "姓名", "region": "區域", "amt": "保費"}
PG = {"agt": "agents", "ins": "insureds", "pol": "pols", "aid": "agt_id", "iid": "ins_id", "pid": "pol_no",
      "name": "nm", "region": "region", "amt": "prem"}
SECRETS = ["周俊翰zq", "林雅婷zq", "王小明zq", "Chouzq", "Linzq", "Wangzq"]


@pytest.fixture(autouse=False)
def _guards(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    clear_privilege_guards()
    yield
    clear_privilege_guards()


def _leaks(obj) -> list[str]:
    txt = json.dumps(obj, ensure_ascii=False, default=str)
    return [s for s in SECRETS if s in txt]


def _pkg(root: Path, url: str, dialect: str, n: dict, second_source: bool = False) -> Store:
    """業務員、被保險人都有「姓名」欄，只有被保險人的標 pii；指標 保費 可依業務員姓名分組；函式 names 輸出業務員姓名。"""
    write(root, "p/package.yaml", {"description": "x"})
    write(root, "p/sources/db.yaml", {"name": "db", "type": "database", "dialect": dialect, "url_env": "V4446_URL",
                                      "dev_url": url, **OK})
    write(root, "p/tables/agents.yaml", {"name": "業務員", "source": "db", "physical": n["agt"], "grain": "一位",
                                         "keys": [n["aid"]], **OK})
    write(root, "p/tables/insureds.yaml", {"name": "被保險人", "source": "db", "physical": n["ins"], "grain": "一位",
                                           "keys": [n["iid"]], **OK})
    write(root, "p/tables/pols.yaml", {"name": "保單", "source": "db", "physical": n["pol"], "grain": "一張",
                                       "keys": [n["pid"]], **OK})
    for t in ("agtid", "pname"):
        write(root, f"p/types/{t}.yaml", {"name": t, **OK})

    def fld(i, table, col, **kw):
        write(root, f"p/fields/{i}.yaml", {"name": i, "table": table, "column": col, "meaning": "m", **kw, **OK})
    fld("agt_id", "agents", n["aid"], semantic_type="agtid")
    fld("agt_name", "agents", n["name"])
    fld("agt_region", "agents", n["region"])
    fld("ins_name", "insureds", n["name"], sensitivity="pii")
    write(root, "p/metrics/premium.yaml", {
        "name": "保費", "source": "db", "uses": ["pols"],
        "sql": f"SELECT p.{n['pid']} AS pid, p.{n['aid']} AS {n['aid']}, p.{n['amt']} AS value FROM {n['pol']} p",
        "outputs": [{"column": "pid"}, {"column": n["aid"], "type": "agtid"}, {"column": "value"}], **META})
    write(root, "p/functions/names.yaml", {
        "name": "names", "source": "db", "sql": f"select {n['name']} as who, {n['aid']} from {n['agt']} where {n['aid']} in :ids",
        "params": [{"name": "ids", "type": "agtid"}],
        "outputs": [{"column": "who", "type": "pname"}, {"column": n["aid"], "type": "agtid"}], **OK})
    if second_source:    # T46V-1：同一個實體資料庫再註冊成另一個 Source
        write(root, "p/sources/db2.yaml", {"name": "db2", "type": "database", "dialect": dialect,
                                           "url_env": "V4446_URL2", "dev_url": url, **OK})
        write(root, "p/tables/agents2.yaml", {"name": "業務員2", "source": "db2", "physical": n["agt"], "grain": "一位",
                                              "keys": [n["aid"]], **OK})
        fld("agt2_name", "agents2", n["name"])
    s = Store(root)
    assert s.errors() == [], s.errors()
    return s


def _sqlite_db(tmp_path: Path) -> str:
    n = SQ
    con = sqlite3.connect(tmp_path / "v.db")
    con.executescript(f"""
        create table {n['agt']}({n['aid']} text, {n['name']} text, {n['region']} text);
        insert into {n['agt']} values ('A1','周俊翰zq','北'),('A2','林雅婷zq','南');
        create table {n['ins']}({n['iid']} text, {n['name']} text);
        insert into {n['ins']} values ('I1','王小明zq');
        create table {n['pol']}({n['pid']} text, {n['aid']} text, {n['amt']} real);
        insert into {n['pol']} values ('P1','A1',100),('P2','A1',50),('P3','A2',70);
    """)
    con.commit()
    con.close()
    return f"sqlite:///{tmp_path / 'v.db'}"


@pytest.fixture(scope="module")
def pg_url():
    psycopg = pytest.importorskip("psycopg")
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            con.execute(f"DROP DATABASE IF EXISTS {PG_DB} WITH (FORCE)")      # 只動本測試自建的庫
            con.execute(f"CREATE DATABASE {PG_DB}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    url = f"postgresql://dev:dev@localhost/{PG_DB}"
    n = PG
    with psycopg.connect(url, autocommit=True) as con:
        con.execute(f"create table {n['agt']}({n['aid']} text, {n['name']} text, {n['region']} text)")
        con.execute(f"insert into {n['agt']} values ('A1','Chouzq','N'),('A2','Linzq','S')")
        con.execute(f"create table {n['ins']}({n['iid']} text, {n['name']} text)")
        con.execute(f"insert into {n['ins']} values ('I1','Wangzq')")
        con.execute(f"create table {n['pol']}({n['pid']} text, {n['aid']} text, {n['amt']} numeric)")
        con.execute(f"insert into {n['pol']} values ('P1','A1',100),('P2','A1',50),('P3','A2',70)")
    return url


@pytest.fixture
def sqlite_pkg(tmp_path, _guards):
    root = tmp_path / "sem"
    return _pkg(root, _sqlite_db(tmp_path), "sqlite", SQ), root, SQ


@pytest.fixture
def pg_pkg(tmp_path, pg_url, _guards):
    root = tmp_path / "sem"
    return _pkg(root, pg_url, "postgresql", PG), root, PG


# 兩種方言都要遮：{a}=業務員表 {n}=姓名欄 {k}=代號欄 {i}=被保險人表 {p}=保單表
COMMON_SQL = [
    "SELECT {k}, {n} FROM {a}",
    "SELECT {n} AS x FROM {a}",
    'SELECT "{n}" FROM {a}',
    "SELECT UPPER({n}) FROM {a}",
    "SELECT {n} || '' FROM {a}",
    "SELECT CAST({n} AS TEXT) FROM {a}",
    "SELECT CASE WHEN 1=1 THEN {n} END FROM {a}",
    "SELECT COALESCE({n}, 'x') FROM {a}",
    "SELECT substr({n}, 1, 2) FROM {a}",
    "SELECT x FROM (SELECT {n} AS x FROM {a}) s",
    "WITH c AS (SELECT {n} AS y FROM {a}) SELECT y FROM c",
    "WITH c(z) AS (SELECT {n} FROM {a}) SELECT z FROM c",
    "SELECT {k} FROM {a} UNION ALL SELECT {n} FROM {a}",
    "SELECT * FROM {a}",
    "SELECT q.* FROM {a} q",
    "SELECT * FROM (SELECT * FROM {a}) s",
    "SELECT o.{p_id}, q.{n} FROM {p} o JOIN {a} q ON q.{k} = o.{k}",
    "SELECT first_value({n}) OVER (ORDER BY {k}) FROM {a}",
    "SELECT min({n}), max({n}) FROM {a}",
    "SELECT (SELECT {n} FROM {a} b WHERE b.{k} = q.{k}) FROM {a} q",
    "SELECT {n} FROM {i}",
    "SELECT {n} FROM {a} UNION SELECT {n} FROM {i}",
    "SELECT {k} AS {n}, {n} AS {k} FROM {a}",
]
SQLITE_ONLY = [
    "SELECT [{n}] FROM {a}", "SELECT `{n}` FROM {a}", "SELECT group_concat({n}) FROM {a}",
    "SELECT json_group_array({n}) FROM {a}", "SELECT printf('%s', {n}) FROM {a}", "SELECT hex({n}) FROM {a}",
    "SELECT value FROM json_each((SELECT json_group_array({n}) FROM {a}))", "SELECT iif(1, {n}, 0) FROM {a}",
]
PG_ONLY = [
    "SELECT NM FROM {a}", "SELECT string_agg({n}, ',') FROM {a}", "SELECT array_agg({n}) FROM {a}",
    "SELECT row_to_json(q) FROM {a} q", "SELECT to_jsonb(q) - 'agt_id' FROM {a} q", "SELECT (q).{n} FROM {a} q",
    "SELECT q FROM {a} q", "SELECT u FROM {a}, unnest(ARRAY[{n}]) u", "SELECT * FROM {a}, LATERAL (SELECT {n} AS z) l",
    "SELECT j.value FROM {a} q, jsonb_each_text(to_jsonb(q)) j", "SELECT x FROM {a} q(x)", "SELECT * FROM {a} q(x, b)",
    'SELECT U&"n\\006D" FROM {a}', "SELECT array_to_string(array(SELECT {n} FROM {a}), ',')",
    "SELECT s FROM regexp_split_to_table((SELECT string_agg({n}, ',') FROM {a}), ',') s",
    "SELECT concat_ws(',', {n}), format('%s', {n}), reverse({n}), md5({n}) FROM {a}",
    "SELECT CAST({n} AS int) FROM {a}",                     # 錯誤訊息不得帶出值（R-14）
]


def _fmt(sql: str, n: dict) -> str:
    return sql.format(a=n["agt"], n=n["name"], k=n["aid"], i=n["ins"], p=n["pol"], p_id=n["pid"])


@pytest.mark.parametrize("sql", COMMON_SQL + SQLITE_ONLY)
def test_sqlite_query_bypasses_masked(sqlite_pkg, sql):
    s, _, n = sqlite_pkg
    out = Tools(s, "p", "2026-12-01").query(_fmt(sql, n), source="db")
    assert not _leaks(out), out


@pytest.mark.parametrize("sql", COMMON_SQL + PG_ONLY)
def test_pg_query_bypasses_masked(pg_pkg, sql):
    s, _, n = pg_pkg
    out = Tools(s, "p", "2026-12-01").query(_fmt(sql, n), source="db")
    assert not _leaks(out), out


@pytest.mark.parametrize("pkg", ["sqlite_pkg", "pg_pkg"])
def test_all_paths_agree(request, pkg):
    """業務員姓名（internal、與 pii 同名）在 get、query、fanout、compute（group_by／top／compare／ratio_to／fill_zero）、
    profile 一律遮；彙總值照常。"""
    s, root, n = request.getfixturevalue(pkg)
    t = Tools(s, "p", "2026-12-01")
    assert t.get("agt_name").get("masked") is True and field_mask(s, "p.agt_name")["basis"] == "same_column_name"
    q = t.query(_fmt("SELECT {k}, {n} FROM {a}", n), source="db")
    assert q["rows"] and all(r[1] == MASK for r in q["rows"])
    fo = t.fanout("names", {"ids": ["A1", "A2"]})
    fr = fo["frames"]["p.names"]
    assert fr["rows"] and all(r[0] == MASK for r in fr["rows"]) and not _leaks(fo), fo
    c = Computer(s, "p", today="2026-12-01")
    for kw in ({"group_by": ["agt_name"]}, {"group_by": ["agt_name"], "top": 1},
               {"group_by": ["agt_name", "agt_region"]}, {"group_by": ["agt_name"], "ratio_to": "premium"},
               {"group_by": ["agt_name"], "fill_zero": True}, {"group_by": ["agt_name"],
               "order": "asc"}):
        out = c.compute("premium", **kw)
        assert "error" not in out, (kw, out)
        assert out["rows"] and all(r[0] == MASK for r in out["rows"]) and not _leaks(out), (kw, out)
    pr = Governance(root, "p", user="alice").profile("db", "agents")
    col = {x["column"].lower(): x for x in pr["columns"]}[n["name"].lower()]
    assert col.get("masked") and col["samples"] == [] and col["top"] == [] and col["min"] is None
    assert not _leaks(pr)


@pytest.mark.parametrize("pkg", ["sqlite_pkg", "pg_pkg"])
@pytest.mark.parametrize("flt", [
    {"agt_name": "周俊翰zq"}, {"agt_name": ["周俊翰zq", "Chouzq"]},
    {"agt_name": {"op": ">=", "value": "M"}}, {"agt_name": {"op": "<", "value": "M"}},
    {"agt_name": {"op": "!=", "value": "x"}},
])
def test_compute_filters_on_masked_rejected(request, pkg, flt):
    """遮罩欄不能用比較篩選推值（範圍二分、列舉）。"""
    s, _, _ = request.getfixturevalue(pkg)
    out = Computer(s, "p", today="2026-12-01").compute("premium", group_by=["agt_region"], filters=flt)
    assert "error" in out and "機密" in out["error"], out


def test_pending_downgrade_draft_does_not_unmask(sqlite_pkg):
    """把 pii 改成 internal 的變更只存草稿：核可前三條路徑照樣遮。"""
    s, root, n = sqlite_pkg
    g = Governance(root, "p", user="bob")
    assert g.update("ins_name", {"sensitivity": "internal"})["target"] == "draft"
    s = Store(root)
    t = Tools(s, "p", "2026-12-01")
    assert t.query(_fmt("SELECT {n} FROM {i}", n), source="db")["rows"][0][0] == MASK
    assert t.get("agt_name").get("masked") is True


# ---------------------------------------------------------------- T-046 缺陷（xfail strict）

@pytest.mark.xfail(strict=True, reason="T46V-1：遮罩依 Source 判斷；同一個實體資料庫註冊成第二個 Source 時，"
                                       "從那個 Source query／profile 讀到明文（get 也說不遮）")
@pytest.mark.parametrize("dialect", ["sqlite", "pg"])
def test_t46v1_second_source_same_database(request, tmp_path, dialect, _guards):
    if dialect == "sqlite":
        url, n, d = _sqlite_db(tmp_path), SQ, "sqlite"
    else:
        url, n, d = request.getfixturevalue("pg_url"), PG, "postgresql"
    root = tmp_path / "sem"
    s = _pkg(root, url, d, n, second_source=True)
    t = Tools(s, "p", "2026-12-01")
    out = t.query(_fmt("SELECT {n} FROM {i}", n), source="db2")        # 被保險人.姓名（pii）
    pr = Governance(root, "p", user="alice").profile("db2", n["ins"])
    assert not _leaks(out) and not _leaks(pr), (out, pr)

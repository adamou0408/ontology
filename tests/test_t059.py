"""T-059（D-117）：存量模式的建議改成白名單，只有已證明可靠的寫法給確定建議，其他一律「不確定」。

白名單（只看語法樹結構：時間欄源頭的種類、time_field 實體表在整段 sql 出現的次數；不看識別字文字）：
1. 時間欄只取自 time_field 的實體欄，而且那張表在整段 sql（含 CTE、子查詢、LATERAL、UNION 分支、EXISTS）只出現一次
   → 依 :as_of 有無給 as_of／event
2. 時間欄完全不是實體欄（常數、generate_series、VALUES）→ last
3. 宣告了 snapshot_field 的實體快照表（複合主鍵含快照日）且只出現一次 → last
交叉警告也只在「確定」時比對。

每種寫法都用中文、英文識別字各測一次，SQLite 與 PG 各一次（PG 用自建庫 t059_whitelist，連不上時 skip）。
手算（POLICY）：P1 7/10 起、P2 8/5～9/15、P3 9/20 起 → 2026Q3 期末（9/30）有效 **2**；
團險 G1 8/20 起也有效（保單＋團險＝**3**）；月快照 9/30：P1、P3 → **2**。
"""
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer, snapshot_cross_warnings, snapshot_inference, suggest_snapshot_mode
from test_store import write
from test_t043 import META, OK, POLICY
from test_t053_verify import MIGRATED, PACKAGES
from test_t056_verify import ASCII, ENDO_SQL, NORMAL_CERTAIN, NORMAL_FLAGGED, PG, SELF, SETOP

import os as _os  # T-079
_SFX = f"_{_os.getpid()}"   # T-079：PG 庫名／角色名加行程唯一後綴，多個 pytest 行程同時跑不互撞

ROOT = Path(__file__).resolve().parent.parent
SNAP = """
    create table 月快照(簽單日 text, 保單號碼 text);
    insert into 月快照 values ('2026-07-31','P1'),('2026-08-31','P1'),('2026-08-31','P2'),
                             ('2026-09-30','P1'),('2026-09-30','P3');
"""
SCRIPT = POLICY + SNAP
# 中文 → 英文識別字（長的先換：保單號碼 含 保單）
EN = [("保單號碼", "id"), ("簽單日", "start_date"), ("終止日", "end_date"), ("業務員", "agent"), ("團險", "group_policy"),
      ("月快照", "snap_m"), ("保單", "policy")]
INFP = "p.簽單日 <= :as_of AND (p.終止日 IS NULL OR p.終止日 > :as_of)"
INFORCE = "簽單日 <= :as_of AND (終止日 IS NULL OR 終止日 > :as_of)"
PG_SCRIPT = [
    "create table 保單(保單號碼 text primary key, 簽單日 date, 終止日 date, 業務員 text)",
    "insert into 保單 values ('P1','2026-07-10',null,'A'),('P2','2026-08-05','2026-09-15','A'),('P3','2026-09-20',null,'B')",
    "create table 團險(保單號碼 text primary key, 簽單日 date, 生效日 date, 終止日 date)",
    "insert into 團險 values ('G1','2026-08-20','2026-09-01',null)",
    "create table 月快照(簽單日 date, 保單號碼 text, primary key (簽單日, 保單號碼))",
    "insert into 月快照 values ('2026-07-31','P1'),('2026-08-31','P1'),('2026-08-31','P2'),('2026-09-30','P1'),"
    "('2026-09-30','P3')",
]
PG_ADMIN = "postgresql://dev:dev@localhost/postgres"
PG_DB = f"t059_whitelist{_SFX}"
DUMMY_PG = "postgresql://nobody@127.0.0.1:1/none"   # 建議只解析 sql、不連線


def tr(text: str, lang: str) -> str:
    if lang == "zh":
        return text
    for a, b in EN:
        text = text.replace(a, b)
    return text


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")


def _pkg(root: Path, url: str, sql: str, lang="zh", dialect="sqlite", snap=False, on_snap=False, **kw) -> Store:
    """語意包：保單（單欄主鍵）；snap＝另宣告月快照（複合主鍵 [簽單日, 保單號碼]）；on_snap＝time_field 指月快照的快照日。"""
    t = lambda x: tr(x, lang)  # noqa: E731
    write(root, "s/package.yaml", {"description": "x"})
    write(root, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": dialect, "dev_url": url, **OK})
    write(root, "s/types/ymd.yaml", {"name": "day", "format": "YYYY-MM-DD", **OK} if dialect == "sqlite"
          else {"name": "day", "base": "date", **OK})
    write(root, "s/tables/pol.yaml", {"name": t("保單"), "source": "db", "physical": t("保單"), "grain": "one",
                                      "keys": [t("保單號碼")], **OK})
    write(root, "s/fields/pol_sdt.yaml", {"name": "sdt", "table": "pol", "column": t("簽單日"), "meaning": "m",
                                          "semantic_type": "ymd", **OK})
    if snap or on_snap:
        write(root, "s/tables/snap.yaml", {"name": t("月快照"), "source": "db", "physical": t("月快照"), "grain": "one",
                                           "keys": [t("簽單日"), t("保單號碼")], **OK})
        write(root, "s/fields/snap_sdt.yaml", {"name": "snap day", "table": "snap", "column": t("簽單日"),
                                               "meaning": "m", "semantic_type": "ymd", **OK})
    write(root, "s/metrics/inforce.yaml", {
        "name": "inforce count", "source": "db", "uses": ["snap" if on_snap else "pol"], "aggregate": "count",
        "additivity": "snapshot", "time_field": "snap_sdt" if on_snap else "pol_sdt", "sql": t(sql),
        "outputs": [{"column": t("簽單日"), "type": "ymd"}, {"column": t("保單號碼")}], **META, **kw})
    return Store(root)


def _sqlite_url(tmp_path: Path, lang: str) -> str:
    import sqlite3
    p = tmp_path / f"{lang}.db"
    if not p.exists():
        con = sqlite3.connect(p)
        con.executescript(tr(SCRIPT, lang))
        con.commit()
        con.close()
    return f"sqlite:///{p}"


@pytest.fixture(scope="module")
def pg_url():
    psycopg = pytest.importorskip("psycopg")
    try:
        with psycopg.connect(PG_ADMIN, autocommit=True, connect_timeout=3) as con:
            con.execute(f"DROP DATABASE IF EXISTS {PG_DB} WITH (FORCE)")   # 只動自己的庫
            con.execute(f"CREATE DATABASE {PG_DB}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    url = f"postgresql://dev:dev@localhost/{PG_DB}"
    with psycopg.connect(url, autocommit=True) as con:
        for lang in ("zh", "en"):
            for x in PG_SCRIPT:
                con.execute(tr(x, lang))
    return url


def _mk(tmp_path, lang, dialect, sql, url=None, **kw):
    root = tmp_path / f"{lang}-{dialect}-{len(list(tmp_path.glob('*')))}"
    if url is None:
        url = _sqlite_url(tmp_path, lang) if dialect == "sqlite" else DUMMY_PG
    return _pkg(root, url, sql, lang=lang, dialect=dialect, **kw)


def _q3(s):
    return Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")


def _is_uncertain(d):
    """內部推斷（D-122 起只給交叉警告用；回應給人的 snapshot_suggestion 一律沒有建議，見 test_t062）。"""
    assert d["mode"] is None and d["uncertain"] and d["reasons"], d
    assert "看起來像" not in d["why"]


COMBOS = [("zh", "sqlite"), ("en", "sqlite"), ("zh", "postgres"), ("en", "postgres")]
CIDS = ["zh-sqlite", "en-sqlite", "zh-pg", "en-pg"]


# ====================================================================== 1. T56V-1～3 的 17 例：全部不確定

def _v_cases():
    out = [(f"T56V-1 {n}", sql, "zh", "sqlite", {}) for n, sql in SELF]
    out += [(f"T56V-2 {n}", sql, "zh", "sqlite", {}) for n, sql in SETOP]
    out += [("T56V-3 批改", ENDO_SQL, "zh", "sqlite", {"endo": True})]
    out += [(f"T56V ascii {n}", sql, "ascii", "sqlite", {}) for n, sql, *_ in ASCII]
    out += [(f"T56V PG {n}", sql, "ascii" if a else "zh", "postgres", {}) for n, sql, a in PG]
    return out


V17 = _v_cases()


def test_v17_count():
    assert len(V17) == 17


@pytest.mark.parametrize("name,sql,lang,dialect,kw", V17, ids=[c[0] for c in V17])
def test_t56v_cases_now_uncertain(tmp_path, dev, name, sql, lang, dialect, kw):
    from test_t056_verify import _ascii
    from test_t053 import ENDO, _pkg as pkg53
    url = DUMMY_PG if dialect == "postgres" else "sqlite:///nowhere.db"
    if lang == "ascii":
        s = _ascii(tmp_path, url, sql, dialect=dialect)
    else:
        s = pkg53(tmp_path, sql, url, dialect=dialect, extra_tables=[ENDO] if kw.get("endo") else ())
    _is_uncertain(snapshot_inference(s, "s.inforce"))
    assert suggest_snapshot_mode(s, "s.inforce")[0] is None


# ====================================================================== 2. 5 個語意包 15 個存量指標

def test_package_metrics_whitelist_results():
    """14 個確定且等於宣告；insurance.unearned_premium 推斷不出（沒有建議，與 T-056 相同）；沒有變成不確定的。"""
    got = {}
    for rel, _ in PACKAGES:
        s = Store(ROOT / rel)
        for full, o in sorted(s.of_kind("metric").items()):
            if o.additivity == "snapshot":
                d = snapshot_inference(s, full)
                got[full] = ("uncertain" if d["uncertain"] else d["mode"])
    assert set(got) == set(MIGRATED) and len(got) == 15
    assert got == {**MIGRATED, "insurance.unearned_premium": None}


# ====================================================================== 3. T56V-4 的正常寫法

@pytest.mark.parametrize("name,sql,want", NORMAL_FLAGGED, ids=[c[0] for c in NORMAL_FLAGGED])
def test_t56v4_flagged_stay_uncertain(tmp_path, dev, name, sql, want):
    """續保自我 JOIN（保單出現 2 次）、CTE 內 UNION 平行事件表（時間欄也來自團險）、COALESCE 同表另一欄（也來自終止日）：
    都不在白名單 → 不確定；照 as_of 宣告仍算出手算答案、沒有交叉警告。"""
    from test_t056_verify import _store
    d = snapshot_inference(_store(tmp_path / "a", sql), "s.inforce")
    _is_uncertain(d)
    assert d["inferred"] == "as_of"
    s = _store(tmp_path / "b", sql, snapshot_mode="as_of")
    assert _q3(s).get("rows") == [[want]] and snapshot_cross_warnings(s) == []


WHITE_CERTAIN = {"JOIN 維度表", "DISTINCT 子查詢", "DATE() 包住", "COALESCE 常數"}


@pytest.mark.parametrize("name,sql,want", NORMAL_CERTAIN, ids=[c[0] for c in NORMAL_CERTAIN])
def test_t56v_normal_shapes_by_whitelist(tmp_path, dev, name, sql, want):
    """T-056 驗收的 6 種正常寫法：4 種在白名單內（確定且正確）；EXISTS 讀同表（保單出現 2 次）、
    頂層 UNION 平行事件表（時間欄也來自團險）不在白名單 → 不確定，推斷值仍是原本的建議。"""
    from test_t056_verify import _store
    d = snapshot_inference(_store(tmp_path, sql), "s.inforce")
    if name in WHITE_CERTAIN:
        assert d["mode"] == want and not d["uncertain"], d
    else:
        _is_uncertain(d)
        assert d["inferred"] == want


# ====================================================================== 4. 自己設計的白名單外寫法（12 種 × 中英 × SQLite／PG）

OWN = [   # (編號, sql（{s}＝預設 schema）, 正確模式, 手算, 參數)
    ("O1 IN 子查詢讀同表", f"SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE {INFP} AND p.保單號碼 IN "
                        "(SELECT 保單號碼 FROM 保單 WHERE 業務員 IS NOT NULL)", "as_of", 2, {}),
    ("O2 純量子查詢讀同表", f"SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE {INFP} AND p.簽單日 >= "
                        "(SELECT MIN(簽單日) FROM 保單)", "as_of", 2, {}),
    ("O3 兩個 CTE 各讀一次", "WITH a AS (SELECT 保單號碼, 簽單日, 終止日 FROM 保單), b AS (SELECT 保單號碼 FROM 保單) "
                          "SELECT a.簽單日, a.保單號碼 FROM a JOIN b ON b.保單號碼 = a.保單號碼 "
                          "WHERE a.簽單日 <= :as_of AND (a.終止日 IS NULL OR a.終止日 > :as_of)", "as_of", 2, {}),
    ("O4 JOIN 同表彙總子查詢", f"SELECT p.簽單日, p.保單號碼 FROM 保單 p JOIN (SELECT 業務員, COUNT(*) AS n FROM 保單 "
                            f"GROUP BY 業務員) g ON g.業務員 = p.業務員 WHERE {INFP}", "as_of", 2, {}),
    ("O5 INTERSECT 同表", f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE} INTERSECT SELECT 簽單日, 保單號碼 FROM 保單",
     "as_of", 2, {}),
    ("O6 CASE 混同表另一欄", f"SELECT CASE WHEN p.終止日 IS NULL THEN p.簽單日 ELSE p.終止日 END AS 簽單日, p.保單號碼 "
                          f"FROM 保單 p WHERE {INFP}", "as_of", 2, {}),
    ("O7 COALESCE 事件日與 VALUES", f"WITH m(d) AS (VALUES ('2026-09-30')) SELECT COALESCE(p.簽單日, m.d) AS 簽單日, "
                                  f"p.保單號碼 FROM 保單 p CROSS JOIN m WHERE {INFP}", "as_of", 2, {}),
    ("O8 頂層 UNION 另一張事件表", f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE} UNION ALL "
                               f"SELECT 簽單日, 保單號碼 FROM 團險 WHERE {INFORCE}", "as_of", 3, {}),
    ("O9 複合主鍵快照表沒宣告 snapshot_field", "SELECT 簽單日, 保單號碼 FROM 月快照", "last", 2, {"snap": True}),
    ("O10 NOT EXISTS 讀同表寫 schema", f"SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE {INFP} AND NOT EXISTS "
                                     "(SELECT 1 FROM {s}.保單 q WHERE q.保單號碼 = p.業務員)", "as_of", 2, {}),
    ("O11 GROUP BY 子查詢 JOIN 回同表", f"SELECT x.簽單日, p.保單號碼 FROM (SELECT 簽單日 FROM 保單 GROUP BY 簽單日) x "
                                     f"JOIN 保單 p ON p.簽單日 = x.簽單日 WHERE {INFP}", "as_of", 2, {}),
    ("O12 CTE 裡同表 UNION 去重", f"WITH a AS (SELECT 簽單日, 保單號碼, 終止日 FROM 保單 UNION SELECT 簽單日, 保單號碼, "
                               f"終止日 FROM 保單) SELECT 簽單日, 保單號碼 FROM a WHERE {INFORCE}", "as_of", 2, {}),
]


def _own(sql, dialect):
    sql = sql.replace("{s}", "main" if dialect == "sqlite" else "public")
    if dialect == "postgres":
        sql = sql.replace("VALUES ('2026-09-30')", "VALUES (DATE '2026-09-30')")
    return sql


@pytest.mark.parametrize("lang,dialect", COMBOS, ids=CIDS)
@pytest.mark.parametrize("name,sql,good,want,kw", OWN, ids=[c[0] for c in OWN])
def test_own_shapes_uncertain(tmp_path, dev, name, sql, good, want, kw, lang, dialect):
    d = snapshot_inference(_mk(tmp_path, lang, dialect, _own(sql, dialect), **kw), "s.inforce")
    _is_uncertain(d)
    assert d["inferred"] == good    # 這 12 種的舊推斷剛好都對，但結構不在白名單，一樣不給確定建議


@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("name,sql,good,want,kw", OWN, ids=[c[0] for c in OWN])
def test_own_shapes_declared_hand_answer_sqlite(tmp_path, dev, name, sql, good, want, kw, lang):
    s = _mk(tmp_path, lang, "sqlite", _own(sql, "sqlite"), snapshot_mode=good, **kw)
    assert _q3(s).get("rows") == [[want]]
    assert snapshot_cross_warnings(s) == []


@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("name,sql,good,want,kw", OWN, ids=[c[0] for c in OWN])
def test_own_shapes_declared_hand_answer_pg(tmp_path, dev, pg_url, name, sql, good, want, kw, lang):
    s = _mk(tmp_path, lang, "postgres", _own(sql, "postgres"), url=pg_url, snapshot_mode=good, **kw)
    assert _q3(s).get("rows") == [[want]]
    assert snapshot_cross_warnings(s) == []


# ====================================================================== 5. 白名單內：確定

CERTAIN = [
    ("W1 直接讀 + :as_of", f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}", "as_of", {}),
    ("W2 CTE 包一層", f"WITH x AS (SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}) SELECT x.簽單日, x.保單號碼 FROM x",
     "as_of", {}),
    ("W3 沒有 :as_of", "SELECT 簽單日, 保單號碼 FROM 保單", "event", {}),
    ("W4 JOIN 別的維度表", f"SELECT p.簽單日, p.保單號碼 FROM 保單 p JOIN 團險 g ON g.保單號碼 = p.業務員 WHERE {INFP}",
     "as_of", {}),
    ("W5 常數日曆 CTE", "WITH m AS (SELECT '2026-09-30' AS d) SELECT m.d AS 簽單日, p.保單號碼 FROM m "
                     "JOIN 保單 p ON p.簽單日 <= m.d", "last", {}),
    ("W6 VALUES 日曆", "SELECT m.d AS 簽單日, p.保單號碼 FROM (VALUES ('2026-08-31'), ('2026-09-30')) AS m(d) "
                     "JOIN 保單 p ON p.簽單日 <= m.d", "last", {}),
    ("W7 snapshot_field 快照表", "SELECT 簽單日, 保單號碼 FROM 月快照", "last", {"on_snap": True,
                                                                     "snapshot_field": "snap_sdt"}),
]


@pytest.mark.parametrize("lang,dialect", COMBOS, ids=CIDS)
@pytest.mark.parametrize("name,sql,want,kw", CERTAIN, ids=[c[0] for c in CERTAIN])
def test_whitelist_certain(tmp_path, dev, name, sql, want, kw, lang, dialect):
    d = snapshot_inference(_mk(tmp_path, lang, dialect, sql, **kw), "s.inforce")
    assert d["mode"] == want and not d["uncertain"], d


def test_generate_series_pg_certain_last(tmp_path, dev):
    for lang in ("zh", "en"):
        sql = ("SELECT g.d::date AS 簽單日, p.保單號碼 FROM generate_series(DATE '2026-07-31', DATE '2026-09-30', "
               "INTERVAL '1 month') AS g(d) JOIN 保單 p ON p.簽單日 <= g.d")
        d = snapshot_inference(_mk(tmp_path, lang, "postgres", sql), "s.inforce")
        assert d["mode"] == "last" and not d["uncertain"], d


@pytest.mark.parametrize("lang,dialect", COMBOS, ids=CIDS)
def test_snapshot_table_same_table_twice_is_uncertain(tmp_path, dev, lang, dialect):
    """規則 3 也要求快照表只出現一次。"""
    sql = ("SELECT s.簽單日, s.保單號碼 FROM 月快照 s WHERE s.簽單日 = (SELECT MAX(簽單日) FROM 月快照)")
    _is_uncertain(snapshot_inference(_mk(tmp_path, lang, dialect, sql, on_snap=True, snapshot_field="snap_sdt"),
                                     "s.inforce"))


@pytest.mark.parametrize("lang,dialect", COMBOS, ids=CIDS)
def test_identifier_text_does_not_matter(tmp_path, dev, lang, dialect):
    """同一個結構，表名換成看起來像快照的名字（日曆、snapshot），結果只看結構。"""
    sql = f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INFORCE}"
    a = snapshot_inference(_mk(tmp_path, lang, dialect, sql), "s.inforce")
    root = tmp_path / "renamed"
    _pkg(root, DUMMY_PG if dialect == "postgres" else "sqlite:///x.db", sql, lang=lang, dialect=dialect)
    for p in (root / "s/tables/pol.yaml", root / "s/metrics/inforce.yaml"):
        txt = p.read_text(encoding="utf-8").replace(tr("保單", lang) + "\n", "snapshot_cal\n")
        txt = txt.replace("FROM " + tr("保單", lang), "FROM snapshot_cal")
        p.write_text(txt, encoding="utf-8")
    b = snapshot_inference(Store(root), "s.inforce")
    assert "snapshot_cal" in (root / "s/tables/pol.yaml").read_text(encoding="utf-8")
    assert a["mode"] == b["mode"] == "as_of" and not b["uncertain"], (a, b)


# ====================================================================== 6. 交叉警告只在確定時比對

def test_cross_warning_only_when_certain(tmp_path, dev):
    # 不確定（O1）：宣告 last 與推斷 as_of 不同，也不警告
    s = _mk(tmp_path, "zh", "sqlite", OWN[0][1], snapshot_mode="last")
    assert snapshot_cross_warnings(s) == []
    assert not any("交叉檢查" in a for a in _q3(s).get("applied", []))
    # 確定（W1）：宣告 last 與確定的 as_of 不同 → 警告
    s = _mk(tmp_path, "zh", "sqlite", CERTAIN[0][1], snapshot_mode="last")
    ws = snapshot_cross_warnings(s)
    assert len(ws) == 1 and "請再確認" in ws[0] and "看起來像" not in ws[0] and "不確定" not in ws[0]   # D-122


def test_snapshot_field_on_event_table_still_warns(tmp_path, dev):
    """snapshot_field 宣告在單欄主鍵的事件表：不算規則 3，照規則 1 確定是 as_of → 與宣告的 last 不同 → 警告。"""
    s = _mk(tmp_path, "en", "sqlite", CERTAIN[0][1], snapshot_field="pol_sdt")
    ws = snapshot_cross_warnings(s)
    assert len(ws) == 1 and "請再確認" in ws[0] and "看起來像" not in ws[0]   # D-122


def test_snapshot_field_on_snapshot_table_no_warning(tmp_path, dev):
    s = _mk(tmp_path, "zh", "sqlite", "SELECT 簽單日, 保單號碼 FROM 月快照", on_snap=True, snapshot_field="snap_sdt")
    assert _q3(s).get("rows") == [[2]]
    assert snapshot_cross_warnings(s) == []

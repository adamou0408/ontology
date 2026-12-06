"""T-057、T-059 獨立驗收（報告：eval/runs/2026-12-06-t057-t059-verify.md）。xfail（strict）＝驗收找到的問題，修好後移除。

T-057：千分位（_num）、多列 expect 最大二分配對（_all_rows_matched，與暴力窮舉對照）、conftest 自動套 frozen_heap 與解凍。
T-059：白名單邊界寫法 29 種 × 中英識別字 × SQLite／PG（自建庫 t057_t059_verify，連不上時 skip）。
每種寫法：(1) 宣告正確模式算出手算答案（確認手算與資料）；(2) 建議要嘛不確定／推斷不出，要嘛照建議宣告算出手算答案。
唯一不可接受：建議「確定」而照建議宣告算錯（SILENT）。

手算資料
- 保單：P1 7/10 起、P2 8/5～9/15、P3 9/20 起 → 2026Q3 期末有效 **2**；依事件日篩 Q3 → **3**；只取最後簽單日 9/20 → **1**。
  把每個簽單日都當日曆、自我 JOIN 相加：7/10{P1}＋8/5{P1,P2}＋9/20{P1,P3}＝**5**（錯）。
- 異動（流水帳）7/5 +100、8/10 +50、9/12 −30、10/3 +10 → 累計餘額 100、150、120、130：Q3 期末餘額 **120**；依事件日相加 370（錯）。
- 日餘額（每天一列的總額表）7/31 100、8/31 150、9/30 120、10/31 130 → Q3 **120**；相加 370（錯）。
- 月快照（序號為代理鍵）7/31 P1、8/31 P1 P2、9/30 P1 P3 → Q3 **2**；相加 5（錯）。
"""
import gc
import itertools
import random
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer, snapshot_cross_warnings, snapshot_inference, snapshot_suggestion
from semantic_mcp.evaluation import _expect_same, expect_problem
from test_store import write
from test_t043 import META, OK

import os as _os  # T-079
_SFX = f"_{_os.getpid()}"   # T-079：PG 庫名／角色名加行程唯一後綴，多個 pytest 行程同時跑不互撞

ROOT = Path(__file__).resolve().parent.parent
_FREEZE_BASE = gc.get_freeze_count()   # 匯入（收集）時的凍結數


# ====================================================================== T-057 千分位

def _red(expect, gold):
    return expect_problem(expect, gold) is not None


@pytest.mark.parametrize("expect,gold", [
    ("1,234", 1234), ("1,234.0", 1234), ("-1,234", -1234), ("+1,234", 1234), (" 1,234 ", 1234),
    ("1,234,567.8", 1234567.8), ("12,345,678", 12345678), ("999,999", 999999), ("1,000,000.25", 1000000.25),
    ("1,234", 1238),   # 容差 0.5% 內
])
def test_thousands_green(expect, gold):
    assert not _red(expect, [(gold,)])


@pytest.mark.parametrize("expect,gold", [
    ("12,34", 1234), ("1,2,3,4", 1234), ("123,4", 1234), ("1_234", 1234), ("1,23", 123), ("1234,567", 1234567),
    (",234", 234), ("1,234,", 1234), ("1,,234", 1234), ("1.234,5", 1234.5), ("1,234.5,6", 1234.56),
    ("1,2345", 12345), ("１,２３４", 1234), ("١,٢٣٤", 1234), ("1 234", 1234), ("1,234e3", 1234000),
    ("12,5", 12.5), ("12,5", 125), ("1,234", 1250),   # 容差外
])
def test_thousands_red(expect, gold):
    assert _red(expect, [(gold,)])


def test_text_gold_with_comma_compares_as_text():
    assert not _red("1,234", [("1,234",)])
    assert _red("1234", [("1,234",)])


@pytest.mark.parametrize("expect", ["0,123", "00,123", "000,123"])
def test_leading_zero_group_not_thousands(expect):
    assert _red(expect, [(123,)])


# ====================================================================== T-057 多列最大配對（與暴力窮舉對照）

def _brute(want: list, gold: list[tuple]) -> bool:
    got = [v for r in gold for v in r]
    if len(want) != len(got):
        return False
    if all(_expect_same(a, b) for a, b in zip(want, got)):
        return True
    w = len(gold[0]) if gold else 0
    if len(gold) <= 1 or not w:
        return False
    rows = [want[k:k + w] for k in range(0, len(want), w)]
    return any(all(all(_expect_same(a, b) for a, b in zip(rows[i], gold[p[i]])) for i in range(len(rows)))
               for p in itertools.permutations(range(len(gold))))


def test_matching_equals_bruteforce_random():
    rng = random.Random(5759)
    pool_num = [100, 100.3, 100.6, 101, 99.7, 5, 5.02, 0, -3, 1234]
    pool_txt = ["北", "南", "A", "007", "1,234"]
    n_diff = n_pass = 0
    for _ in range(4000):
        nrow, ncol = rng.randint(2, 5), rng.randint(1, 3)
        kinds = [rng.random() < 0.7 for _ in range(ncol)]   # 數字欄或文字欄
        gold = [tuple(rng.choice(pool_num) if k else rng.choice(pool_txt) for k in kinds) for _ in range(nrow)]
        want = []
        for r in rng.sample(gold, nrow):
            for k, v in zip(kinds, r):
                x = v
                if rng.random() < 0.35:
                    x = rng.choice(pool_num) if k else rng.choice(pool_txt)
                if k and rng.random() < 0.3:
                    x = f"{x:,}" if isinstance(x, int) else str(x)
                want.append(x)
        exp_ok = _brute(want, gold)
        got_ok = expect_problem(want, gold) is None
        n_diff += exp_ok != got_ok
        n_pass += got_ok
    assert n_diff == 0 and n_pass > 200, (n_diff, n_pass)


def test_greedy_trap_three_rows():
    # w1 配得上 g1、g2；w2 只配 g1；w3 只配 g2 以外的 g3 → 需要重新指派
    gold = [("A", 100), ("A", 100.6), ("A", 101.2)]
    assert not _red("A / 100.3 / A / 100 / A / 100.9", gold)
    assert _red("A / 100.3 / A / 100 / A / 100", gold)      # 兩列不能共用同一列 gold


def test_row_values_not_split_across_rows():
    assert _red("北 / 80 / 南 / 120", [("北", 120), ("南", 80)])


# ====================================================================== T-057 conftest frozen_heap

T57V2 = ("T57V-2：conftest 在 pytest_collection_modifyitems 才 add_marker(usefixtures('frozen_heap'))，"
         "這時 fixture 清單已經算好，marker 不生效：自動套的 503 個計時測試實際都沒有凍結（只有明確要 fixture 的 2 個有）")


def test_auto_marked_measurement_is_frozen():
    """這個測試原始碼提到 perf_counter → conftest 會加 marker；實際執行時應該在凍結狀態（凍結數 > 0）。"""
    assert gc.get_freeze_count() > 0


def test_auto_marked_has_marker_but_not_fixture(request):
    """現況記錄（T57V-2 已修，T-062）：perf_counter 出現在原始碼 → hook 在 item.stash 記旗標，由 autouse fixture 凍結。"""
    import conftest
    assert request.node.stash.get(conftest._AUTO, False)
    assert "frozen_heap" not in request.node.fixturenames


def test_after_frozen_test_count_restored():
    """前面的測試結束後凍結數回到收集時的值；本測試沒用時鐘，不該被套。"""
    assert gc.get_freeze_count() == _FREEZE_BASE == 0


def test_explicit_frozen_heap_freezes_and_restores(frozen_heap):
    assert gc.get_freeze_count() > 0


def test_explicit_frozen_heap_restored_afterwards():
    assert gc.get_freeze_count() == _FREEZE_BASE


def test_not_marked_without_clock(request):
    import conftest
    assert not request.node.stash.get(conftest._AUTO, False)
    assert "frozen_heap" not in request.node.fixturenames
    assert not any(m.name == "usefixtures" and "frozen_heap" in m.args for m in request.node.iter_markers())


CHILD = """
import gc, time
from pathlib import Path
OUT = Path(__file__).with_name("counts.txt")

def _helper_measure():
    t = time.perf_counter()
    return time.perf_counter() - t

def test_a_helper_auto():
    _helper_measure()
    OUT.write_text(str(gc.get_freeze_count()))

def test_b_explicit_fails(frozen_heap):
    assert gc.get_freeze_count() > 0
    raise AssertionError("boom")

def test_c_restored_after_failure():
    assert gc.get_freeze_count() == 0

def test_d_wall_clock_only():
    t = time.time()
    assert gc.get_freeze_count() == 0
    assert time.time() - t < 5
"""


@pytest.fixture(scope="module")
def child_run(tmp_path_factory):
    d = tmp_path_factory.mktemp("child")
    (d / "conftest.py").write_text((ROOT / "tests" / "conftest.py").read_text(encoding="utf-8"), encoding="utf-8")
    (d / "test_child.py").write_text(CHILD, encoding="utf-8")
    out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(d)],
                         capture_output=True, text=True, timeout=120, cwd=d)
    return out.stdout, d


def test_child_unfreeze_after_failing_test(child_run):
    """明確要 frozen_heap 的測試失敗後，下一個測試凍結數仍為 0（確實解凍）；time.time() 計時不會被套（觀察）。"""
    out, _ = child_run
    assert "1 failed, 3 passed" in out and "boom" in out, out[-2000:]


def test_child_helper_auto_frozen(child_run):
    """經同檔 helper 用到時鐘的測試：conftest 加了 marker，但執行時沒有凍結。"""
    _, d = child_run
    assert int((d / "counts.txt").read_text()) > 0


# ====================================================================== T-059 白名單邊界

EN = [("保單備份", "policy_copy"), ("保單號碼", "id"), ("簽單日", "start_date"), ("終止日", "end_date"),
      ("業務員", "agent"), ("團險", "group_policy"), ("月快照", "snap_m"), ("日餘額", "daily_bal"), ("餘額", "bal"),
      ("異動", "ledger"), ("日期", "dt"), ("金額", "amt"), ("序號", "seq"), ("保單", "policy")]


def tr(text: str, lang: str) -> str:
    if lang == "zh":
        return text
    for a, b in EN:
        text = text.replace(a, b)
    return text


SQLITE_DB = """
create table 保單(保單號碼 text primary key, 簽單日 text, 終止日 text, 業務員 text);
insert into 保單 values ('P1','2026-07-10',null,'A'),('P2','2026-08-05','2026-09-15','A'),('P3','2026-09-20',null,'B');
create table 團險(保單號碼 text primary key, 簽單日 text, 生效日 text, 終止日 text);
insert into 團險 values ('G1','2026-08-20','2026-09-01',null);
create view v_保單 as select * from 保單;
create table 保單備份 as select * from 保單;
create table 異動(序號 integer primary key, 日期 text, 金額 integer);
insert into 異動 values (1,'2026-07-05',100),(2,'2026-08-10',50),(3,'2026-09-12',-30),(4,'2026-10-03',10);
create table 日餘額(日期 text primary key, 餘額 integer);
insert into 日餘額 values ('2026-07-31',100),('2026-08-31',150),('2026-09-30',120),('2026-10-31',130);
create table 月快照(序號 integer primary key, 簽單日 text, 保單號碼 text);
insert into 月快照 values (1,'2026-07-31','P1'),(2,'2026-08-31','P1'),(3,'2026-08-31','P2'),(4,'2026-09-30','P1'),
                         (5,'2026-09-30','P3');
"""
PG_DB_SQL = [
    "create table 保單(保單號碼 text primary key, 簽單日 date, 終止日 date, 業務員 text)",
    "insert into 保單 values ('P1','2026-07-10',null,'A'),('P2','2026-08-05','2026-09-15','A'),('P3','2026-09-20',null,'B')",
    "create table 團險(保單號碼 text primary key, 簽單日 date, 生效日 date, 終止日 date)",
    "insert into 團險 values ('G1','2026-08-20','2026-09-01',null)",
    "create view v_保單 as select * from 保單",
    "create table 保單備份 as select * from 保單",
    "create table 異動(序號 int primary key, 日期 date, 金額 int)",
    "insert into 異動 values (1,'2026-07-05',100),(2,'2026-08-10',50),(3,'2026-09-12',-30),(4,'2026-10-03',10)",
    "create table 日餘額(日期 date primary key, 餘額 int)",
    "insert into 日餘額 values ('2026-07-31',100),('2026-08-31',150),('2026-09-30',120),('2026-10-31',130)",
    "create table 月快照(序號 int primary key, 簽單日 date, 保單號碼 text)",
    "insert into 月快照 values (1,'2026-07-31','P1'),(2,'2026-08-31','P1'),(3,'2026-08-31','P2'),(4,'2026-09-30','P1'),"
    "(5,'2026-09-30','P3')",
    "create table s5759.保單 as select * from public.保單",
]
PG_ADMIN = "postgresql://dev:dev@localhost/postgres"
PG_DB = f"t057_t059_verify{_SFX}"

# 語意包設定：(time_field 的實體表, keys, 時間欄, outputs 的值欄, aggregate, value_column)
CFG = {
    "pol": ("保單", ["保單號碼"], "簽單日", "保單號碼", "count", None),
    "bal": ("異動", ["序號"], "日期", "餘額", "sum", "餘額"),
    "day": ("日餘額", ["日期"], "日期", "餘額", "sum", "餘額"),
    "day0": ("日餘額", [], "日期", "餘額", "sum", "餘額"),
    "snap": ("月快照", ["序號"], "簽單日", "保單號碼", "count", None),
}
INF = "簽單日 <= :as_of AND (終止日 IS NULL OR 終止日 > :as_of)"
INFP = "p.簽單日 <= :as_of AND (p.終止日 IS NULL OR p.終止日 > :as_of)"
JD = "p.簽單日 <= d.簽單日 AND (p.終止日 IS NULL OR p.終止日 > d.簽單日)"
SQ, PG = "sqlite", "postgres"

# (編號, sql（字串或 {方言: sql}）, 設定, 正確模式, 手算, 類別)
# 類別：ok＝白名單內、建議確定且等於正確模式；unc＝不確定或推斷不出；bug＝建議確定但照建議宣告算錯（SILENT）
CASES = [
    ("W01 單表事件", "SELECT 簽單日, 保單號碼 FROM 保單", "pol", "event", 3, "ok"),
    ("W02 單表 as_of", f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INF}", "pol", "as_of", 2, "ok"),
    ("W03 CAST", {SQ: f"SELECT CAST(簽單日 AS TEXT) AS 簽單日, 保單號碼 FROM 保單 WHERE {INF}",
                  PG: f"SELECT CAST(簽單日 AS DATE) AS 簽單日, 保單號碼 FROM 保單 WHERE {INF}"}, "pol", "as_of", 2, "ok"),
    ("W04 兩層改名子查詢", f"SELECT z.d AS 簽單日, z.k AS 保單號碼 FROM (SELECT 簽單日 AS d, 保單號碼 AS k FROM 保單 "
                         f"WHERE {INF}) z", "pol", "as_of", 2, "ok"),
    ("W05 別名互換兩次", "SELECT z.終止日 AS 簽單日, z.保單號碼 FROM (SELECT 終止日 AS 簽單日, 簽單日 AS 終止日, 保單號碼 "
                        "FROM 保單) z", "pol", "event", 3, "ok"),
    ("W06 GROUP BY HAVING", f"SELECT MAX(簽單日) AS 簽單日, 保單號碼 FROM 保單 WHERE {INF} GROUP BY 保單號碼 "
                            "HAVING COUNT(*) >= 1", "pol", "as_of", 2, "ok"),
    ("W07 視窗 ROW_NUMBER", f"SELECT 簽單日, 保單號碼 FROM (SELECT 簽單日, 保單號碼, ROW_NUMBER() OVER (PARTITION BY "
                           f"保單號碼 ORDER BY 簽單日) AS rn FROM 保單 WHERE {INF}) z WHERE rn = 1", "pol", "as_of", 2, "ok"),
    ("W08 相關 NOT EXISTS 別表", f"SELECT p.簽單日, p.保單號碼 FROM 保單 p WHERE NOT EXISTS (SELECT 1 FROM 團險 g "
                                f"WHERE g.保單號碼 = p.保單號碼) AND {INFP}", "pol", "as_of", 2, "ok"),
    ("W09 NOT IN 別表", f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE 保單號碼 NOT IN (SELECT 保單號碼 FROM 團險) AND {INF}",
     "pol", "as_of", 2, "ok"),
    ("W10 引號識別字", 'SELECT "簽單日", "保單號碼" FROM "保單" WHERE "簽單日" <= :as_of AND ("終止日" IS NULL OR '
                      '"終止日" > :as_of)', "pol", "as_of", 2, "ok"),
    ("W11 預設 schema", {SQ: f"SELECT 簽單日, 保單號碼 FROM main.保單 WHERE {INF}",
                         PG: f"SELECT 簽單日, 保單號碼 FROM public.保單 WHERE {INF}"}, "pol", "as_of", 2, "ok"),
    ("W12 時間欄是 :as_of", {SQ: f"SELECT :as_of AS 簽單日, 保單號碼 FROM 保單 WHERE {INF}",
                             PG: f"SELECT CAST(:as_of AS DATE) AS 簽單日, 保單號碼 FROM 保單 WHERE {INF}"},
     "pol", "last", 2, "ok"),
    ("W13 MAX OVER ()", f"SELECT MAX(簽單日) OVER () AS 簽單日, 保單號碼 FROM 保單 WHERE {INF}", "pol", "as_of", 2, "ok"),
    ("W14 常數 CTE 日曆", {SQ: "WITH m AS (SELECT '2026-09-30' AS d) SELECT m.d AS 簽單日, p.保單號碼 FROM m JOIN 保單 p "
                              "ON p.簽單日 <= m.d AND (p.終止日 IS NULL OR p.終止日 > m.d)",
                          PG: "WITH m AS (SELECT DATE '2026-09-30' AS d) SELECT m.d AS 簽單日, p.保單號碼 FROM m "
                              "JOIN 保單 p ON p.簽單日 <= m.d AND (p.終止日 IS NULL OR p.終止日 > m.d)"},
     "pol", "last", 2, "ok"),
    ("U07 CTE 欄名清單 VALUES 日曆", {SQ: "WITH v(d) AS (VALUES ('2026-09-30')) SELECT v.d AS 簽單日, p.保單號碼 FROM v JOIN 保單 p "
                             "ON p.簽單日 <= v.d AND (p.終止日 IS NULL OR p.終止日 > v.d)",
                         PG: "WITH v(d) AS (VALUES (DATE '2026-09-30')) SELECT v.d AS 簽單日, p.保單號碼 FROM v "
                             "JOIN 保單 p ON p.簽單日 <= v.d AND (p.終止日 IS NULL OR p.終止日 > v.d)"},
     "pol", "last", 2, "unc"),   # WITH v(d) AS (VALUES …)：推斷不出（保守），文件寫 VALUES → last 但這個寫法沒給
    ("W15 PG 每張保單展開成每日", {PG: "SELECT CAST(g.d AS DATE) AS 簽單日, p.保單號碼 FROM 保單 p CROSS JOIN LATERAL "
                                     "generate_series(p.簽單日, COALESCE(p.終止日 - 1, DATE '2026-12-31'), "
                                     "interval '1 day') AS g(d)"}, "pol", "last", 2, "ok"),
    ("U01 ORDER BY 子查詢讀同表", f"SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INF} ORDER BY (SELECT COUNT(*) FROM 保單)",
     "pol", "as_of", 2, "unc"),
    ("U02 沒用到的 CTE 讀同表", f"WITH u AS (SELECT * FROM 保單) SELECT 簽單日, 保單號碼 FROM 保單 WHERE {INF}",
     "pol", "as_of", 2, "unc"),
    ("U03 時間欄是別表純量子查詢", "SELECT (SELECT MAX(g.簽單日) FROM 團險 g) AS 簽單日, p.保單號碼 FROM 保單 p",
     "pol", "last", 3, "unc"),
    ("U04 別名互換一次", "SELECT z.簽單日, z.保單號碼 FROM (SELECT 終止日 AS 簽單日, 保單號碼 FROM 保單) z",
     "pol", "event", 1, "unc"),
    ("U05 PG 別的 schema", {PG: f"SELECT 簽單日, 保單號碼 FROM s5759.保單 WHERE {INF}"}, "pol", "as_of", 2, "unc"),
    ("U06 PG LATERAL VALUES 反樞紐", {PG: "SELECT v.d AS 簽單日, p.保單號碼 FROM 保單 p CROSS JOIN LATERAL "
                                         "(VALUES (p.簽單日)) AS v(d)"}, "pol", "event", 3, "unc"),
    ("B01 view 藏自我 JOIN", f"SELECT d.簽單日, p.保單號碼 FROM 保單 d JOIN v_保單 p ON {JD}", "pol", "last", 2, "bug"),
    ("B02 備份表當日曆", f"SELECT d.簽單日, p.保單號碼 FROM 保單 d JOIN 保單備份 p ON {JD}", "pol", "last", 2, "bug"),
    ("B03 視窗累計餘額", "SELECT 日期, SUM(金額) OVER (ORDER BY 日期) AS 餘額 FROM 異動", "bal", "last", 120, "bug"),
    ("B04 日期是單欄主鍵的總額表", "SELECT 日期, 餘額 FROM 日餘額", "day", "last", 120, "bug"),
    ("B05 沒宣告主鍵的總額表", "SELECT 日期, 餘額 FROM 日餘額", "day0", "last", 120, "bug"),
    ("B06 代理鍵快照表", "SELECT 簽單日, 保單號碼 FROM 月快照", "snap", "last", 2, "bug"),
    ("B07 SQLite json_each 包事件表", {SQ: "SELECT json_extract(j.value, '$.d') AS 簽單日, json_extract(j.value, '$.k') "
                                          "AS 保單號碼 FROM json_each((SELECT json_group_array(json_object('d', 簽單日, "
                                          "'k', 保單號碼)) FROM 保單)) j"}, "pol", "event", 3, "bug"),
    ("B08 PG unnest(ARRAY(子查詢))", {PG: "SELECT u.簽單日, u.保單號碼 FROM unnest(ARRAY(SELECT 簽單日 FROM 保單), "
                                         "ARRAY(SELECT 保單號碼 FROM 保單)) AS u(簽單日, 保單號碼)"}, "pol", "event", 3, "bug"),
]
BUG_REASON = {
    "B01": "T59V-1：time_field 的表只出現一次，但自我 JOIN 的另一份藏在 view 後面（實體表名不同）→ 確定 event，算出 5（應為 2）",
    "B02": "T59V-1：time_field 的表當日曆 JOIN 另一張同內容的表 → 確定 event，算出 5（應為 2）",
    "B03": "T59V-2：值欄是依時間欄累計的視窗函式（每列是當天的餘額快照）→ 確定 event，相加 370（應為 120）",
    "B04": "T59V-3：time_field 的表本身是快照／總額表（日期是單欄主鍵）→ 規則 1 確定 event，相加 370（應為 120）",
    "B05": "T59V-3：time_field 的表沒宣告主鍵（快照表）→ 規則 1 確定 event，相加 370（應為 120）",
    "B06": "T59V-3：快照表用代理鍵（主鍵不含快照日）→ 規則 1 確定 event，相加 5（應為 2）",
    "B07": "T59V-4：時間欄來自函式表（json_each），函式表內讀的是事件表 → 規則 2 確定 last，算出 1（應為 3）",
    "B08": "T59V-4：時間欄來自 unnest(ARRAY(SELECT 事件日 …)) → 規則 2 確定 last，算出 1（應為 3）",
}


def _dialects(sql):
    return list(sql) if isinstance(sql, dict) else [SQ, PG]


PARAMS = []
for _c in CASES:
    for _d in _dialects(_c[1]):
        for _lang in ("zh", "en"):
            PARAMS.append(pytest.param(*_c, _d, _lang, id=f"{_c[0]}-{_d}-{_lang}"))   # T59V-1～4：D-122 後沒有建議而通過
PARAMS_NOMARK = [pytest.param(*p.values, id=p.id) for p in PARAMS]


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_ALLOW_SUPERUSER", "1")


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
        con.execute("create schema s5759")
        for lang in ("zh", "en"):
            for x in PG_DB_SQL:
                con.execute(tr(x, lang))
    return url


def _sqlite_url(tmp_path: Path, lang: str) -> str:
    p = tmp_path / f"{lang}.db"
    if not p.exists():
        con = sqlite3.connect(p)
        con.executescript(tr(SQLITE_DB, lang))
        con.commit()
        con.close()
    return f"sqlite:///{p}"


def _pkg(root: Path, url: str, dialect: str, sql: str, cfg: str, lang: str, **kw) -> Store:
    t = lambda x: tr(x, lang)  # noqa: E731
    table, keys, col, valcol, agg, val = CFG[cfg]
    write(root, "s/package.yaml", {"description": "x"})
    write(root, "s/sources/db.yaml", {"name": "db", "type": "database", "dialect": dialect, "dev_url": url, **OK})
    write(root, "s/types/ymd.yaml", {"name": "day", "format": "YYYY-MM-DD", **OK} if dialect == SQ
          else {"name": "day", "base": "date", **OK})
    write(root, "s/tables/t.yaml", {"name": t(table), "source": "db", "physical": t(table), "grain": "g",
                                    "keys": [t(k) for k in keys], **OK})
    write(root, "s/fields/tf.yaml", {"name": "tf", "table": "t", "column": t(col), "meaning": "m",
                                     "semantic_type": "ymd", **OK})
    m = {"name": "m", "source": "db", "uses": ["t"], "aggregate": agg, "additivity": "snapshot", "time_field": "tf",
         "sql": t(sql), "outputs": [{"column": t(col), "type": "ymd"}, {"column": t(valcol)}], **META, **kw}
    if val:
        m["value_column"] = t(val)
    write(root, "s/metrics/inforce.yaml", m)
    return Store(root)


def _mk(tmp_path, request, dialect, lang, sql, cfg, **kw):
    url = _sqlite_url(tmp_path, lang) if dialect == SQ else request.getfixturevalue("pg_url")
    root = tmp_path / f"p{len(list(tmp_path.glob('p*')))}"
    return _pkg(root, url, dialect, sql[dialect] if isinstance(sql, dict) else sql, cfg, lang, **kw)


def _val(s):
    q = Computer(s, "s", today="2026-12-01").compute("inforce", period="2026Q3")
    assert "rows" in q, q
    return [[float(v) if v is not None else None for v in r] for r in q["rows"]]


@pytest.mark.parametrize("name,sql,cfg,good,want,cls,dialect,lang", PARAMS_NOMARK)
def test_declared_good_mode_hand_answer(tmp_path, request, dev, name, sql, cfg, good, want, cls, dialect, lang):
    """宣告正確的模式 → 手算答案（確認手算與資料都對）。"""
    assert _val(_mk(tmp_path, request, dialect, lang, sql, cfg, snapshot_mode=good)) == [[float(want)]]


@pytest.mark.parametrize("name,sql,cfg,good,want,cls,dialect,lang", PARAMS)
def test_never_certain_and_wrong(tmp_path, request, dev, name, sql, cfg, good, want, cls, dialect, lang):
    """唯一不可接受的情況：建議確定、照建議宣告算錯、交叉警告也不響。"""
    d = snapshot_suggestion(_mk(tmp_path, request, dialect, lang, sql, cfg), "s.inforce")
    if d["uncertain"] or not d["mode"]:
        return
    s2 = _mk(tmp_path, request, dialect, lang, sql, cfg, snapshot_mode=d["mode"])
    got = _val(s2)
    assert got == [[float(want)]] or snapshot_cross_warnings(s2), (d["mode"], got)


@pytest.mark.parametrize("name,sql,cfg,good,want,cls,dialect,lang", PARAMS_NOMARK)
def test_classification_recorded(tmp_path, request, dev, name, sql, cfg, good, want, cls, dialect, lang):
    """D-122（T-062）：回應一律沒有單一建議、不給推斷值。內部推斷（只給交叉警告用）的現況記錄：
    ok＝確定且等於正確模式；unc＝不確定或推斷不出；bug＝確定但不等於正確模式（交叉警告會請人再確認）。"""
    s = _mk(tmp_path, request, dialect, lang, sql, cfg)
    d = snapshot_suggestion(s, "s.inforce")
    assert d["mode"] is None and d["inferred"] is None, d
    i = snapshot_inference(s, "s.inforce")
    if cls == "ok":
        assert i["inferred"] == good and not i["uncertain"], i
    elif cls == "unc":
        assert i["inferred"] is None or i["uncertain"], i
    else:
        assert i["inferred"] not in (None, good) and not i["uncertain"], i


# ====================================================================== T-059 規則 3（snapshot_field）

CFG["snapc"] = ("月快照", ["簽單日", "保單號碼"], "簽單日", "保單號碼", "count", None)


@pytest.mark.parametrize("dialect", [SQ, PG])
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_rule3_declared_snapshot_field_certain_last(tmp_path, request, dev, dialect, lang):
    s = _mk(tmp_path, request, dialect, lang, "SELECT 簽單日, 保單號碼 FROM 月快照", "snapc", snapshot_field="tf")
    d = snapshot_suggestion(s, "s.inforce")
    assert d["mode"] is None, d                                   # D-122：沒有單一建議
    i = snapshot_inference(s, "s.inforce")
    assert i["inferred"] == "last" and not i["uncertain"], i      # 內部推斷（交叉警告用）
    assert _val(s) == [[2.0]] and snapshot_cross_warnings(s) == []


@pytest.mark.parametrize("sql", [
    "SELECT 簽單日, 保單號碼 FROM 月快照 WHERE 保單號碼 IN (SELECT 保單號碼 FROM 月快照)",
    "SELECT CAST(簽單日 AS TEXT) AS 簽單日, 保單號碼 FROM 月快照 UNION ALL SELECT 簽單日, 保單號碼 FROM 月快照 WHERE 1 = 0",
])
def test_rule3_twice_uncertain(tmp_path, request, dev, sql):
    s = _mk(tmp_path, request, SQ, "zh", sql, "snapc", snapshot_field="tf")
    d = snapshot_suggestion(s, "s.inforce")
    assert d["mode"] is None and d["uncertain"], d
    assert snapshot_inference(s, "s.inforce")["uncertain"]


def test_rule3_snapshot_field_must_equal_time_field(tmp_path, request, dev):
    """snapshot_field 指到 time_field 以外的欄：沒有建議（驗證擋下），不會被規則 3 當成確定的 last。"""
    s = _mk(tmp_path, request, SQ, "zh", "SELECT 簽單日, 保單號碼 FROM 月快照", "snapc", snapshot_field="tf2")
    write(s.root, "s/fields/tf2.yaml", {"name": "tf2", "table": "t", "column": "保單號碼", "meaning": "m", **OK})
    d = snapshot_suggestion(Store(s.root), "s.inforce")
    assert d["mode"] is None and "要與 time_field" in d["why"], d

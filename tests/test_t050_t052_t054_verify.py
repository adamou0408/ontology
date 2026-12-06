"""T-050、T-052、T-054 獨立驗收（2026-12-06，驗收者沒寫這些程式）。報告：eval/runs/2026-12-06-t050-t052-t054-verify.md

1. T-050：多列 expect 繞過嘗試（列錯配、欄錯配、重複列、列數不同、NULL、千分位、負號、空白）；文字／數字邊界；鑑別力訊息
2. T-052：被改的計時測試只換時鐘、門檻不變；thread_time 量到的是 guard 所在的執行緒（不是 0 的假通過）
3. T-054：serve 只凍結一次、在跑服務之前、不開多 worker／reload；凍結後重新載入語意不留凍結的循環垃圾；
   guard 不呼叫任何 gc 函式；呼叫端在 except／finally／__exit__／巢狀 except 裡呼叫 guard，呼叫端 frame 不動；
   日誌（logging.exception）仍看得到解析失敗的原因鏈；隨機的斷詞失敗＋危險命中在 GC 關著時不殘留 token
xfail(strict=True)：T50V-1、T50V-2（修好後會 XPASS 轉紅，請一併拿掉標記）
"""
import gc
import io
import logging
import random
import re
import sys
import threading
import time
import types
from pathlib import Path

import pytest
import sqlglot
from sqlglot.tokens import Token

from semantic_mcp import deploy
from semantic_mcp.evaluation import expect_problem, match, no_discrimination
from semantic_mcp.sources import RejectedSQL, guard

TESTS = Path(__file__).parent
ROOT = TESTS.parent


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("SEMANTIC_MAX_SQL_CHARS", raising=False)


def _reason(sql, dialect=None, mode=None) -> str:
    try:
        guard(sql, dialect, mode)
    except RejectedSQL as e:
        return str(e)
    return ""


def _red(expect, gold) -> bool:
    return expect_problem(expect, gold) is not None


# ====================================================================== 1. T-050

GOLD2 = [("北", 120), ("南", 80)]


@pytest.mark.parametrize("expect", [
    "北 / 80 / 南 / 120",            # 列內配對拆開
    "120 / 北 / 80 / 南",            # 欄錯配（列內順序）
    "北 / 120 / 北 / 120",           # 重複列
    "南 / 80 / 南 / 80",
    "北 / 120",                      # 列數少
    "北 / 120 / 南 / 80 / 東 / 1",   # 列數多
    "北 / 120 / 南",                 # 切不整齊
    "北 / 120 / 南 / 80 / ",
    "北 / 120 / 南 / None",          # NULL 冒充
    "北 / 120 / 南 / -80",           # 負號
    "北/120/南/80",                  # 沒有空白的分隔不算分隔
    "北 / 12 0 / 南 / 80",           # 數字中間空白
    "北 / 120 / 南 / 80.5",          # 超過 0.5%
    "北京 / 120 / 南 / 80",
])
def test_t050_multi_row_bypass_rejected(expect):
    assert _red(expect, GOLD2), expect


@pytest.mark.parametrize("expect", [
    "北 / 120 / 南 / 80", "南 / 80 / 北 / 120", " 北 / 120 / 南 / 80 ", "北 / 120.4 / 南 / 80",
    "北 / 1.2e2 / 南 / 80", ["南", 80, "北", 120],
])
def test_t050_multi_row_legit_green(expect):
    assert not _red(expect, GOLD2), expect


@pytest.mark.parametrize("expect,gold,red", [
    ("007", [("007",)], False), ("7", [("007",)], True), (7, [("007",)], True), ("7.0", [("7",)], True),
    ("007", [(7,)], False),                                   # gold 是數字時 expect 才當數字
    ("None", [(None,)], False), ("NULL", [(None,)], True), ("", [(None,)], True), ("0", [(None,)], True),
    ("None", [("None",)], False),
    ("True", [(True,)], False), ("1", [(True,)], True), ("true", [(True,)], True), ("True", [(1,)], True),
    ("1,234", [(1234,)], False), ("1,234", [("1234",)], True), ("-1,234.5", [(-1234.5,)], False),
    ("−5", [(-5,)], True), ("(5)", [(-5,)], True), ("5", [(-5,)], True), ("-0", [(0,)], False),
    ("  12  ", [(12,)], False), ("1 2", [(12,)], True), ("12", [(" 12 ",)], False),
    ("nan", [(float("nan"),)], True),
    ("A / B", [("A / B",)], True), (["A / B"], [("A / B",)], False),
])
def test_t050_text_number_boundaries(expect, gold, red):
    assert _red(expect, gold) is red, (expect, gold)


def test_t050_red_message_shows_raw_values():
    msg = expect_problem("7", [("007",)])
    assert "007" in msg and "expect 7" in msg


@pytest.mark.parametrize("gold,naive,want", [
    ([(1, 2)], [(2, 1)], "結果相同"),
    ([("A", 1), ("B", 2)], [("B", 2), ("A", 1)], "結果相同"),
    ([(100,)], [(100.3,)], "差距 0.30% 小於容差"),
    ([("A", 100), ("B", 2)], [("B", 2), ("A", 100.4)], "差距 0.40% 小於容差"),
    ([(0.0,)], [(1e-7,)], "絕對誤差 1e-6"),
])
def test_t050_discrimination_message(gold, naive, want):
    assert match(gold, naive)
    msg = no_discrimination(gold, naive)
    assert want in msg, msg
    assert not re.search(r"差距 (\d{2,}|[1-9])\.\d+% 小於容差", msg), msg   # 不再出現「差距 50% 小於容差」


def test_t050_discrimination_random_never_reports_gap_above_tolerance():
    """match 判相同的隨機列（打亂列序、列內欄序、0.5% 內抖動），訊息裡的百分比一律 ≤ 0.5%。"""
    rng = random.Random(5050)
    for _ in range(3000):
        w, h = rng.randint(1, 3), rng.randint(1, 4)
        gold = [tuple(rng.choice([rng.randint(-500, 500), round(rng.uniform(-1e4, 1e4), 3), rng.choice("ABC")])
                      for _ in range(w)) for _ in range(h)]
        naive = []
        for r in gold:
            r = [v * (1 + rng.uniform(-0.004, 0.004)) if isinstance(v, (int, float)) and rng.random() < 0.5 else v
                 for v in r]
            rng.shuffle(r)
            naive.append(tuple(r))
        rng.shuffle(naive)
        if not match(gold, naive):
            continue
        m = re.search(r"差距 ([\d.]+)% 小於容差", no_discrimination(gold, naive))
        if m:
            assert float(m.group(1)) <= 0.5, (gold, naive)


@pytest.mark.xfail(strict=True, reason="T50V-1：gold 是數字時 _num 把所有逗號拿掉、也接受底線，'12,34'、'1,2,3,4'、'1_234' 都等於 1234；"
                                       "'12,5'（小數逗號的寫法，本意 12.5）對 gold 125 判綠")
@pytest.mark.parametrize("expect", ["12,34", "1,2,3,4", "1_234", "123,4"])
def test_t50v1_misplaced_thousands_separator_red(expect):
    assert _red(expect, [(1234,)])


@pytest.mark.xfail(strict=True, reason="T50V-2：多列 expect 以第一個配得上的列貪婪配對；容差內兩列都配得上時可能誤判紅"
                                       "（match() 同樣是貪婪，屬既有行為，方向是 fail closed）")
def test_t50v2_greedy_row_assignment_false_red():
    # 100.3↔100.6（0.3%）、100↔100 是合法配對；貪婪先把 100.3 配給 100，剩下 100 對 100.6（0.6%）配不上
    assert not _red("100.3 / 100", [(100,), (100.6,)])


# ====================================================================== 2. T-052

T052 = {   # 檔案: [(門檻片段)]，T-052 前後相同
    "test_t027.py": ["thread_time() - t0 < 2, len(s)"],
    "test_t028.py": ["thread_time() - t0 < 2.0"],
    "test_t033.py": ["thread_time() - t0 < 0.5", "return time.thread_time() - t0"],
    "test_t034.py": ["return time.thread_time() - t0"],
    "test_t035.py": ["thread_time() - t0 < 1.0"],
    "test_t037.py": ["thread_time() - t < 2.0"],
    "test_t039.py": ["thread_time() - t < 2.0"],
    "test_t042.py": ["ts.append(time.thread_time() - t)", "statistics.median(ts) < 0.5"],
    "test_t047.py": ["ts.append(time.thread_time() - t)", "statistics.median(ts) < 1.0"],
}


@pytest.mark.parametrize("name", sorted(T052))
def test_t052_clock_swapped_threshold_kept(name):
    src = (TESTS / name).read_text(encoding="utf-8")
    assert "perf_counter" not in src
    for frag in T052[name]:
        assert frag in src, (name, frag)


def _cpu_split(fn):
    """回傳 (本執行緒 CPU, 整個行程 CPU)。"""
    t, p = time.thread_time(), time.process_time()
    fn()
    return time.thread_time() - t, time.process_time() - p


def _work_cases():
    from test_t042 import SQL0
    from test_t047 import SQL_BOTH
    from semantic_mcp.server import redact_pii
    return {
        "t042_sql0": lambda: _reason(SQL0, "mysql", ""),
        "t047_both": lambda: _reason(SQL_BOTH, "mysql", None),
        "t037_non_ascii": lambda: _reason(("SELECT * FROM t WHERE a IN (" + "information_schema.名稱," * 3_000 + "1)")[:100_000],
                                          "mysql", None),
        "t027_redact": lambda: redact_pii("x." * 250_000),
    }


@pytest.mark.parametrize("case", ["t042_sql0", "t047_both", "t037_non_ascii", "t027_redact"])
def test_t052_thread_time_measures_the_guard_thread(case):
    """被量的工作就在呼叫端執行緒：thread_time 幾乎等於整個行程的 CPU，而且不是 0。"""
    fn = _work_cases()[case]
    th, pr = _cpu_split(fn)
    assert th > 0.005, (th, pr)
    assert th >= 0.8 * pr, (th, pr)


def test_t052_cross_thread_would_be_detected():
    """對照：同樣的工作丟到別的執行緒跑時，呼叫端的 thread_time 接近 0（上面的檢查確實抓得到假通過）。"""
    fn = _work_cases()["t042_sql0"]

    def run():
        th = threading.Thread(target=fn)
        th.start()
        th.join()
    mine, pr = _cpu_split(run)
    assert pr > 0.005 and mine < 0.2 * pr, (mine, pr)


# ====================================================================== 3. T-054

def _fake_serve_env(monkeypatch, events, kwargs_box):
    class _Srv:
        def run(self, *_a):
            events.append("run")

    def build_stdio(*_a):
        events.append("build")
        return _Srv()

    def build_http(*_a):
        events.append("build")
        return object()

    def uv_run(app, *a, **k):
        kwargs_box.update(k, app=app)
        events.append("run")
    monkeypatch.setattr(deploy, "prepare", lambda h: (types.SimpleNamespace(package="p"), None,
                                                       types.SimpleNamespace(path="a"), types.SimpleNamespace(users=[])))
    monkeypatch.setattr(deploy, "build_stdio_server", build_stdio)
    monkeypatch.setattr(deploy, "build_http_app", build_http)
    monkeypatch.setattr(deploy, "host_warning", lambda h: "")
    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(run=uv_run))


@pytest.mark.parametrize("http", [False, True])
def test_t054_serve_freezes_once_after_build_single_process(monkeypatch, http):
    events, kw = [], {}
    _fake_serve_env(monkeypatch, events, kw)
    real_freeze = gc.freeze
    monkeypatch.setattr(gc, "freeze", lambda: events.append("freeze"))
    monkeypatch.setattr(gc, "collect", lambda *a: events.append("collect") or 0)
    assert deploy.serve(http) == 0
    assert gc.freeze is not real_freeze
    assert events == ["build", "collect", "freeze", "run"], events
    if http:
        # app 傳物件而不是 "module:app" 字串：uvicorn 不能開 reload／多 worker，不會在子行程重複凍結
        assert not isinstance(kw["app"], str)
        assert not {"reload", "workers"} & set(kw), kw


def test_t054_reload_after_freeze_leaves_no_frozen_cyclic_garbage():
    """gc.freeze 之後被換掉的物件若有循環，就永遠收不回。語意重新載入（Governance.reload 換 Store）不會留下循環垃圾。"""
    from semantic_mcp import Store
    was = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        s = Store(str(ROOT / "semantics"))
        s.errors()
        gc.collect()
        del s
        assert gc.collect() == 0
    finally:
        if was:
            gc.enable()


GC_SQL = [("SELECT 1 FROM", "mysql", ""), ("SELECT sleep(1), a, 'x", "mysql", ""),
          ("SELECT (" * 3000 + "1" + ")" * 3000, "mysql", None), ("SELECT a FROM t", "mysql", ""),
          ("SELECT 1 " + "--x\n" * 2_000, "mysql", None), ("SELECT 'a\\'b' FROM mysql.user", None, None)]


def test_t054_guard_never_calls_gc(monkeypatch):
    called = []
    for name in ("collect", "freeze", "unfreeze", "disable", "enable"):
        monkeypatch.setattr(gc, name, lambda *a, _n=name: called.append(_n))
    for sql, d, m in GC_SQL:
        _reason(sql, d, m)
    assert called == []


def _raise_with_local():
    caller_owned = {"conn": "呼叫端的資料"}   # noqa: F841
    raise ValueError("連線失敗")


CALLER_SQL = [("SELECT 1 FROM", ""), ("SELECT sleep(1), a, 'x", ""), ("SELECT (" * 3000 + "1" + ")" * 3000, None)]


@pytest.mark.parametrize("sql,mode", CALLER_SQL)
def test_t054_caller_finally_untouched(sql, mode):
    seen = {}
    with pytest.raises(ValueError):
        try:
            _raise_with_local()
        finally:
            ex = sys.exception()
            tb = ex.__traceback__
            frame = tb.tb_next.tb_frame
            assert _reason(sql, "mysql", mode)
            seen["ok"] = ex.__traceback__ is tb and "caller_owned" in frame.f_locals
    assert seen["ok"]


@pytest.mark.parametrize("sql,mode", CALLER_SQL)
def test_t054_caller_exit_untouched(sql, mode):
    class CM:
        def __enter__(self):
            return self

        def __exit__(self, t, v, tb):
            frame = tb.tb_next.tb_frame
            assert _reason(sql, "mysql", mode)
            self.ok = v.__traceback__ is tb and "caller_owned" in frame.f_locals
            return True
    with (cm := CM()):
        _raise_with_local()
    assert cm.ok


def _raise_inner():
    inner_owned = 1   # noqa: F841
    raise KeyError("內層")


@pytest.mark.parametrize("sql,mode", CALLER_SQL)
def test_t054_caller_nested_except_untouched(sql, mode):
    try:
        _raise_with_local()
    except ValueError as a:
        fa = a.__traceback__.tb_next.tb_frame
        try:
            _raise_inner()
        except KeyError as b:
            fb = b.__traceback__.tb_next.tb_frame
            assert _reason(sql, "mysql", mode)
            assert "caller_owned" in fa.f_locals and "inner_owned" in fb.f_locals


def test_t054_logging_still_shows_cause_chain():
    """日誌／Sentry 類工具：RejectedSQL 的 from e 原因鏈與 traceback 文字（檔名、行號、函式名）都還在。"""
    buf = io.StringIO()
    log = logging.getLogger("t054v")
    h = logging.StreamHandler(buf)
    log.addHandler(h)
    try:
        try:
            guard("SELECT 1 FROM", "mysql", "")
        except RejectedSQL:
            log.exception("拒絕")
    finally:
        log.removeHandler(h)
    out = buf.getvalue()
    assert "direct cause" in out and "_guard" in out and "sources.py" in out and "ParseError" in out, out


def test_t054_random_swallowed_tokenize_no_residue_gc_off():
    """隨機：危險命中＋沒收尾的字串／識別字／註解（讀法已知），GC 關著連跑 60 次，不殘留方言物件與 token。"""
    rng = random.Random(5454)
    heads = ["SELECT sleep(1),", "SELECT benchmark(1, 1),", "SELECT 1 FROM t FOR UPDATE,", "SELECT * FROM mysql.user WHERE",
             "SELECT 1; SELECT", "SELECT get_lock('a', 1),"]
    tails = [" 'x", ' "x', " `x", " 'a\\'", " /* x"]
    gc.collect()
    base_d, base_t = sum(isinstance(o, sqlglot.Dialect) for o in gc.get_objects()), \
        sum(isinstance(o, Token) for o in gc.get_objects())
    gc.disable()
    try:
        for _ in range(60):
            sql = rng.choice(heads) + " a," * rng.choice([10, 1000, 5000]) + rng.choice(tails)
            assert _reason(sql, "mysql", rng.choice(["", "ANSI_QUOTES", "NO_BACKSLASH_ESCAPES", "ANSI"]))
        objs = gc.get_objects()
        assert sum(isinstance(o, sqlglot.Dialect) for o in objs) - base_d == 0
        assert sum(isinstance(o, Token) for o in objs) - base_t < 50
    finally:
        gc.enable()

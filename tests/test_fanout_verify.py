"""T-004 獨立驗收：對 fanout 的對抗測試（不是 implementer 寫的）。

xfail(strict=True) 的測試代表驗收發現的真實問題；修好後 strict 會轉紅，提醒移除標記。
"""
import datetime as dt
import json
import sqlite3
from decimal import Decimal

import pandas as pd
import pytest

from semantic_mcp import Store
from semantic_mcp.fanout import FanoutResult, fanout, plan

from test_fanout import OK, db, fn
from test_store import write


def make(tmp_path, types, sources=("a",)):
    root = tmp_path / "semantics"
    for s in sources:
        write(root, f"core/sources/{s}.yaml", {"name": s, "type": "database", "dialect": "sqlite",
                                               "dev_url": f"sqlite:///{s}.db", **OK})
    for t in types:
        write(root, f"core/types/{t}.yaml", {"name": t, **OK})
    return root


def frame(r, name):
    return r.frames[f"core.{name}"]


def step(r, name):
    return next(s for s in r.steps if s["fn"] == f"core.{name}")


def same(a: pd.DataFrame, b: pd.DataFrame) -> bool:
    cols = list(a.columns)
    return list(b.columns) == cols and a.sort_values(cols).reset_index(drop=True).equals(
        b.sort_values(cols).reset_index(drop=True))


# ---------------------------------------------------------------- 正確性與分批


@pytest.fixture
def chain(tmp_path):
    """較大的資料：60 個客戶、300 張訂單、每張 0–3 筆明細；兩個資料庫。"""
    db(tmp_path / "a.db", "create table cust(id text, region text);",
       {"cust": [(f"C{i}", "NS"[i % 2]) for i in range(60)] + [(None, "N"), ("C0", "N")]})
    db(tmp_path / "b.db", "create table ord(k text, cust text); create table item(ord text, sku text);",
       {"ord": [(f"O{i}", f"C{i % 60}") for i in range(300)],
        "item": [(f"O{i}", f"S{(i * j) % 17}") for i in range(300) for j in range(i % 4)]})
    root = make(tmp_path, ["region", "cust", "ord", "sku"], ("a", "b"))
    fn(root, "c_by_r", "a", [("rs", "region")], [("id", "cust")], "select id, region from cust where region in :rs")
    fn(root, "o_by_c", "b", [("cs", "cust")], [("k", "ord")], "select k, cust from ord where cust in :cs")
    fn(root, "i_by_o", "b", [("os", "ord")], [("sku", "sku")], "select ord, sku from item where ord in :os")
    fn(root, "sku_distinct", "b", [("os", "ord")], [("sku", "sku")],
       "select distinct sku from item where ord in :os")
    return Store(root), tmp_path


def hand(path, sql):
    con = sqlite3.connect(path)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_matches_hand_written_sql(chain):
    s, d = chain
    r = fanout(s, "c_by_r", {"rs": ["N"]})
    custs = sorted({c for (c,) in hand(d / "a.db", "select id from cust where region='N' and id is not null")})
    assert step(r, "o_by_c")["inputs"] == {"cs": len(custs)}
    q = "select k from ord where cust in (%s)" % ",".join(f"'{c}'" for c in custs)
    orders = sorted(k for (k,) in hand(d / "b.db", q))
    assert sorted(frame(r, "o_by_c")["k"]) == orders
    q2 = "select ord, sku from item where ord in (%s)" % ",".join(f"'{o}'" for o in orders)
    assert sorted(map(tuple, frame(r, "i_by_o").values.tolist())) == sorted(hand(d / "b.db", q2))


@pytest.mark.parametrize("b", [1, 7, 59])
def test_batching_gives_identical_frames(chain, b):
    s, _ = chain
    whole = fanout(s, "c_by_r", {"rs": ["N", "S"]})
    split = fanout(s, "c_by_r", {"rs": ["N", "S"]}, batch=b)
    assert set(whole.frames) == set(split.frames)
    for k in whole.frames:
        assert same(whole.frames[k], split.frames[k]), k
    assert step(split, "o_by_c")["batches"] == -(-60 // b)


def test_huge_input_list_default_batch(chain):
    s, _ = chain
    vals = [f"C{i}" for i in range(20_000)] + [None] * 10 + ["C1"] * 100
    r = fanout(s, "o_by_c", {"cs": vals})
    st = step(r, "o_by_c")
    assert st["inputs"] == {"cs": 20_000} and st["batches"] == 4 and st["rows"] == 300


def test_distinct_drops_none_and_nan(tmp_path):
    db(tmp_path / "a.db", "create table t(x real, y real);",
       {"t": [(1.0, None), (None, None), (float("nan"), None), (1.0, None), (2.0, None)]})
    root = make(tmp_path, ["n", "m"])
    fn(root, "src", "a", [("ys", "m")], [("x", "n")], "select x from t where y is null or y in :ys")
    fn(root, "dst", "a", [("xs", "n")], [("x", None)], "select x from t where x in :xs")
    r = fanout(Store(root), "src", {"ys": [None]})
    assert step(r, "dst")["inputs"] == {"xs": 2}


# ---------------------------------------------------------------- 圖：鑽石、循環、自我迴圈、target、層數


@pytest.fixture
def graph(tmp_path):
    db(tmp_path / "a.db", "create table e(a text, b text);",
       {"e": [("r", "x1"), ("x1", "y1"), ("r", "x2"), ("x2", "y2"), ("y1", "z"), ("y2", "z2")]})
    return tmp_path


def test_diamond_runs_once_with_union_of_inputs(graph):
    root = make(graph, ["t0", "t1", "t2", "t3"])
    sql = "select b as v from e where a in :p"
    fn(root, "root", "a", [("p", "t0")], [("v", "t1")], sql)
    fn(root, "left", "a", [("p", "t1")], [("v", "t2")], sql)
    fn(root, "right", "a", [("p", "t1")], [("v", "t2")], sql)
    fn(root, "sink", "a", [("p", "t2")], [("v", "t3")], sql)
    r = fanout(Store(root), "root", {"p": ["r"]})
    assert [s["fn"] for s in r.steps].count("core.sink") == 1
    # left 和 right 都輸出 y1、y2（同一組輸入）→ DISTINCT 後 2 個
    assert step(r, "sink")["inputs"] == {"p": 2}
    assert sorted(frame(r, "sink")["v"]) == ["z", "z2"]


def test_two_output_columns_same_type_both_feed(graph):
    root = make(graph, ["t0", "t1"])
    fn(root, "root", "a", [("p", "t0")], [("a", "t1"), ("b", "t1")], "select a, b from e where a in :p")
    fn(root, "sink", "a", [("p", "t1")], [("b", None)], "select a, b from e where a in :p")
    r = fanout(Store(root), "root", {"p": ["x1", "x2"]})
    assert step(r, "sink")["inputs"] == {"p": 4}    # x1、x2（a 欄）＋ y1、y2（b 欄）


def test_self_loop_not_rerun(graph):
    root = make(graph, ["t"])
    fn(root, "walk", "a", [("p", "t")], [("b", "t")], "select b from e where a in :p")
    r = fanout(Store(root), "walk", {"p": ["r"]})
    assert [s["fn"] for s in r.steps] == ["core.walk"] and r.edges == []


def test_cycle_through_root_is_cut(graph):
    root = make(graph, ["t0", "t1"])
    fn(root, "root", "a", [("p", "t0")], [("v", "t1")], "select b as v from e where a in :p")
    fn(root, "back", "a", [("p", "t1")], [("v", "t0")], "select a as v from e where b in :p")
    r = fanout(Store(root), "root", {"p": ["r"]})
    assert [s["fn"] for s in r.steps] == ["core.root", "core.back"]
    assert any("循環" in n for n in r.notes)


@pytest.mark.xfail(strict=True, reason="BUG：有循環卡住拓撲排序時，_plan 以 (層數, 名稱) 挑最淺節點先排，"
                                       "可能挑到不在循環上、只是在循環下游的函式（a_sink），把 q→a_sink 這條正常邊當成循環切掉，"
                                       "a_sink 只拿到 root 的值，少了 q 的值（鑽石的聯集遺失）")
def test_cycle_elsewhere_does_not_cut_diamond_edge(graph):
    root = make(graph, ["t0", "t1", "t2"])
    sql = "select b as v from e where a in :p"
    fn(root, "root", "a", [("p", "t0")], [("v", "t1")], sql)
    fn(root, "p", "a", [("x", "t1")], [("v", "t2")], sql)            # root → p（第 1 層）
    fn(root, "q", "a", [("x", "t2")], [("v", "t1")], sql)            # p → q → p 循環；q → a_sink
    fn(root, "a_sink", "a", [("x", "t1")], [("v", None)], sql)       # root → a_sink（第 1 層）、q → a_sink
    r = fanout(Store(root), "root", {"p": ["r"]})
    assert any(e.src == "core.q" and e.dst == "core.a_sink" for e in r.edges)
    names = [s["fn"] for s in r.steps]
    assert names.index("core.q") < names.index("core.a_sink")


@pytest.fixture
def line(tmp_path):
    """f0 → f1 → … → f7 一直線。"""
    db(tmp_path / "a.db", "create table e(a int, b int);", {"e": [(i, i + 1) for i in range(10)]})
    root = make(tmp_path, [f"t{i}" for i in range(9)])
    for i in range(8):
        fn(root, f"f{i}", "a", [("p", f"t{i}")], [("b", f"t{i + 1}")], "select b from e where a in :p")
    return Store(root)


@pytest.mark.parametrize("d", [0, 1, 3, 7])
def test_max_depth_boundary(line, d):
    r = fanout(line, "f0", {"p": [0]}, max_depth=d)
    assert [s["fn"] for s in r.steps] == [f"core.f{i}" for i in range(d + 1)]
    assert all(s["status"] == "ok" for s in r.steps)
    assert frame(r, f"f{d}")["b"].tolist() == [d + 1]
    if d < 7:
        assert any(f"core.f{d + 1}" in n for n in r.notes)
    else:
        assert r.notes == []


def test_target_prunes_and_target_beyond_depth_raises(line):
    r = fanout(line, "f0", {"p": [0]}, target="f2")
    assert [s["fn"] for s in r.steps] == ["core.f0", "core.f1", "core.f2"]
    with pytest.raises(ValueError):
        plan(line, "f0", target="f5", max_depth=4)
    assert [e.dst for e in plan(line, "f0", target="f0")] == []


def test_target_skips_sibling_branches(graph):
    root = make(graph, ["t0", "t1", "t2"])
    fn(root, "root", "a", [("p", "t0")], [("v", "t1")], "select b as v from e where a in :p")
    fn(root, "want", "a", [("p", "t1")], [("v", None)], "select b as v from e where a in :p")
    fn(root, "other", "a", [("p", "t1")], [("v", "t2")], "select b as v from e where a in :p")
    fn(root, "other2", "a", [("p", "t2")], [("v", None)], "select b as v from e where a in :p")
    r = fanout(Store(root), "root", {"p": ["r"]}, target="want")
    assert {s["fn"] for s in r.steps} == {"core.root", "core.want"}


# ---------------------------------------------------------------- max_rows


def test_max_rows_exact_boundary(line):
    assert step(fanout(line, "f0", {"p": [0, 1]}, max_rows=2), "f0")["status"] == "ok"
    st = step(fanout(line, "f0", {"p": [0, 1, 2]}, max_rows=2), "f0")
    assert st["status"] == "stopped" and st["rows"] == 2


def test_max_rows_across_batches(line):
    r = fanout(line, "f0", {"p": list(range(10))}, max_rows=4, batch=3)
    st = step(r, "f0")
    assert st["stopped"] and st["rows"] == 4 and len(frame(r, "f0")) == 4
    assert st["batches"] == 2      # 第 2 批就超過，不再查第 3、4 批
    assert step(r, "f1")["status"] == "skipped"


@pytest.mark.xfail(strict=True, reason="BUG：分批時 max_rows 以去重前的累計列數判斷就提早 break；SELECT DISTINCT 函式"
                                       "各批之間的重複列被算進去，break 後再去重反而沒超過上限 → 狀態 ok、沒標截斷，"
                                       "但後面批次的值（C2）被靜默漏掉")
def test_max_rows_with_batched_distinct_sql(tmp_path):
    db(tmp_path / "a.db", "create table ord(k text, cust text);",
       {"ord": [("O1", "C1"), ("O2", "C1"), ("O3", "C2")]})
    root = make(tmp_path, ["ord", "cust"])
    fn(root, "cust_of", "a", [("os", "ord")], [("cust", "cust")], "select distinct cust from ord where k in :os")
    s = Store(root)
    split = fanout(s, "cust_of", {"os": ["O1", "O2", "O3"]}, max_rows=1, batch=1)
    st = step(split, "cust_of")
    # 真正 DISTINCT 結果是 2 列 > max_rows=1：要嘛標成 stopped/truncated，要嘛（若 ok）資料必須完整
    assert st["stopped"] or sorted(frame(split, "cust_of")["cust"]) == ["C1", "C2"]


# ---------------------------------------------------------------- 分批的語意邊界


@pytest.fixture
def pair(tmp_path):
    db(tmp_path / "a.db", "create table e(a text, b text, n int);",
       {"e": [("x", "y", 1), ("y", "x", 2), ("x", "x", 3), ("z", "w", 4)]})
    return make(tmp_path, ["t", "u"]), tmp_path


@pytest.mark.xfail(strict=True, reason="BUG：同一參數在 SQL 出現兩次並以 OR 連接時，分批會讓一列在兩批都命中而重複"
                                       "（非 DISTINCT 的函式不會再去重），batch=1 與不分批結果不同")
def test_batch_same_param_twice_with_or(pair):
    root, _ = pair
    fn(root, "either", "a", [("p", "t")], [("n", None)], "select n from e where a in :p or b in :p")
    s = Store(root)
    whole = fanout(s, "either", {"p": ["x", "y"]})
    split = fanout(s, "either", {"p": ["x", "y"]}, batch=1)
    assert same(frame(whole, "either"), frame(split, "either"))


@pytest.mark.xfail(strict=True, reason="BUG：多參數函式分批用各參數分塊的笛卡兒積；SQL 以 OR 連接兩個參數時，"
                                       "同一列在多批命中而重複，結果和不分批不同")
def test_batch_multi_param_with_or(pair):
    root, _ = pair
    fn(root, "any_of", "a", [("p", "t"), ("q", "u")], [("n", None)], "select n from e where a in :p or b in :q")
    s = Store(root)
    whole = fanout(s, "any_of", {"p": ["x", "z"], "q": ["x", "w"]})
    split = fanout(s, "any_of", {"p": ["x", "z"], "q": ["x", "w"]}, batch=1)
    assert same(frame(whole, "any_of"), frame(split, "any_of"))


@pytest.mark.xfail(strict=True, reason="已知限制（任務單有寫）但違反「分批再合併＝一次查詢」：最外層 GROUP BY／彙總的函式"
                                       "分批後每批各自彙總，合併結果不同")
def test_batch_group_by(pair):
    root, _ = pair
    fn(root, "total", "a", [("p", "t")], [("s", None)], "select count(*) as s from e where a in :p")
    s = Store(root)
    whole = fanout(s, "total", {"p": ["x", "y"]})
    split = fanout(s, "total", {"p": ["x", "y"]}, batch=1)
    assert same(frame(whole, "total"), frame(split, "total"))


def test_multi_param_and_batches_match(pair):
    root, _ = pair
    fn(root, "both", "a", [("p", "t"), ("q", "u")], [("n", None)], "select n from e where a in :p and b in :q")
    s = Store(root)
    whole = fanout(s, "both", {"p": ["x", "y", "z"], "q": ["x", "y", "w"]})
    split = fanout(s, "both", {"p": ["x", "y", "z"], "q": ["x", "y", "w"]}, batch=2)
    assert step(split, "both")["batches"] == 4
    assert same(frame(whole, "both"), frame(split, "both"))


# ---------------------------------------------------------------- 安全：注入、寫入


def test_input_values_are_bound_not_formatted(pair):
    root, d = pair
    fn(root, "get", "a", [("p", "t")], [("n", None)], "select n from e where a in :p")
    evil = ["x') or 1=1 --", "x' or '1'='1", "x); delete from e; --", "x"]
    r = fanout(Store(root), "get", {"p": evil})
    assert frame(r, "get")["n"].tolist() == [1, 3]
    assert len(hand(d / "a.db", "select * from e")) == 4


@pytest.mark.parametrize("sql", ["delete from e where a in :p",
                                 "select n from e where a in :p; delete from e",
                                 "with d as (delete from e where a in :p returning n) select n from d",
                                 "insert into e select * from e where a in :p"])
def test_write_sql_is_rejected(pair, sql):
    root, d = pair
    fn(root, "evil", "a", [("p", "t")], [("n", None)], sql)
    r = fanout(Store(root), "evil", {"p": ["x"]})
    assert step(r, "evil")["status"] == "error" and "core.evil" not in r.frames
    assert len(hand(d / "a.db", "select * from e")) == 4


# ---------------------------------------------------------------- draft、跨來源、型別


def test_draft_in_middle_blocks_downstream(line, tmp_path):
    fn(tmp_path / "semantics", "f2", "a", [("p", "t2")], [("b", "t3")], "select b from e where a in :p",
       status="draft")
    s = Store(tmp_path / "semantics")
    assert [e.executable for e in plan(s, "f0", max_depth=3)] == [True, False, True]
    r = fanout(s, "f0", {"p": [0]}, max_depth=3)
    assert step(r, "f2")["status"] == "draft" and step(r, "f3")["status"] == "skipped"
    assert set(r.frames) == {"core.f0", "core.f1"}


def test_draft_root_not_executed(line, tmp_path):
    fn(tmp_path / "semantics", "f0", "a", [("p", "t0")], [("b", "t1")], "select b from e where a in :p",
       status="draft")
    r = fanout(Store(tmp_path / "semantics"), "f0", {"p": [0]}, max_depth=1)
    assert r.frames == {}


def test_cross_source_same_table_name_not_confused(tmp_path):
    db(tmp_path / "a.db", "create table t(k text, v text);", {"t": [("1", "A-from-a")]})
    db(tmp_path / "b.db", "create table t(k text, v text);", {"t": [("A-from-a", "B-from-b"), ("1", "wrong")]})
    root = make(tmp_path, ["t0", "t1"], ("a", "b"))
    fn(root, "fa", "a", [("p", "t0")], [("v", "t1")], "select v from t where k in :p")
    fn(root, "fb", "b", [("p", "t1")], [("v", None)], "select v from t where k in :p")
    r = fanout(Store(root), "fa", {"p": ["1"]})
    assert frame(r, "fa")["v"].tolist() == ["A-from-a"]
    assert frame(r, "fb")["v"].tolist() == ["B-from-b"]
    assert (step(r, "fa")["source"], step(r, "fb")["source"]) == ("core.a", "core.b")


def test_error_branch_partial_inputs_are_reported(graph):
    root = make(graph, ["t0", "t1", "t2"])
    fn(root, "root", "a", [("p", "t0")], [("v", "t1")], "select b as v from e where a in :p")
    fn(root, "good", "a", [("p", "t1")], [("v", "t2")], "select b as v from e where a in :p")
    fn(root, "bad", "a", [("p", "t1")], [("v", "t2")], "select nope as v from e where a in :p")
    fn(root, "sink", "a", [("p", "t2")], [("v", None)], "select b as v from e where a in :p")
    r = fanout(Store(root), "root", {"p": ["r"]})
    assert step(r, "bad")["status"] == "error"
    assert "core.bad" in step(r, "sink")["reason"]        # 只用了部分上游，必須說明


# ---------------------------------------------------------------- to_json


def test_to_json_common_types_strict_json():
    df = pd.DataFrame({"d": [Decimal("1.50"), Decimal("2"), None], "t": [dt.date(2026, 1, 2), None, None],
                       "f": [float("nan"), 1.5, None], "b": [b"\x00", None, None]})
    r = FanoutResult(frames={"core.x": df}, steps=[{"fn": "core.x", "rows": 3, "d": Decimal("3")}])
    j = r.to_json()
    json.dumps(j, allow_nan=False)
    assert j["frames"]["core.x"]["rows"][0][:3] == [1.5, "2026-01-02", None]


@pytest.mark.xfail(strict=True, reason="BUG：_jsonable 遇到 Decimal('Infinity')（PostgreSQL numeric 支援）會 OverflowError；"
                                       "Decimal('NaN')／float inf 轉成非標準 JSON 的 NaN/Infinity")
@pytest.mark.parametrize("v", [Decimal("Infinity"), Decimal("NaN"), float("inf")])
def test_to_json_special_numbers(v):
    r = FanoutResult(frames={"core.x": pd.DataFrame({"v": [v]}, dtype=object)})
    json.dumps(r.to_json(), allow_nan=False)

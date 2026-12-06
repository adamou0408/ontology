"""T-072：回答固定附出處（citation／citation_text）。

server 依這次實際算的東西產生：指標全名＋中文名＋版本、核可人與時間、實際起訖日期（存量寫「截至」）、分組與篩選、
規則與 applied 的每一條、遮罩與小組隱藏數、資料來源。不含連線字串、SQL 參數值以外的機密、資料列的值。
compute 快取（T-066）連 citation 一起存，命中時內容相同。query 附「未經核可指標口徑」的固定提示。
"""
import asyncio
import json
import sqlite3

import pytest

from semantic_mcp import Store
from semantic_mcp.compute import Computer
from semantic_mcp.governance import HISTORY
from semantic_mcp.server import INSTRUCTIONS, Tools, build_server
from test_store import write
from test_t022 import _store
from test_t066 import TODAY, Env

LINE_KEYS = ("【出處】指標：", "期間：", "規則：", "遮罩：")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.delenv("SEMANTIC_COMPUTE_CACHE_TTL_S", raising=False)
    monkeypatch.delenv("SEMANTIC_COMPUTE_CACHE_MAX", raising=False)
    monkeypatch.setenv("SEMANTIC_RATE_LIMIT_PER_MIN", "0")


def _comp(root, restricted=False, **kw) -> dict:
    out = Computer(Store(root), "s", TODAY, restricted=restricted).compute(kw.pop("metric", "amount"), **kw)
    assert "error" not in out, out
    return out


def _timed(tmp_path):
    """test_t022 的小資料加上日期欄 dt（2026-08-15）與 time_field，給期間測試用。"""
    r = _store(tmp_path)
    con = sqlite3.connect(tmp_path / "r.db")
    con.execute("alter table ln add column dt text")
    con.execute("update ln set dt = '2026-08-15'")
    con.commit()
    con.close()
    write(r, "s/fields/ln_dt.yaml", {"name": "日期", "table": "ln", "column": "dt", "meaning": "m",
                                     "status": "approved"})
    write(r, "s/metrics/amount.yaml", {
        "name": "金額", "source": "db", "uses": ["ln"], "time_field": "ln_dt",
        "sql": "SELECT l.ono, l.lno, l.cat, l.dt AS ln_dt, l.qty * l.price AS value FROM ln l",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "lno"}, {"column": "cat"}, {"column": "ln_dt"},
                    {"column": "value"}],
        "definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], "status": "approved"})
    assert Store(r).errors() == [], Store(r).errors()
    return r


def _lines(text: str) -> list[str]:
    ls = text.split("\n")
    assert 3 <= len(ls) <= 5, text
    for ln, k in zip(ls, LINE_KEYS):
        assert ln.startswith(k), (ln, k)
    return ls


# ====================================================================== 基本格式

def test_compute_has_citation_and_text(tmp_path):
    r = _store(tmp_path)
    out = _comp(r, group_by=["cat"])
    c = out["citation"]
    assert c["metric"]["id"] == "s.amount" and c["metric"]["name"] == "金額"
    assert c["sources"] == ["db（s.db）"]
    ls = _lines(out["citation_text"])
    assert "金額（s.amount）" in ls[0]
    assert "核可：語意檔標記 approved（無核可流程紀錄）" in ls[0]      # 手寫的語意檔沒有 .history
    assert "分組：cat" in ls[1] and "篩選：無" in ls[1]
    assert ls[3] == "遮罩：無｜來源：db（s.db）"


def test_period_is_actual_dates(tmp_path):
    r = _timed(tmp_path)
    out = _comp(r, period="2026Q3")
    assert "期間：2026-07-01～2026-09-30｜" in out["citation_text"]
    assert out["citation"]["period"]["from"] == "2026-07-01" and out["citation"]["period"]["to"] == "2026-09-30"
    out = _comp(r, period={"from": "2026-07", "to": "2026-08"}, compare={"from": "2026-05", "to": "2026-06"})
    assert "期間：2026-07-01～2026-08-31（比較期 2026-05-01～2026-06-30）" in out["citation_text"]
    out = _comp(r, period="2026-11..")                                   # 開放迄：寫資料截至今天
    assert "期間：2026-11-01～（資料截至 2026-12-01）" in out["citation_text"]
    out = _comp(r, period="2026")                                        # 迄在今天之後
    assert "期間：2026-01-01～2026-12-31（資料截至 2026-12-01）" in out["citation_text"]
    out = _comp(r)
    assert "期間：全部期間（未指定 period；資料截至 2026-12-01）" in out["citation_text"]


def test_snapshot_period_written_as_of(tmp_path):
    r = _store(tmp_path)
    write(r, "s/fields/hdr_dt.yaml", {"name": "日期", "table": "ln", "column": "dt", "meaning": "m",
                                      "status": "approved"})
    write(r, "s/metrics/bal.yaml", {
        "name": "餘額", "source": "db", "uses": ["ln"], "additivity": "snapshot", "time_field": "hdr_dt",
        "snapshot_mode": "as_of",
        "sql": "SELECT l.ono, '2026-01-01' AS hdr_dt, l.qty AS value FROM ln l WHERE '2026-01-01' <= :as_of",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "hdr_dt"}, {"column": "value"}],
        "definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}], "status": "approved"})
    assert Store(r).errors() == [], Store(r).errors()
    out = _comp(r, metric="bal", period="2026-10")
    ls = _lines(out["citation_text"])
    assert ls[1].startswith("期間：截至 2026-10-31（期間 2026-10 的期末）")
    assert out["citation"]["period"]["as_of"] == "2026-10-31"
    for a in out["applied"]:                                             # applied 的每一條都在
        assert a in ls[2]
    out = _comp(r, metric="bal")
    assert "期間：截至 2026-12-01（未指定 period，取今天的存量）" in out["citation_text"]


def test_rules_and_applied_listed(tmp_path):
    r = _store(tmp_path)
    write(r, "s/rules/no_void.yaml", {"name": "排除作廢", "statement": "作廢單不算", "applies_to": ["s.amount"],
                                      "status": "approved"})
    assert Store(r).errors() == [], Store(r).errors()
    out = _comp(r, group_by=["cat"], top=1)
    ls = _lines(out["citation_text"])
    assert "排除作廢（s.no_void）" in ls[2]
    assert out["applied"] and all(a in ls[2] for a in out["applied"])
    assert out["citation"]["rules"] == ["排除作廢（s.no_void）"]


def test_filters_listed(tmp_path):
    r = _store(tmp_path)
    out = _comp(r, filters={"cat": ["A", "B"]})
    assert 'cat in ["A", "B"]' in out["citation_text"]
    out = _comp(r, filters={"cat": "A"})
    assert "篩選：cat = A" in out["citation_text"]


def test_approval_from_history(tmp_path):
    r = _store(tmp_path)
    h = r / HISTORY / "s" / "amount.jsonl"
    h.parent.mkdir(parents=True)
    h.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in [
        {"version": 1, "at": "2026-11-01T01:00:00+00:00", "by": "a", "action": "propose"},
        {"version": 2, "at": "2026-11-02T01:00:00+00:00", "by": "x", "action": "approve", "effective": False,
         "approvals": ["x"]},
        {"version": 3, "at": "2026-11-03T01:00:00+00:00", "by": "y", "action": "approve", "effective": True,
         "approvals": ["x", "y"]},
    ]) + "\n", encoding="utf-8")
    out = _comp(r)
    m = out["citation"]["metric"]
    assert m["version"] == 3 and m["approved_by"] == ["x", "y"] and m["approved_at"].startswith("2026-11-03")
    assert "金額（s.amount）v3｜核可：x、y 2026-11-03" in out["citation_text"]


# ====================================================================== 遮罩、不含機密值

def test_small_groups_written_and_no_values(tmp_path):
    r = _store(tmp_path)
    out = _comp(r, restricted=True, group_by=["cat"])
    assert out.get("small_groups_masked")
    ls = _lines(out["citation_text"])
    assert f"{out['small_groups_masked']} 組明細太少" in ls[3] and "值以 *** 表示" in ls[3]
    assert out["citation"]["masking"]["small_groups_masked"] == out["small_groups_masked"]
    _no_secrets(out, tmp_path, ("60", "10.0"))


def test_masked_dimension_written(tmp_path):
    r = _store(tmp_path)
    write(r, "s/fields/hdr_region.yaml", {"name": "區域", "table": "hdr", "column": "region", "meaning": "m",
                                          "sensitivity": "confidential", "status": "approved"})
    out = _comp(r, group_by=["hdr_region"])
    assert out.get("masked")
    ls = _lines(out["citation_text"])
    assert "hdr_region" in ls[3] and "機密／個資" in ls[3]
    assert out["citation"]["masking"]["masked_columns"] == out["masked"]
    _no_secrets(out, tmp_path, ('"N"', '"S"', "N、S", "= N", "= S"))


def _no_secrets(out: dict, tmp_path, values=()) -> None:
    text = out["citation_text"] + json.dumps(out["citation"], ensure_ascii=False)
    assert str(tmp_path) not in text and "sqlite:" not in text and "SELECT" not in text
    for v in values:                                                     # 真實的值（金額、區域）不在出處裡
        assert v not in text, v


# ====================================================================== 快取連 citation 一起存

def test_cache_hit_has_same_citation(tmp_path):
    env = Env(tmp_path)
    a = env.call("biz", group_by=["cat"])
    assert a.get("citation_text")
    b = env.call("biz", group_by=["cat"])
    assert env.tools.compute_cache.hits == 1
    assert b["citation"] == a["citation"] and b["citation_text"] == a["citation_text"]
    b["citation"]["applied"].append("x")                               # 改回應不會改到快取
    c = env.call("biz", group_by=["cat"])
    assert c["citation_text"] == a["citation_text"] and "x" not in c["citation"]["applied"]


# ====================================================================== query／fanout／instructions

def test_query_citation_text(tmp_path):
    r = _store(tmp_path)
    t = Tools(Store(r), "s", today=TODAY)
    sql = "SELECT cat,\n  SUM(qty) AS q FROM ln WHERE ono <> 'A123456789' GROUP BY cat" + " " * 50 + "-- " + "x" * 300
    out = t.query(sql)
    assert "error" not in out, out
    txt = out["citation_text"]
    assert txt.startswith("【出處】以下為自由查詢結果，未經核可指標口徑；SQL：SELECT cat, SUM(qty)")
    assert txt.endswith("…") and len(txt.split("SQL：", 1)[1]) == 201
    assert "A123456789" not in txt                                       # 個資樣式（身分證）遮掉


def test_instructions_require_verbatim_citation():
    assert "citation_text" in INSTRUCTIONS and "原樣" in INSTRUCTIONS


def test_mcp_call_returns_citation_text(tmp_path):
    """經 MCP server（與用戶端相同的路徑）呼叫 compute：回應有 citation_text，instructions 有要求。"""
    r = _timed(tmp_path)
    server = build_server(Tools(Store(r), "s", today=TODAY))
    assert "citation_text" in (server.instructions or "")

    async def go():
        res = await server.call_tool("compute", {"metric": "amount", "period": "2026Q3"})
        return json.loads(res.content[0].text)
    out = asyncio.run(go())
    assert out["citation_text"].startswith("【出處】指標：金額（s.amount）")
    assert "期間：2026-07-01～2026-09-30" in out["citation_text"]

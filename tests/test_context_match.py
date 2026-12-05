"""T-009 context 比對強化：用中性的小語意（氣象站），測日常說法的部分命中、排序、門檻、期間規則、簡報長度、未命中紀錄。"""
import json
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.governance import Governance
from semantic_mcp.matching import feedback_path
from semantic_mcp import matching
from semantic_mcp.server import Tools
from test_store import write

OK = {"status": "approved"}
EX = {"examples": [{"question": "q", "correct": "c"}], "not_": ["別的東西"]}


def station(root, extra_metrics: int = 0):
    write(root, "wx/package.yaml", {"description": "氣象站"})
    write(root, "wx/sources/db.yaml", {"name": "觀測資料庫", "type": "database", "dialect": "sqlite",
                                       "dev_url": "sqlite:///none.db", "description": "觀測紀錄", **OK})
    write(root, "wx/types/day.yaml", {"name": "日期字串", "base": "date", "format": "YYYY-MM-DD", **OK})
    write(root, "wx/tables/readings.yaml", {"name": "觀測紀錄", "source": "db", "physical": "readings",
                                            "grain": "一次觀測", **OK})
    write(root, "wx/fields/read_day.yaml", {"name": "觀測日期", "table": "readings", "column": "day",
                                            "meaning": "量測當天", "semantic_type": "day", **OK})
    write(root, "wx/fields/rain_value.yaml", {"name": "雨量", "table": "readings", "column": "rain",
                                              "meaning": "這次觀測的雨量讀數", **OK})
    write(root, "wx/fields/valid.yaml", {"name": "有效旗標", "table": "readings", "column": "ok",
                                         "meaning": "Y 才是有效讀數", **OK})
    write(root, "wx/rules/day_format.yaml", {"name": "日期格式", "statement": "DAYFORMAT 日期欄位是 YYYY-MM-DD 字串",
                                             "applies_to": ["day"], **OK})
    write(root, "wx/rules/valid_only.yaml", {"name": "只算有效讀數", "statement": "VALIDONLY 有效旗標 Y 才算",
                                             "applies_to": ["readings"], "sql_any": ["ok = 'Y'"], **OK})
    write(root, "wx/metrics/avg_temp.yaml", {"name": "平均溫度", "aliases": ["均溫"], "source": "db",
                                             "definition": "有效讀數的溫度平均（攝氏），依觀測日期歸屬",
                                             "sql": "SELECT day, temp AS value FROM readings WHERE ok = 'Y'",
                                             "aggregate": "avg", "time_field": "read_day", **EX, **OK})
    write(root, "wx/metrics/rainfall.yaml", {"name": "累積雨量", "aliases": ["雨量", "下了多少雨"], "source": "db",
                                             "definition": "有效讀數的雨量加總（毫米），依觀測日期歸屬",
                                             "sql": "SELECT day, rain AS value FROM readings WHERE ok = 'Y'",
                                             "time_field": "read_day", **EX, **OK})
    write(root, "wx/concepts/scorcher.yaml", {"name": "酷熱日", "aliases": ["熱浪日"], "source": "db",
                                              "definition": "單日最高溫度超過 30 度的日子",
                                              "sql": "SELECT day FROM readings WHERE ok = 'Y' GROUP BY day HAVING MAX(temp) > 30",
                                              **EX, **OK})
    write(root, "wx/concepts/draft_idea.yaml", {"name": "草稿用語", "definition": "下了多少雨的草稿"})
    for i in range(extra_metrics):
        write(root, f"wx/metrics/m{i:02d}.yaml", {"name": f"填充指標{i:02d}", "source": "db", "definition": f"DEF{i:02d}",
                                                  "sql": "SELECT day, temp AS value FROM readings WHERE ok = 'Y'",
                                                  **EX, **OK})
    return root


@pytest.fixture
def root(tmp_path):
    return station(tmp_path / "sem")


@pytest.fixture
def tools(root):
    t = Tools(Store(root), "wx", today="2026-12-01")
    assert t.store.errors() == [], t.store.errors()
    return t


def ids(hits):
    return [h.split(".", 1)[1] for h in hits]


# ---------------------------------------------------------------- 部分說法命中

def test_partial_phrase_finds_metric(tools):
    c = tools.context("昨天到底下了多少的雨？")          # 「下了多少雨」中間多了一個字
    assert ids(c["likely"])[0] == "rainfall"
    p = {x["id"]: x for x in c["possible"]}
    assert p["wx.rainfall"]["via"] == "term" and p["wx.rainfall"]["fragments"]
    assert "## 最可能用到的指標／業務用語" in c["markdown"]
    assert c["markdown"].index("累積雨量（wx.rainfall）") < c["markdown"].index("## 全域規則")


def test_gapped_characters_match(tools):
    c = tools.context("這週雨的量有多少")                 # 「雨量」拆成「雨的量」
    p = {x["id"]: x for x in c["possible"]}
    assert "wx.rainfall" in p and "雨的量" in p["wx.rainfall"]["fragments"]


def test_definition_overlap_finds_concept(tools):
    c = tools.context("最高溫度超過的日子有哪些")
    p = {x["id"]: x for x in c["possible"]}
    assert p["wx.scorcher"]["via"] == "definition"
    assert "wx.scorcher" in c["likely"]


# ---------------------------------------------------------------- 排序

def test_ranking_exact_then_term_then_definition(tools):
    hits = tools._index().rank("均溫，還有下了多少的雨，最高溫度超過的日子")
    order = [h.id for h in hits]
    via = {h.id: h.via for h in hits}
    assert via["wx.avg_temp"] == "exact" and via["wx.rainfall"] == "term" and via["wx.scorcher"] == "definition"
    assert order.index("wx.avg_temp") < order.index("wx.rainfall") < order.index("wx.scorcher")


def test_same_score_metric_before_field(tools):
    hits = tools._index().rank("雨量")
    top = [(h.id, h.score) for h in hits[:2]]
    assert top[0][1] == top[1][1] == 3.0
    assert [h for h, _ in top] == ["wx.rainfall", "wx.rain_value"]


def test_drafts_never_ranked(tools):
    assert "wx.draft_idea" not in {h.id for h in tools._index().rank("下了多少雨的草稿")}


# ---------------------------------------------------------------- 門檻

def test_unrelated_question_has_no_candidates(tools):
    c = tools.context("今天天氣如何")
    assert c["possible"] == [] and c["likely"] == []
    assert "## 可能相關" not in c["markdown"]


def test_single_common_gram_below_threshold(tools):
    assert tools._index().rank("有多少") == []
    assert len(tools.context("均溫" + "多少" * 10)["possible"]) <= 6


# ---------------------------------------------------------------- 規則與期間

def test_period_question_attaches_period_rules(tools):
    c = tools.context("上個月的均溫")
    assert c["period_rules"] == ["wx.day_format"]
    md = c["markdown"]
    assert "## 期間" in md and "DAYFORMAT" in md.split("## 期間")[1].split("\n## ")[0]
    assert "DAYFORMAT" not in md.split("## 全域規則")[1].split("\n## ")[0]   # 不重複列在全域規則
    assert "VALIDONLY" in md                            # 套用的規則照舊


def test_no_period_keeps_global_rules(tools):
    c = tools.context("均溫")
    assert c["period_rules"] == [] and "## 期間" not in c["markdown"]
    assert "DAYFORMAT" in c["markdown"].split("## 全域規則")[1]


@pytest.mark.parametrize("q", ["2026 年 11 月的雨量", "第三季雨量", "最近三個月雨量", "Q3 rainfall", "每月雨量"])
def test_period_words_detected(tools, q):
    assert tools.context(q)["period_rules"] == ["wx.day_format"]


# ---------------------------------------------------------------- 簡報長度

def _catalog(md: str) -> list[str]:
    sec = md.split("## 指標與業務用語目錄")[1].split("\n## ")[0].split("---")[0]
    return [ln for ln in sec.splitlines() if ln.startswith("- ")]


def test_catalog_lists_every_metric_and_concept_one_line(tmp_path):
    """T-014：目錄列出全部指標與業務用語，每個一行（名稱、id、最多 3 個同義詞、定義前 40 字），草稿不列。"""
    t = Tools(Store(station(tmp_path / "sem", extra_metrics=40)), "wx", today="2026-12-01")
    c = t.context("均溫")
    lines = _catalog(c["markdown"])
    assert len(lines) == len(c["catalog"]) == 43
    assert "wx.draft_idea" not in c["catalog"] and "草稿用語" not in "\n".join(lines)
    assert "- 填充指標07（wx.m07）：DEF07" in lines
    assert "- 累積雨量（wx.rainfall）｜又稱 雨量、下了多少雨：有效讀數的雨量加總（毫米），依觀測日期歸屬" in lines
    assert "wx.avg_temp" not in c["other_candidates"] and len(c["other_candidates"]) == 42


def test_catalog_line_caps_aliases_and_definition(tmp_path):
    root = station(tmp_path / "sem")
    write(root, "wx/metrics/long.yaml", {"name": "長指標", "aliases": ["甲一", "乙二", "丙三", "丁四"], "source": "db",
                                         "definition": "字" * 60, "sql": "SELECT day, 1 AS value FROM readings",
                                         **EX, **OK})
    c = Tools(Store(root), "wx", today="2026-12-01").context("均溫")
    line = next(ln for ln in _catalog(c["markdown"]) if "wx.long" in ln)
    assert line == "- 長指標（wx.long）｜又稱 甲一、乙二、丙三：" + "字" * 40 + "…"


def test_catalog_matched_first(tmp_path):
    t = Tools(Store(station(tmp_path / "sem", extra_metrics=5)), "wx", today="2026-12-01")
    c = t.context("昨天下了多少的雨")                  # 部分命中累積雨量 → 排目錄第一
    assert c["catalog"][0] == "wx.rainfall" and _catalog(c["markdown"])[0].startswith("- 累積雨量（wx.rainfall）")
    c = t.context("熱浪日有幾天")                      # 完整命中業務用語 → 排第一
    assert c["catalog"][0] == "wx.scorcher"


def test_catalog_names_only_over_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("SEMANTIC_CATALOG_MAX", "10")
    t = Tools(Store(station(tmp_path / "sem", extra_metrics=12)), "wx", today="2026-12-01")
    c = t.context("均溫")
    lines = _catalog(c["markdown"])
    assert len(lines) == 15 and "- 填充指標03（wx.m03）" in lines and "DEF" not in "\n".join(lines)
    assert "search(詞)" in c["markdown"].split("## 指標與業務用語目錄")[1]


def test_brief_says_matches_are_hints_and_compute_first(tools):
    md = tools.context("均溫")["markdown"]
    head = md.split("\n## ")[0]
    assert "只是字面提示" in head and "get(id)" in head and "compute" in head and "list_dimensions" in head


def test_instructions_say_pick_from_catalog_and_compute_first():
    from semantic_mcp.server import INSTRUCTIONS
    for w in ("目錄", "只是字面提示", "get(id)", "口徑", "compute", "list_dimensions", "query"):
        assert w in INSTRUCTIONS, w


def test_core_catalog_size():
    """真正 core 的目錄大小（記錄在 T-014 結果；超過這個值要重新評估格式）。"""
    from pathlib import Path
    core = Tools(Store(Path(__file__).resolve().parent.parent / "semantics"), "core", today="2026-12-01")
    objs = [(f, core._obj(f)) for kind in ("metric", "concept") for f in core.store.of_kind(kind) if core._approved(f)]
    lines, names_only = matching.catalog_lines(objs)
    assert not names_only and len("\n".join(lines)) < 4000


# ---------------------------------------------------------------- 未命中紀錄

def test_unmatched_question_is_logged_and_listed_in_gaps(root, tools):
    c = tools.context("昨天下了多少的雨")
    assert c["unmatched_logged"] is True
    recs = [json.loads(x) for x in feedback_path(root).read_text(encoding="utf-8").splitlines()]
    assert recs[-1]["question"] == "昨天下了多少的雨" and "wx.rainfall" in recs[-1]["candidates"]
    assert recs[-1]["package"] == "wx" and recs[-1]["at"]
    assert tools.context("均溫")["unmatched_logged"] is False      # 完整命中指標：不記
    g = tools.gaps()
    assert g["unmatched_questions"][0]["question"] == "昨天下了多少的雨"
    assert Store(root).errors() == []                                 # .feedback 不會被當成語意包


def test_gaps_lists_at_most_20_recent(tools):
    for i in range(25):
        tools.context(f"完全無關的問題{i}")
    qs = [r["question"] for r in tools.gaps()["unmatched_questions"]]
    assert len(qs) == 20 and qs[0] == "完全無關的問題24"


def test_log_failure_never_breaks_context(root, tools):
    (root / ".feedback").write_text("不是資料夾", encoding="utf-8")
    c = tools.context("昨天下了多少的雨")
    assert c["unmatched_logged"] is False and "wx.rainfall" in c["likely"]
    assert tools.gaps()["unmatched_questions"] == []


def test_feedback_does_not_trigger_reload(root, tools):
    g = Governance(root, user="tester", tools=tools)
    before = g._fp
    tools.context("昨天下了多少的雨")
    assert g._fingerprint() == before


# ---------------------------------------------------------------- search

def test_search_falls_back_to_fuzzy(tools):
    r = tools.search("下了多少的雨")
    assert r["candidates"][0]["id"] == "wx.rainfall" and r["candidates"][0]["match"] == "fuzzy"
    assert "get(id)" in r["note"]


# ---------------------------------------------------------------- T-014：紀錄輪替、檔尾讀取、通用片段

def test_feedback_rotates_over_max_lines(root, tools, monkeypatch):
    monkeypatch.setenv("SEMANTIC_FEEDBACK_MAX_LINES", "10")
    for i in range(25):
        tools.context(f"完全無關的問題{i}")
    p = feedback_path(root)
    old = p.with_name(p.name + ".1")
    cur = p.read_text(encoding="utf-8").splitlines()
    assert len(cur) == 5 and len(old.read_text(encoding="utf-8").splitlines()) == 10
    assert json.loads(cur[-1])["question"] == "完全無關的問題24"
    assert tools.gaps()["unmatched_questions"][0]["question"] == "完全無關的問題24"


def test_gaps_reads_only_tail(root, tools, monkeypatch):
    p = feedback_path(root)
    p.parent.mkdir(parents=True)
    rec = json.dumps({"question": "舊" * 1500}, ensure_ascii=False)
    p.write_text((rec + "\n") * 300, encoding="utf-8")       # 約 1.3 MB
    tools.context("完全無關的最新問題")
    monkeypatch.setattr(matching, "TAIL_BLOCK", 8 * 1024)
    reads = []
    real_open = Path.open

    class Spy:
        def __init__(self, f):
            self.f = f

        def read(self, n=-1):
            reads.append(n)
            return self.f.read(n)

        def __getattr__(self, k):
            return getattr(self.f, k)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

    def spy(self, mode="r", *a, **kw):
        f = real_open(self, mode, *a, **kw)
        return Spy(f) if self == p and "b" in mode else f
    monkeypatch.setattr(Path, "open", spy)
    qs = tools.gaps()["unmatched_questions"]
    assert qs[0]["question"] == "完全無關的最新問題" and len(qs) == 20
    assert 0 < sum(reads) < p.stat().st_size / 2


def test_generic_grams_alone_do_not_hit(tmp_path):
    root = station(tmp_path / "sem")
    write(root, "wx/metrics/owed.yaml", {"name": "欠繳費用", "aliases": ["欠我們"], "source": "db",
                                         "definition": "還沒繳的費用", "sql": "SELECT day, 1 AS value FROM readings",
                                         **EX, **OK})
    t = Tools(Store(root), "wx", today="2026-12-01")
    assert "wx.owed" not in t.context("跟我們一起去看雨")["likely"]
    assert "wx.owed" in t.context("誰欠我們錢")["likely"]

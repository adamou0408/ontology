"""T-009 獨立驗收（驗收者沒有寫這段程式）：通用性（中性的圖書館語意，中英混合）、穩健性、回饋紀錄、找到但未修的問題（strict xfail）。
召回率量測是腳本，不在這裡（見驗收報告）。"""
import json
import re
import shutil
import threading
import time
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp import matching
from semantic_mcp.governance import Governance
from semantic_mcp.matching import feedback_path, mentions_period
from semantic_mcp.server import Tools
from test_store import write

OK = {"status": "approved"}
EX = {"examples": [{"question": "q", "correct": "c"}], "not_": ["別的東西"]}
SRC = Path(__file__).resolve().parent.parent / "src" / "semantic_mcp"
REPO_SEM = Path(__file__).resolve().parent.parent / "semantics"


def library(root: Path) -> Path:
    write(root, "lib/package.yaml", {"description": "圖書館"})
    write(root, "lib/sources/db.yaml", {"name": "館藏資料庫", "type": "database", "dialect": "sqlite",
                                        "dev_url": "sqlite:///none.db", "description": "借閱紀錄", **OK})
    write(root, "lib/types/day.yaml", {"name": "日期字串", "base": "date", "format": "YYYY-MM-DD", **OK})
    write(root, "lib/tables/loans.yaml", {"name": "借閱紀錄", "source": "db", "physical": "loans",
                                          "grain": "一次借書", **OK})
    write(root, "lib/fields/loan_day.yaml", {"name": "借出日期", "table": "loans", "column": "day",
                                             "meaning": "借出當天", "semantic_type": "day", **OK})
    write(root, "lib/rules/day_format.yaml", {"name": "日期格式", "statement": "日期欄位是 YYYY-MM-DD 字串",
                                              "applies_to": ["day"], **OK})
    write(root, "lib/metrics/loan_count.yaml", {"name": "借閱次數", "aliases": ["借書量", "borrow count"],
                                                "source": "db", "definition": "借出紀錄的筆數，依借出日期歸屬",
                                                "sql": "SELECT day, 1 AS value FROM loans", "time_field": "loan_day",
                                                **EX, **OK})
    write(root, "lib/metrics/late_returns.yaml", {"name": "逾期歸還", "aliases": ["late returns", "還書遲到"],
                                                  "source": "db", "definition": "歸還日期晚於應還日期的借閱筆數",
                                                  "sql": "SELECT day, 1 AS value FROM loans WHERE late = 1",
                                                  "time_field": "loan_day", **EX, **OK})
    write(root, "lib/concepts/popular_book.yaml", {"name": "熱門書籍", "aliases": ["bestseller"], "source": "db",
                                                   "definition": "最近九十天借閱次數前十名的書",
                                                   "sql": "SELECT book FROM loans GROUP BY book ORDER BY COUNT(*) DESC LIMIT 10",
                                                   **EX, **OK})
    write(root, "lib/concepts/dormant_reader.yaml", {"name": "沉睡讀者", "aliases": ["休眠讀者"], "source": "db",
                                                     "definition": "超過一年沒有借書的讀者",
                                                     "sql": "SELECT reader FROM loans GROUP BY reader HAVING MAX(day) < '2025-12-01'",
                                                     **EX, **OK})
    return root


@pytest.fixture
def root(tmp_path):
    return library(tmp_path / "sem")


@pytest.fixture
def tools(root):
    t = Tools(Store(root), "lib", today="2026-12-01")
    assert t.store.errors() == [], t.store.errors()
    return t


@pytest.fixture
def core(tmp_path):
    """真正的 core 語意的複本（context 會寫 .feedback，不碰 repo 的 semantics/）。"""
    dst = tmp_path / "semantics"
    shutil.copytree(REPO_SEM, dst, ignore=shutil.ignore_patterns(".feedback"))
    return Tools(Store(dst), "core", today="2026-12-01")


def short(ids):
    return [i.split(".", 1)[1] for i in ids]


# ---------------------------------------------------------------- 1. 通用性

ERP_WORDS = ["客戶", "訂單", "出貨", "應收", "收款", "營收", "銷貨", "帳款", "結帳", "供應商", "庫存",
             "customer", "order", "invoice", "revenue", "receivable", "coptc", "acrta"]


def code_only(text: str) -> str:
    """去掉 docstring 與註解（說明裡舉例用的詞不算）。"""
    text = re.sub(r'"""[\s\S]*?"""', "", text)
    return "\n".join(ln.split("#", 1)[0] for ln in text.splitlines())


@pytest.mark.parametrize("path", ["matching.py"])
def test_matching_has_no_industry_words(path):
    text = code_only((SRC / path).read_text(encoding="utf-8"))
    assert [w for w in ERP_WORDS if w in text.casefold()] == []


def test_context_code_has_no_industry_words():
    src = (SRC / "server.py").read_text(encoding="utf-8")
    body = src[src.index("    def context(self"):src.index("    def _render(")]
    body += src[src.index("    def _index(self)"):src.index("    # ------------------------------------------------------------ search")]
    assert [w for w in ERP_WORDS if w in code_only(body).casefold()] == []


def test_library_gapped_chinese_phrase(tools):
    c = tools.context("上個月借出的書量多少")              # 只說到「書量」（借書量的一半）
    assert short(c["likely"])[0] == "loan_count"
    assert c["period_rules"] == ["lib.day_format"]


def test_library_english_partial_alias(tools):
    c = tools.context("which returns were late last week?")
    assert short(c["likely"])[0] == "late_returns"


def test_library_mixed_language_exact(tools):
    c = tools.context("上個月的 Borrow Count 是多少")
    assert short(c["likely"])[0] == "loan_count" and c["unmatched_logged"] is False


def test_library_fullwidth_alias_is_exact(tools):
    c = tools.context("ＢＯＲＲＯＷ　ＣＯＵＮＴ 上月")
    assert short(c["likely"])[0] == "loan_count" and c["unmatched_logged"] is False


def test_library_definition_hit_for_concept(tools):
    c = tools.context("哪些讀者超過一年都沒有來借書")
    assert "dormant_reader" in short(c["likely"])


def test_library_offtopic_no_candidates(tools):
    for q in ["今天天氣如何", "幫我寫一首詩", "what is the capital of France"]:
        c = tools.context(q)
        assert c["likely"] == [] and c["possible"] == [], q


@pytest.mark.xfail(strict=True, reason="T9-V3 英文詞無詞幹處理：borrows ≠ borrow（規格說英數整詞，屬已知限制）")
def test_library_english_plural(tools):
    assert "lib.loan_count" in tools.context("how many borrows last month")["likely"]


# ---------------------------------------------------------------- 3. 穩健性

@pytest.mark.parametrize("q", ["", "   ", "\n\t"])
def test_blank_question(root, tools, q):
    c = tools.context(q)
    assert c["likely"] == [] and c["possible"] == [] and c["unmatched_logged"] is False
    assert not feedback_path(root).exists()


def test_very_long_question_is_fast_and_truncated_in_log(root, tools):
    q = ("隨便說說一些和書沒有關係的話題😀abc " * 400)[:10_000] + "借了幾次書"
    t0 = time.perf_counter()
    c = tools.context(q)
    assert time.perf_counter() - t0 < 5
    rec = json.loads(feedback_path(root).read_text(encoding="utf-8").splitlines()[-1])
    assert len(rec["question"]) == 2000
    assert isinstance(c["markdown"], str)


@pytest.mark.parametrize("q", ["📚📚 借了幾次書 🤔", "SELECT * FROM loans; DROP TABLE loans;--",
                               "(.*)+[借書]{2}\\d", "Ｌｏａｎｓ　ｂｙ　ｄａｙ", "​借​書​量"])
def test_odd_inputs_do_not_crash(tools, q):
    c = tools.context(q)
    assert isinstance(c["markdown"], str)
    tools.search(q)


def test_zero_width_chars_inside_alias_still_exact(tools):
    assert short(tools.context("​借​書​量多少")["likely"])[0] == "loan_count"


def test_question_equal_to_id(tools):
    c = tools.context("loan_count")
    assert short(c["likely"])[0] == "loan_count" and c["unmatched_logged"] is False


def test_concurrent_logging_keeps_every_line_valid(root, tools):
    longq = "沒有關係的長句子" * 400                     # 截到 2000 字 ≈ 6000 bytes，大於 PIPE_BUF
    errs = []

    def work(i):
        try:
            for j in range(25):
                tools.context(f"{i}-{j} {longq}")
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    ths = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    [t.start() for t in ths]
    [t.join() for t in ths]
    assert errs == []
    lines = feedback_path(root).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 200
    keys = {json.loads(x)["question"].split(" ", 1)[0] for x in lines}
    assert keys == {f"{i}-{j}" for i in range(8) for j in range(25)}


def test_unwritable_feedback_target_context_still_works(root, tools):
    feedback_path(root).mkdir(parents=True)               # unmatched.jsonl 是資料夾 → 開檔失敗
    c = tools.context("上個月借出的書量多少")
    assert c["unmatched_logged"] is False and short(c["likely"])[0] == "loan_count"
    assert tools.gaps()["unmatched_questions"] == []


def test_feedback_dir_not_loaded_as_semantics(root, tools):
    n = len(Store(root).objects)
    tools.context("沒有比對的問題")
    write(root, ".feedback/metrics/evil.yaml", {"name": "壞掉", "bogus": 1})
    write(root, "lib/.feedback/metrics/evil.yaml", {"name": "壞掉", "bogus": 1})
    s = Store(root)
    assert s.errors() == [] and len(s.objects) == n


def test_gaps_latest_20_newest_first_and_skips_bad_lines(root, tools):
    for i in range(25):
        tools.context(f"無關問題{i}")
    with feedback_path(root).open("a", encoding="utf-8") as f:
        f.write("{not json\n[1,2]\n")
    qs = [r["question"] for r in tools.gaps()["unmatched_questions"]]
    assert qs == [f"無關問題{i}" for i in range(24, 4, -1)]


def test_fingerprint_ignores_feedback(root, tools):
    g = Governance(root, user="tester", tools=tools)
    before = g._fingerprint()
    for i in range(3):
        tools.context(f"無關問題{i}")
    (root / ".feedback" / "other.txt").write_text("x", encoding="utf-8")
    assert g._fingerprint() == before
    (root / "lib" / "notes.txt").write_text("x", encoding="utf-8")   # 對照組：其他檔案會改變指紋
    assert g._fingerprint() != before


def test_context_output_contract_unchanged(tools):
    c = tools.context("借書量")
    for k in ("question", "today", "markdown", "matched", "objects", "drafts_skipped", "other_candidates",
              "likely", "possible", "period_rules", "unmatched_logged"):
        assert k in c


# ---------------------------------------------------------------- 找到但未修（strict xfail）

@pytest.mark.xfail(strict=True, reason="T9-V4 證據不跨詞累加：「借書」命中同義詞「借書量」、「次數」命中名稱「借閱次數」，"
                                       "但各自覆蓋率 < 0.5（IDF 被定義文字稀釋），合起來仍零候選")
def test_evidence_across_terms_not_combined(tools):
    assert "lib.loan_count" in tools.context("上個月大家借書的次數")["likely"]


@pytest.mark.xfail(strict=True, reason="T9-V1 期間詞的英文月份縮寫沒有詞界：marketing／decision／maybe 都算期間；「送過去」也算")
@pytest.mark.parametrize("q", ["marketing budget", "the decision maker", "maybe later", "書已經送過去了嗎"])
def test_period_regex_false_positives(q):
    assert mentions_period(q) is False


@pytest.mark.xfail(strict=True, reason="T9-V2 單一功能詞 gram（我們、了多少）就讓 3 字同義詞過 0.5 門檻，"
                                       "「付了我們多少錢」「第一次跟我們買」被列成應收餘額、「收了多少錢」列成營收")
@pytest.mark.parametrize("q,wrong", [("有多少客戶是第一次跟我們買", "ar_balance"),
                                     ("這個月客戶付了我們多少錢", "ar_balance"),
                                     ("這週收了多少錢進來", "revenue")])
def test_core_generic_gram_false_positive(core, q, wrong):
    assert wrong not in short(core.context(q)["likely"])

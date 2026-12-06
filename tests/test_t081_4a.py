"""T-081-4A：語意包驗收題（docs/specs/T-081-4-draft-compute-and-questions.md 的 (A)，DQ-R1～R7、DQ-S1～S6）。

用 test_compute 的圖書館小語意（SQLite，語意包 lib 代替規格例子的 finance）。所有寫入都在 tmp_path；不連 PostgreSQL。
DQ-S1 沒有題目檔，analyst 提案 question（uses 草稿指標）→ ok、draft
DQ-S2 analyst approve → 角色拒絕（hook）；作者自己核可 → 拒絕；steward（非作者）approve → 成功
DQ-S3 題目核可後，核可草稿指標時驗收題關卡跑這一題（不再回「找不到題目檔」）
DQ-S4 gold＝naive → 拒絕（沒有鑑別力）；另含 gold 沒結果、expect 不符、題號撞題目檔
DQ-S5 草稿題的 gold 走受限連線（url_env 與 compute_url_env 指到不同資料的兩個庫）、值經 query 遮罩
DQ-S6 search／context／match_terms 不回傳 question；受細粒度限制的身分（business）get question → denied
"""
import json
import shutil
import sqlite3

import pytest

from semantic_mcp import Store, auth
from semantic_mcp.auth import AuthTable, ToolHook, hash_token
from semantic_mcp.evaluation import check_questions
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools
from test_compute import lib  # noqa: F401  fixture
from test_store import write
from test_t012_verify import _auth

SUF = "t0814a"   # 唯一字尾（T-079）
A1, EXP, EXP3 = f"analyst1{SUF}", f"expert2{SUF}", f"expert3{SUF}"
OCT = "SELECT SUM(fee) FROM loans WHERE ok = 'Y' AND out_on >= '2026-10-01' AND out_on < '2026-11-01'"   # 80
OCT_NAIVE = "SELECT SUM(fee) FROM loans WHERE out_on >= '2026-10-01' AND out_on < '2026-11-01'"           # 80＋0（有效）
NAIVE_ALL = "SELECT SUM(fee) FROM loans WHERE out_on < '2026-11-01'"                                         # 90
NEW_METRIC = {"name": "有效借閱費", "source": "db", "time_field": "loan_date", "uses": ["loans"],
              "sql": "SELECT l.out_on AS doc_date, l.member AS member_id, l.fee AS value FROM loans l WHERE l.ok = 'Y'",
              "definition": "有效借閱的費用", "not_": ["無效借閱"], "examples": [{"question": "q", "correct": "c"}]}


def _question(uses=("fees_new",), gold=OCT, naive=NAIVE_ALL, **extra):
    return {"name": "借閱費", "question": "2026 年 10 月的有效借閱費是多少？", "uses": list(uses),
            "gold": gold, "naive": naive, **extra}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.setenv("SEMANTIC_TODAY", "2026-12-01")
    monkeypatch.delenv("SEMANTIC_APPROVE_EVAL", raising=False)


@pytest.fixture
def root(lib):  # noqa: F811
    return lib[0].store.root


def _gov(root, user, eval_name="none.yaml"):
    return Governance(root, "lib", user=user, eval_file=root.parent / "eval" / eval_name)


def _with_question(root, qid="q_oct", **kw):
    """analyst1 提案草稿指標 fees_new 與題目 qid（DQ-S1 的前提）。"""
    g = _gov(root, A1)
    assert g.propose("metric", "fees_new", NEW_METRIC)["ok"]
    out = g.propose("question", qid, _question(**kw))
    assert out.get("ok"), out
    return out


# ---------------------------------------------------------------- DQ-S1、DQ-I1

def test_s1_analyst_proposes_question_as_draft(root):
    out = _with_question(root)
    assert out["id"] == "lib.q_oct" and out["status"] == "draft"
    st = Store(root)
    obj = st.objects["lib.q_oct"]
    assert obj.kind == "question" and obj.status == "draft" and obj.uses == ["fees_new"]
    assert (root / "lib" / "questions" / "q_oct.yaml").exists()
    assert st.errors() == [], st.errors()


def test_question_requires_question_uses_gold_naive(root):
    g = _gov(root, A1)
    for drop in ("question", "gold", "naive"):
        data = {k: v for k, v in _question(uses=["fees"]).items() if k != drop}
        out = g.propose("question", f"bad_{drop}", data)
        assert out.get("ok") is False and any(drop in e for e in out["errors"]), (drop, out)
    out = g.propose("question", "bad_uses", _question(uses=[]))
    assert out.get("ok") is False and any("uses" in e for e in out["errors"]), out
    out = g.propose("question", "bad_ref", _question(uses=["nope"]))
    assert out.get("ok") is False and any("nope" in e for e in out["errors"]), out


def test_propose_question_checks_gold_executable(root):
    out = _gov(root, A1).propose("question", "q_bad", _question(uses=["fees"], gold="SELECT nope FROM loans"))
    assert out.get("ok") is False and any("gold" in e for e in out["errors"]), out


def test_question_name_not_in_synonym_layer(root):
    """題目名稱與指標同名（借閱費）也不算同義詞撞名（DQ-I5）。"""
    _with_question(root)
    st = Store(root)
    assert st.errors() == []
    assert st.find("借閱費", "lib") == ["lib.fees"]
    assert not any("lib.q_oct" in owners for owners in st.terms.values())


# ---------------------------------------------------------------- DQ-S2

def _hook(tmp_path):
    users = [
        {"name": A1, "token_sha256": hash_token("tok-a1-" + SUF), "role": "analyst", "read": ["lib"],
         "propose": ["lib"]},
        {"name": EXP, "token_sha256": hash_token("tok-e2-" + SUF), "role": "steward", "read": ["lib"],
         "propose": ["lib"], "approve": ["lib"]},
    ]
    p = _auth(tmp_path / f"auth-{SUF}.yaml", users)
    return ToolHook("lib", None, AuthTable.load(p), None)


def test_s2_analyst_denied_steward_approves(root, tmp_path):
    _with_question(root)
    hook = _hook(tmp_path)
    assert hook.check("propose", {"kind": "question", "id": "q2", "data": {}}, A1) is None
    out = hook.check("approve", {"id": "q_oct"}, A1)
    assert out["denied"] is True and "approve" in out["error"], out
    assert hook.check("approve", {"id": "q_oct"}, EXP) is None
    own = _gov(root, A1).approve("q_oct")                  # 作者不能核可（現有第 7 關）
    assert own["ok"] is False and own.get("denied") is True and "作者不可核可" in own["error"], own
    ok = _gov(root, EXP).approve("q_oct")                  # 沒有題目檔、沒有其他題：第一題也能核可
    assert ok.get("ok") is True and ok["effective"] is True and ok["status"] == "approved", ok
    assert "untested" not in ok
    assert Store(root).objects["lib.q_oct"].status == "approved"


# ---------------------------------------------------------------- DQ-S3、DQ-R7

def test_s3_approved_question_gates_metric_approval(root):
    _with_question(root)
    assert _gov(root, EXP).approve("q_oct")["ok"]
    out = _gov(root, EXP).approve("fees_new")
    assert out.get("ok") is True, out
    ev = out["evaluation"]
    assert "lib.q_oct" in ev["affected"] and "lib.q_oct" in ev["rerun"], ev
    assert "untested" not in out
    assert "找不到" not in json.dumps(out, ensure_ascii=False)


def test_s3_approved_question_shows_in_impact(root):
    _with_question(root)
    assert _gov(root, EXP).approve("q_oct")["ok"]
    assert _gov(root, EXP).impact("fees_new")["questions"] == ["lib.q_oct"]


def test_s3_broken_approved_question_blocks_metric_change(root):
    """核可的語意包題和題目檔題一樣擋核可：停用 fees_new 改指到草稿指標 → 題目從對變錯 → 拒絕。"""
    _with_question(root)
    g = _gov(root, EXP)
    assert g.approve("q_oct")["ok"] and g.approve("fees_new")["ok"]
    assert _gov(root, A1).deprecate("fees_new", "draft_metric")["ok"]
    out = _gov(root, EXP).approve("fees_new")
    assert out["ok"] is False and [b["id"] for b in out["broken"]] == ["lib.q_oct"], out


def test_r7_no_questions_anywhere_keeps_bootstrap_rule(root):
    g = _gov(root, A1)
    assert g.propose("metric", "fees_new", NEW_METRIC)["ok"]
    out = _gov(root, EXP).approve("fees_new")
    assert out["ok"] is False and "找不到驗收題" in out["error"], out
    assert g.propose("semantic_type", "t_new", {"name": "新型別"})["ok"]
    out = _gov(root, EXP).approve("t_new")
    assert out.get("ok") is True and out.get("untested") is True, out


def test_r7_draft_question_does_not_count_as_questions(root):
    _with_question(root)
    out = _gov(root, EXP).approve("fees_new")       # 只有草稿題：仍是「沒有任何驗收題」
    assert out["ok"] is False and "找不到驗收題" in out["error"], out


# ---------------------------------------------------------------- DQ-S4、DQ-I3、DQ-I4

def _approve_reasons(root, qid, **kw):
    g = _gov(root, A1)
    if "lib.fees_new" not in g.store.objects:
        assert g.propose("metric", "fees_new", NEW_METRIC)["ok"]
    out = g.propose("question", qid, _question(**kw))
    assert out.get("ok"), out
    res = _gov(root, EXP).approve(qid)
    assert res["ok"] is False, res
    return res


def test_s4_gold_equals_naive_rejected(root):
    res = _approve_reasons(root, "q_same", naive=OCT)
    assert "沒有鑑別力" in res["error"], res
    assert Store(root).objects["lib.q_same"].status == "draft"


def test_s4_within_tolerance_rejected(root):
    res = _approve_reasons(root, "q_close", naive=OCT_NAIVE)
    assert "鑑別力" in res["error"], res


def test_gold_no_result_rejected(root):
    res = _approve_reasons(root, "q_empty", gold=OCT + " AND 1 = 0")
    assert "gold 沒有結果" in res["error"], res


def test_expect_mismatch_rejected_and_match_passes(root):
    res = _approve_reasons(root, "q_exp", expect="81")
    assert "與題目的 expect 81 不符" in res["error"], res
    assert _gov(root, A1).propose("question", "q_exp2", _question(expect="80"))["ok"]
    assert _gov(root, EXP).approve("q_exp2")["ok"] is True


def test_i4_id_collides_with_file_question(root):
    write(root.parent, "eval/q.yaml", {"source": "db", "questions": [
        {"id": "F1", "question": "?", "uses": ["fees"], "gold": OCT, "naive": NAIVE_ALL}]})
    g = Governance(root, "lib", user=A1, eval_file=root.parent / "eval" / "q.yaml")
    assert g.propose("question", "F1", _question(uses=["fees"]))["ok"]
    res = Governance(root, "lib", user=EXP, eval_file=root.parent / "eval" / "q.yaml").approve("F1")
    assert res["ok"] is False and "題號 F1 已在題目檔，請換 id" in res["error"], res
    problems, n = check_questions(Store(root), root.parent / "eval" / "q.yaml", "lib")   # fly check 的 error
    assert n == 1 and any("題號 F1 已在題目檔，請換 id" in str(p) for p in problems), problems


def test_i4_file_question_wins_in_merged_set(root):
    """手寫成 approved 的同號題：題目檔為準，不進核可關卡與分數。"""
    write(root.parent, "eval/q.yaml", {"source": "db", "questions": [
        {"id": "F1", "question": "?", "uses": ["fees"], "gold": OCT, "naive": NAIVE_ALL}]})
    write(root, "lib/questions/F1.yaml", {**_question(uses=["fees"]), "status": "approved"})
    ev = Governance(root, "lib", user=EXP, eval_file=root.parent / "eval" / "q.yaml").evaluate()
    assert ev["questions"] == 1 and ev["sources"] == {"file": 1, "package": 0}, ev
    assert ev["gold_ok"] is False and any("題號 F1 已在題目檔" in p for p in ev["gold_problems"]), ev


# ---------------------------------------------------------------- DQ-R2、DQ-I2、DQ-I7：evaluate 合併兩種來源

def test_evaluate_without_file_uses_package_questions(root):
    _with_question(root)
    g = _gov(root, EXP)
    assert g.approve("q_oct")["ok"] and g.approve("fees_new")["ok"]
    ev = _gov(root, EXP).evaluate()
    assert "error" not in ev, ev
    assert ev["questions"] == 1 and ev["sources"] == {"file": 0, "package": 1}, ev
    assert ev["score"] == "1/1" and ev["gold_ok"] is True and ev["draft_questions"] == [], ev


def test_evaluate_merges_file_and_package_and_previews_drafts(root):
    write(root.parent, "eval/q.yaml", {"source": "db", "questions": [
        {"id": "F1", "question": "?", "uses": ["fees"], "gold": OCT, "naive": NAIVE_ALL}]})
    ef = root.parent / "eval" / "q.yaml"
    _with_question(root)
    assert Governance(root, "lib", user=EXP, eval_file=ef).approve("q_oct")["ok"]
    a1 = Governance(root, "lib", user=A1, eval_file=ef)
    assert a1.propose("question", "q_draft", _question(uses=["fees"], naive=OCT))["ok"]   # 沒有鑑別力的草稿題
    ev = Governance(root, "lib", user=EXP, eval_file=ef).evaluate()
    assert ev["questions"] == 2 and ev["sources"] == {"file": 1, "package": 1}, ev
    assert ev["score"] == "1/2", ev                         # q_oct 用到草稿指標 fees_new → 紅；草稿題不算分
    assert [f["id"] for f in ev["failing"]] == ["lib.q_oct"], ev
    (d,) = ev["draft_questions"]
    assert d["id"] == "lib.q_draft" and d["gold_ok"] is True and d["would_pass"] is False, d
    assert any("沒有鑑別力" in r for r in d["reasons"]), d


def test_i2_draft_question_never_gates_approval(root):
    """草稿題就算會從對變錯，也不影響核可。"""
    write(root.parent, "eval/q.yaml", {"source": "db", "questions": [
        {"id": "F1", "question": "?", "uses": ["fees"], "gold": OCT, "naive": NAIVE_ALL}]})
    ef = root.parent / "eval" / "q.yaml"
    a1 = Governance(root, "lib", user=A1, eval_file=ef)
    assert a1.propose("question", "q_d", _question(uses=["fees_snapshot"]))["ok"]
    assert a1.update("fees_snapshot", {"sql": NEW_METRIC["sql"] + " AND l.fee > 1000"})["ok"]
    out = Governance(root, "lib", user=EXP, eval_file=ef).approve("fees_snapshot", accept_change=True)
    assert out.get("ok") is True, out
    assert "lib.q_d" not in out["evaluation"]["rerun"]


def test_evaluate_with_nothing_still_errors(root):
    assert "找不到驗收題" in _gov(root, EXP).evaluate()["error"]


# ---------------------------------------------------------------- DQ-S5、DQ-R6：受限連線＋遮罩

@pytest.fixture
def two_roles(root, monkeypatch):
    """url_env（受限）指到 fee×10 的副本，compute_url_env（計算）指到原庫：看結果就知道走哪條連線。"""
    db = root.parent / "lib.db"
    limited = root.parent / f"limited-{SUF}.db"
    shutil.copy(db, limited)
    con = sqlite3.connect(limited)
    con.execute("UPDATE loans SET fee = fee * 10")
    con.commit()
    con.close()
    u, c = f"T0814A_URL_{SUF.upper()}", f"T0814A_CURL_{SUF.upper()}"
    monkeypatch.setenv(u, f"sqlite:///{limited}")
    monkeypatch.setenv(c, f"sqlite:///{db}")
    write(root, "lib/sources/db.yaml", {"name": "館藏系統", "type": "database", "dialect": "sqlite",
                                       "url_env": u, "compute_url_env": c, "status": "approved"})
    assert Store(root).errors() == []
    return root


def test_s5_draft_question_runs_on_restricted_connection(two_roles):
    root = two_roles
    a1 = _gov(root, A1)
    assert a1.propose("question", "q_r", _question(uses=["fees"], expect="800"))["ok"]   # 受限庫：800
    assert a1.propose("question", "q_c", _question(uses=["fees"], expect="80"))["ok"]    # 計算庫：80
    ev = _gov(root, EXP).evaluate()
    d = {x["id"]: x for x in ev["draft_questions"]}
    assert d["lib.q_r"]["would_pass"] is True, d
    assert d["lib.q_c"]["would_pass"] is False and any("gold 結果 800" in r for r in d["lib.q_c"]["reasons"]), d
    # 核可時的題目關卡也是未核可的題：走受限連線（q_r 過、q_c 拒絕）
    assert _gov(root, EXP).approve("q_r")["ok"] is True
    res = _gov(root, EXP).approve("q_c")
    assert res["ok"] is False and "expect 80 不符" in res["error"], res
    # 核可後才用計算連線（D-069）：q_r 的 expect 800 在計算庫是 80 → 紅
    ev = _gov(root, EXP).evaluate()
    assert ev["sources"] == {"file": 0, "package": 1} and ev["gold_ok"] is False, ev
    assert any("gold 結果 80 " in p for p in ev["gold_problems"]), ev


def test_s5_draft_question_values_masked(root):
    a1 = _gov(root, A1)
    data = _question(uses=["member_phone"], gold="SELECT phone FROM members WHERE no = 'M1'",
                     naive="SELECT phone FROM members WHERE no = 'M2'", expect="zzz")
    assert a1.propose("question", "q_pii", data)["ok"]
    ev = _gov(root, EXP).evaluate()
    (d,) = ev["draft_questions"]
    text = json.dumps(ev, ensure_ascii=False)
    assert "0911" not in text and "0922" not in text, text
    assert any("***" in r for r in d["reasons"]), d


# ---------------------------------------------------------------- DQ-S6、DQ-I5

def test_s6_search_context_match_terms_skip_questions(root):
    _with_question(root, qid="q_turnover")
    assert _gov(root, EXP).approve("q_turnover")["ok"]
    t = Tools(Store(root), "lib", today="2026-12-01")
    for text in ("借閱費", "q_turnover", "lib.q_turnover", "turnover"):
        ids = [c["id"] for c in t.search(text)["candidates"]]
        assert "lib.q_turnover" not in ids, (text, ids)
    assert all(o != "lib.q_turnover" for _, o in t.match_terms("q_turnover 借閱費 2026 年 10 月"))
    ctx = t.context("q_turnover 2026 年 10 月的有效借閱費是多少？")
    blob = json.dumps(ctx, ensure_ascii=False)
    assert "lib.q_turnover" not in blob, blob


def test_s6_business_get_question_denied(root):
    _with_question(root)
    t = Tools(Store(root), "lib", today="2026-12-01")
    assert t.get("q_oct")["kind"] == "question"            # analyst／steward（可用 query）讀得到
    tok = auth._FINE_RESTRICTED.set(True)
    try:
        out = t.get("q_oct")
    finally:
        auth._FINE_RESTRICTED.reset(tok)
    assert out.get("denied") is True and "gold" not in out, out

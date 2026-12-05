"""T-010a 治理加固（上線審查 R-08、R-11、R-16、R-18、R-21、R-22）：所有寫入只發生在 tmp_path。"""
import multiprocessing as mp
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
import yaml

from semantic_mcp import Store, evaluation
from semantic_mcp import governance as gv
from test_governance import NEW_CONCEPT, gov, setup, snapshot
from test_store import write


@pytest.fixture
def root(tmp_path):
    return setup(tmp_path)


SALES_MARGIN = {"name": "毛利", "aliases": ["業績"], "source": "db", "definition": "售價減成本", "not_": ["營收"],
                "sql": "SELECT amt AS value FROM orders WHERE ok = 'Y'", "examples": [{"question": "q", "correct": "c"}]}


def spy(monkeypatch, module, calls: list):
    real = module.run

    def fake(url, sql, params=None, limit=None):
        calls.append((sql, limit))
        return real(url, sql, params, limit)
    monkeypatch.setattr(module, "run", fake)


# ---------------------------------------------------------------- R-08 列數上限、彙總在資料庫算

def test_metric_value_is_aggregated_in_sql(root, monkeypatch):
    calls = []
    spy(monkeypatch, gv, calls)
    s = Store(root)
    assert gv.Governance._sql_value(s, "core.intake") == 130
    final = calls[-1]
    assert final[0].startswith("SELECT SUM(") and final[1] == 1          # 只取回一列
    assert all(lim is not None for _, lim in calls)                       # 沒有任何不設上限的查詢


def test_metric_aggregates_match_python_semantics(root):
    s = Store(root)
    for agg, want in [("count", 2), ("count_distinct", 2), ("avg", 65.0)]:
        s.objects["core.intake"].aggregate = agg
        assert gv.Governance._sql_value(s, "core.intake") == pytest.approx(want)
    # T-012：比率比較「分子和 ÷ 分母和」（不是 SUM(分子)）；沒有分母欄回錯誤字串
    s.objects["core.intake"].aggregate = "ratio"
    assert "denominator" in gv.Governance._sql_value(s, "core.intake")
    s.objects["core.intake"].sql = "SELECT d, amt AS value, amt * 4 AS denominator FROM orders WHERE ok = 'Y'"
    assert gv.Governance._sql_value(s, "core.intake") == pytest.approx(0.25)


def test_result_change_still_detected(root):
    alice = gov(root, "alice")
    alice.update("intake", {"sql": "SELECT d, amt * 2 AS value FROM orders WHERE ok = 'Y'"})
    ch = alice.approve("intake")["evaluation"]["result_change"]
    assert ch["before"] == 130 and ch["after"] == 260


def test_eval_rows_capped_and_fail_closed(root, monkeypatch):
    url = evaluation._url(Store(root), {"source": "db"}, "core")
    calls = []
    spy(monkeypatch, evaluation, calls)
    monkeypatch.setenv("SEMANTIC_EVAL_MAX_ROWS", "2")
    assert len(evaluation.rows(url, "SELECT * FROM orders WHERE ok = 'Y'")) == 2
    assert "LIMIT 3" in calls[-1][0] and calls[-1][1] == 3               # 在資料庫端限制列數
    with pytest.raises(evaluation.TooManyRows, match="SEMANTIC_EVAL_MAX_ROWS"):
        evaluation.rows(url, "SELECT * FROM orders")
    assert evaluation.rows(url, "SELECT * FROM orders", cap=1, strict=False) and "LIMIT 1" in calls[-1][0]


def test_evaluate_reports_cap_and_fetches_gold_once(root, monkeypatch):
    calls = []
    spy(monkeypatch, evaluation, calls)
    r = gov(root).evaluate()
    golds = [sql for sql, _ in calls if "SUM(amt) FROM orders WHERE ok = 'Y'" in sql]
    assert r["gold_ok"] and len(golds) == 1                                  # gold 只查一次
    write(root.parent, "eval/questions.yaml", {"context": "x", "source": "db", "questions": [
        {"id": "T01", "uses": ["intake"], "question": "明細", "gold": "SELECT amt FROM orders WHERE ok = 'Y'",
         "naive": "SELECT amt FROM orders"}]})
    monkeypatch.setenv("SEMANTIC_EVAL_MAX_ROWS", "1")
    r = gov(root).evaluate()
    assert r["gold_ok"] is False and any("上限" in p for p in r["gold_problems"])


def test_approve_gold_check_fetches_one_row(root, monkeypatch):
    calls = []
    spy(monkeypatch, evaluation, calls)
    g = gov(root)
    g.update("intake", {"description": "補說明"})
    assert gov(root, "bob").approve("intake")["ok"]
    gold = [(sql, lim) for sql, lim in calls if "orders" in sql]
    assert gold and all(lim == 1 for _, lim in gold)


# ---------------------------------------------------------------- R-11 鎖、CAS、原子寫入

def test_parallel_threads_get_unique_versions(root):
    def work(i):
        gov(root, f"u{i}").update("intake", {"description": f"說明 {i}"})
    ts = [threading.Thread(target=work, args=(i,)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    versions = [e["version"] for e in gov(root).history("intake")["entries"]]
    assert sorted(versions) == list(range(1, len(versions) + 1)) and len(versions) == 7   # baseline + 6


def _proc_update(root: str, i: int):
    gov(Path(root), f"p{i}").update("intake", {"description": f"行程 {i}"})


@pytest.mark.skipif(gv.fcntl is None or "fork" not in mp.get_all_start_methods(), reason="需要 POSIX fork")
def test_parallel_processes_get_unique_versions(root):
    ctx = mp.get_context("fork")
    ps = [ctx.Process(target=_proc_update, args=(str(root), i)) for i in range(5)]
    for p in ps:
        p.start()
    for p in ps:
        p.join(60)
        assert p.exitcode == 0
    versions = [e["version"] for e in gov(root).history("intake")["entries"]]
    assert sorted(versions) == list(range(1, 7))


@pytest.mark.skipif(gv.fcntl is None, reason="需要 fcntl")
def test_package_lock_is_held_across_processes(root):
    probe = ("import fcntl,sys\nf=open(sys.argv[1],'a+')\n"
             "try:\n fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); print('free')\n"
             "except BlockingIOError: print('held')\n")
    lock = root / "core" / ".lock"
    with gv.package_lock(root, "core"):
        with gv.package_lock(root, "core"):          # 同一執行緒可重入
            pass
        out = subprocess.run([sys.executable, "-c", probe, str(lock)], capture_output=True, text=True).stdout
        assert out.strip() == "held"
    out = subprocess.run([sys.executable, "-c", probe, str(lock)], capture_output=True, text=True).stdout
    assert out.strip() == "free"


def test_lock_rejects_bad_package_name(root):
    with pytest.raises(ValueError):
        with gv.package_lock(root, "../x"):
            pass


def test_approve_refuses_if_draft_changed_during_eval(root, monkeypatch):
    alice = gov(root, "alice")
    alice.update("intake", {"definition": "甲"})
    draft = root / ".drafts/core/intake.yaml"
    real, n = alice.score, []

    def sneaky(store, **kw):            # 驗收跑到一半，有人（沒走鎖）改了草稿
        n.append(1)
        if len(n) == 2:
            d = yaml.safe_load(draft.read_text(encoding="utf-8"))
            d["content"]["definition"] = "乙"
            draft.write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")
        return real(store, **kw)
    monkeypatch.setattr(alice, "score", sneaky)
    hist_before = len(alice.history("intake")["entries"])
    r = alice.approve("intake")
    assert r["ok"] is False and r["stale"] and "被改過" in r["error"]
    assert len(gov(root).history("intake")["entries"]) == hist_before    # 沒有記下任何核可


def test_atomic_write_keeps_old_file_on_failure(root, monkeypatch):
    target = root / "core/metrics/intake.yaml"
    before = target.read_text(encoding="utf-8")

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(gv.os, "replace", boom)
    with pytest.raises(OSError):
        gv._write_yaml(target, {"id": "intake", "name": "壞"})
    assert target.read_text(encoding="utf-8") == before
    assert not [p for p in target.parent.iterdir() if p.name.endswith(".tmp")]


# ---------------------------------------------------------------- R-16 指紋不掃 .history／.drafts

def test_fingerprint_ignores_history_drafts_and_lock(root):
    g = gov(root)
    fp = g._fingerprint()
    for p in (root / ".history/core/x.jsonl", root / ".drafts/core/x.yaml", root / "core/.lock",
              root / ".git/HEAD"):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x", encoding="utf-8")
    assert g._fingerprint() == fp
    write(root, "core/concepts/vip.yaml", {**NEW_CONCEPT, "status": "draft"})
    assert g._fingerprint() != fp


def test_draft_only_write_elsewhere_is_seen_without_reload(root):
    reader = gov(root, "bob")
    store, n = reader.store, reader.pending_count()
    gov(root, "alice").update("intake", {"description": "另一個行程寫的"})   # 只寫 .drafts／.history
    assert reader.pending_count() == n + 1 and reader.store is store           # 沒有整個重新載入
    gov(root, "alice").propose("concept", "vip", NEW_CONCEPT)              # 改了現行語意 → 會重新載入
    reader.refresh()
    assert reader.store is not store and "core.vip" in reader.store.objects


# ---------------------------------------------------------------- R-18 自動 git commit（預設關）

def _git_repo(tmp_path: Path):
    if not shutil.which("git"):
        pytest.skip("沒有 git")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text(".history/\n.drafts/\n", encoding="utf-8")   # 即使被忽略也要提交


def _log(tmp_path):
    return subprocess.run(["git", "log", "--format=%an|%s"], cwd=tmp_path, capture_output=True, text=True).stdout


def test_git_commit_after_effective_approve(root, tmp_path, monkeypatch):
    _git_repo(tmp_path)
    monkeypatch.setenv("SEMANTIC_GIT_COMMIT", "1")
    write(root, "sales/metrics/margin.yaml", SALES_MARGIN)
    alice, bob = gov(root, "alice"), gov(root, "bob")
    gov(root, "carol").update("intake", {"definition": "新口徑"})
    alice.approve("intake")
    assert _log(tmp_path) == ""                                 # 1/2 還沒生效：不提交
    assert bob.approve("intake")["effective"]
    assert bob.approve("sales.margin")["effective"]
    log = _log(tmp_path).splitlines()
    assert log[0].startswith("bob|semantic: approve sales.margin") and "approve core.intake" in log[1]
    files = subprocess.run(["git", "ls-files"], cwd=tmp_path, capture_output=True, text=True).stdout.split()
    assert "sem/.history/core/intake.jsonl" in files and "sem/core/metrics/intake.yaml" in files
    assert not [f for f in files if f.endswith(".lock")]
    status = subprocess.run(["git", "status", "--porcelain", "--", "sem/core"], cwd=tmp_path,
                            capture_output=True, text=True).stdout
    assert ".yaml" not in status                              # 語意包目錄都已提交


def test_git_commit_after_direct_delete(root, tmp_path, monkeypatch):
    _git_repo(tmp_path)
    monkeypatch.setenv("SEMANTIC_GIT_COMMIT", "1")
    g = gov(root)
    g.propose("concept", "vip", NEW_CONCEPT)
    assert _log(tmp_path) == ""                                 # 提案不提交
    assert g.delete("vip")["target"] == "live"
    assert "delete core.vip" in _log(tmp_path)


def test_git_commit_off_by_default_and_never_breaks(root, tmp_path, monkeypatch):
    _git_repo(tmp_path)
    write(root, "sales/metrics/margin.yaml", SALES_MARGIN)
    assert gov(root).approve("sales.margin")["effective"]
    assert _log(tmp_path) == ""
    monkeypatch.setenv("SEMANTIC_GIT_COMMIT", "1")
    shutil.rmtree(tmp_path / ".git")                             # 不在 git repo 裡：記 log、工具照常成功
    write(root, "sales/metrics/margin2.yaml", {**SALES_MARGIN, "name": "毛利二", "aliases": ["毛利額"]})
    assert gov(root).approve("sales.margin2")["effective"]
    monkeypatch.setattr(gv, "_git", lambda *a, **k: (_ for _ in ()).throw(OSError("no git")))
    assert gv.git_commit(root, "core", "x", "alice") is False


# ---------------------------------------------------------------- R-21 沒有驗收題覆蓋就標出來

def test_approve_flags_untested_object(root):
    write(root, "sales/metrics/margin.yaml", SALES_MARGIN)
    r = gov(root).approve("sales.margin")
    assert r["ok"] and r["untested"] is True and "沒有任何驗收題" in r["warning"]
    assert r["evaluation"]["affected"] == [] and r["evaluation"]["untested"] is True


def test_approve_covered_object_is_not_flagged(root):
    g = gov(root)
    g.update("intake", {"description": "補說明"})
    r = gov(root, "bob").approve("intake")
    assert r["ok"] and "untested" not in r and r["evaluation"]["affected"]


# ---------------------------------------------------------------- R-22 payload 上限

def test_payload_cap(root, monkeypatch):
    g = gov(root)
    before = snapshot(root)
    r = g.propose("concept", "vip", {**NEW_CONCEPT, "definition": "x" * 70_000})
    assert r.get("too_large") and "SEMANTIC_MAX_PAYLOAD_BYTES" in r["error"]
    r = g.update("intake", {"description": "長" * 30_000})            # 中文 3 bytes：90000 bytes
    assert r.get("too_large")
    assert snapshot(root) == before
    monkeypatch.setenv("SEMANTIC_MAX_PAYLOAD_BYTES", "200")
    assert g.update("intake", {"description": "x" * 300}).get("too_large")
    assert g.update("intake", {"description": "短"})["ok"]


def test_no_identity_takes_no_lock(root):
    before = snapshot(root)
    assert gov(root, None).update("intake", {"description": "x"})["denied"]
    assert not (root / "core/.lock").exists() and snapshot(root) == before

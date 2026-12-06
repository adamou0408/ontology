"""T-089：guard 差分工具要呼叫 _guard_local，並有哨兵自我檢查（新舊版相同時失敗退出，不報假的 0）。"""
import os
import re
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from semantic_mcp import sources as new

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "eval" / "tools"
sys.path.insert(0, str(TOOLS))

import guard_differential_common as common  # noqa: E402
import guard_differential_t037 as t037  # noqa: E402


def fake_old(reject_in_guard=True):
    """模擬 T-087 前的舊版：_guard_local 放行一切；guard() 卻拒絕（T-071 後轉給新版工作程序的陷阱）。"""
    m = types.SimpleNamespace()
    m.RejectedSQL = new.RejectedSQL

    def local(sql, d=None, mode=None):
        return sql

    def via_worker(sql, d=None, mode=None):
        raise new.RejectedSQL("worker 是新版")

    m._guard_local = local
    m.guard = via_worker if reject_in_guard else local
    return m


def test_sentinel_differs_old_pass_new_reject():
    assert common.selfcheck(fake_old(), new) == ("PASS", "REJ")


def test_sentinel_same_version_fails():
    with pytest.raises(RuntimeError, match="自我檢查失敗"):
        common.selfcheck(new, new)


def test_sentinel_t082_builtin_and_custom_sql():
    assert common.selfcheck(fake_old(), new, "t082") == ("PASS", "REJ")
    with pytest.raises(RuntimeError):
        common.selfcheck(fake_old(), new, "SELECT 1")  # 兩版都放行，不是哨兵


def test_tool_reports_difference_for_different_versions():
    """用 _guard_local 比：舊版（假）放行、新版拒絕的長串要被抓成 PASS→REJ。"""
    old = fake_old()
    sql = common.sentinel_sql("t087")
    o = t037.verdict(old._guard_local, old.RejectedSQL, sql, "mysql", "")
    w = t037.verdict(new._guard_local, new.RejectedSQL, sql, "mysql", "")
    assert (o, w) == ("PASS", "REJ")
    # 若用 guard()（陷阱），舊版也會拒絕，差分變 0
    assert t037.verdict(old.guard, old.RejectedSQL, sql, "mysql", "") == "REJ"


def test_tool_reports_zero_for_identical_versions():
    import random
    rng = random.Random(89)
    for _ in range(200):
        sql = t037.gen(rng)
        d, m = rng.choice(t037.MODES)
        a = t037.verdict(new._guard_local, new.RejectedSQL, sql, d, m)
        b = t037.verdict(new._guard_local, new.RejectedSQL, sql, d, m)
        assert a == b


def test_local_guard_prefers_guard_local_and_falls_back_for_pre_t071():
    assert common.local_guard(new) is new._guard_local
    pre = types.SimpleNamespace(guard=lambda *a: "x")
    assert common.local_guard(pre) is pre.guard


def test_tools_never_call_guard_directly():
    pat = re.compile(r"\b(old|new|mod|sources)\.guard\b|\bimport .*(?<!as )\bguard\b(?! as)", re.M)
    bad = {p.name: pat.findall(p.read_text()) for p in TOOLS.glob("guard_differential*.py")
           if p.name != "guard_differential_common.py"}  # common 的 local_guard 有 T-071 前版本的 guard 後備
    assert {k: v for k, v in bad.items() if v} == {}


def test_t037_tool_exits_nonzero_when_both_sides_same(tmp_path):
    """端到端：semantic_mcp_old 是同一份程式 → 工具啟動即失敗，不產出差分。"""
    shutil.copytree(ROOT / "src" / "semantic_mcp", tmp_path / "semantic_mcp_old",
                    ignore=shutil.ignore_patterns("__pycache__"))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / "src"), str(tmp_path), str(TOOLS)]))
    r = subprocess.run([sys.executable, str(TOOLS / "guard_differential_t037.py"), "40", "1", str(tmp_path / "o.json")],
                       env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode != 0
    assert "自我檢查失敗" in r.stderr

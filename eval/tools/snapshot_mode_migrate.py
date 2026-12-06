"""T-053 遷移：5 個語意包的存量指標補 snapshot_mode＝目前推斷值（經 governance update＋approve）。"""
import json
import os
import sys
from pathlib import Path

W = Path("/home/user/ontology/.claude/worktrees/agent-a108025cf61f22cc0")
import os
S = Path(os.environ.get("SCRATCH", "/tmp/semantic_scratch"))
os.environ.update(SEMANTIC_ALLOW_DEV_URL="1", SEMANTIC_ALLOW_SUPERUSER="1", SEMANTIC_TODAY="2026-12-01",
                  INS_POLICY_URL=f"sqlite:///{S}/ins/data/policy.db",
                  INS_CLAIMS_URL="postgresql://dev:dev@localhost/insure_claims_t053")
sys.path.insert(0, str(W / "src"))
from semantic_mcp import Store  # noqa: E402
from semantic_mcp.compute import suggest_snapshot_mode  # noqa: E402
from semantic_mcp.governance import Governance  # noqa: E402

PKGS = [("semantics", "core", None), ("examples/clinic/semantics", "clinic", "examples/clinic/eval/expert.yaml"),
        ("examples/factory/semantics", "factory", "examples/factory/eval/expert.yaml"),
        ("examples/saas/semantics", "saas", "examples/saas/eval/expert.yaml"),
        ("examples/insurance/semantics", "insurance", "examples/insurance/eval/expert.yaml")]
dry = "--dry" in sys.argv
out = []
for rel, pkg, ev in PKGS:
    root = W / rel
    s = Store(root)
    for full, obj in sorted(s.of_kind("metric").items()):
        if obj.additivity != "snapshot":
            continue
        name, why = suggest_snapshot_mode(s, full)
        row = {"metric": full, "status": obj.status, "declared": obj.snapshot_mode, "suggested": name,
               "why": why[:120]}
        if obj.snapshot_mode or dry or not name:
            out.append(row)
            continue
        kw = {"eval_file": W / ev} if ev else {}
        g = Governance(root, pkg, user="t053_migrate", **kw)
        r1 = g.update(full.split(".", 1)[1], {"snapshot_mode": name})
        row["update"] = {k: r1.get(k) for k in ("ok", "error", "errors", "status", "target") if k in r1}
        res = []
        for who in ("expert", "expert2"):
            if r1.get("ok"):
                r2 = Governance(root, pkg, user=who, **kw).approve(full.split(".", 1)[1])
                res.append({k: r2.get(k) for k in ("ok", "effective", "approvals", "error", "errors", "evaluation")
                            if k in r2})
                if r2.get("effective") or not r2.get("ok"):
                    break
        row["approve"] = res
        out.append(row)
print(json.dumps(out, ensure_ascii=False, indent=1, default=str))

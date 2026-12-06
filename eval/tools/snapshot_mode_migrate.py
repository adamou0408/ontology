"""T-053 遷移工具：列出 5 個語意包裡沒宣告 snapshot_mode 的存量指標與依 sql 推斷的建議（T-056 起預設只印，不寫入）。

用法：
  python3 eval/tools/snapshot_mode_migrate.py            # dry-run：只印建議（預設）
  python3 eval/tools/snapshot_mode_migrate.py --apply    # 經 governance update＋approve 寫入「確定」的建議

建議只是推斷（D-104）：寫入前請逐一讀 sql 確認語意。推斷「不確定」的指標（sql 有已知會推錯的結構，T48V-1～6）
一律跳過並列在 skipped_uncertain，請人依語意自行宣告。回歸 0 差異只證明與舊推斷一致，不證明舊推斷是對的。
"""
import json
import os
import sys
from pathlib import Path

W = Path(os.environ.get("REPO", Path(__file__).resolve().parents[2]))
S = Path(os.environ.get("SCRATCH", "/tmp/semantic_scratch"))
os.environ.setdefault("SEMANTIC_ALLOW_DEV_URL", "1")
os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")
os.environ.setdefault("SEMANTIC_TODAY", "2026-12-01")
os.environ.setdefault("INS_POLICY_URL", f"sqlite:///{S}/ins/data/policy.db")
os.environ.setdefault("INS_CLAIMS_URL", "postgresql://dev:dev@localhost/insure_claims")
sys.path.insert(0, str(W / "src"))
from semantic_mcp import Store  # noqa: E402
from semantic_mcp.compute import snapshot_suggestion  # noqa: E402
from semantic_mcp.governance import Governance  # noqa: E402

PKGS = [("semantics", "core", None), ("examples/clinic/semantics", "clinic", "examples/clinic/eval/expert.yaml"),
        ("examples/factory/semantics", "factory", "examples/factory/eval/expert.yaml"),
        ("examples/saas/semantics", "saas", "examples/saas/eval/expert.yaml"),
        ("examples/insurance/semantics", "insurance", "examples/insurance/eval/expert.yaml")]


def plan(pkgs=PKGS, root=W) -> list[dict]:
    """每個存量指標一列：declared（已宣告）、suggested（確定的建議）、uncertain、inferred、reasons／why。"""
    out = []
    for rel, pkg, ev in pkgs:
        s = Store(root / rel)
        for full, obj in sorted(s.of_kind("metric").items()):
            if obj.additivity != "snapshot":
                continue
            d = snapshot_suggestion(s, full)
            out.append({"metric": full, "package": pkg, "root": rel, "eval": ev, "status": obj.status,
                        "declared": obj.snapshot_mode or ("last（snapshot_field）" if obj.snapshot_field else ""),
                        "suggested": d["mode"], "uncertain": d["uncertain"], "inferred": d["inferred"],
                        "reasons": d["reasons"], "why": (d["why"] or "")[:300]})
    return out


def apply(rows: list[dict], root=W, approvers=("expert", "expert2")) -> list[dict]:
    """只寫入「沒宣告、建議確定」的指標；不確定或推斷不出的跳過（回傳的列標 skipped）。"""
    for row in rows:
        if row["declared"]:
            continue
        if row["uncertain"] or not row["suggested"]:
            row["skipped"] = "uncertain" if row["uncertain"] else "no_suggestion"
            continue
        kw = {"eval_file": root / row["eval"]} if row["eval"] else {}
        name = row["metric"].split(".", 1)[1]
        g = Governance(root / row["root"], row["package"], user="t053_migrate", **kw)
        r1 = g.update(name, {"snapshot_mode": row["suggested"]})
        row["update"] = {k: r1.get(k) for k in ("ok", "error", "errors", "status", "target") if k in r1}
        res = []
        for who in approvers:
            if r1.get("ok"):
                r2 = Governance(root / row["root"], row["package"], user=who, **kw).approve(name)
                res.append({k: r2.get(k) for k in ("ok", "effective", "approvals", "error", "errors", "evaluation")
                            if k in r2})
                if r2.get("effective") or not r2.get("ok"):
                    break
        row["approve"] = res
    return rows


def main(argv: list[str]) -> int:
    rows = plan()
    todo = [r for r in rows if not r["declared"]]
    if "--apply" in argv:
        apply(rows)
    report = {"mode": "apply" if "--apply" in argv else "dry-run",
              "undeclared": [r for r in todo if not r["uncertain"]],
              "skipped_uncertain": [{k: r[k] for k in ("metric", "inferred", "reasons")} for r in todo if r["uncertain"]],
              "declared": [{k: r[k] for k in ("metric", "declared")} for r in rows if r["declared"]],
              "note": "建議只是推斷：寫入前請逐一讀 sql 確認語意；不確定的請人依語意自行宣告"}
    print(json.dumps(report, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

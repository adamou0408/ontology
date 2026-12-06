"""T-053 遷移工具：列出 5 個語意包裡沒宣告 snapshot_mode 的存量指標（D-122 起不給任何建議、不依推斷寫入）。

用法：
  python3 eval/tools/snapshot_mode_migrate.py                       # dry-run：列出需要宣告的指標（預設，不寫入）
  python3 eval/tools/snapshot_mode_migrate.py --apply 對照檔.yaml   # 依人寫的對照檔（指標全名 → 模式）經 governance
                                                                    # update＋approve 寫入；沒給對照檔就不寫入

對照檔（YAML 或 JSON）：{"core.inforce_count": "as_of", "saas.mrr_balance": "last", ...}，模式只能是 as_of／event／last。
每個指標請先回答判斷問題（見 dry-run 的 question）再寫進對照檔：從 sql 結構推斷已連續多輪被找到會算錯的寫法（D-122），
所以工具只列需要宣告的指標，不推斷、不建議。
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
from semantic_mcp.compute import SNAPSHOT_MODE_MEANINGS, SNAPSHOT_MODES, SNAPSHOT_QUESTION  # noqa: E402
from semantic_mcp.governance import Governance  # noqa: E402

PKGS = [("semantics", "core", None), ("examples/clinic/semantics", "clinic", "examples/clinic/eval/expert.yaml"),
        ("examples/factory/semantics", "factory", "examples/factory/eval/expert.yaml"),
        ("examples/saas/semantics", "saas", "examples/saas/eval/expert.yaml"),
        ("examples/insurance/semantics", "insurance", "examples/insurance/eval/expert.yaml")]


def plan(pkgs=PKGS, root=W) -> list[dict]:
    """每個存量指標一列：metric、package、status、declared（已宣告的模式；空＝需要人宣告）。不推斷、不建議（D-122）。"""
    out = []
    for rel, pkg, ev in pkgs:
        s = Store(root / rel)
        for full, obj in sorted(s.of_kind("metric").items()):
            if obj.additivity != "snapshot":
                continue
            out.append({"metric": full, "package": pkg, "root": rel, "eval": ev, "status": obj.status,
                        "declared": obj.snapshot_mode or ("last（snapshot_field）" if obj.snapshot_field else "")})
    return out


def load_mapping(path: Path) -> dict:
    """人寫的對照檔（指標全名 → as_of／event／last）；格式錯就丟 ValueError，不寫入任何東西。"""
    text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except ValueError:
        import yaml
        data = yaml.safe_load(text)
    if not isinstance(data, dict) or not data:
        raise ValueError(f"對照檔 {path} 要是「指標全名: 模式」的對應表")
    bad = {k: v for k, v in data.items() if not isinstance(k, str) or v not in SNAPSHOT_MODES}
    if bad:
        raise ValueError(f"對照檔 {path} 的模式只能是 {'／'.join(SNAPSHOT_MODES)}：{bad}")
    return data


def apply(rows: list[dict], mapping: dict, root=W, approvers=("expert", "expert2")) -> list[dict]:
    """只寫入對照檔列出、而且還沒宣告的指標；沒列在對照檔的標 skipped=not_in_mapping（不推斷、不代填）。"""
    for row in rows:
        if row["declared"]:
            if row["metric"] in mapping:
                row["skipped"] = "already_declared"
            continue
        mode = mapping.get(row["metric"])
        if not mode:
            row["skipped"] = "not_in_mapping"
            continue
        row["written"] = mode
        kw = {"eval_file": root / row["eval"]} if row["eval"] else {}
        name = row["metric"].split(".", 1)[1]
        g = Governance(root / row["root"], row["package"], user="t053_migrate", **kw)
        r1 = g.update(name, {"snapshot_mode": mode})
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
    mode = "dry-run"
    unknown: list[str] = []
    if "--apply" in argv:
        i = argv.index("--apply")
        if i + 1 >= len(argv) or argv[i + 1].startswith("-"):
            print(json.dumps({"mode": "refused", "error": "--apply 要接人寫的對照檔（指標全名 → as_of／event／last），"
                              "工具不依推斷寫入（D-122）"}, ensure_ascii=False, indent=1))
            return 2
        try:
            mapping = load_mapping(Path(argv[i + 1]))
        except (OSError, ValueError) as e:
            print(json.dumps({"mode": "refused", "error": str(e)}, ensure_ascii=False, indent=1))
            return 2
        known = {r["metric"] for r in rows}
        unknown = sorted(set(mapping) - known)
        apply(rows, mapping)
        mode = "apply"
    report = {"mode": mode,
              "undeclared": [{k: r[k] for k in ("metric", "package", "status") if k in r} for r in rows
                             if not r["declared"] and "written" not in r],
              "declared": [{k: r[k] for k in ("metric", "declared")} for r in rows if r["declared"]],
              "question": SNAPSHOT_QUESTION, "options": dict(SNAPSHOT_MODE_MEANINGS),
              "note": "工具不推斷、不建議（D-122）：每個指標請依上面的問題回答，寫成對照檔後用 --apply 對照檔 寫入"}
    if mode == "apply":
        report["written"] = [{k: r[k] for k in ("metric", "written", "update", "approve") if k in r}
                             for r in rows if "written" in r]
        report["skipped"] = [{k: r[k] for k in ("metric", "skipped")} for r in rows if "skipped" in r]
        report["unknown_in_mapping"] = unknown
    print(json.dumps(report, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

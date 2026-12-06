"""語意包回歸快照（任何領域通用）：用指定的程式版本對一個語意包
  1) 每份驗收題檔跑 evaluate；
  2) 每個核可指標 × 幾個期間（全部、各年、最近 3 個月）× （不分組、依第一個可用維度 top 5）跑 compute；
把結果存成 JSON 快照；給 --compare 時逐項比對（數值容差 1e-6 相對），列出差異。

用途：src 修改（例如 T-043～T-046）後，確認既有語意包的計算結果沒有被改變，只有預期的地方變了。

用法：
  python3 examples/insurance/tools/semantic_regress.py --code <程式根目錄，含 src/ 與 .venv/> \
      --root examples/insurance/semantics --package insurance \
      --eval examples/insurance/eval/builder.yaml --eval examples/insurance/eval/expert.yaml \
      --today 2026-12-01 --years 2025,2026 --months 202609,202610,202611 \
      --out snap.json [--compare old_snap.json]
環境：資料庫連線沿用語意包 Source 的設定（開發環境需 SEMANTIC_ALLOW_DEV_URL=1、SEMANTIC_ALLOW_SUPERUSER=1）。
"""
import argparse
import json
import os
import sys
from pathlib import Path

import anyio
import yaml
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def unwrap(res):
    if res.structured_content is not None:
        out = res.structured_content
        return out.get("result", out) if isinstance(out, dict) and set(out) == {"result"} else out
    texts = [getattr(c, "text", str(c)) for c in res.content]
    try:
        return json.loads(texts[0]) if len(texts) == 1 else texts
    except ValueError:
        return texts[0] if texts else None


def metrics_of(root: Path, package: str):
    out = []
    for p in sorted((root / package / "metrics").glob("*.yaml")):
        d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if d.get("status", "approved") == "approved":
            out.append(d["id"].split(".")[-1])
    return out


async def session(code: Path, env: dict, calls_fn):
    py = code / ".venv" / "bin" / "python"
    params = StdioServerParameters(command=str(py if py.exists() else sys.executable),
                                   args=["-m", "semantic_mcp", "serve"], env=env, cwd=str(code))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        return await calls_fn(s)


def norm(v):
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, list):
        return [norm(x) for x in v]
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--package", required=True)
    ap.add_argument("--eval", action="append", default=[])
    ap.add_argument("--today", default="2026-12-01")
    ap.add_argument("--years", default="")
    ap.add_argument("--months", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--compare")
    a = ap.parse_args()
    code, root = Path(a.code).resolve(), Path(a.root).resolve()
    base = dict(os.environ)
    base.update(SEMANTIC_ROOT=str(root), SEMANTIC_PACKAGE=a.package, SEMANTIC_TODAY=a.today,
                SEMANTIC_USER=base.get("SEMANTIC_USER", "regress"), PYTHONPATH=str(code / "src"),
                SEMANTIC_AUDIT_LOG=base.get("SEMANTIC_AUDIT_LOG", "/dev/null"))
    periods = [None] + [y for y in a.years.split(",") if y] + [m for m in a.months.split(",") if m]
    snap = {"evaluate": {}, "compute": {}}

    for ev in a.eval:
        env = dict(base, SEMANTIC_EVAL=str(Path(ev).resolve()))

        async def do_eval(s):
            return unwrap(await s.call_tool("evaluate", {}))
        r = anyio.run(session, code, env, do_eval)
        keep = {k: r.get(k) for k in ("score", "total", "passed", "gold_ok", "failed", "gold_problems") if isinstance(r, dict) and k in r}
        snap["evaluate"][Path(ev).name] = keep or r

    mets = metrics_of(root, a.package)

    async def do_compute(s):
        res = {}
        for m in mets:
            dims = unwrap(await s.call_tool("list_dimensions", {"metric": m}))
            first = None
            if isinstance(dims, dict):
                for d in dims.get("dimensions", []) or []:
                    did = d.get("id") if isinstance(d, dict) else d
                    if did and did.split(".")[-1] not in ("month", "quarter", "year", "day"):
                        first = did
                        break
            for p in periods:
                for g in ([None, first] if first else [None]):
                    args = {"metric": m}
                    if p:
                        args["period"] = p
                    if g:
                        args.update(group_by=[g], top=5)
                    out = unwrap(await s.call_tool("compute", args))
                    key = f"{m}|{p or '*'}|{g or '-'}"
                    if isinstance(out, dict) and out.get("rows") is not None:
                        res[key] = norm(out["rows"])
                    else:
                        res[key] = {"error": (out or {}).get("error") if isinstance(out, dict) else str(out)[:200]}
        return res
    snap["compute"] = anyio.run(session, code, base, do_compute)
    Path(a.out).write_text(json.dumps(snap, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"evaluate: {json.dumps(snap['evaluate'], ensure_ascii=False, default=str)[:400]}")
    print(f"compute 呼叫 {len(snap['compute'])} 個，錯誤 {sum(1 for v in snap['compute'].values() if isinstance(v, dict))} 個")

    if a.compare:
        old = json.loads(Path(a.compare).read_text(encoding="utf-8"))
        diffs = []
        for k in sorted(set(old["compute"]) | set(snap["compute"])):
            if old["compute"].get(k) != snap["compute"].get(k):
                diffs.append(k)
        evd = [k for k in set(old["evaluate"]) | set(snap["evaluate"]) if old["evaluate"].get(k) != snap["evaluate"].get(k)]
        print(f"比對 {a.compare}：compute 差異 {len(diffs)} 個；evaluate 差異 {len(evd)} 個")
        for k in diffs[:50]:
            print("  Δ", k, "舊", json.dumps(old["compute"].get(k), ensure_ascii=False, default=str)[:150],
                  "新", json.dumps(snap["compute"].get(k), ensure_ascii=False, default=str)[:150])
        for k in evd:
            print("  Δ evaluate", k, old["evaluate"].get(k), "→", snap["evaluate"].get(k))
        sys.exit(1 if diffs or evd else 0)


if __name__ == "__main__":
    main()

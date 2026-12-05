"""Score row answers {id: {path, rows, note}} against gold SQL in an eval yaml.
usage: PYTHONPATH=src python eval/runs/ablation/score_rows.py eval/holdout3.yaml answers.json [more.json ...]
Same rule as the eval gate: evaluation.match (multiset rows, relative 0.5%)."""
import json, os, sys, yaml
os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")  # dev mock DB only
from semantic_mcp import evaluation as ev

URL = "postgresql://dev:dev@localhost/erp_mock"

def coerce(v):
    if isinstance(v, str):
        s = v.replace(",", "").strip()
        try:
            return int(s) if s.lstrip("-").isdigit() else float(s)
        except ValueError:
            return v.strip()
    return v

def load_rows(a):
    r = a.get("rows") if isinstance(a, dict) else a
    if r is None: return []
    if r and not isinstance(r[0], (list, tuple, dict)): r = [r]
    return [tuple(coerce(x) for x in (row.values() if isinstance(row, dict) else row)) for row in r]

qs = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))["questions"]
gold = {q["id"]: [tuple(ev.norm(x) for x in row) for row in ev.rows(URL, q["gold"], strict=False)] for q in qs}
for f in sys.argv[2:]:
    ans = json.load(open(f, encoding="utf-8"))
    ok, paths, bad = 0, {}, []
    for q in qs:
        a = ans.get(q["id"], {})
        p = a.get("path", "?") if isinstance(a, dict) else "?"
        r = ev.match(gold[q["id"]], load_rows(a))
        ok += r; paths.setdefault(p, [0, 0]); paths[p][0] += r; paths[p][1] += 1
        if not r: bad.append(q["id"])
    print(f"{f.split('/')[-1]}: {ok}/{len(qs)}  by path {paths}  wrong {bad}")

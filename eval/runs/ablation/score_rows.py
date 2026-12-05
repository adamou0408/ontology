"""Score row answers {id: {path, rows, note}} against gold SQL in a question yaml.
usage: PYTHONPATH=src python eval/runs/ablation/score_rows.py QUESTIONS.yaml answers.json [more.json ...]
env: SCORE_URL (default erp_mock), SCORE_GOLD_KEY (gold | gold_sql), SCORE_BATCH (filter on `batch`).
Same rule as the eval gate: evaluation.match (multiset rows, relative 0.5%)."""
import json, os, re, sys, yaml
os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")  # dev mock DBs only
from semantic_mcp import evaluation as ev

_DATE = re.compile(r"^(\d{4})[-/](\d{2})(?:[-/](\d{2}))?$")

def coerce(v):
    if isinstance(v, str) and _DATE.match(v.strip()):   # 2026-06 / 2026-06-01 → 202606 / 20260601（格式差異不算錯）
        return "".join(x for x in _DATE.match(v.strip()).groups() if x)
    if isinstance(v, str):
        s = re.sub(r"^(NT\$|US\$|\$|TWD|USD)\s*|\s*(元|%|TWD|USD)$", "", v.replace(",", "").strip())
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

doc = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
url = os.environ.get("SCORE_URL") or doc.get("dsn") or "postgresql://dev:dev@localhost/erp_mock"
key = os.environ.get("SCORE_GOLD_KEY") or ("gold_sql" if "gold_sql" in doc["questions"][0] else "gold")
qs = [q for q in doc["questions"] if not os.environ.get("SCORE_BATCH") or str(q.get("batch")) == os.environ["SCORE_BATCH"]]
gold = {q["id"]: [tuple(coerce(ev.norm(x)) for x in row) for row in ev.rows(url, q[key], strict=False)] for q in qs}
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

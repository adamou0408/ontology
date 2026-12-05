"""T-014：core 的「指標與業務用語目錄」字數與幾個問句的簡報長度。用法：python eval/runs/2026-12-05-t014-size.py <repo 路徑>"""
import shutil, sys, tempfile
from pathlib import Path
W = sys.argv[1]
sys.path.insert(0, W + "/src")
from semantic_mcp import Store, matching
from semantic_mcp.server import Tools
tmp = Path(tempfile.mkdtemp()) / "semantics"
shutil.copytree(W + "/semantics", tmp)
t = Tools(Store(tmp), "core", today="2026-12-01")
objs = [(f, t._obj(f)) for k in ("metric", "concept") for f in t.store.of_kind(k) if t._approved(f)]
lines, _ = matching.catalog_lines(objs)
print("catalog items", len(objs), "chars", len("\n".join(lines)))
for q in ["上個月營收多少", "哪些客戶的逾期應收超過 60 天", "誰還欠我們最多", "今年新客戶有幾個", "晚餐要吃什麼好"]:
    md = t.context(q)["markdown"]
    print(q, len(md))

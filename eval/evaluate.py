"""問數驗收：檢查題目、匯出給 AI 的題本、替 AI 的答案打分。

  python3 eval/evaluate.py check                  # 重建 mock、確認每題 gold 可執行且和 naive 不同
  python3 eval/evaluate.py export <目錄> [--cards] # 匯出題本給 AI（不含答案）；--cards 一併附上概念卡
  python3 eval/evaluate.py score <answers.json>   # answers.json：{"Q01": "SELECT ...", ...}

比對方式：不看欄位名稱與列的順序；數字相對誤差 0.5% 以內算相同；
每一列標準答案都要在 AI 的結果中找到一列「包含它所有值」的列，且列數相同。
"""
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "mock" / "retail.db"
QUESTIONS = ROOT / "eval" / "questions.yaml"
CONCEPTS = ROOT / "concepts"


def load():
    return yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))


def ensure_db():
    sys.path.insert(0, str(ROOT / "mock"))
    import build_db  # noqa: E402
    build_db.build(DB)


def run(sql, db=DB):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return [tuple(r) for r in con.execute(sql).fetchall()]
    finally:
        con.close()


def same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if a == b:
            return True
        return abs(a - b) <= max(0.005 * max(abs(a), abs(b)), 0.01)
    return str(a).strip() == str(b).strip()


def row_covers(cand, gold):
    """AI 的這一列是否包含標準答案這一列的每個值（各對到不同欄位）。"""
    used = [False] * len(cand)
    for g in gold:
        for i, c in enumerate(cand):
            if not used[i] and same(g, c):
                used[i] = True
                break
        else:
            return False
    return True


def match(gold_rows, cand_rows):
    gold_rows = [r for r in gold_rows if any(v is not None for v in r)]
    cand_rows = [r for r in cand_rows if any(v is not None for v in r)]
    if len(gold_rows) != len(cand_rows):
        return False
    left = list(cand_rows)
    for g in gold_rows:
        for i, c in enumerate(left):
            if row_covers(c, g):
                left.pop(i)
                break
        else:
            return False
    return True


def cmd_check():
    ensure_db()
    data = load()
    errors = []
    ids = set()
    for q in data["questions"]:
        qid = q["id"]
        if qid in ids:
            errors.append(f"{qid}: 編號重複")
        ids.add(qid)
        for k in ("question", "gold", "naive", "rules"):
            if not q.get(k):
                errors.append(f"{qid}: 缺 {k}")
        try:
            g = run(q["gold"])
            n = run(q["naive"])
        except sqlite3.Error as e:
            errors.append(f"{qid}: SQL 錯誤 {e}")
            continue
        if not g or all(v is None for v in g[0]):
            errors.append(f"{qid}: gold 沒有結果")
        if match(g, n):
            errors.append(f"{qid}: gold 與 naive 結果相同，題目沒有鑑別力")
    errors += check_cards()
    for e in errors:
        print("✗", e)
    print(f"{'✓' if not errors else '✗'} 驗收題 {len(data['questions'])} 題、概念卡 {len(list(CONCEPTS.glob('*.yaml')))} 張")
    return 1 if errors else 0


CARD_REQUIRED = ["id", "名稱", "定義", "不是", "對應", "例子"]


def check_cards():
    errors = []
    if not CONCEPTS.exists():
        return errors
    seen = {}
    for f in sorted(CONCEPTS.glob("*.yaml")):
        try:
            card = yaml.safe_load(f.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            errors.append(f"{f.name}: YAML 格式錯誤 {e}")
            continue
        for k in CARD_REQUIRED:
            if not card.get(k):
                errors.append(f"{f.name}: 缺欄位「{k}」")
        if card.get("id") in seen:
            errors.append(f"{f.name}: id 與 {seen[card['id']]} 重複")
        seen[card.get("id")] = f.name
        sql = (card.get("對應") or {}).get("sql") if isinstance(card.get("對應"), dict) else None
        if sql:
            try:
                run(f"SELECT * FROM ({sql}) LIMIT 1")
            except sqlite3.Error as e:
                errors.append(f"{f.name}: 對應的 SQL 無法執行：{e}")
    return errors


def schema_text():
    con = sqlite3.connect(DB)
    rows = con.execute("SELECT sql FROM sqlite_master WHERE type='table' ORDER BY rowid").fetchall()
    con.close()
    return ";\n\n".join(r[0] for r in rows) + ";\n"


def cmd_export(out, with_cards=False):
    ensure_db()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(DB, out / "retail.db")
    (out / "schema.sql").write_text(schema_text(), encoding="utf-8")
    data = load()
    lines = [f"# 問數題本\n\n{data['context']}\n"]
    for q in data["questions"]:
        lines.append(f"- {q['id']}：{q['question']}")
    (out / "questions.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if with_cards:
        parts = []
        for f in sorted(CONCEPTS.glob("*.yaml")):
            parts.append(f"# --- {f.name}\n" + f.read_text(encoding="utf-8"))
        (out / "concepts.yaml").write_text("\n".join(parts), encoding="utf-8")
    print(f"已匯出到 {out}")


def cmd_score(answers_path):
    data = load()
    answers = json.loads(Path(answers_path).read_text(encoding="utf-8"))
    ok = 0
    by_rule = {}
    print("| 題 | 規則 | 結果 | 說明 |\n| --- | --- | --- | --- |")
    for q in data["questions"]:
        qid = q["id"]
        sql = answers.get(qid)
        note = ""
        if not sql:
            res, note = False, "沒有作答"
        else:
            try:
                res = match(run(q["gold"]), run(sql))
                if not res:
                    note = "結果與標準答案不同"
            except sqlite3.Error as e:
                res, note = False, f"SQL 錯誤：{e}"
        ok += res
        for r in q["rules"]:
            t = by_rule.setdefault(r, [0, 0])
            t[0] += res
            t[1] += 1
        print(f"| {qid} | {','.join(q['rules'])} | {'✓' if res else '✗'} | {note} |")
    n = len(data["questions"])
    print(f"\n答對 {ok}/{n}（{ok * 100 // n}%）")
    print("\n| 規則 | 答對 |\n| --- | --- |")
    for r in sorted(by_rule):
        print(f"| {r} | {by_rule[r][0]}/{by_rule[r][1]} |")
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] == "check":
        sys.exit(cmd_check())
    if a[0] == "export":
        sys.exit(cmd_export(a[1], "--cards" in a) or 0)
    if a[0] == "score":
        sys.exit(cmd_score(a[1]))
    print(__doc__)
    sys.exit(2)

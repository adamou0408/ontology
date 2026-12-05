"""驗收題：檢查、匯出題本、計分（D-003、D-004）。

比對方式：不看欄位名稱與列的順序；數字相對誤差 0.5% 以內算相同；
每一列標準答案都要在作答結果中找到一列「包含它所有值」的列，且列數相同。
"""
from __future__ import annotations

import json
import shutil
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import yaml

from .sources import run, url_for
from .store import Problem, Store


def load(eval_file: Path) -> dict:
    return yaml.safe_load(eval_file.read_text(encoding="utf-8"))


def _url(store: Store, data: dict) -> str:
    src = store.resolve(data.get("source", "erp_pg"), "core")
    return url_for(store.objects[src], store.root.parent)


def norm(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def rows(url: str, sql: str) -> list[tuple]:
    _, rs = run(url, sql)
    return [tuple(norm(v) for v in r) for r in rs]


def same(a, b) -> bool:
    num = (int, float)
    if isinstance(a, num) and isinstance(b, num) and not isinstance(a, bool) and not isinstance(b, bool):
        return a == b or abs(a - b) <= max(0.005 * max(abs(a), abs(b)), 1e-6)   # 相對 0.5%；不設 0.01 的絕對下限（比例會被放水）
    return str(a).strip() == str(b).strip()


def row_covers(cand: tuple, gold: tuple) -> bool:
    used = [False] * len(cand)
    for g in gold:
        for i, c in enumerate(cand):
            if not used[i] and same(g, c):
                used[i] = True
                break
        else:
            return False
    return True


def match(gold: list[tuple], cand: list[tuple]) -> bool:
    gold = [r for r in gold if any(v is not None for v in r)]
    cand = [r for r in cand if any(v is not None for v in r)]
    if len(gold) != len(cand):
        return False
    left = list(cand)
    for g in gold:
        for i, c in enumerate(left):
            if row_covers(c, g):
                left.pop(i)
                break
        else:
            return False
    return True


def check_questions(store: Store, eval_file: Path) -> tuple[list[Problem], int]:
    data = load(eval_file)
    url = _url(store, data)
    problems, ids = [], set()
    for q in data["questions"]:
        qid = q.get("id", "?")
        if qid in ids:
            problems.append(Problem(qid, "編號重複"))
        ids.add(qid)
        for k in ("question", "gold", "naive", "uses"):
            if not q.get(k):
                problems.append(Problem(qid, f"缺 {k}"))
        for u in q.get("uses", []):
            if not store.resolve(u, "core"):
                problems.append(Problem(qid, f"uses 指到不存在的語意「{u}」"))
        try:
            g = rows(url, q["gold"])
            n = rows(url, q["naive"])
        except Exception as e:  # noqa: BLE001
            problems.append(Problem(qid, f"SQL 錯誤：{str(e).splitlines()[0]}"))
            continue
        if not g or all(v is None for v in g[0]):
            problems.append(Problem(qid, "gold 沒有結果"))
        elif match(g, n):
            problems.append(Problem(qid, "gold 與 naive 結果相同，題目沒有鑑別力"))
    return problems, len(data["questions"])


def score(store: Store, eval_file: Path, answers_file: Path) -> int:
    data = load(eval_file)
    url = _url(store, data)
    answers = json.loads(answers_file.read_text(encoding="utf-8"))
    ok, by_use = 0, {}
    print("| 題 | 用到的語意 | 結果 | 說明 |\n| --- | --- | --- | --- |")
    for q in data["questions"]:
        sql = answers.get(q["id"])
        note = ""
        if not sql:
            res, note = False, "沒有作答"
        else:
            try:
                res = match(rows(url, q["gold"]), rows(url, sql))
                note = "" if res else "結果與標準答案不同"
            except Exception as e:  # noqa: BLE001
                res, note = False, f"SQL 錯誤：{str(e).splitlines()[0][:80]}"
        ok += res
        for u in q["uses"]:
            t = by_use.setdefault(u, [0, 0])
            t[0] += res
            t[1] += 1
        print(f"| {q['id']} | {'、'.join(q['uses'])} | {'✓' if res else '✗'} | {note} |")
    n = len(data["questions"])
    print(f"\n答對 {ok}/{n}（{ok * 100 // n}%）")
    print("\n| 語意 | 答對 |\n| --- | --- |")
    for u in sorted(by_use):
        print(f"| {u} | {by_use[u][0]}/{by_use[u][1]} |")
    return 0


def schema_ddl(url: str) -> str:
    cols, rs = run(url, """SELECT table_name, column_name, data_type, character_maximum_length
        FROM information_schema.columns WHERE table_schema = 'public' ORDER BY table_name, ordinal_position""")
    out, cur = [], None
    for t, c, typ, ln in rs:
        if t != cur:
            if cur:
                out.append(");\n")
            out.append(f"CREATE TABLE {t} (")
            cur = t
        out.append(f"  {c} {typ}{f'({ln})' if ln else ''},")
    out.append(");")
    return "\n".join(out)


def export(store: Store, eval_file: Path, out: Path, with_semantics: bool) -> int:
    """匯出給作答 agent 的題本：資料表結構＋問題（不含答案）；可附上語意內容。"""
    data = load(eval_file)
    url = _url(store, data)
    out.mkdir(parents=True, exist_ok=True)
    (out / "schema.sql").write_text(schema_ddl(url), encoding="utf-8")
    lines = [f"# 問數題本\n\n{data['context']}\n"]
    lines += [f"- {q['id']}：{q['question']}" for q in data["questions"]]
    (out / "questions.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "connection.txt").write_text(url + "\n", encoding="utf-8")
    if with_semantics:
        if (out / "semantics").exists():
            shutil.rmtree(out / "semantics")
        shutil.copytree(store.root, out / "semantics")
    print(f"已匯出到 {out}")
    return 0

"""驗收題：檢查、匯出題本、計分（D-003、D-004）。

比對方式：不看欄位名稱與列的順序；數字相對誤差 0.5% 以內算相同；
每一列標準答案都要在作答結果中找到一列「包含它所有值」的列，且列數相同。

題目檔最上層可寫 `package`（在哪個語意包解析 uses）與 `source`（gold 在哪個 Source 執行）；每一題也可以各自寫
`package`／`source` 覆蓋（多個 Source 的語意包，T-012）。沒寫時語意包用呼叫端給的（server 的 SEMANTIC_PACKAGE）
或唯一的語意包，Source 用該語意包看得到的唯一 Source；有多個又沒寫，只有那一題回錯誤。

gold／naive SQL 走 Source 的 compute 連線（compute_url_env，沒設就是一般連線；D-069）：與 compute 同一條路，
正式環境受限角色讀不到機密欄位時驗收仍跑得了。給作答 agent 的東西一律用受限連線（url_for，T-024 T23V-1）：
export 的 connection.txt／schema.sql、score 執行作答 SQL；score 的標準答案仍在 compute 連線算。
錯誤訊息一律經 safe_error（R-14；T-024 T23V-2）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import yaml

from .sources import clean, columns, compute_url_for, dialect_of, may_execute, quote, run, safe_error, url_for
from .store import Problem, Store, pick_package, pick_source


def load(eval_file: Path) -> dict:
    return yaml.safe_load(eval_file.read_text(encoding="utf-8"))


def target(store: Store, data: dict, package: str | None = None) -> tuple[str, str]:
    """(語意包, Source 全名)：題目檔的 package／source 優先，其次呼叫端的語意包與唯一的 Source。
    決定不了就丟 ValueError（不猜）。"""
    pkg = pick_package(store, data.get("package") or package)
    return pkg, pick_source(store, pkg, data.get("source"))


def question_target(store: Store, data: dict, q: dict, package: str | None = None) -> tuple[str, str]:
    """一題的 (語意包, Source 全名)：題目自己的 package／source > 題目檔最上層的 > 呼叫端的語意包與唯一的 Source。
    決定不了丟 ValueError。"""
    pkg = pick_package(store, q.get("package") or data.get("package") or package)
    return pkg, pick_source(store, pkg, q.get("source") or data.get("source"))


def question_url(store: Store, data: dict, q: dict, package: str | None = None) -> str:
    _, src = question_target(store, data, q, package)
    return compute_url_for(store.objects[src], store.root.parent)


def answer_url(store: Store, data: dict, q: dict, package: str | None = None) -> str:
    """作答 agent 的 SQL 跑在受限連線（url_for）：作答者不該讀得到 compute 角色才讀得到的機密欄位（T-024 T23V-1）。"""
    _, src = question_target(store, data, q, package)
    return url_for(store.objects[src], store.root.parent)


def _url(store: Store, data: dict, package: str | None = None) -> str:
    """export 給作答 agent 的連線：受限連線（url_for），不給 compute 角色的帳密（T-024 T23V-1）。"""
    _, src = target(store, data, package)
    if not may_execute(store.objects[src]):
        raise ValueError(f"驗收題的 Source {src} 還沒核可，不連線執行（T-015 I-11）")
    return url_for(store.objects[src], store.root.parent)


def norm(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


MAX_ROWS_ENV = "SEMANTIC_EVAL_MAX_ROWS"
DEFAULT_MAX_ROWS = 100_000


class TooManyRows(RuntimeError):
    """驗收題 SQL 的結果超過列數上限（保護 server 記憶體；fail closed）。"""


def max_rows() -> int:
    """驗收題比對時，一段 SQL 最多取幾列（環境變數 SEMANTIC_EVAL_MAX_ROWS，預設 100000）。"""
    try:
        n = int(os.environ.get(MAX_ROWS_ENV, DEFAULT_MAX_ROWS))
    except ValueError:
        n = DEFAULT_MAX_ROWS
    return max(1, n)


def limited_sql(url: str, sql: str, n: int) -> str:
    """把 SQL 包成子查詢並限制列數（在資料庫端限制，不把整個結果拉回來；寫法依方言）。"""
    body = clean(sql)
    d = dialect_of(url)
    if d == "mssql":
        return f"SELECT TOP {int(n)} * FROM (\n{body}\n) q"
    if d == "oracle":
        return f"SELECT * FROM (\n{body}\n) q FETCH FIRST {int(n)} ROWS ONLY"
    return f"SELECT * FROM (\n{body}\n) q LIMIT {int(n)}"


def rows(url: str, sql: str, cap: int | None = None, strict: bool = True) -> list[tuple]:
    """執行 SQL，最多取 cap 列（預設 max_rows()）。strict 時超過上限丟 TooManyRows（不默默截斷後比對）；
    strict=False 只取前 cap 列（例如只需要知道「有沒有結果」）。"""
    cap = max_rows() if cap is None else max(1, int(cap))
    fetch = cap + 1 if strict else cap
    _, rs = run(url, limited_sql(url, sql, fetch), limit=fetch)
    if strict and len(rs) > cap:
        raise TooManyRows(f"結果超過 {cap} 列上限（{MAX_ROWS_ENV}），為保護記憶體拒絕比對；請把題目的 SQL 先彙總")
    return [tuple(norm(v) for v in r) for r in rs]


TOLERANCE = 0.005   # same() 的相對容差（0.5%）


def same(a, b) -> bool:
    num = (int, float)
    if isinstance(a, num) and isinstance(b, num) and not isinstance(a, bool) and not isinstance(b, bool):
        return a == b or abs(a - b) <= max(TOLERANCE * max(abs(a), abs(b)), 1e-6)   # 相對 0.5%；不設 0.01 的絕對下限（比例會被放水）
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


_THOUSANDS = re.compile(r"^[+-]?[1-9]\d{0,2}(,\d{3})+(\.\d+)?$")   # 首組不能以 0 開頭（T57V-1：0,123 可能是小數逗號）


def _num(v):
    """字串裡的數字轉成數字（'81931.00' → 81931.0）；不是數字就原樣回傳（去頭尾空白）。"""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return v
    t = str(v).strip()
    # 逗號只在千分位位置正確時才拿掉（'1,234'、'1,234,567.8'）；'12,5'（小數逗號）、'1,2,3,4' 當文字；底線不接受（T50V-1）
    if "," in t:
        if not _THOUSANDS.match(t):
            return t
        t = t.replace(",", "")
    if "_" in t or not t.isascii():
        return t
    try:
        return float(t)
    except ValueError:
        return t


def _raw(v):
    """expect 的單一值：YAML 日期轉 ISO 字串，其他原樣（是否轉數字看對應的 gold 值，見 _expect_same）。"""
    return v.isoformat() if isinstance(v, (date, datetime)) else v


def expect_values(expect) -> list:
    """題目的 expect 拆成值的清單：多個值用「 / 」分隔（例：'52 / -73225.25'），依 gold 結果的欄、列順序。
    值保留原樣（T44V-2：要不要當數字比由 gold 值的型別決定）。"""
    if isinstance(expect, (list, tuple)):
        return [_raw(v) for v in expect]
    if isinstance(expect, str):
        return expect.split(" / ")
    return [_raw(expect)]


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _expect_same(w, g) -> bool:
    """expect 的一個值 w 與 gold 的一個值 g 是否相符。gold 是數字才把 w 轉數字比（容差同 same）；
    gold 是文字就用字串比（去頭尾空白），代碼 '007' 不等於 expect 7（T44V-2）。"""
    if _is_num(g):
        return same(_num(w), g)
    if isinstance(g, str):
        return isinstance(w, (str, int, float)) and not isinstance(w, bool) and str(w).strip() == g.strip()
    return same(_num(w), g)


def _fmt(vals: list) -> str:
    return " / ".join(str(int(v)) if isinstance(v, float) and v.is_integer() else str(v) for v in vals)


def _all_rows_matched(wrows: list, gold: list[tuple]) -> bool:
    """expect 的每一列各配一列 gold（一對一）；最大二分配對（增廣路徑），容差內多列都配得上時不會因配對順序誤判（T50V-2）。"""
    ok = [[all(_expect_same(a, b) for a, b in zip(w, g)) for g in gold] for w in wrows]
    owner: dict[int, int] = {}

    def place(i: int, seen: set) -> bool:
        for j, fit in enumerate(ok[i]):
            if fit and j not in seen:
                seen.add(j)
                if j not in owner or place(owner[j], seen):
                    owner[j] = i
                    return True
        return False

    return all(place(i, set()) for i in range(len(wrows)))


def expect_problem(expect, gold: list[tuple]) -> str | None:
    """gold 結果與題目的 expect 不符時回傳說明（T-044）；相符回傳 None。數字比對用 same()（相對 0.5%）。
    gold 依列攤平成一串值後依序比對；多列結果的順序不固定，依序比不上時再以「列」為單位不計列序比對：
    expect 依 gold 的欄數切成列，每一列 expect 要對到一列 gold（列內依欄位順序），列內配對不能拆開（T44V-1）。"""
    want = expect_values(expect)
    got = [v for r in gold for v in r]
    if len(want) == len(got):
        if all(_expect_same(a, b) for a, b in zip(want, got)):
            return None
        width = len(gold[0]) if gold else 0
        if len(gold) > 1 and width and all(len(r) == width for r in gold):
            if _all_rows_matched([want[k:k + width] for k in range(0, len(want), width)], gold):
                return None
    return (f"gold 結果 {_fmt(got)} 與題目的 expect {_fmt(want)} 不符"
            "（題目或語意過時？請以正式口徑核對後更新其中一方）")


def _row_gap(cand: tuple, gold: tuple) -> float | None:
    """與 row_covers 相同的配對規則；配得上時回傳配對數字的最大相對差距，配不上回傳 None。"""
    used, gap = [False] * len(cand), 0.0
    for g in gold:
        for i, c in enumerate(cand):
            if not used[i] and same(g, c):
                used[i] = True
                if _is_num(g) and _is_num(c) and (m := max(abs(g), abs(c))):
                    gap = max(gap, abs(g - c) / m)
                break
        else:
            return None
    return gap


def _gap(gold: list[tuple], naive: list[tuple]) -> float | None:
    """gold 與 naive 依 match() 的規則配對列與值之後，配對數字的最大相對差距（T44V-3：不依位置比）；
    配不上回傳 None。"""
    gold = [r for r in gold if any(v is not None for v in r)]
    left = [r for r in naive if any(v is not None for v in r)]
    if len(gold) != len(left):
        return None
    gap = 0.0
    for g in gold:
        for i, c in enumerate(left):
            if (d := _row_gap(c, g)) is not None:
                gap = max(gap, d)
                left.pop(i)
                break
        else:
            return None
    return gap


def no_discrimination(gold: list[tuple], naive: list[tuple]) -> str:
    """gold 與 naive 比對相同時的說明：完全相同，或差距落在容差內（T-044：不要把容差內說成「相同」）。
    差距依 match() 的配對計算；超過相對容差的只會是落在絕對誤差 1e-6 內的接近 0 的值（T44V-3）。"""
    gap = _gap(gold, naive)
    if gap:
        vals = ""
        if len(gold) == 1 and len(gold[0]) == 1 and len(naive) == 1 and len(naive[0]) == 1:
            vals = f"（gold {gold[0][0]}、naive {naive[0][0]}）"
        if gap > TOLERANCE:
            return f"gold 與 naive 差距在絕對誤差 1e-6 內，鑑別力不足{vals}；請改題讓錯誤讀法的結果差得更多"
        return (f"gold 與 naive 差距 {gap * 100:.2f}% 小於容差 {TOLERANCE * 100:g}%，鑑別力不足{vals}；"
                "請改題讓錯誤讀法的結果差得更多")
    return "gold 與 naive 結果相同，題目沒有鑑別力"


def check_questions(store: Store, eval_file: Path, package: str | None = None,
                    gold_cache: dict | None = None, failing: dict | None = None) -> tuple[list[Problem], int]:
    """gold_cache：{(url, 題號): gold 結果列或錯誤字串}；有給就順便填好，之後 Governance.score 不必再查一次。
    failing：{題號: [原因]}；有給就把「該題要判紅」的原因（目前是 expect 不符，T-044）填進去。"""
    data = load(eval_file) or {}
    questions = data.get("questions") or []
    if not questions:                       # 空的題目檔：0 題，不是錯誤（多個 Source 也一樣）
        return [], 0
    try:
        pick_package(store, data.get("package") or package)
    except ValueError as e:
        return [Problem(str(eval_file.name), str(e))], len(questions)
    problems, ids = [], set()
    for q in questions:
        qid = q.get("id", "?")
        if qid in ids:
            problems.append(Problem(qid, "編號重複"))
        ids.add(qid)
        for k in ("question", "gold", "naive", "uses"):
            if not q.get(k):
                problems.append(Problem(qid, f"缺 {k}"))
        try:                                # 每題在自己的 Source 上跑（題目可覆蓋 source／package）
            pkg, src = question_target(store, data, q, package)
            url = compute_url_for(store.objects[src], store.root.parent)
        except (RuntimeError, ValueError) as e:
            problems.append(Problem(qid, str(e)))
            continue
        for u in q.get("uses", []):
            if not store.resolve(u, pkg):
                problems.append(Problem(qid, f"uses 指到不存在的語意「{u}」"))
        try:
            g = rows(url, q["gold"])
        except Exception as e:  # noqa: BLE001
            msg = f"gold SQL 錯誤：{safe_error(e)}"
            if gold_cache is not None:
                gold_cache[(url, qid)] = msg
            problems.append(Problem(qid, f"SQL 錯誤：{safe_error(e)}"))
            continue
        if gold_cache is not None:
            gold_cache[(url, qid)] = g
        if q.get("expect") is not None and g:
            if (msg := expect_problem(q["expect"], g)):
                problems.append(Problem(qid, msg))
                if failing is not None:
                    failing.setdefault(qid, []).append(msg)
        if not q.get("naive"):              # 已回報「缺 naive」；不再拿不存在的 SQL 去跑（T-044）
            continue
        try:
            n = rows(url, q["naive"])
        except Exception as e:  # noqa: BLE001
            problems.append(Problem(qid, f"SQL 錯誤：{safe_error(e)}"))
            continue
        if not g or all(v is None for v in g[0]):
            problems.append(Problem(qid, "gold 沒有結果"))
        elif match(g, n):
            problems.append(Problem(qid, no_discrimination(g, n)))
    return problems, len(questions)


def score(store: Store, eval_file: Path, answers_file: Path, package: str | None = None) -> int:
    data = load(eval_file)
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
                gold = rows(question_url(store, data, q, package), q["gold"])
                res = match(gold, rows(answer_url(store, data, q, package), sql))
                note = "" if res else "結果與標準答案不同"
            except Exception as e:  # noqa: BLE001
                res, note = False, f"SQL 錯誤：{safe_error(e)[:80]}"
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
    """實體結構的 DDL 摘要（讀結構的方言差異在 sources.columns）。"""
    out = []
    tables = columns(url)
    for t, cols in sorted(tables.items()):
        out.append(f"CREATE TABLE {quote(url, tables.real.get(t, t))} (")   # 識別字一律加引號（含空白、大小寫）
        out += [f"  {quote(url, c)} {typ}," for c, typ in cols]
        out.append(");\n")
    return "\n".join(out).rstrip()


def export(store: Store, eval_file: Path, out: Path, with_semantics: bool, package: str | None = None) -> int:
    """匯出給作答 agent 的題本：資料表結構＋問題（不含答案）；可附上語意內容。"""
    data = load(eval_file)
    url = _url(store, data, package)
    out.mkdir(parents=True, exist_ok=True)
    (out / "schema.sql").write_text(schema_ddl(url), encoding="utf-8")
    lines = [f"# 問數題本\n\n{data.get('context', '')}\n"]
    lines += [f"- {q['id']}：{q['question']}" for q in data["questions"]]
    (out / "questions.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "connection.txt").write_text(url + "\n", encoding="utf-8")
    if with_semantics:
        if (out / "semantics").exists():
            shutil.rmtree(out / "semantics")
        # T24V-6：只給語意定義；.history（含 result_change 前後值）、.drafts、.feedback（未 redact 的原始問題）、
        # .git、鎖檔等隱藏內容一律不給作答者
        shutil.copytree(store.root, out / "semantics",
                        ignore=lambda _d, names: [n for n in names if n.startswith(".") or n.endswith(".lock")])
    print(f"已匯出到 {out}")
    return 0

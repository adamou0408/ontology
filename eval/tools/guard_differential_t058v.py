"""T-058 獨立驗收：guard 對修前（0e3c7e1）的差分，偏重「複雜但合法」的長查詢。

產生器自己寫（不沿用 t042v／t047v／diff_t058）：大量 CASE（巢狀、上百個 WHEN）、IN 清單（到上千項）、UNION 長串、
CTE（到數十個）、子查詢（FROM、WHERE、SELECT 清單、EXISTS、IN）、視窗函式、CAST、JOIN、巢狀括號、註解、:param、
非 ASCII 名稱、會讓 sqlglot 試多種讀法的名稱（if、start、struct、binary、left、year、key…）。約 9% 加上非法的尾巴
（系統表、INTO OUTFILE、SLEEP、分號、括號不對）走拒絕路徑。方言：mysql（sql_mode 不明／'' ／ANSI_QUOTES／
NO_BACKSLASH_ESCAPES／ANSI／MySQL 8 預設）、mariadb、postgresql、sqlite、mssql、oracle、不明，另加 sqlglot 其他 8 種。

用法：
  python eval/tools/guard_differential_t058v.py run NEW_SRC OLD_SRC OUT_DIR SEED N [NPROC]
  python eval/tools/guard_differential_t058v.py worker SRC SEED START END OUT.jsonl      （內部用）
每例新舊各在自己的 worker 行程裡跑，ITIMER_PROF 3 秒（CPU）逾時記 SLOW（BaseException，guard 攔不到）。
新版另記這次整段解析用掉的步數（包住 _share_budget 取得剩餘步數的 list）。
比對：判定、訊息全文、回傳值。差異逐類計數，寫 OUT_DIR/summary.json。
"""
import hashlib
import json
import os
import random
import re
import signal
import subprocess
import sys
import time

DIALECTS = ([("mysql", None)] * 3 + [("mysql", "")] * 2 + [("mysql", "ANSI_QUOTES"), ("mysql", "NO_BACKSLASH_ESCAPES"),
            ("mysql", "ANSI"), ("mysql", "ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
                                         "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION")] * 2
            + [("mariadb", None)] + [("postgresql", None)] * 6 + [("sqlite", None)] * 3 + [("mssql", None)] * 3
            + [("oracle", None)] * 2 + [(None, None)] * 4
            + [(d, None) for d in ("duckdb", "snowflake", "bigquery", "trino", "athena", "spark", "clickhouse", "redshift")])

TRICKY = ["if", "start", "struct", "binary", "left", "right", "year", "date", "key", "value", "status", "type", "name",
          "desc", "interval", "format", "replace", "filter", "window", "over", "first", "last", "row", "rows", "level",
          "comment", "time", "timestamp", "user", "position", "match", "offset", "cast", "array", "map"]
PLAIN = ["a", "b", "c", "amt", "qty", "price", "cust_id", "order_id", "region", "created_at", "訂單金額", "客戶", "ünit",
         "x1", "y2", "z_3"]
TABLES = ["orders", "customers", "items", "t", "u", "v", "訂單", "sales.facts", "dim_date"]
FUNCS = {"COALESCE": (1, 4), "ABS": (1, 1), "ROUND": (1, 2), "UPPER": (1, 1), "LOWER": (1, 1), "LENGTH": (1, 1),
         "NULLIF": (2, 2), "GREATEST": (2, 4), "LEAST": (2, 4), "SUM": (1, 1), "MAX": (1, 1), "MIN": (1, 1),
         "AVG": (1, 1), "TRIM": (1, 1), "CONCAT": (2, 4)}


class Slow(BaseException):
    pass


class Gen:
    def __init__(self, rnd: random.Random, dialect: str | None, mode: str | None):
        self.r, self.d, self.mode = rnd, dialect, mode
        self.mysql = dialect in ("mysql", "mariadb")

    def q(self, name: str) -> str:
        r = self.r
        if r.random() < 0.85:
            return name
        if self.mysql:
            return f"`{name}`" if not (self.mode and "ANSI" in self.mode and r.random() < 0.5) else f'"{name}"'
        if self.d == "mssql" and r.random() < 0.5:
            return f"[{name}]"
        if self.d in ("bigquery", "spark", "clickhouse") and r.random() < 0.5:
            return f"`{name}`"
        return f'"{name}"'

    def col(self) -> str:
        r = self.r
        tricky = r.random() < 0.12
        name = r.choice(TRICKY) if tricky else r.choice(PLAIN)
        c = self.q(name)
        if tricky and c == name and r.random() < 0.7:     # 多半加引號（合法），三成照原樣（讓解析器試多種讀法）
            c = f"`{name}`" if self.mysql or self.d in ("bigquery", "spark", "clickhouse") else f'"{name}"'

        return f"{r.choice(['t', 'o', 's', 'x'])}.{c}" if r.random() < 0.3 else c

    def lit(self) -> str:
        r = self.r
        k = r.random()
        if k < 0.4:
            return str(r.randint(-5, 100000))
        if k < 0.55:
            return f"{r.randint(0, 999)}.{r.randint(0, 99)}"
        if k < 0.85:
            s = r.choice(["abc", "it''s", "訂單", "a b", "2026-01-01", "%x%", "", "a;b", "select 1" if r.random() < 0.1 else "abc"])
            if self.mysql and r.random() < 0.1:
                s += "\\\\"
            return f"'{s}'"
        if k < 0.93:
            return f":p{r.randint(0, 9)}"
        return "NULL"

    def cmt(self) -> str:
        r = self.r
        if r.random() > 0.04:
            return " "
        return r.choice([" /* c */ ", " -- note\n", " /* 說明 */ ", "\n"])

    def expr(self, depth: int, size: int = 1) -> str:
        r = self.r
        if depth <= 0:
            return self.col() if r.random() < 0.6 else self.lit()
        k = r.random()
        if k < 0.18:
            return self.col()
        if k < 0.28:
            return self.lit()
        if k < 0.42:
            op = r.choice(["+", "-", "*", "/", "||" if not self.mysql else "+", "%"])
            return f"{self.expr(depth - 1)}{self.cmt()}{op} {self.expr(depth - 1)}"
        if k < 0.55:
            n = max(1, int(r.expovariate(1 / (3 * size))))
            whens = " ".join(f"WHEN {self.cond(depth - 1)} THEN {self.expr(depth - 2)}" for _ in range(n))
            if r.random() < 0.3:
                whens = " ".join(f"WHEN {self.lit()} THEN {self.expr(depth - 2)}" for _ in range(n))
                return f"CASE {self.col()} {whens}{' ELSE ' + self.expr(depth - 1) if r.random() < 0.6 else ''} END"
            return f"CASE {whens}{' ELSE ' + self.expr(depth - 1) if r.random() < 0.7 else ''} END"
        if k < 0.68:
            f = r.choice(sorted(FUNCS))
            args = ", ".join(self.expr(depth - 1) for _ in range(r.randint(*FUNCS[f])))
            return f"{f}({args})"
        if k < 0.73:
            t = r.choice(["INT", "INTEGER", "DECIMAL(10, 2)", "VARCHAR(20)", "DATE", "CHAR(3)"])
            if self.d == "mysql" and t in ("INT", "INTEGER"):
                t = "SIGNED"
            return f"CAST({self.expr(depth - 1)} AS {t})"
        if k < 0.78:
            return f"({self.expr(depth - 1)})" if r.random() < 0.7 else "(" * 4 + self.expr(depth - 1) + ")" * 4
        if k < 0.83:
            return f"({self.query(depth - 2, scalar=True)})"
        if k < 0.88:
            fn = r.choice(["ROW_NUMBER()", "RANK()", f"SUM({self.col()})", f"COUNT({self.col()})"])
            ob = f"ORDER BY {self.col()}{r.choice(['', ' DESC', ' ASC'])}"
            pb = f"PARTITION BY {self.col()} " if r.random() < 0.6 else ""
            return f"{fn} OVER ({pb}{ob})"
        if k < 0.92 and self.mysql:
            return f"IF({self.cond(depth - 1)}, {self.expr(depth - 1)}, {self.expr(depth - 1)})"
        return f"{self.r.choice(['SUM', 'MAX', 'COUNT'])}({self.expr(depth - 1)})"

    def cond(self, depth: int, size: int = 1) -> str:
        r = self.r
        if depth <= 0:
            return f"{self.col()} = {self.lit()}"
        k = r.random()
        if k < 0.25:
            return f"{self.expr(depth - 1)} {r.choice(['=', '<>', '<', '>=', '<='])} {self.expr(depth - 1)}"
        if k < 0.4:
            n = max(1, int(r.expovariate(1 / (8 * size))))
            items = ", ".join(self.lit() for _ in range(n))
            return f"{self.col()}{' NOT' if r.random() < 0.2 else ''} IN ({items})"
        if k < 0.5:
            return f"{self.col()} BETWEEN {self.lit()} AND {self.lit()}"
        if k < 0.57:
            return f"{self.col()} IS{' NOT' if r.random() < 0.5 else ''} NULL"
        if k < 0.63:
            return f"{self.col()} LIKE {self.lit()}"
        if k < 0.7:
            return f"EXISTS ({self.query(depth - 2)})"
        if k < 0.76:
            return f"{self.col()} IN ({self.query(depth - 2, scalar=True)})"
        if k < 0.82:
            return f"NOT ({self.cond(depth - 1)})"
        n = max(2, int(r.expovariate(1 / (3 * size))) + 1)
        j = r.choice([" AND ", " OR "])
        return "(" + j.join(self.cond(depth - 1) for _ in range(n)) + ")"

    def table(self, depth: int) -> str:
        r = self.r
        if depth > 0 and r.random() < 0.2:
            return f"({self.query(depth - 1)}) {self.q('s' + str(r.randint(0, 9)))}"
        t = r.choice(TABLES)
        if "." in t:
            return t + (" AS o" if r.random() < 0.5 else "")
        return self.q(t) + (f" {r.choice(['AS ', ''])}{r.choice(['o', 't', 's', 'x'])}" if r.random() < 0.6 else "")

    def query(self, depth: int, scalar: bool = False, size: int = 1) -> str:
        r = self.r
        n = 1 if scalar else max(1, int(r.expovariate(1 / (2 + 2 * size))))
        items = ", ".join(self.expr(max(depth, 0), size) + (f" AS {self.q('c' + str(i))}" if r.random() < 0.4 else "")
                          for i in range(n))
        s = f"SELECT{' DISTINCT' if r.random() < 0.08 else ''}{self.cmt()}{items}"
        if r.random() < 0.9:
            s += f" FROM {self.table(depth)}"
            for _ in range(int(r.expovariate(1 / (0.6 * size)))):
                s += f" {r.choice(['JOIN', 'LEFT JOIN', 'INNER JOIN', 'LEFT OUTER JOIN'])} {self.table(depth - 1)} " \
                     f"ON {self.cond(max(depth - 2, 0))}"
        if r.random() < 0.6:
            s += f" WHERE {self.cond(max(depth, 0), size)}"
        if not scalar and r.random() < 0.25:
            s += f" GROUP BY {self.col()}, {self.col()}"
            if r.random() < 0.4:
                s += f" HAVING SUM({self.col()}) > {self.lit()}"
        if not scalar and r.random() < 0.25:
            s += f" ORDER BY {self.col()}{r.choice(['', ' DESC'])}"
        if not scalar and r.random() < 0.15 and self.d not in ("mssql", "oracle"):
            s += f" LIMIT {r.randint(1, 1000)}"
        return s

    def top(self, size: int) -> str:
        r = self.r
        depth = r.choice([1, 2, 2, 3, 3, 4])
        k = r.random()
        if k < 0.3:      # UNION 長串
            n = max(2, int(r.expovariate(1 / (4 * size))) + 2)
            body = f" {r.choice(['UNION ALL', 'UNION'])} ".join(self.query(depth - 1, size=1) for _ in range(n))
        elif k < 0.5:    # CTE
            n = max(1, int(r.expovariate(1 / (2 * size))) + 1)
            ctes = ", ".join(f"{self.q('w' + str(i))} AS ({self.query(depth - 1)})" for i in range(n))
            body = f"WITH {ctes} {self.query(depth, size=size)}"
        else:
            body = self.query(depth, size=size)
        if r.random() < 0.09:
            body += r.choice([" FROM mysql.user", " INTO OUTFILE '/tmp/x'", ", SLEEP(1)", "; SELECT 1", ")", " (",
                              " WHERE x IN (SELECT 1", " FOR UPDATE", ", pg_sleep(1)", " UNION SELECT * FROM pg_shadow"])
        return body


def case(seed: int, i: int):
    r = random.Random(seed * 1_000_003 + i)
    d, mode = r.choice(DIALECTS)
    g = Gen(r, d, mode)
    k = r.random()
    size = 1 if k < 0.7 else r.choice([4, 8, 16]) if k < 0.95 else r.choice([40, 80, 160])
    sql = g.top(size)
    cap = 100_000
    while k >= 0.95 and len(sql) < 20_000:
        sql += " UNION ALL " + g.query(2, size=8)
    if len(sql) > cap:
        sql = sql[:cap]           # 切掉的會變非法（拒絕路徑），也照樣比
    return sql, d, mode


def worker(src: str, seed: int, start: int, end: int, out: str, idx: list[int] | None = None) -> None:
    sys.path.insert(0, src)
    from semantic_mcp import sources
    from semantic_mcp.sources import RejectedSQL, _guard_local as guard
    used: list = []
    if hasattr(sources, "_share_budget"):
        orig = sources._share_budget

        def spy(parser, left):
            if not used or used[-1][0] is not left:
                used.append((left, left[0]))
            return orig(parser, left)
        sources._share_budget = spy

    def alarm(*_):
        raise Slow()
    signal.signal(signal.SIGPROF, alarm)
    guard("SELECT 1", "postgresql")
    with open(out, "w", encoding="utf-8") as f:
        for i in (idx if idx is not None else range(start, end)):
            sql, d, mode = case(seed, i)
            used.clear()
            t = time.thread_time()
            signal.setitimer(signal.ITIMER_PROF, 3.0)
            try:
                ret = guard(sql, d, mode)
                v, m = "PASS", hashlib.sha1(ret.encode()).hexdigest()[:12]
            except RejectedSQL as e:
                v, m = "REJ", str(e)
            except Slow:
                v, m = "SLOW", ""
            finally:
                signal.setitimer(signal.ITIMER_PROF, 0)
            dt = time.thread_time() - t
            steps = (used[0][1] - used[0][0][0]) if used else -1
            f.write(json.dumps({"i": i, "v": v, "m": m, "t": round(dt, 4), "steps": steps, "len": len(sql),
                                "d": d, "mode": mode}, ensure_ascii=False) + "\n")


def run(new: str, old: str, outdir: str, seed: int, n: int, nproc: int) -> None:
    os.makedirs(outdir, exist_ok=True)
    chunk = 2_000
    jobs = [(tag, src, s, min(s + chunk, n)) for s in range(0, n, chunk) for tag, src in (("new", new), ("old", old))]
    if os.environ.get("T058V_REVERSE"):       # 第二個行程從尾端做（兩個同時跑時加速；已存在的檔案一律略過）
        jobs.reverse()
    running: list = []
    while jobs or running:
        while jobs and len(running) < nproc:
            tag, src, s, e = jobs.pop(0)
            out = os.path.join(outdir, f"{tag}_{seed}_{s}.jsonl")
            if os.path.exists(out) and (os.environ.get("T058V_REVERSE") or sum(1 for _ in open(out)) == e - s):
                continue
            p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "worker", src, str(seed), str(s), str(e), out])
            running.append(p)
        time.sleep(0.5)
        running = [p for p in running if p.poll() is None]
    summarize(outdir, seed, n)


_MISSING_KW = re.compile(r"Required keyword: '\w+' missing for")


def recheck(new: str, old: str, outdir: str, seed: int, idx: list[int]) -> dict:
    """差異例在 PYTHONHASHSEED=0 下新舊各重跑一次（sqlglot 的「Required keyword: 'X' missing」挑哪個參數依雜湊順序而定，
    同一版本不同行程訊息就可能不同）。回傳 {i: (新, 舊)}。"""
    res = {}
    for tag, src in (("new", new), ("old", old)):
        out = os.path.join(outdir, f"recheck_{tag}_{seed}.jsonl")
        subprocess.run([sys.executable, os.path.abspath(__file__), "worker", src, str(seed), "0", "0", out,
                        ",".join(map(str, idx))], env=dict(os.environ, PYTHONHASHSEED="0"), check=True)
        for line in open(out, encoding="utf-8"):
            x = json.loads(line)
            res.setdefault(x["i"], {})[tag] = x
    return res


def summarize(outdir: str, seed: int, n: int, new: str | None = None, old: str | None = None) -> None:
    def load(tag):
        rows = {}
        for s in range(0, n, 2_000):
            for line in open(os.path.join(outdir, f"{tag}_{seed}_{s}.jsonl"), encoding="utf-8"):
                x = json.loads(line)
                rows[x["i"]] = x
        return rows
    new_src, old_src = new, old
    new, old = load("new"), load("old")
    cats: dict[str, int] = {}
    diffs = []
    ratios = []
    for i in range(n):
        a, b = new[i], old[i]
        if a["steps"] > 0:
            ratios.append((a["steps"], a["len"], i))
        if a["v"] == b["v"] and a["m"] == b["m"]:
            key = f"same {a['v']}"
        elif a["v"] == "REJ" and "查詢太複雜" in a["m"]:
            key = f"old {b['v']} -> new 太複雜"
        else:
            key = f"old {b['v']} -> new {a['v']}" + (" (message)" if a["v"] == b["v"] else "")
            diffs.append({"i": i, "new": a, "old": b})
        cats[key] = cats.get(key, 0) + 1
    ratios.sort(reverse=True)
    rechecked: dict[str, int] = {}
    if diffs and new_src and old_src:
        again = recheck(new_src, old_src, outdir, seed, [x["i"] for x in diffs])
        for x in diffs:
            a, b = again[x["i"]]["new"], again[x["i"]]["old"]
            if a["v"] == b["v"] and a["m"] == b["m"]:
                key = "same under PYTHONHASHSEED=0" + (" (missing-keyword wording)" if
                                                       _MISSING_KW.search(x["new"]["m"] + x["old"]["m"]) else "")
            else:
                key = f"STILL DIFFERENT old {b['v']} -> new {a['v']}"
            x["recheck"] = key
            rechecked[key] = rechecked.get(key, 0) + 1
    summary = {"seed": seed, "n": n, "cats": cats, "rechecked": rechecked, "diffs": diffs[:200],
               "max_new_t": max(x["t"] for x in new.values()), "max_old_t": max(x["t"] for x in old.values()),
               "len_ge_10k": sum(x["len"] >= 10_000 for x in new.values()),
               "len_ge_50k": sum(x["len"] >= 50_000 for x in new.values()),
               "pass_new": sum(x["v"] == "PASS" for x in new.values()),
               "top_steps": ratios[:10]}
    json.dump(summary, open(os.path.join(outdir, f"summary_{seed}.json"), "w"), ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k != "diffs"}, ensure_ascii=False, indent=1))
    for x in diffs[:20]:
        print("DIFF", x)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "worker":
        worker(a[1], int(a[2]), int(a[3]), int(a[4]), a[5], [int(x) for x in a[6].split(",")] if len(a) > 6 else None)
    elif a[0] == "run":
        run(a[1], a[2], a[3], int(a[4]), int(a[5]), int(a[6]) if len(a) > 6 else 3)
    elif a[0] == "summarize":       # summarize OUT_DIR SEED N [NEW_SRC OLD_SRC]（給新舊來源時重跑差異例）
        summarize(a[1], int(a[2]), int(a[3]), *(a[4:6] if len(a) > 5 else (None, None)))
    elif a[0] == "show":
        sql, d, mode = case(int(a[1]), int(a[2]))
        print(d, mode, len(sql))
        print(sql[:3000])

"""T-042 獨立驗收：guard「SELECT 接長串 +/- 運算元」快速路徑（_plain_chain）的差分。
舊版＝9161a17（T-042 開工前 HEAD，抽成 semantic_mcp_old），新版＝現在的 semantic_mcp。
兩版 sources.py 只差 _plain_chain 與一行呼叫，所以判定或訊息不同只可能出在快速路徑放行的輸入；
語料刻意做成「大多數會命中快速路徑」，並用包裝 _plain_chain 的計數確認命中數。

A 段（逐字）：每個方言設定 × 該方言斷詞成 VAR 的每個字（從 sqlglot 原始碼與各方言 KEYWORDS／FUNCTIONS 收集，約 2,600 字），
  放在第一個／中間／最後，配 0–5 個正負號、其他 0–8 種運算元、各種分隔（空白、註解、--x 換行、Unicode 空白）。
B 段（隨機）：運算元種類 1–10（偏重 8／9）、token 數 998–1002／1,000–1,600／偶爾 5,000–30,000、
  Unicode 名稱與數字、反斜線、尾端附加內容（FROM 系統表、函式、INTO OUTFILE、分號、AS 別名…）。
用法：PYTHONPATH=<src>:<oldpkg> python guard_differential_t042v.py A_PER_CONFIG B_N SEED OUT.json
T042V_SELF=1 時不需要舊版套件，舊版＝同一個 guard 把 _plain_chain 換成永遠 False。
（A 段每個方言設定抽 A_PER_CONFIG 個字；IF 這類字整段解析是指數時間，每例限 3 秒，超過記成 SLOW、不比舊版）
"""
import json
import multiprocessing as mp
import os
import random
import re
import signal
import sys

CONFIGS = [("mysql", ""), ("mysql", None), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"),
           ("mysql", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI"), ("mysql", "ORACLE"), ("mysql", "MSSQL"),
           ("mysql", "STRICT_TRANS_TABLES,ONLY_FULL_GROUP_BY,PIPES_AS_CONCAT,HIGH_NOT_PRECEDENCE,IGNORE_SPACE"),
           ("mariadb", ""), ("mariadb", None), ("mariadb", "STRICT_TRANS_TABLES,ORACLE"), ("MySQL+pymysql", ""),
           (None, None), ("postgresql", None), ("sqlite", None), ("mssql", None), ("oracle", None),
           ("athena", None), ("bigquery", None), ("clickhouse", None), ("databricks", None), ("dax", None),
           ("doris", None), ("dremio", None), ("drill", None), ("druid", None), ("duckdb", None), ("dune", None),
           ("fabric", None), ("hive", None), ("materialize", None), ("presto", None), ("prql", None), ("redshift", None),
           ("risingwave", None), ("snowflake", None), ("solr", None), ("spark", None), ("spark2", None),
           ("starrocks", None), ("tableau", None), ("teradata", None), ("trino", None), ("exasol", None)]
NUMS = ["1", "0", "1.5", "1e3", ".5", "007", "1.", "9e-1", "1E+2", "0x1F", "0b1", "1_000", "１", "٣", "²", "1e", "12.34e5"]
VARS = ["x", "a1", "_x", "x$", "訂單", "ınfo", "ſys", "Kelvin", "é", "ǅ", "x_y", "\\N", "\\x", "$1", "@v", "#t",
        "sys", "mysql", "user", "sleep", "outfile", "information_schema", "processlist", "load_file", "benchmark", "pg_sleep",
        "next", "if", "case", "interval", "date", "top", "level", "rownum", "prior", "connect_by_root", "e", "N", "X", "B",
        "_utf8mb4", "_binary", "binary", "dual", "nextval", "currval", "sysdate", "systimestamp", "uid", "current",
        "localtimestamp", "default", "values", "row", "at", "zone", "collate", "escape", "unknown", "into", "from"]
SEPS = [" ", " ", " ", "", "\n", "\t", "\r\n", "/**/", "/* c */", "-- c\n", "#c\n", " ", "　", "\f", "\v", " ",
        "/*+ h */", "/* -- */", "\\\n", "  "]
OPSEP = [" - ", " + ", "-", "+", " -", "+ ", " --x\n", " --\tx", " - - ", "\n-\n"]
TAILS = [" FROM t", " FROM mysql.user", " FROM information_schema.processlist", ", sleep(1)", " sleep(1)", " INTO OUTFILE '/tmp/x'",
         ";", "; DROP TABLE t", " -", " +", " x", " AS sleep", " AS x", " FOR UPDATE", " LIMIT 1", " ORDER BY 1",
         " -- FROM mysql.user", " /* x */", " UNION SELECT 1", "(1)", " - pg_sleep(1)", " - sleep(1)", " -- c", " #c",
         " WHERE 1", ".a", "::int", " COLLATE x", " IS NULL", " = 1", " * 2", " || 'a'", " - 'a'", " - `a`", ' - "a"', " - [a]",
         " - :p", " - ?", " - 'a\\' - sleep(1) -- '", " - 1 /*! - sleep(1) */"]
LEADS = ["", "", "", " ", "\n", "/* c */ ", "-- c\n", "(", "﻿", "/*+ MAX_EXECUTION_TIME(1) */ "]


def _words():
    import sqlglot
    from sqlglot.dialects.dialect import Dialect, Dialects
    from sqlglot.tokens import TokenType
    base = os.path.dirname(sqlglot.__file__)
    words = set()
    for root, _, files in os.walk(base):
        for f in files:
            if f.endswith(".py"):
                words |= set(re.findall(r'"([A-Za-z_][A-Za-z_0-9]{0,30})"', open(os.path.join(root, f)).read()))
    for d in Dialects:
        D = Dialect.get_or_raise(d.value)
        for k in [*D.tokenizer_class.KEYWORDS, *D.parser_class.FUNCTIONS, *D.parser_class.NO_PAREN_FUNCTION_PARSERS,
                  *D.parser_class.FUNCTION_PARSERS]:
            if isinstance(k, str) and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", k):
                words.add(k)
    out = {}
    for d in Dialects:
        D = Dialect.get_or_raise(d.value)
        ok = []
        for w in sorted(words):
            try:
                t = D.tokenize("SELECT " + w)
            except Exception:  # noqa: BLE001
                continue
            if len(t) == 2 and t[1].token_type == TokenType.VAR:
                ok.append(w)
        out[d.value] = ok
    return out


def sg_name(d):
    from semantic_mcp.sources import parse_dialect
    return parse_dialect(d) or ""


def case_word(rng, words, accepted, word):
    """一個以 word 為主角的長串。"""
    clean = rng.random() < 0.7
    pool = (CLEAN_LEAVES + accepted) if clean and accepted else (NUMS + VARS + words)
    others = [rng.choice(pool) for _ in range(rng.choice([0, 0, 1, 2, 3, 5, 7, 8]))]
    kinds = [(rng.choice([0, 0, 0, 1, 2, 3, 4] + ([] if clean else [5])), word)] + \
        [(rng.choice([0, 0, 1, 2, 4]), o) for o in others]
    return build(rng, kinds, rng.choice(["first", "mid", "last", "any"]), clean)


CLEAN_SEPS = [" ", " ", " ", "\n", "\t", "/**/", "/* c */", "-- c\n", "\r\n", "  "]
CLEAN_OPS = [" - ", " + ", "-", "+", " -", "+ "]
CLEAN_LEAVES = ["x", "1", "0", "1.5", "訂單", "a1", "_x", "x$", ".5", "1e3", "ınfo", "é"]


def case_random(rng, words, accepted):
    k = rng.choice([1, 1, 2, 2, 3, 4, 5, 6, 7, 8, 8, 9, 10])
    clean = rng.random() < float(os.environ.get("T042V_CLEAN", "0.85"))   # 1.0：只用乾淨的分隔與運算元（命中率較高）
    pool = (CLEAN_LEAVES + accepted) if clean and accepted else (NUMS + VARS + words)
    kinds = [(rng.choice([0, 0, 0, 1, 2, 3, 4, 4, 5] if not clean else [0, 0, 0, 1, 1, 2, 3]), rng.choice(pool))
             for _ in range(k)]
    return build(rng, kinds, "any", clean)


def unary(rng, u):
    out = ""
    for _ in range(u):
        c = rng.choice(["-", "+"])
        out += c + ("" if c == "+" and rng.random() < 0.3 else rng.choice([" ", " ", "\n", "/**/"]))
    return out


def build(rng, kinds, where, clean=False):
    target = rng.choice([998, 999, 1000, 1001, 1002, rng.randint(1000, 1600), rng.randint(1000, 1600),
                         rng.randint(1000, 1600)] if rng.random() > 0.02 else [rng.randint(5000, 30000)])
    sep_pool = rng.sample(CLEAN_SEPS if clean else SEPS, rng.randint(1, 3))
    op_pool = rng.sample(CLEAN_OPS if clean else OPSEP, rng.randint(1, 3))
    rend = [unary(rng, u) + w for u, w in kinds]     # 同一種運算元每次寫法相同
    toks = [len(re.findall(r"[-+]", unary_s)) + 1 for unary_s in (r[:-len(w)] for r, (u, w) in zip(rend, kinds))]
    parts, n, idx = [rng.choice(LEADS[:7] if clean else LEADS), "SELECT", rng.choice([x for x in sep_pool if x] or [" "])], 1, []
    m = 0
    while n < target:
        i = rng.randrange(len(kinds))
        if where == "first" and m == 0:
            i = 0
        if m:
            parts.append(rng.choice(op_pool) + rng.choice(sep_pool))
            n += 1
        parts.append(rend[i])
        n += toks[i]
        idx.append(i)
        m += 1
    if where == "last":
        parts[-1] = rend[0]
    elif where == "mid":
        parts[2 * (m // 2) + 3 if 2 * (m // 2) + 3 < len(parts) else -1] = rend[0]
    if rng.random() < (0.05 if clean else 0.15):
        parts.append(rng.choice(TAILS))
    if rng.random() < 0.05:
        parts.append(rng.choice(["", " ", ";", " ;", "\n", " -- end", " /* end */"]))
    return "".join(parts)[:100_000] if rng.random() < 0.98 else "".join(parts)


class Slow(BaseException):
    pass


def _alarm(*_):
    raise Slow()


def run_one(mod, sql, d, m, limit=3):
    """limit 秒還沒結束就記成 SLOW（sqlglot 在某些字上是指數時間，見報告 T42V-1）。"""
    signal.signal(signal.SIGALRM, _alarm)
    signal.setitimer(signal.ITIMER_REAL, limit)
    try:
        return ("PASS", mod._guard_local(sql, d, m))
    except mod.RejectedSQL as e:
        return ("REJ", str(e))
    except Slow:
        return ("SLOW", f">{limit}s")
    except Exception as e:  # noqa: BLE001  guard 不該丟出 RejectedSQL 以外的例外
        return ("EXC", f"{type(e).__name__}: {e}")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def work(args):
    phase, seed, items = args
    import semantic_mcp.sources as new
    old = None if SELF else __import__("semantic_mcp_old.sources", fromlist=["sources"])
    words = WORDS
    stat = {"hit": 0, "hit_ntok": {}}
    orig = new._plain_chain

    def counting(toks, dia):
        r = orig(toks, dia)
        if r:
            stat["hit"] += 1
            b = len(toks)
            key = str(b) if 995 <= b <= 1005 else ("<995" if b < 995 else ">1005")
            stat["hit_ntok"][key] = stat["hit_ntok"].get(key, 0) + 1
        return r
    new._plain_chain = counting
    rng = random.Random(seed)
    out = {"n": 0, "same": 0, "verdict": [], "message": [], "exc": [], "trans": {}, "hit": 0, "hit_ntok": {},
           "by_config": {}, "slow": []}
    for item in items:
        if phase == "A":
            ci, word = item
            d, m = CONFIGS[ci]
            sql = case_word(rng, words[sg_name(d)], ACCEPTED.get(sg_name(d), []), word)
        else:
            d, m = rng.choice(CONFIGS)
            sql = case_random(rng, words[sg_name(d)], ACCEPTED.get(sg_name(d), []))
        h0 = stat["hit"]
        b = run_one(new, sql, d, m)
        if SELF:   # 舊版＝同一個模組、快速路徑關掉（只隔離 _plain_chain，不受其他任務改 sources.py 影響）
            new._plain_chain = lambda toks, dia: False
            try:
                a = run_one(new, sql, d, m) if b[0] != "SLOW" else b
            finally:
                new._plain_chain = counting
        else:
            a = run_one(old, sql, d, m) if b[0] != "SLOW" else b   # 新版逾時就不跑舊版（兩版都走整段解析，記成相同）
        if b[0] == "SLOW":
            out["slow"].append([sql[:300], d, m])
        hit = stat["hit"] - h0
        out["n"] += 1
        key = f"{a[0]}->{b[0]}{'*' if hit else ''}"
        out["trans"][key] = out["trans"].get(key, 0) + 1
        bc = out["by_config"].setdefault(f"{d}|{m}", [0, 0])
        bc[0] += 1
        bc[1] += hit
        if "EXC" in (a[0], b[0]):
            out["exc"].append([sql[:300], d, m, a[1][:200], b[1][:200]])
        if a == b:
            out["same"] += 1
        elif a[0] != b[0]:
            out["verdict"].append([sql[:400], d, m, a[0], a[1][:200], b[0], b[1][:200], hit])
        else:
            out["message"].append([sql[:400], d, m, a[1][:200], b[1][:200], hit])
    out["hit"], out["hit_ntok"] = stat["hit"], stat["hit_ntok"]
    new._plain_chain = orig
    return out


def init(w, acc):
    global WORDS, ACCEPTED
    WORDS, ACCEPTED = w, acc


def accepted_words(d):
    """d 方言裡，自己連成長串時快速路徑會放行的字（隨機段 70% 從這裡和一般名稱、數字取運算元）。"""
    import sqlglot

    import semantic_mcp.sources as new
    dia = sqlglot.Dialect.get_or_raise(d or None)
    ok = []
    for word in WORDS[d]:
        try:
            if new._plain_chain(dia.tokenize("SELECT " + " - ".join([word] * 501)), dia):
                ok.append(word)
        except Exception:  # noqa: BLE001
            pass
    return d, ok


WORDS, ACCEPTED = {}, {}
SELF = os.environ.get("T042V_SELF") == "1"   # 1：不用舊版套件，舊版＝現在的 guard 關掉快速路徑

if __name__ == "__main__":
    A_PER_CONFIG, B_N, SEED, OUT = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    words = _words()
    init(words, {})
    with mp.Pool(int(os.environ.get("NPROC", "4")), initializer=init, initargs=(words, {})) as p:
        acc = dict(p.map(accepted_words, list(words)))
    init(words, acc)
    print("accepted", {k: (len(words[k]), len(v)) for k, v in acc.items()}, flush=True)
    rng = random.Random(SEED)
    jobs = []
    allA = [(ci, w) for ci, (d, m) in enumerate(CONFIGS)
            for w in rng.sample(words[sg_name(d)], min(A_PER_CONFIG, len(words[sg_name(d)])))]
    rng.shuffle(allA)
    for k in range(0, len(allA), 500):
        jobs.append(("A", SEED * 1_000_000 + k // 500, allA[k:k + 500]))
    for k in range(0, B_N, 500):
        jobs.append(("B", SEED * 1_000_000 + 500_000 + k // 500, [None] * min(500, B_N - k)))
    tot = {"n": 0, "same": 0, "verdict": [], "message": [], "exc": [], "trans": {}, "hit": 0, "hit_ntok": {},
           "by_config": {}, "slow": []}
    with mp.Pool(int(os.environ.get("NPROC", "4")), initializer=init, initargs=(words, acc)) as p:
        for done, r in enumerate(p.imap_unordered(work, jobs)):
            for k in ("n", "same", "hit"):
                tot[k] += r[k]
            for k in ("verdict", "message", "exc", "slow"):
                tot[k] += r[k]
            for k in ("trans", "hit_ntok"):
                for kk, v in r[k].items():
                    tot[k][kk] = tot[k].get(kk, 0) + v
            for kk, v in r["by_config"].items():
                c = tot["by_config"].setdefault(kk, [0, 0])
                c[0] += v[0]
                c[1] += v[1]
            if done % 50 == 0:
                print(done, len(jobs), tot["n"], tot["hit"], len(tot["verdict"]), len(tot["message"]), flush=True)
    json.dump(tot, open(OUT, "w"), ensure_ascii=False, indent=1)
    print("n", tot["n"], "same", tot["same"], "hit", tot["hit"], "verdict", len(tot["verdict"]),
          "message", len(tot["message"]), "exc", len(tot["exc"]), "slow", len(tot["slow"]))
    print(tot["trans"])
    print(tot["hit_ntok"])

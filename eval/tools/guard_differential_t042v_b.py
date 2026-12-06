"""T-042 獨立驗收 B：快速路徑（_plain_chain）開／關差分 fuzzer。
產生大量「接近快速路徑形狀」的長串（SELECT 運算元 ± 運算元 …，≥1,000 token），加上各種變異：
特殊字當運算元、各種數字寫法、正負號 0～5 個、運算元寫法 1～10 種、各種空白／註解分隔、
第 1／999／1000／1001／最後一個位置換成別的運算子或別的運算元、結尾接第二段語句／INTO OUTFILE／列鎖／系統表等。
每例先照現狀跑 guard（記下 _plain_chain 有沒有回 True）；有走快速路徑的例子再把 _plain_chain 換成回 False
（強制整段解析）重跑，比較判定與訊息全文。沒走快速路徑的例子兩邊程式路徑相同，另抽 1% 也重跑當對照。
用法：PYTHONPATH=<repo>/src python eval/tools/guard_differential_t042v_b.py N SEED [OUT.json] [WORKERS]
"""
import collections
import json
import multiprocessing as mp
import random
import sys

WORDS = [
    # 一般名稱
    "x", "a", "b1", "t_1", "e", "N", "_utf8mb4", "_binary", "訂單", "ınfo", "ſys", "Kelvin", "Ab$c", "a#b",
    # 函式名（不帶括號）
    "sleep", "SLEEP", "benchmark", "load_file", "get_lock", "user", "current_user", "session_user", "system_user",
    "current_role", "current_schema", "current_catalog", "version", "database", "schema", "pg_sleep", "connection_id",
    "last_insert_id", "found_rows", "row_count", "uuid", "rand", "now", "curdate", "pi", "sysdate", "systimestamp",
    "current_timestamp", "current_date", "current_time", "localtime", "localtimestamp", "utc_timestamp", "utc_date",
    # 關鍵字／運算子字
    "if", "case", "when", "then", "else", "end", "interval", "binary", "collate", "not", "div", "mod", "xor", "and",
    "or", "is", "null", "true", "false", "unknown", "default", "values", "row", "array", "map", "struct", "exists",
    "any", "some", "all", "distinct", "distinctrow", "top", "straight_join", "high_priority", "sql_no_cache",
    "sql_calc_found_rows", "sql_small_result", "next", "prior", "level", "rownum", "rowid", "date", "time", "timestamp",
    "at", "zone", "escape", "over", "filter", "within", "partition", "rows", "range", "between", "like", "rlike",
    "regexp", "sounds", "member", "of", "union", "from", "where", "into", "outfile", "dumpfile", "for", "lock",
    "share", "update", "delete", "insert", "set", "call", "do", "show", "use", "limit", "offset", "fetch", "natural",
    "using", "qualify", "window", "pivot", "sample", "connect", "start", "with", "returning", "global", "local",
    "session", "character", "charset", "cast", "convert", "match", "against", "key", "index", "primary", "unique",
    "nulls", "first", "last", "asc", "desc", "order", "group", "having", "as", "on", "in", "to", "by", "trim",
    "leading", "trailing", "both", "position", "extract", "substring", "overlay", "placing", "similar", "glob",
    "isnull", "notnull", "collation", "dual", "lateral", "unnest", "nextval", "currval", "sequence", "uescape",
]
NUMS = ["1", "0", "2", "1.5", "1e5", "1E-2", "1e+3", ".5", "1.", "1.e5", "007", "0x1F", "0X1f", "0b101", "1_000",
        "9e", "12.34e5", "1e309", "99999999999999999999999999", "0.0", "00", "1d", "1f", "1L"]
ODD_UNITS = ["`a`", '"a"', "[a]", "'s'", "@v", "@@v", "@@global.v", ":p", "$1", "?", "X'1F'", "b'01'", "N'x'",
             "x'1F'", "0x", "{fn x}", "a.b", "a(1)", "sleep(1)", "(1)", "1 x", "\\N", "$$x$$", "e'x'", "U&'x'"]
SAFE = ["x", "a", "b1", "t_1", "e", "N", "訂單", "ınfo", "sleep", "user", "version", "pg_sleep", "load_file",
        "benchmark", "1", "1.5", "1e5", ".5", "007", "0", "uuid", "rand", "pi", "level", "next", "top", "at", "zone"]
PLAIN = ["x", "a", "b1", "t_1", "c", "N", "訂單", "ınfo", "1", "1.5", "1e5", ".5", "007", "0", "2", "uuid", "rand"]
UNARY = ["", "", "", "-", "+", "- ", "--", "-+", "+-", "- -", "- - -", "-+-+", "- - - -", "- - - - -", "+++++"]
SEPS = [" ", " ", " ", "", "\t", "\n", "\r\n", "\x0b", "\x0c", "\xa0", "　", " ", "\x85", "\x1f",
        "/**/", "/* c */", " -- c\n", " #c\n", "/*! */", "/*M! */", "/*+ x */", " -- 　\n", "\\"]
OPS = ["-", "+", "-", "+", "-", "--x\n", "- ", "+ "]
ALT_OPS = ["||", "*", "/", "%", "^", "&", "|", "<<", ">>", "->", "->>", ":=", "=", "<", "<=>", "!=", " DIV ", " MOD ",
           " AND ", " OR ", " XOR ", "::", ".", ",", " ", "~", "!", "-+", "+-", " IS ", " IN ", " COLLATE ", "@",
           "#", "--", "-- ", "/*", "*/", ";", "(", ")", "?", "$", "\x00"]
TAILS = ["", "", "", "", ";", "; SELECT 1", "; DROP TABLE t", "; SELECT sleep(1)", " INTO OUTFILE '/tmp/x'",
         " INTO DUMPFILE '/tmp/x'", " INTO @v", " FOR UPDATE", " FOR SHARE", " LOCK IN SHARE MODE", " UNION SELECT 1",
         " UNION SELECT 1 FROM mysql.user", " FROM mysql.user", " FROM t", " FROM dual", " FROM pg_shadow", " AS x",
         " x", "-", "+", " sleep(1)", "(1)", ")", " -- c", " #c", "/* c */", " WHERE 1", " LIMIT 1", " ORDER BY 1",
         " PROCEDURE ANALYSE()", "\n-- */", " */"]
HEADS = ["SELECT ", "SELECT ", "SELECT ", "select ", "SeLeCt\t", "SELECT/**/", "SELECT\n", "SELECT DISTINCT ",
         "SELECT ALL ", "SELECT STRAIGHT_JOIN ", "SELECT /*+ x */ ", "SELECT SQL_NO_CACHE ", "SELECT TOP 1 ",
         "(SELECT ", "WITH c AS (SELECT 1) SELECT ", " SELECT ", "SELECT -- c\n", "SELECT #c\n", "VALUES ", "TABLE t; SELECT "]
MODES = [("mysql", ""), ("mysql", None), ("mysql", "ANSI_QUOTES"), ("mysql", "PIPES_AS_CONCAT"),
         ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "HIGH_NOT_PRECEDENCE"), ("mysql", "IGNORE_SPACE"),
         ("mysql", "ANSI"), ("mysql", "ORACLE"), ("mysql", "TRADITIONAL"), ("mysql", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES"),
         ("mariadb", ""), ("mariadb", None), (None, None), ("postgresql", None), ("mssql", None), ("sqlite", None)]
OTHER_DIALECTS = ["bigquery", "snowflake", "duckdb", "clickhouse", "oracle", "trino", "presto", "spark", "databricks",
                  "hive", "redshift", "teradata", "starrocks", "doris", "drill", "athena", "materialize", "risingwave",
                  "exasol", "fabric", "dremio", "druid", "singlestore", "tableau", "prql", "spark2", "dune", "solr"]


def _unit(rng, pool):
    return rng.choice(UNARY) + rng.choice(pool)


def make_near(rng: random.Random):
    """幾乎一定會走快速路徑的長串，只在一個關鍵位置放一個特殊字或運算子（或在全部運算元放同一個特殊字）。"""
    k = rng.choice([1, 2, 4, 7, 8, 8])
    pool = SAFE if rng.random() < 0.4 else PLAIN   # SAFE 含 sleep 等字：讀法已知時延到語法樹核對，不走快速路徑
    units = [rng.choice(UNARY[:9]) + rng.choice(pool) for _ in range(k)]
    n = rng.choice([500, 501, 502, 600, 1_000, 3_000, 20_000])
    seq = [rng.choice(units) for _ in range(n)]
    sep = rng.choice([" ", " ", "", "\n", "\t"])
    opseq = [rng.choice(["-", "+"]) for _ in range(n - 1)]
    cat = "near"
    r = rng.random()
    pos = max(0, min(n - 1, rng.choice([0, 1, 499, 500, 501, 998, 999, 1000, 1001, n - 2, n - 1, rng.randrange(n)])))
    if r < 0.45:
        seq[pos] = rng.choice(UNARY) + rng.choice(WORDS + NUMS + ODD_UNITS)
        cat = "near_unit"
    elif r < 0.6 and n > 1:
        opseq[min(pos, n - 2)] = rng.choice(ALT_OPS)
        cat = "near_op"
    elif r < 0.75:
        w = rng.choice(WORDS + NUMS)
        seq = [rng.choice(UNARY[:9]) + w if rng.random() < 0.5 else x for x in seq]
        cat = "near_word"
    elif r < 0.85:
        seq[pos] = seq[pos] + rng.choice(SEPS)
        cat = "near_sep"
    parts = ["SELECT "]
    for i, u in enumerate(seq):
        parts.append(u)
        if i < n - 1:
            parts += [sep, opseq[i], sep]
    if rng.random() < 0.2:
        parts.append(rng.choice(TAILS))
        cat += "+tail"
    sql = "".join(parts)[:100_000]
    if rng.random() < 0.85:
        d, m = rng.choice(MODES)
    else:
        d, m = rng.choice(OTHER_DIALECTS), None
    return sql, d, m, cat


def make_case(rng: random.Random):
    """回傳 (sql, dialect, sql_mode, 類別)。"""
    if rng.random() < 0.5:
        return make_near(rng)
    k = rng.choice([1, 1, 2, 3, 4, 6, 7, 8, 8, 9, 10])
    src = rng.random()
    if src < 0.35:
        base = WORDS
    elif src < 0.55:
        base = NUMS
    elif src < 0.8:
        base = SAFE
    else:
        base = WORDS + NUMS
    pool = rng.sample(base, min(k, len(base)))
    units = [_unit(rng, pool) for _ in range(k)]
    ops = rng.sample(OPS, rng.randint(1, 3))
    seps = [" "] if rng.random() < 0.7 else rng.sample(SEPS, rng.randint(1, 3))
    n = rng.choice([500, 520, 700, 1_000, 1_200, 2_000, 6_000, 30_000])   # 運算元個數（token ≥ 1,000）
    seq = [rng.choice(units) for _ in range(n)]
    opseq = [rng.choice(ops) for _ in range(n - 1)]
    cat = "plain"
    r = rng.random()
    # 在關鍵位置換掉一個運算子或運算元
    if r < 0.4:
        pos = rng.choice([0, 1, 2, 498, 499, 500, 998, 999, 1000, 1001, n - 2, n - 1, rng.randrange(n)])
        pos = max(0, min(pos, n - 1))
        if rng.random() < 0.5 and n > 1:
            opseq[min(pos, n - 2)] = rng.choice(ALT_OPS)
            cat = "alt_op"
        else:
            seq[pos] = rng.choice(UNARY) + rng.choice(ODD_UNITS + WORDS + NUMS)
            cat = "odd_unit"
    parts = [rng.choice(HEADS) if rng.random() < 0.2 else "SELECT "]
    for i, u in enumerate(seq):
        parts.append(u)
        if i < n - 1:
            s1, s2 = rng.choice(seps), rng.choice(seps)
            parts += [s1, opseq[i], s2]
    tail = rng.choice(TAILS) if rng.random() < 0.35 else ""
    if tail:
        cat += "+tail"
    parts.append(tail)
    sql = "".join(parts)
    if len(sql) > 100_000:
        sql = sql[:100_000]
    if rng.random() < 0.85:
        d, m = rng.choice(MODES)
    else:
        d, m = rng.choice(OTHER_DIALECTS), None
    return sql, d, m, cat


def _init():
    global sources, RejectedSQL, HITS, ORIG
    from semantic_mcp import sources
    from semantic_mcp.sources import RejectedSQL
    ORIG = sources._plain_chain
    HITS = []

    def spy(toks, dia):
        r = ORIG(toks, dia)
        HITS.append(r)
        return r
    sources._plain_chain = spy


def _res(sql, d, m):
    try:
        return "PASS", sources._guard_local(sql, d, m)
    except RejectedSQL as e:
        return "REJ", str(e)


def run_one(args):
    seed, i = args
    rng = random.Random(seed * 1_000_003 + i)
    sql, d, m, cat = make_case(rng)
    HITS.clear()
    fast = _res(sql, d, m)
    hit = any(HITS)
    reran = hit or rng.random() < 0.01
    slow = None
    if reran:
        keep = sources._plain_chain
        sources._plain_chain = lambda toks, dia: False
        try:
            slow = _res(sql, d, m)
        finally:
            sources._plain_chain = keep
    diff = reran and slow != fast
    return {"i": i, "dialect": d, "mode": m, "cat": cat, "hit": hit, "reran": reran, "fast": fast[0],
            "slow": slow[0] if slow else None, "diff": diff,
            "sql": sql[:400] if diff else None, "len": len(sql),
            "fast_msg": fast[1][:300] if diff else None, "slow_msg": slow[1][:300] if diff and slow else None}


def main():
    n, seed = int(sys.argv[1]), int(sys.argv[2])
    out = sys.argv[3] if len(sys.argv) > 3 else None
    workers = int(sys.argv[4]) if len(sys.argv) > 4 else mp.cpu_count()
    with mp.Pool(workers, initializer=_init) as pool:
        rows = list(pool.imap_unordered(run_one, ((seed, i) for i in range(n)), chunksize=50))
    c = collections.Counter()
    for r in rows:
        c["cases"] += 1
        c["hit"] += r["hit"]
        c["reran"] += r["reran"]
        c["diff"] += r["diff"]
        c[f"fast_{r['fast']}"] += 1
        if r["hit"]:
            c[f"hit_{r['fast']}"] += 1
            c[f"hit_cat_{r['cat']}"] += 1
    diffs = [r for r in rows if r["diff"]]
    summary = {"seed": seed, "counts": dict(sorted(c.items())), "diffs": diffs[:200]}
    print(json.dumps(summary["counts"], ensure_ascii=False, indent=1))
    for r in diffs[:20]:
        print(json.dumps(r, ensure_ascii=False)[:900])
    if out:
        with open(out, "w") as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()

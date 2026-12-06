"""T-038 驗收者的獨立差分：舊版（8975393^ 抽成 semantic_mcp_old）vs 現在的 guard，判定＋訊息全文＋回傳值都比。
產生器：片段湊字＋逐字元突變（引號、反斜線、NUL、Unicode、註解、提示、:param）＋偶發 10 萬字元長輸入；23 種方言／sql_mode。
用法：PYTHONPATH=<src>:<oldpkg> python guard_differential_t038v.py N SEED OUT.json
"""
import json
import multiprocessing as mp
import random
import sys

FRAG = ["SELECT", "select", " ", "  ", "\n", "\t", "\r", "\x0b", "\x0c", "a", "b", "t", "FROM", "WHERE", "AND", "OR",
        "=", "1", "1.", ".5", "1e5", "0x1f", "x'0A'", "b'1'", "N'x'", "_utf8mb4'x'", "'", "''", '"', '""', "`", "``",
        "\\", "\\\\", "\\'", '\\"', "--", "-- ", "--x", "-", "#", "/*", "*/", "/*!", "/*!50000", "/*M!", "/*+", "*/",
        ":p", ":p1", ":_x", "::int", ":=", "?", "%s", "$1", "@v", "@@version", "(", ")", ",", ";", ".", "*",
        "sleep(1)", "SLEEP", "benchmark", "load_file", "get_lock", "pg_sleep(1)", "pg_read_file", "dblink",
        "mysql.user", "mysql", "sys", "performance_schema", "information_schema", "processlist", "innodb_trx",
        "outfile", "INTO", "OUTFILE", "DUMPFILE", "FOR UPDATE", "FOR SHARE", "LOCK IN SHARE MODE", "WITH (NOLOCK)",
        "WITH (UPDLOCK)", "UNION", "JOIN", "ON", "AS", "LIMIT 1", "ORDER BY 1", "GROUP BY", "HAVING", "CASE WHEN",
        "END", "INSERT", "UPDATE", "DELETE", "DROP", "CREATE", "CALL", "EXEC", "SET", "PREPARE", "COPY", "DO",
        "\x00", " ", "　", " ", "﻿", "ı", "İ", "ſ", "K", "訂單", "金額", "é", "é",
        "\U0001F600", "\udcff"[:0], "MAX_EXECUTION_TIME(1)", "concat('select 1')", "'select * from t'", "E'\\x'",
        "$$x$$", "$tag$y$tag$", "[a]", "[a]]b]", "{fn now()}", "N", "e1FROM", "1.FROM", "1e1x", "COUNT(*)"]

TEMPL = ["SELECT {e} FROM {t} {w}", "SELECT {e}", "WITH c AS (SELECT {e} FROM {t}) SELECT * FROM c {w}",
         "SELECT {e} FROM {t} {w} {tail}", "{e}", "SELECT * FROM ({q}) s {w}", "SELECT {e} FROM {t} UNION ALL {q}"]
EXPR = ["a", "t.a", "1", "'x'", "'a\\'b'", "'it''s'", '"q"', "`c`", ":p", "sleep(1)", "mysql.f()", "s.outfile",
        "sys.name", "COUNT(*)", "SUM(x)/1.0", "1.5", "1.e5", "- -1", "1 --x", "CAST(a AS INT)", "a::text",
        "'王小明'", "訂單編號", "ınfo", "CONCAT(a, 'b')", "CASE WHEN a THEN 1 END", "'\\\\'", "x'41'", "@a := 1"]
TAB = ["t", "t s", "mysql.user", "`mysql`.`user`", "sys.x", "information_schema.tables", "information_schema.processlist",
       "performance_schema.threads", "dual", "t WITH (NOLOCK)", "t x (UPDLOCK)", "pg_catalog.pg_stat_activity",
       "訂單", "information_schema.processlıst", "mysql.uſer", "(SELECT 1) z", "t JOIN u ON t.i = u.i", "sqlite_master"]
WH = ["", "WHERE a = :p", "WHERE a = '\\'' OR sleep(1) -- '", "WHERE b = \"\\\"\" OR 1 -- \"", "-- c\n",
      "# c\n", "/* x */", "/*! sleep(1) */", "WHERE a LIKE '%\\_%'", "WHERE a = :p AND b = :q", "WHERE x = 'for update'",
      "--　sleep(1)\n", "WHERE a IN (:p, :p2)", "WHERE a = ':p'", "WHERE \"a\" = 'b'"]
TAIL = ["", "FOR UPDATE", "INTO OUTFILE '/x'", "; SELECT 1", ";", "LIMIT 1", "LOCK IN SHARE MODE", "OPTION (MAXDOP 1)"]

MODES = [("mysql", ""), ("mysql", None), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"), ("mysql", "ANSI"),
         ("mysql", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES"), ("mysql", "TRADITIONAL"), ("mysql", "ORACLE"),
         ("mysql", " ansi_quotes , no_backslash_escapes "), ("mysql", "PIPES_AS_CONCAT"), ("MySQL", ""),
         ("mariadb", ""), ("mariadb", None), ("mariadb", "NO_BACKSLASH_ESCAPES"), (None, None), (None, ""),
         (None, "ANSI_QUOTES"), ("postgresql", None), ("postgres", None), ("mssql", None), ("sqlite", None),
         ("oracle", None), ("mysql+pymysql", None)]


def gen(rng):
    r = rng.random()
    if r < 0.35:      # random fragment soup
        s = "".join(rng.choice(FRAG) + rng.choice(["", " ", ""]) for _ in range(rng.randint(1, 25)))
    else:
        def q():
            return rng.choice(TEMPL[:4]).format(e=rng.choice(EXPR), t=rng.choice(TAB), w=rng.choice(WH),
                                               tail=rng.choice(TAIL))
        s = rng.choice(TEMPL).format(e=", ".join(rng.choice(EXPR) for _ in range(rng.randint(1, 3))),
                                     t=rng.choice(TAB), w=rng.choice(WH), tail=rng.choice(TAIL), q=q())
    # character-level mutations
    for _ in range(rng.choice([0, 0, 1, 2, 4])):
        k = rng.randint(0, len(s))
        op = rng.random()
        if op < 0.5:
            s = s[:k] + rng.choice(FRAG) + s[k:]
        elif op < 0.75:
            s = s[:k] + s[k + rng.randint(1, 3):]
        else:
            s = s[:k] + chr(rng.choice([0, 9, 10, 13, 34, 35, 39, 45, 47, 58, 92, 96, 127, 160, 0x2028, 0x3000,
                                       rng.randint(1, 0x10FFFF) if rng.random() < .3 else 0x131])) + s[k:]
    s = "".join(c for c in s if not 0xD800 <= ord(c) <= 0xDFFF)
    if rng.random() < 0.004:     # long inputs (rare: slow)
        unit = rng.choice(["--x\n", "-- c\n", "a,", "'x',", "/**/", ":p,", "\\'", "# z\n", "1.5,", "訂", "`a`,", "' "])
        s = "SELECT 1 " + unit * rng.randint(1000, 95_000 // len(unit)) + rng.choice(["", " FROM t", " sleep(1)"])
        s = s[:100_000 + rng.choice([0, 0, 1, 50])]
    return s


def run_one(mod, sql, d, m):
    try:
        return ["PASS", mod._guard_local(sql, d, m)]
    except mod.RejectedSQL as e:
        return ["REJ", str(e)]
    except BaseException as e:  # noqa
        return ["EXC", f"{type(e).__name__}: {e}"]


def work(args):
    seed, n = args
    import semantic_mcp.sources as new
    import semantic_mcp_old.sources as old
    rng = random.Random(seed)
    out = {"n": 0, "same": 0, "verdict": [], "message": [], "trans": {}}
    for _ in range(n):
        sql = gen(rng)
        d, m = rng.choice(MODES)
        a, b = run_one(old, sql, d, m), run_one(new, sql, d, m)
        out["n"] += 1
        key = f"{a[0]}->{b[0]}"
        out["trans"][key] = out["trans"].get(key, 0) + 1
        if a == b:
            out["same"] += 1
        elif a[0] != b[0]:
            out["verdict"].append([sql[:300], d, m, a, b])
        else:
            out["message"].append([sql[:300], d, m, a[1][:200], b[1][:200]])
    return out


if __name__ == "__main__":
    N, SEED, OUT = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    chunks = [(SEED * 100_000 + i, 1000) for i in range(N // 1000)]
    tot = {"n": 0, "same": 0, "verdict": [], "message": [], "trans": {}}
    with mp.Pool(4) as p:
        for r in p.imap_unordered(work, chunks):
            tot["n"] += r["n"]; tot["same"] += r["same"]
            tot["verdict"] += r["verdict"]; tot["message"] += r["message"]
            for k, v in r["trans"].items():
                tot["trans"][k] = tot["trans"].get(k, 0) + v
    json.dump(tot, open(OUT, "w"), ensure_ascii=False, indent=1)
    print(tot["n"], tot["same"], len(tot["verdict"]), len(tot["message"]), tot["trans"])

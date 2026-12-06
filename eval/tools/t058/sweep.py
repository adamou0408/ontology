"""T-058：指數解析案例掃描。每例一個子行程（逾時就 kill），新版／修前各跑一次。
用法：python sweep.py NEW_SRC OLD_SRC OUT.json OLD_TIMEOUT case1 [case2 ...]
case 名稱見 CASES。新版逾時 10 秒；修前逾時 OLD_TIMEOUT（記成 SLOW）。"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DIALECTS = ["postgresql", "mysql", "sqlite", "mssql", "oracle", "-", "athena", "bigquery", "clickhouse", "databricks",
            "doris", "dremio", "drill", "druid", "duckdb", "dune", "fabric", "hive", "materialize", "presto",
            "redshift", "risingwave", "snowflake", "solr", "spark", "spark2", "starrocks", "tableau", "teradata",
            "trino", "exasol", "mariadb"]


def CASES(name, n):
    return {
        "if": "SELECT " + " - ".join(["IF"] * n),
        "if_lower": "SELECT " + " - ".join(["if"] * n),
        "join_list": "SELECT " + ", ".join(["x JOIN y"] * n),
        "join_start": "SELECT " + "JOIN START " * n,
        "struct_open": "SELECT " + "STRUCT ( " * n,
        "binary_nest": "SELECT " + "BINARY(" * n + "1" + ")" * n,
    }[name]


def run(src, d, sql, timeout):
    with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, dir=os.environ.get("T058_TMP")) as f:
        f.write(sql)
    env = dict(os.environ, PYTHONPATH=src)
    try:
        p = subprocess.run([sys.executable, os.path.join(HERE, "one.py"), d, f.name], capture_output=True, text=True,
                           timeout=timeout, env=env)
        out = json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else {"v": "ERR", "m": p.stderr[-200:]}
    except subprocess.TimeoutExpired:
        out = {"v": "SLOW", "m": "", "t": timeout}
    finally:
        os.unlink(f.name)
    return out


def one_series(args):
    new, old, old_to, name, d, nmax = args
    rows = []
    for n in range(1, nmax + 1):
        sql = CASES(name, n)
        a = run(new, d, sql, 10)
        # 新版以「查詢太複雜」拒絕的不必跑修前（拒絕一律算過）；其他（放行、別的拒絕訊息）要和修前判定＋訊息相同
        b = {"v": "-", "m": "", "t": 0} if a["v"] == "REJ" and COMPLEX in a["m"] else run(old, d, sql, old_to)
        same = a["v"] == b["v"] and a.get("m") == b.get("m")
        ok = a["v"] != "SLOW" and a["t"] <= 1.0 and ((a["v"] == "REJ" and COMPLEX in a["m"]) or same)
        rows.append({"case": name, "d": d, "n": n, "new": a, "old": b, "same": same, "ok": ok})
    return rows


COMPLEX = "查詢太複雜"


def main():
    import multiprocessing as mp
    new, old, outp, old_to = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4])
    names = sys.argv[5:]
    nmax = int(os.environ.get("T058_NMAX", 60))
    dialects = os.environ.get("T058_DIALECTS", ",".join(DIALECTS)).split(",")
    rows = []
    jobs = [(new, old, old_to, name, d, nmax) for name in names for d in dialects]
    with mp.Pool(int(os.environ.get("NPROC", "4"))) as p:
        for rs in p.imap_unordered(one_series, jobs):
            rows += rs
            bad = [r for r in rs if not r["ok"]]
            for r in bad:
                print("BAD", r["case"], r["d"], r["n"], r["new"], r["old"], flush=True)
            print(rs[0]["case"], rs[0]["d"], "max_t=%.3f" % max(r["new"]["t"] for r in rs), "bad", len(bad), flush=True)
    json.dump(rows, open(outp, "w"), ensure_ascii=False)
    bad = [r for r in rows if not r["ok"]]
    print("total", len(rows), "bad", len(bad), "max_t", max(r["new"]["t"] for r in rows))


if __name__ == "__main__":
    main()

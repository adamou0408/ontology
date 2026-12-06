"""T-058 差分：修前（0e3c7e1 抽成 semantic_mcp_old）vs 現在的 guard，判定＋訊息全文都比，差異逐例記下並分類。
語料沿用兩支驗收工具的產生器：
  042：eval/tools/guard_differential_t042v.py 的 case_word／case_random（長串、各方言、4,455 個字當運算元）
  047：eval/tools/guard_differential_t047v.py 的 gen（系統 schema、讀法依 sql_mode 而不同的字串、中文查詢）
用法：PYTHONPATH=<src>:<oldpkg>:<eval/tools> python diff_t058.py 042|047 N SEED OUT.json
每例新舊各限 3 秒（SIGALRM，超過記 SLOW），並記 thread_time。
分類：
  same
  complex/old_slow    新版「查詢太複雜」拒絕、修前逾時（指數）
  complex/old_X(t)    新版「查詢太複雜」拒絕、修前 X 判定但花了 t 秒（指數，只是還沒到逾時）
  t42v2               athena、修前快速路徑放行、新版整段解析拒絕（T42V-2）
  other               其他（必須是 0）
"""
import json
import multiprocessing as mp
import os
import random
import signal
import sys
import time

COMPLEX = "查詢太複雜"


class Slow(Exception):
    pass


def _alarm(*_):
    raise Slow()


def run_one(mod, sql, d, m, limit=3):
    signal.signal(signal.SIGALRM, _alarm)
    signal.setitimer(signal.ITIMER_REAL, limit)
    t = time.thread_time()
    try:
        r = ("PASS", mod.guard(sql, d, m))
    except mod.RejectedSQL as e:
        r = ("REJ", str(e))
    except Slow:
        r = ("SLOW", f">{limit}s")
    except Exception as e:  # noqa: BLE001
        r = ("EXC", f"{type(e).__name__}: {e}")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    return r, time.thread_time() - t


def classify(sql, d, a, ta, b):
    if a == b:
        return "same"
    if d == "athena" and a[0] == "PASS" and b[0] == "REJ":
        return "t42v2" + ("/complex" if COMPLEX in b[1] else "")
    if b[0] == "REJ" and COMPLEX in b[1]:
        if a[0] == "SLOW" or a[1] == "無法解析，拒絕執行：Slow":   # 逾時的 SIGALRM 在 guard 裡被包成「無法解析」
            return "complex/old_slow"
        return f"complex/old_{a[0]}" + ("(>=0.3s)" if ta >= 0.3 else "(<0.3s)")
    if d == "athena" and a[0] == "PASS" and b[0] == "REJ":
        return "t42v2"
    return "other"


def work(args):
    kind, seed, items = args
    import logging
    logging.disable(logging.CRITICAL)
    import semantic_mcp.sources as new
    import semantic_mcp_old.sources as old
    rng = random.Random(seed)
    out = {"n": 0, "cls": {}, "ex": {}, "max_new_t": 0.0, "slow_new": 0}
    if kind == "042":
        import guard_differential_t042v as G
        G.init(WORDS, ACCEPTED)
    else:
        import guard_differential_t047v as G
    for item in items:
        if kind == "042":
            if item is not None:
                ci, word = item
                d, m = G.CONFIGS[ci]
                sql = G.case_word(rng, WORDS[G.sg_name(d)], ACCEPTED.get(G.sg_name(d), []), word)
            else:
                d, m = rng.choice(G.CONFIGS)
                sql = G.case_random(rng, WORDS[G.sg_name(d)], ACCEPTED.get(G.sg_name(d), []))
        else:
            sql, _src = G.gen(rng)
            d, m = rng.choices(G.MODES, G.W_MODES)[0]
        b, tb = run_one(new, sql, d, m)
        a, ta = run_one(old, sql, d, m) if b[0] != "SLOW" else (b, 3.0)
        out["n"] += 1
        if tb > out["max_new_t"]:
            out["max_ex"] = [sql[:200], len(sql), d, m, a[0], b[0], round(ta, 3), round(tb, 3)]
        out["max_new_t"] = max(out["max_new_t"], tb)
        out["slow_new"] += b[0] == "SLOW"
        c = classify(sql, d, a, ta, b)
        out["cls"][c] = out["cls"].get(c, 0) + 1
        if c != "same":
            ex = out["ex"].setdefault(c, [])
            if len(ex) < 20:
                ex.append([sql[:300], d, m, a[0], a[1][:120], round(ta, 3), b[0], b[1][:120], round(tb, 3)])
    return out


WORDS, ACCEPTED = {}, {}


def init(w, acc):
    global WORDS, ACCEPTED
    WORDS, ACCEPTED = w, acc


def main():
    kind, N, SEED, OUT = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    nproc = int(os.environ.get("NPROC", "4"))
    words, acc = {}, {}
    jobs = []
    if kind == "042":
        import guard_differential_t042v as G
        words = G._words()
        G.init(words, {})
        with mp.Pool(nproc, initializer=G.init, initargs=(words, {})) as p:
            acc = dict(p.map(G.accepted_words, list(words)))
        rng = random.Random(SEED)
        a_per = int(os.environ.get("A_PER_CONFIG", "300"))
        allA = [(ci, w) for ci, (d, m) in enumerate(G.CONFIGS)
                for w in rng.sample(words[G.sg_name(d)], min(a_per, len(words[G.sg_name(d)])))]
        rng.shuffle(allA)
        allA = allA[:N // 4]
        for k in range(0, len(allA), 500):
            jobs.append((kind, SEED * 1_000_000 + k // 500, allA[k:k + 500]))
        rest = N - len(allA)
        for k in range(0, rest, 500):
            jobs.append((kind, SEED * 1_000_000 + 500_000 + k // 500, [None] * min(500, rest - k)))
    else:
        for k in range(0, N, 500):
            jobs.append((kind, SEED * 1_000_000 + k // 500, [None] * min(500, N - k)))
    tot = {"n": 0, "cls": {}, "ex": {}, "max_new_t": 0.0, "slow_new": 0}
    with mp.Pool(nproc, initializer=init, initargs=(words, acc)) as p:
        for r in p.imap_unordered(work, jobs):
            tot["n"] += r["n"]
            tot["slow_new"] += r["slow_new"]
            if r["max_new_t"] > tot["max_new_t"]:
                tot["max_ex"] = r.get("max_ex")
            tot["max_new_t"] = max(tot["max_new_t"], r["max_new_t"])
            for k, v in r["cls"].items():
                tot["cls"][k] = tot["cls"].get(k, 0) + v
            for k, v in r["ex"].items():
                tot["ex"][k] = (tot["ex"].get(k, []) + v)[:20]
            print(tot["n"], tot["cls"], flush=True)
    json.dump(tot, open(OUT, "w"), ensure_ascii=False, indent=1)
    print(json.dumps({k: tot.get(k) for k in ("n", "cls", "max_new_t", "slow_new", "max_ex")}, ensure_ascii=False))


if __name__ == "__main__":
    main()

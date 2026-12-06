"""Sustained concurrent guard load: is GC ever re-enabled, and does RSS grow? usage: gcload.py new|old threads seconds"""
import gc
import resource
import sys
import threading
import time

mod = sys.argv[1]
if mod == "old":
    import semantic_mcp_old.sources as S
else:
    import semantic_mcp.sources as S

T, SEC = int(sys.argv[2]), float(sys.argv[3])
SQLS = ["SELECT a, b FROM t WHERE c = :p ORDER BY a " + "AND x = 1 " * 300,
        "SELECT " + ", ".join(f"c{i}" for i in range(2000)) + " FROM t",
        "SELECT sleep(1)", "SELECT 1 " + "--x\n" * 3000]
stop = time.time() + SEC
calls = [0]


def loop(k):
    i = k
    while time.time() < stop:
        try:
            S.guard(SQLS[i % len(SQLS)], "mysql", None)
        except S.RejectedSQL:
            pass
        i += 1
        calls[0] += 1


def rss_mb():
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS"):
                return int(line.split()[1]) / 1024


ths = [threading.Thread(target=loop, args=(k,)) for k in range(T)]
for t in ths:
    t.start()
samples, enabled, t0 = [], 0, time.time()
while time.time() < stop:
    enabled += gc.isenabled()
    samples.append(rss_mb())
    time.sleep(0.05)
for t in ths:
    t.join()
print(f"{mod} threads={T} calls={calls[0]} gc_enabled_fraction={enabled/len(samples):.3f} "
      f"rss_start={samples[0]:.0f}MB rss_max={max(samples):.0f}MB rss_end={samples[-1]:.0f}MB "
      f"gc_counts={gc.get_count()} isenabled_after={gc.isenabled()}")

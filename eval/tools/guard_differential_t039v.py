"""T-039 驗收者的獨立差分：修前（85a5c63 抽成 semantic_mcp_old）vs 現在的 guard，判定＋訊息全文都比。
產生器偏重 T-039 會走到的路徑（讀法不明、body 有反斜線、非 ASCII），並混入合理查詢（中文表名、別名 sys／mysql、
字串裡的 information_schema.名稱、LIKE '\\_'）與繞過寫法（全形點、零寬字元、組合字元、NFKC 不同形、註解夾在 schema 與點之間、
換行、多重引號、雙引號名稱）。PASS→REJ 逐例分類：觸發的讀法、該讀法字串是否收尾、命中位置在 sqlglot 讀法下是字串／註解／程式碼。
用法：PYTHONPATH=<src>:<oldpkg 的上層> python guard_differential_t039v.py N SEED OUT.json
"""
import json
import multiprocessing as mp
import random
import sys

SCHEMAS = ["information_schema", "INFORMATION_SCHEMA", "mysql", "MySQL", "sys", "SYS", "performance_schema",
           "ınformation_schema", "İNFORMATION_SCHEMA", "ſys", "myſql", "`information_schema`", "`mysql`", "`sys`",
           '"information_schema"', '"mysql"', "information_schemа",   # 最後一個是西里爾 а
           "ｍｙｓｑｌ", "sys\u200b", "x_sys", "mysqlx", "sys_config"]
DOTS = [".", ".", ".", " . ", "\n.\n", "/**/.", "/*x*/./*y*/", "#c\n.", "-- c\n.", "．", "\u3002", "\u200b.", ".\u200b",
        "\u00a0.", ".\u00a0", ".\u3000", "\t.\t"]
NAMES = ["prócesslist", "processlist", "PROCESSLİST", "uſer", "user", "名稱", "表", "設定", "processlist\u0301",
         "pro\u0301cesslist", "ｐｒｏｃｅｓｓｌｉｓｔ", "processlist\u200b", "\u200bprocesslist", "proc\u00adesslist",
         "`prócesslist`", "`pr``ócesslist`", '"prócesslist"', '"uſer"', "`user`", "innodb_trẋ", "threadſ",
         "ﬁles", "tables", "訂單", "x"]
HIDE = [("'\\'", "-- '"), ('"\\"', '-- "'), ("'a\\'b'", ""), ("'\\\\'", ""), ("'\\''", "-- '"), ("'it\\'s'", ""),
        ("'C:\\\\temp\\\\'", ""), ("'%\\_%'", ""), ("''", ""), ("'\\' '", "'"), ("'\\\"'", '"')]
LEGIT = [  # 合理查詢（含反斜線、非 ASCII）
    "SELECT 名稱 FROM 客戶 WHERE 代碼 LIKE 'A\\_%'",
    "SELECT sys.名稱 FROM 系統設定 sys WHERE sys.代碼 LIKE 'A\\_%'",
    "SELECT mysql.客戶 FROM 客戶表 mysql WHERE note = 'C:\\\\temp'",
    "SELECT 名稱 FROM t WHERE note = 'a\\'b' AND d = '見 information_schema.資料表'",
    "SELECT 'it\\'s', 'sys.設定' FROM t",
    "SELECT 說明 FROM 文件 WHERE 內容 LIKE '%information_schema.表%' ESCAPE '\\\\'",
    "SELECT `sys`.`名稱` FROM `系統` AS `sys` WHERE x = 'a\\nb'",
    "SELECT o.金額 FROM 訂單 o WHERE o.備註 = '王小明\\'s' ",
    "SELECT \"欄\" FROM t WHERE a = '\\\\'",
    "SELECT * FROM `information_schema.名稱` WHERE a = '\\''",
    "SELECT * FROM 訂單 WHERE 備註 = 'mysql.使用者 \\\\ 說明'",
    "SELECT 名稱 -- 說明 mysql.使用者 '\\'\nFROM 客戶",
    "SELECT 名稱 /* sys.名稱 \\' */ FROM 客戶 WHERE a = 'x'",
]
MODES = [("mysql", None), ("mariadb", None), ("mysql", "ORACLE"), ("mariadb", "ORACLE"), ("mariadb", "STRICT_TRANS_TABLES,ORACLE"),
         ("mariadb", "ORACLE,NO_BACKSLASH_ESCAPES"), (None, None), (None, ""), ("mysql", "MSSQL"),
         ("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"), ("mysql", "ANSI,NO_BACKSLASH_ESCAPES"),
         ("mariadb", ""), ("postgresql", None), ("sqlite", None), ("mssql", None)]
W_MODES = [8, 8, 5, 5, 3, 3, 4, 1, 2, 3, 2, 2, 2, 2, 1, 1, 1]
FRAG = ["'", '"', "`", "\\", "\\\\", "\\'", "--", "-- ", "#", "/*", "*/", "\n", " ", ".", ",", "(", ")", ";", "訂單",
        "é", "ı", "\u00a0", "\u200b", "\u0301", "１", "FROM", "WHERE", "information_schema", "mysql", "sys", "."]


ORIGIN = ["?"]   # 最近一次 gen 的來源（legit／hidden），分類用


def gen(rng):
    r = rng.random()
    ORIGIN[0] = "legit" if r < 0.30 else "hidden"
    if r < 0.30:
        s = rng.choice(LEGIT)
    else:
        sch, dot, name = rng.choice(SCHEMAS), rng.choice(DOTS), rng.choice(NAMES)
        if rng.random() < 0.15:
            name = name + "." + rng.choice(NAMES)
        ref = sch + dot + name
        h, tail = rng.choice(HIDE)
        t = rng.random()
        if t < 0.5:
            s = f"SELECT {h} FROM {ref} {tail}"
        elif t < 0.7:
            s = f"SELECT {h}, {ref} FROM t {tail}"
        elif t < 0.85:
            s = f"SELECT a FROM t WHERE b = {h} OR c IN (SELECT 1 FROM {ref}) {tail}"
        else:
            s = f"SELECT '{ref}' AS x, {h} FROM 訂單 {tail}"
    for _ in range(rng.choice([0, 0, 0, 1, 2, 3])):
        k = rng.randint(0, len(s))
        op = rng.random()
        if op < 0.6:
            s = s[:k] + rng.choice(FRAG) + s[k:]
        elif op < 0.8:
            s = s[:k] + s[k + rng.randint(1, 2):]
        else:
            s = s[:k] + chr(rng.choice([0x131, 0x130, 0x17f, 0x212a, 0xe9, 0x301, 0xff0e, 0x200b, 0x3000, 92, 39, 34, 96,
                                       rng.randint(0x80, 0x2fff)])) + s[k:]
    if rng.random() < 0.002:
        s = s + " " + "o.金額 " * rng.randint(100, 11000)
    return s


def run_one(mod, sql, d, m):
    try:
        return ["PASS", mod._guard_local(sql, d, m)]
    except mod.RejectedSQL as e:
        return ["REJ", str(e)]
    except BaseException as e:  # noqa: BLE001
        return ["EXC", f"{type(e).__name__}: {e}"]


def classify(S, sql, d, m, msg):
    """PASS→REJ 的分類。"""
    if "系統 schema 底下的名稱含非 ASCII" not in msg or "sql_mode 不明" not in msg:
        return "X:其他訊息（非 T-039）"
    body = sql
    readings = list(dict.fromkeys((bs if "\\" in body else True, a if '"' in body else False) for bs, a in S._ALL_READINGS))
    ref = S._mysql_scan(body, True, False, keep_comments=True, same_len=True)[0]  # sqlglot 預設讀法
    found = []
    for bs, a in readings:
        idents = S._mysql_scan(body, bs, a, keep_comments=False, same_len=True)[0]
        bare = S._mysql_scan(body, bs, a, keep_comments=False, same_len=True, keep_idents=False)[0]
        closed = S._mysql_scan(body, bs, a)[2]
        for mm in S._SYS_SCHEMA_TAIL.finditer(idents):
            e = mm.end(2)
            if S._sys_schema_non_ascii(idents[mm.start():e] + " ", body[mm.start():e] + " ", bare[mm.start():e] + " "):
                k = mm.start()
                # sqlglot 讀法下該位置是程式碼（保留原字）或字串／註解（空白）
                found.append(("A" if closed else "B", "K" if ref[k] == body[k] else "S", f"{int(bs)}{int(a)}"))
                break
    if found:
        best = min(found)        # 有任何收尾的讀法命中就算 A
        return f"{best[0]}{best[1]}:reading={best[2]}:{ORIGIN[0]}"
    return "Z:分類器找不到命中"


def work(args):
    seed, n = args
    import semantic_mcp.sources as new
    import semantic_mcp_old.sources as old
    rng = random.Random(seed)
    out = {"n": 0, "same": 0, "trans": {}, "p2r": {}, "p2r_ex": {}, "r2p": [], "msg": 0, "msg_ex": [], "exc": [], "msg_kind": {}, "msg_other": []}
    for _ in range(n):
        sql = gen(rng)
        d, m = rng.choices(MODES, W_MODES)[0]
        a, b = run_one(old, sql, d, m), run_one(new, sql, d, m)
        out["n"] += 1
        key = f"{a[0]}->{b[0]}"
        out["trans"][key] = out["trans"].get(key, 0) + 1
        if "EXC" in (a[0], b[0]):
            out["exc"].append([sql[:300], d, m, a, b])
        if a == b:
            out["same"] += 1
        elif a[0] == "REJ" and b[0] == "PASS":
            out["r2p"].append([sql[:300], d, m, a[1][:200]])
        elif a[0] == "PASS" and b[0] == "REJ":
            c = classify(new, sql, d, m, b[1]) + f"|{d},{m}"
            out["p2r"][c] = out["p2r"].get(c, 0) + 1
            out["p2r_ex"].setdefault(c, [])
            if len(out["p2r_ex"][c]) < 5:
                out["p2r_ex"][c].append([sql[:300], b[1][:160]])
        elif a[0] == b[0] == "REJ":
            out["msg"] += 1
            mk = "new=T039" if "sql_mode 不明，照其中一種字串讀法，系統 schema" in b[1] else "new=其他"
            out["msg_kind"][mk] = out["msg_kind"].get(mk, 0) + 1
            if mk == "new=其他" and len(out["msg_other"]) < 20:
                out["msg_other"].append([sql[:200], d, m, a[1][:120], b[1][:120]])
            if len(out["msg_ex"]) < 20:
                out["msg_ex"].append([sql[:200], d, m, a[1][:120], b[1][:120]])
    return out


if __name__ == "__main__":
    N, SEED, OUT = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    chunks = [(SEED * 100_000 + i, 1000) for i in range(N // 1000)]
    tot = {"n": 0, "same": 0, "trans": {}, "p2r": {}, "p2r_ex": {}, "r2p": [], "msg": 0, "msg_ex": [], "exc": [], "msg_kind": {}, "msg_other": []}
    with mp.Pool(4) as p:
        for r in p.imap_unordered(work, chunks):
            for k in ("n", "same", "msg"):
                tot[k] += r[k]
            for k in ("r2p", "exc"):
                tot[k] += r[k]
            tot["msg_ex"] = (tot["msg_ex"] + r["msg_ex"])[:40]
            for k, v in r["trans"].items():
                tot["trans"][k] = tot["trans"].get(k, 0) + v
            tot["msg_other"] = (tot["msg_other"] + r["msg_other"])[:40]
            for k, v in r["msg_kind"].items():
                tot["msg_kind"][k] = tot["msg_kind"].get(k, 0) + v
            for k, v in r["p2r"].items():
                tot["p2r"][k] = tot["p2r"].get(k, 0) + v
            for k, v in r["p2r_ex"].items():
                tot["p2r_ex"][k] = (tot["p2r_ex"].get(k, []) + v)[:5]
    json.dump(tot, open(OUT, "w"), ensure_ascii=False, indent=1)
    p2r = sum(tot["p2r"].values())
    print(f"n={tot['n']} same={tot['same']} REJ->PASS={len(tot['r2p'])} PASS->REJ={p2r} msgchg={tot['msg']} "
          f"exc={len(tot['exc'])} msg_kind={tot['msg_kind']} trans={tot['trans']}")

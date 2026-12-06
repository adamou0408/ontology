"""T-047 驗收者的獨立差分：修前（2112bd8 抽成 semantic_mcp_old）vs 現在的 guard，判定＋訊息全文都比。

產生器自己寫（不沿用 t039v 的 gen）：系統 schema 參照（各種折疊、全形、引號、點與註解的組合）×
依讀法而不同的字串（'\\'、"\\"、'a\\'b'、'\\"'、"\\'" …）× 雙引號識別字 × 合理中文查詢，隨機拼接後再變異。
sql_mode 涵蓋 None、ORACLE、MSSQL、DB2、ANSI、NO_BACKSLASH_ESCAPES 組合、不認得的旗標，以及讀法已知的模式與其他方言。

歸因：
- REJ→PASS：舊訊息必須是 T-039 的訊息，而且（用新版的掃描）命中 T-039 檢查的讀法全部是字串沒收尾的讀法 → 「T39V-2」；
  另外用本檔自己的 MySQL 斷詞器（oracle_*）獨立確認：那些讀法真的沒收尾；並且在每一種「有收尾」的讀法下，
  程式碼部分都沒有系統 schema 參照（寬鬆折疊：NFKD、去組合字元、casefold、ſ→s、ı→i、去零寬字元）。有的話記成 SECURITY。
- PASS→REJ：把新版的 _ALL_READINGS 換回舊的三種讀法後新版放行 → 「T39V-1」；另外確認 (False, True) 讀法下字串有收尾。
- REJ→REJ 訊息改變：舊訊息是 T-039 而新訊息不是 → T39V-2 類；新訊息是 (False, True) 讀法先命中（拿掉後訊息回到舊的）→ T39V-1 類。
用法：PYTHONPATH=<src>:<semantic_mcp_old 的上層> python guard_differential_t047v.py N SEED OUT.json
"""
import json
import multiprocessing as mp
import random
import re
import sys
import unicodedata

SCHEMAS = ["information_schema", "INFORMATION_SCHEMA", "Information_Schema", "mysql", "MYSQL", "sys", "Sys",
           "performance_schema", "PERFORMANCE_SCHEMA", "ınformation_schema", "İnformation_schema", "ſys", "myſql",
           "perſormance_schema", "MyſQL", "`mysql`", "`information_schema`", '"mysql"', '"sys"',
           '"information_schema"', '"performance_schema"', "ｓｙｓ", "mys\u0301ql", "sys\u00ad", "\u200bmysql", "my_sys", "sysx"]
SEPS = [".", ".", ".", " .", ". ", "\n.", "/* */.", "./**/", "#x\n.", "-- x\n.", "\u00a0.", ".\u3000", "．", "\u200b."]
NAMES = ["user", "USER", "uſer", "úser", "processlist", "prócesslist", "PROCESSLİST", "innodb_trx", "innodb_trẋ",
         "threads", "threadſ", "設定", "名稱", "表", "`user`", "`uſer`", '"user"', '"uſer"', '"prócesslist"', "ｕｓｅｒ",
         "user\u200b", "us\u0301er", "x"]
HIDERS = ["'\\'", "'\\\\'", '"\\"', "'a\\'b'", '"x\\"y"', "'\\''", "'\\\"'", "\"\\'\"", "''''", "'it\\'s'", "'O\\'Neil'",
          "'C:\\\\tmp\\\\'", "'%\\_%'", "'\\n'", '"a""b"', "'a''b'", "'\\\\\\''"]
TAILS = ["", "", "-- '", '-- "', "#'", '#"', "'", '"', "-- ' \"", "/* ' */"]
LEGIT_COLS = ["名稱", "o.金額", "\"欄位\"", "`備註`", "o.\"名稱\"", "COUNT(*)", "代碼", "'sys.設定'", "'mysql.使用者'",
              "'見 information_schema.資料表'", "\"information_schema.表\"", "`mysql.名稱`", "sys.名稱", "mysql.客戶"]
LEGIT_FROM = ["客戶", "訂單 o", "t", "`系統` AS sys", "客戶表 mysql", "\"訂單\" o", "文件"]
FRAG = ["'", '"', "`", "\\", "\\\\", "\\'", '\\"', "-- ", "--", "#", "/*", "*/", "\n", " ", ".", ",", "(", ")", "訂單",
        "ı", "ſ", "é", "\u00a0", "\u200b", "\u0301", "FROM", "mysql", "sys", "information_schema", '"mysql".', "uſer"]
MODES = [("mysql", None), ("mariadb", None), ("mysql", "ORACLE"), ("mariadb", "ORACLE"), ("mariadb", "MSSQL"),
         ("mariadb", "DB2"), ("mariadb", "ORACLE,NO_BACKSLASH_ESCAPES"), ("mariadb", "MSSQL,NO_BACKSLASH_ESCAPES"),
         ("mysql", "BOGUS_FLAG"), ("mysql", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES,WHATEVER"), (None, None), (None, ""),
         ("mysql", ""), ("mysql", "ANSI"), ("mysql", "ANSI_QUOTES"), ("mysql", "NO_BACKSLASH_ESCAPES"),
         ("mysql", "ANSI,NO_BACKSLASH_ESCAPES"), ("mysql", "ansi_quotes, no_backslash_escapes"), ("mariadb", "TRADITIONAL"),
         ("postgresql", None), ("sqlite", None), ("mssql", None)]
W_MODES = [9, 6, 5, 4, 3, 2, 4, 2, 2, 2, 4, 1, 2, 2, 2, 2, 2, 1, 1, 1, 1, 1]
T039_MSG = "sql_mode 不明，照其中一種字串讀法，系統 schema 底下的名稱含非 ASCII"
OLD_READINGS = ((True, False), (False, False), (True, True))


def sysref(rng):
    s = rng.choice(SCHEMAS) + rng.choice(SEPS) + rng.choice(NAMES)
    return s


def gen(rng):
    """回傳 (sql, 來源)。"""
    r = rng.random()
    if r < 0.25:   # 合理查詢：中文、雙引號欄名、反斜線字串、字串內容像系統表
        cols = ", ".join(rng.choice(LEGIT_COLS) for _ in range(rng.randint(1, 3)))
        h = rng.choice(HIDERS)
        s = f"SELECT {cols}, {h} FROM {rng.choice(LEGIT_FROM)} WHERE 1 = 1"
        if rng.random() < 0.5:
            s += f" AND 備註 = {rng.choice(HIDERS)} AND 說明 = {rng.choice(LEGIT_COLS)}"
        src = "legit"
    else:          # 依讀法藏系統表
        parts = []
        for _ in range(rng.randint(1, 3)):
            parts.append(rng.choice(HIDERS))
        ref = sysref(rng)
        t = rng.random()
        if t < 0.35:
            s = f"SELECT {', '.join(parts)} FROM {ref} {rng.choice(TAILS)}"
        elif t < 0.55:
            s = f"SELECT {parts[0]}, {ref} FROM t {rng.choice(TAILS)}"
        elif t < 0.7:
            s = f"SELECT a FROM t WHERE b = {parts[0]} OR c IN (SELECT 1 FROM {ref}) {rng.choice(TAILS)}"
        elif t < 0.85:
            s = f"SELECT {parts[0]} AS x, '{ref}' AS y, {parts[-1]} FROM 訂單 {rng.choice(TAILS)}"
        else:
            s = f"SELECT {parts[0]} FROM t {rng.choice(TAILS)}\nUNION SELECT 1 FROM {ref} {rng.choice(TAILS)}"
        src = "hidden"
    for _ in range(rng.choice([0, 0, 1, 1, 2, 3])):
        k = rng.randint(0, len(s))
        op = rng.random()
        if op < 0.6:
            s = s[:k] + rng.choice(FRAG) + s[k:]
        elif op < 0.8:
            s = s[:k] + s[k + rng.randint(1, 3):]
        else:
            s = s[:k] + chr(rng.choice([0x131, 0x130, 0x17f, 0x212a, 0xe9, 0x301, 0x200b, 0xa0, 0x3000, 92, 39, 34, 96,
                                       rng.randint(0x80, 0x2fff)])) + s[k:]
    if rng.random() < 0.002:
        s = s + " AND o.金額 > 1" * rng.randint(100, 6000)
    return s, src


# ---------------------------------------------------------------- 獨立的 MySQL 斷詞器（只為歸因與安全檢查）

def oracle_scan(sql, bs, ansi):
    """照 (反斜線跳脫, ANSI_QUOTES) 掃描：回傳 (程式碼：字串與註解換空白、識別字留內容, 字串／識別字／註解都有收尾)。"""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "'" or (c == '"' and not ansi):
            j = i + 1
            while True:
                if j >= n:
                    return "".join(out), False
                if bs and sql[j] == "\\":
                    j += 2
                    continue
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            out.append(" " * (j + 1 - i))
            i = j + 1
        elif c == "`" or (c == '"' and ansi):
            j = i + 1
            while True:
                if j >= n:
                    return "".join(out), False
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            # 引號識別字裡的點不是限定名稱的點（"information_schema.表" 是一個名稱），換成底線
            out.append(" " + sql[i + 1:j].replace(".", "_") + " ")
            i = j + 1
        elif c == "#" or (sql.startswith("--", i) and (i + 2 >= n or ord(sql[i + 2]) <= 32 or sql[i + 2] == "\x7f")):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if j < 0:
                return "".join(out), False
            out.append(" " * (j + 2 - i))
            i = j + 2
        else:
            out.append(c)
            i += 1
    return "".join(out), True


_IGN = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
_IDENT = re.compile(r"[\w$\x80-\U0010FFFF]+")
SYS = {"information_schema", "performance_schema", "mysql", "sys"}


def loose_fold(w):
    w = unicodedata.normalize("NFKD", w.translate(_IGN))
    w = "".join(ch for ch in w if not unicodedata.combining(ch))
    return w.replace("ſ", "s").replace("ı", "i").casefold()


def oracle_sys_refs(code):
    """程式碼部分裡「系統 schema（寬鬆折疊）後面接 .」的位置（點前可有空白；U+00A0、U+3000 也算 MySQL 的名稱字元，這裡寬鬆地也當空白）。"""
    hits = []
    for m in _IDENT.finditer(code):
        w = m.group(0).replace("\u00a0", "").replace("\u3000", "")
        if loose_fold(w) in SYS or loose_fold(m.group(0).strip("\u00a0\u3000")) in SYS:
            k = m.end()
            while k < len(code) and (code[k].isspace() or code[k] in "\u00a0\u3000\u200b"):
                k += 1
            if k < len(code) and code[k] == ".":
                hits.append(m.start())
    return hits


def run_one(mod, sql, d, m):
    try:
        return ["PASS", mod._guard_local(sql, d, m)]
    except mod.RejectedSQL as e:
        return ["REJ", str(e)]
    except BaseException as e:  # noqa: BLE001
        return ["EXC", f"{type(e).__name__}: {e}"]


def readings_of(sql):
    return list(dict.fromkeys((bs if "\\" in sql else True, a if '"' in sql else False)
                              for bs, a in ((True, False), (False, False), (True, True), (False, True))))


def t039_hits(S, sql):
    """新版的掃描：每種讀法 (bs, ansi) → (closed, T-039 檢查是否命中)。"""
    res = {}
    for bs, a in readings_of(sql):
        code, _h, closed, _d = S._mysql_scan(sql, bs, a)
        idents = S._mysql_scan(sql, bs, a, keep_comments=False, same_len=True)[0]
        bare = S._mysql_scan(sql, bs, a, keep_comments=False, same_len=True, keep_idents=False)[0]
        res[(bs, a)] = (closed, bool(S._sys_schema_non_ascii(idents, sql, bare)))
    return res


def classify_r2p(S, sql, d, m, old_msg):
    if T039_MSG not in old_msg:
        return "X:舊訊息不是 T-039"
    hits = t039_hits(S, sql)
    hit_r = [r for r, (cl, h) in hits.items() if h]
    if not hit_r:
        return "Z:新版掃描找不到命中"
    if any(hits[r][0] for r in hit_r):
        return "Y:有收尾的讀法也命中（不該放行）"
    # 獨立斷詞器：命中的讀法真的沒收尾
    if any(oracle_scan(sql, *r)[1] for r in hit_r):
        return "W:獨立斷詞器認為命中的讀法有收尾"
    # 安全：每一種有收尾的讀法下（四種全看，不只 guard 去重後的），程式碼部分沒有系統 schema 參照
    for r in ((True, False), (False, False), (True, True), (False, True)):
        code, closed = oracle_scan(sql, *r)
        if closed and oracle_sys_refs(code):
            return f"SECURITY:讀法{int(r[0])}{int(r[1])}有收尾且有系統 schema 參照"
    return "T39V-2"


def classify_p2r(S, sql, d, m, new_msg):
    saved = S._ALL_READINGS
    S._ALL_READINGS = OLD_READINGS
    try:
        alt = run_one(S, sql, d, m)
    finally:
        S._ALL_READINGS = saved
    if alt[0] != "PASS":
        return "X:拿掉 (False, True) 仍拒絕"
    code, closed = oracle_scan(sql, False, True)
    return "T39V-1" + ("" if closed else ":但獨立斷詞器認為 (False, True) 沒收尾")


def work(args):
    seed, n = args
    import logging
    logging.disable(logging.CRITICAL)   # sqlglot 的 fallback 警告
    import semantic_mcp.sources as new
    import semantic_mcp_old.sources as old
    rng = random.Random(seed)
    out = {"n": 0, "same": 0, "trans": {}, "r2p": {}, "r2p_ex": {}, "p2r": {}, "p2r_ex": {}, "msg": {}, "msg_ex": {},
           "exc": [], "modes": {}, "src": {}, "bs": 0, "dq": 0, "nonascii": 0, "long": 0}
    for _ in range(n):
        sql, src = gen(rng)
        d, m = rng.choices(MODES, W_MODES)[0]
        out["n"] += 1
        mk = f"{d},{m}"
        out["modes"][mk] = out["modes"].get(mk, 0) + 1
        out["src"][src] = out["src"].get(src, 0) + 1
        out["bs"] += "\\" in sql
        out["dq"] += '"' in sql
        out["nonascii"] += not sql.isascii()
        out["long"] += len(sql) > 10_000
        a, b = run_one(old, sql, d, m), run_one(new, sql, d, m)
        key = f"{a[0]}->{b[0]}"
        out["trans"][key] = out["trans"].get(key, 0) + 1
        if "EXC" in (a[0], b[0]):
            out["exc"].append([sql[:300], d, m, a, b])
            continue
        if a == b:
            out["same"] += 1
            continue
        if a[0] == "REJ" and b[0] == "PASS":
            c, bucket, ex = classify_r2p(new, sql, d, m, a[1]), "r2p", "r2p_ex"
        elif a[0] == "PASS" and b[0] == "REJ":
            c, bucket, ex = classify_p2r(new, sql, d, m, b[1]), "p2r", "p2r_ex"
        else:
            if T039_MSG in a[1] and T039_MSG not in b[1]:
                c = "T39V-2:舊 T-039 訊息→新別的訊息"
            else:
                saved = new._ALL_READINGS
                new._ALL_READINGS = OLD_READINGS
                try:
                    alt = run_one(new, sql, d, m)
                finally:
                    new._ALL_READINGS = saved
                c = ("T39V-1:新讀法先命中" if alt == a else
                     "T-039 訊息裡顯示的名稱不同（判定相同）" if T039_MSG in a[1] and T039_MSG in b[1] else "X:其他訊息改變")
            bucket, ex = "msg", "msg_ex"
        c = f"{c}|{src}"
        out[bucket][c] = out[bucket].get(c, 0) + 1
        out[ex].setdefault(c, [])
        if len(out[ex][c]) < 6:
            out[ex][c].append([sql[:300], d, m, a[1][:140], b[1][:140]])
    return out


def merge(tot, r):
    for k in ("n", "same", "bs", "dq", "nonascii", "long"):
        tot[k] += r[k]
    tot["exc"] += r["exc"]
    for k in ("trans", "r2p", "p2r", "msg", "modes", "src"):
        for kk, v in r[k].items():
            tot[k][kk] = tot[k].get(kk, 0) + v
    for k in ("r2p_ex", "p2r_ex", "msg_ex"):
        for kk, v in r[k].items():
            tot[k][kk] = (tot[k].get(kk, []) + v)[:6]


if __name__ == "__main__":
    N, SEED, OUT = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    chunks = [(SEED * 100_000 + i, 1000) for i in range(N // 1000)]
    tot = {"n": 0, "same": 0, "trans": {}, "r2p": {}, "r2p_ex": {}, "p2r": {}, "p2r_ex": {}, "msg": {}, "msg_ex": {},
           "exc": [], "modes": {}, "src": {}, "bs": 0, "dq": 0, "nonascii": 0, "long": 0}
    with mp.Pool(4) as p:
        for r in p.imap_unordered(work, chunks):
            merge(tot, r)
    json.dump(tot, open(OUT, "w"), ensure_ascii=False, indent=1)
    print(json.dumps({k: tot[k] for k in ("n", "same", "trans", "r2p", "p2r", "msg", "bs", "dq", "nonascii", "long")},
                     ensure_ascii=False, indent=1), "exc", len(tot["exc"]))

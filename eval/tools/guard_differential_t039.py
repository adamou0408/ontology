"""guard 差分：舊版 guard（semantic_mcp_old）vs 現在的 guard，產生語料比較判定。
T-035 對 3084b93^；T-037 對 4bc5c03（T-036），語料加入 NUL、土耳其 ı／İ、ſ、Kelvin K（U+212A）與中文一般表名。
T-039 對 85a5c63（T-039 開工前的 HEAD，含 T-038），由 t037 版複製；語料加入「反斜線讓讀法不同＋系統 schema 後接非 ASCII」
的寫法（'\\' … -- '、"\\" … -- "、/* '）、MariaDB 讀法不明的模式，PASS→REJ 依拒絕理由分類。
用法：PYTHONPATH=<src>:<oldpkg> python guard_differential.py N SEED OUT.json
"""
import collections
import json
import multiprocessing as mp
import random
import sys

ITEMS = ["a", "t.a", "s.outfile", "sys.name", "mysql.a", "`for update`", "`mysql`.name", "sleep(1)", "SLEEP/*x*/(1)",
         "`SLEEP`(1)", "x.sleep(1)", "'mysql.user'", '"mysql.user"', "processlist", "s.processlist",
         "sys.version_major()", "mysql.f(1)", "1.5", "1e3", ".5", "concat('a', 'select 1 from t')",
         "u.authentication_string", "load_file('/etc/passwd')", "benchmark(1, md5(1))", "COUNT(*)", "x AS outfile",
         "performance_schema.x", "sys . name", "'a\\'b'", "'it''s'", "`a``b`", "get_lock('x', 1)", "1 AS `sleep`",
         "1. AS r", "1.e5", "0x1F", "1e", "b'01'", "N'x'", "- -1", "'1.FROM'", "`1.FROM`",
         # T-037：中文欄名、非 ASCII 折疊字元、NUL
         "訂單編號", "o.金額", "SUM(o.金額) AS 總額", "'王小明'", "ınfo", "sys.名稱", "mysql.名稱", "'ı'", "'a\x00b'",
         "information_schema.processlist.ınfo", "\u212aelvin", "a\x00",
         # T-039：反斜線＋系統 schema 後接非 ASCII（在字串裡、在程式碼裡）
         "'\\\\'", "'\\'", "'information_schema.表'", "information_schema.表.欄", "'\\' AS x",
         "`information_schema.名稱`", "ſys.ſ", "'a\\'b'"]
NUMS = ["1", "1.", "1.5", "1e1", "1e+1", "1E-2", ".5", "0x1", "1e", "9.", "12.34e5", "007", "1_"]
SEPS = ["", " ", "/**/", "\n", "\t"]
TABLES = ["t", "t s", "systems sys", "t AS mysql", "t `mysql`", "mysql.user u", "`mysql`.`user`", "mysql . user",
          "sys.x", "sys.user_summary s", "performance_schema.threads p", "information_schema.processlist",
          "information_schema.tables", "(SELECT 1 AS c) s", "t JOIN u ON t.id = u.id", "t, u",
          "t x (UPDLOCK)", "dual", "t AS sys", "t s JOIN systems sys ON s.id = sys.id",
          # T-037
          "訂單", "銷售.訂單 o", "`客戶`", "訂單 sys", "information_schema.processlıst", "information_schema.ınnodb_trx",
          "information_schema.İNNODB_TRX", "information_schema.uſer_privileges", "information_schema.innodb_loc\u212as",
          "information_schema.innodb_trx\x00", "information_schema.processlist\x00", "t\x00",
          "information_schema.connection_control_failed_login_attempts", "mysql.uſer", "sys.ſession",
          "information_schema.表", "information_schema.columns c", "ınformation_schema.tables", "app.processlıst_備份",
          # T-039
          "information_schema.prócesslist", "information_schema . `prócesslist`", "`information_schema`.`表`",
          "İNFORMATION_SCHEMA.PRÓCESSLIST", "information_schema.processlist\u00a0", "ınformation_schema.表 i",
          "information_schema.tables 表", "訂單 information_schemas", "information_schema.\"prócesslist\""]
WHERES = ["", "WHERE a = 'x'", "WHERE a = 'it''s'", "WHERE a = 'a\\'b'", "WHERE a = \"x\"", "WHERE b = :p",
          "WHERE x = 'for update'", "-- c\n", "# c\n", "/* c */", "WHERE a = 1 -- mysql.user\n",
          "WHERE a = '\\'' OR sleep(1) -- '", "WHERE a = \"\\\"\" OR mysql.a = 1 -- \"", "WHERE s.processlist = 1",
          "WHERE a IN (SELECT mysql.c FROM u mysql)", "WHERE a = '\\\\' AND b = 1", "WHERE a = 1.5",
          "WHERE a = 1.FROM", "WHERE sys.name = 'x'", "--　sleep(1)\n", "/*+ MAX_EXECUTION_TIME(1) */",
          # T-039：反斜線跳脫讀法下是字串、NO_BACKSLASH_ESCAPES／ANSI_QUOTES 讀法下是程式碼
          "WHERE a = '\\' OR b IN (SELECT 1 FROM information_schema.prócesslist) -- '",
          "WHERE a = \"\\\" OR b IN (SELECT 1 FROM information_schema.表) -- \"",
          "WHERE a = '\\' OR b IN (SELECT 1 FROM ınformation_schema . `prócesslist`) /* '",
          "WHERE a = '\\' OR b = '王' -- '", "WHERE a = '\\\\' AND b = '王'", "WHERE 金額 = '\\\\'"]
TAILS = ["", "FOR UPDATE", "LOCK IN SHARE MODE", "FOR SHARE", "INTO OUTFILE '/tmp/x'", "ORDER BY 1", "LIMIT 1",
         "; SELECT 1", "GROUP BY a", "ORDER BY 1.5", "LIMIT 1.", "FOR `update`", "UNION SELECT 1 FROM mysql.user",
         "UNION SELECT host FROM t mysql WHERE mysql.x = 1"]
MODES = [("mysql", ""), ("mysql", "NO_BACKSLASH_ESCAPES"), ("mysql", "ANSI_QUOTES"),
         ("mysql", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES"), ("mysql", "STRICT_TRANS_TABLES,ONLY_FULL_GROUP_BY"),
         ("mysql", None), ("mysql", "ORACLE"), (None, None), ("mariadb", ""), ("postgresql", None),
         # T-039
         ("mariadb", None), ("mariadb", "STRICT_TRANS_TABLES,ORACLE")]
LEGIT = ["SELECT a, b FROM t WHERE c = 1 ORDER BY a", "SELECT COUNT(*) FROM t GROUP BY a HAVING COUNT(*) > 1",
         "WITH c AS (SELECT a FROM t) SELECT * FROM c", "SELECT a FROM t JOIN u ON t.id = u.id WHERE u.x = 'for update'",
         "SELECT a FROM t -- 說明\nWHERE b = 1", "SELECT 1.5 AS ratio, a FROM t", "SELECT SUM(x) / 1.0 FROM t",
         "SELECT a FROM t WHERE d >= '2026-01-01' AND d < '2026-02-01'", "SELECT t.a, s.b FROM t, s WHERE t.id = s.id"]


def gen(rng):
    r = rng.random()
    if r < 0.15:
        sql = rng.choice(LEGIT)
    else:
        items = ", ".join(rng.choice(ITEMS) for _ in range(rng.randint(1, 3)))
        if rng.random() < 0.35:
            frm = rng.choice(NUMS) + rng.choice(SEPS) + rng.choice(["FROM", "from", "UNION", "FOR", "INTO", "_x", "e1FROM"])
            items = items + ", " + frm
            sql = f"SELECT {items} {rng.choice(TABLES)} {rng.choice(WHERES)} {rng.choice(TAILS)}"
        else:
            sql = f"SELECT {items} FROM {rng.choice(TABLES)} {rng.choice(WHERES)} {rng.choice(TAILS)}"
    # 變形：拿掉某個空白（黏字）、插入註解、換大小寫
    for _ in range(rng.randint(0, 2)):
        m = rng.random()
        sp = [i for i, c in enumerate(sql) if c == " "]
        if not sp:
            break
        i = rng.choice(sp)
        if m < 0.4:
            sql = sql[:i] + sql[i + 1:]
        elif m < 0.6:
            sql = sql[:i] + rng.choice([" /* x */ ", " -- x\n", " #x\n", "/**/", " `", " '", "\x00", " 中 "]) + sql[i + 1:]
        elif m < 0.8:
            sql = sql.upper() if rng.random() < 0.5 else sql.lower()
        else:
            sql = sql[:i] + "." + sql[i:]
    return sql


def verdict(guard, RejectedSQL, sql, d, m):
    try:
        guard(sql, d, m)
        return "PASS"
    except RejectedSQL:
        return "REJ"
    except Exception as e:  # noqa: BLE001
        return "ERR:" + type(e).__name__


def classify(new, old, sql, d, m):
    """舊拒絕→新放行：舊的拒絕理由＋命中在新語法樹裡的角色。"""
    import sqlglot
    from sqlglot import exp
    try:
        old._guard_local(sql, d, m)
    except old.RejectedSQL as e:
        msg = str(e)
    if "照伺服器的讀法" not in msg:
        return "OTHER:" + msg[:60]
    known = new.mysql_reading(m)
    read = new._reading_dialect(*known) if known != new._SQLGLOT_READING else "mysql"
    body = new.clean(sql)
    _, seen = new._split_risky(body, *known, read)
    probe = new._PARAM.sub("NULL", body)
    if probe != body and ":" in body:
        pass
    root = sqlglot.parse_one(probe, read=read)
    spans = [(n.meta["start"], n.meta["end"], n) for n in root.find_all(exp.Identifier) if "start" in n.meta]
    labels = []
    shift = len(probe) - len(body)
    for word, pos in seen:
        w = word.lower()
        k = pos[0]
        # :p 只出現在 WHERE，命中在它之後時位置差一個固定值（語料裡每段最多一個 :p）
        if ":p" in body and k > body.index(":p"):
            k += shift
        ident = next((n for a, b, n in spans if a <= k <= b), None)
        if ident is None:
            labels.append(f"{w}:無識別字")
            continue
        par = type(ident.parent).__name__
        role = f"{par}.{ident.arg_key}"
        if w in ("for update", "for share", "lock in share"):
            labels.append("列鎖字樣在引號識別字裡" if ident.quoted else f"{w}:{role}")
        elif w.endswith("."):
            if par == "Column":
                labels.append("系統 schema 名當成 FROM 別名的欄位限定名")
            elif par == "Dot":
                labels.append("系統 schema 下的函式呼叫")
            else:
                labels.append(f"{w}:{role}")
        else:
            labels.append({"Column": "processlist／outfile 等是欄名", "Alias": "processlist／outfile 等是別名",
                           "TableAlias": "processlist／outfile 等是表別名",
                           "Table": "processlist／outfile 等是一般表名"}.get(par, f"{w}:{role}"))
    return " + ".join(sorted(set(labels))) or "無命中"


def work(args):
    seed, n = args
    from semantic_mcp import sources as new
    from semantic_mcp_old import sources as old
    rng = random.Random(seed)
    out = collections.Counter()
    flips = []
    for _ in range(n):
        sql = gen(rng)
        d, m = rng.choice(MODES)
        o = verdict(old._guard_local, old.RejectedSQL, sql, d, m)
        w = verdict(new._guard_local, new.RejectedSQL, sql, d, m)
        out[(o, w)] += 1
        if o != w:
            cat = classify(new, old, sql, d, m) if (o, w) == ("REJ", "PASS") else ""
            flips.append((o, w, sql, d, m, cat))
    return out, flips


if __name__ == "__main__":
    from semantic_mcp import sources as _new
    from semantic_mcp_old import sources as _old
    import guard_differential_common as _common
    _common.selfcheck(_old, _new)
    total, seed0 = int(sys.argv[1]), int(sys.argv[2])
    chunks = [(seed0 + k, total // 40) for k in range(40)]
    agg, flips = collections.Counter(), []
    with mp.Pool(4) as p:
        for c, f in p.imap_unordered(work, chunks):
            agg.update(c)
            flips += f
    print("total", sum(agg.values()))
    print({f"{a}->{b}": v for (a, b), v in sorted(agg.items())})
    cats = collections.Counter(f[5] for f in flips if f[:2] == ("REJ", "PASS"))
    for c, v in cats.most_common():
        print("REJ->PASS", v, c)
    modes = collections.Counter((f[3], f[4]) for f in flips if f[:2] == ("REJ", "PASS"))
    print("REJ->PASS by mode", dict(modes))
    from semantic_mcp import sources as new
    pr = collections.Counter()
    for f in flips:
        if f[:2] == ("PASS", "REJ"):
            try:
                new._guard_local(f[2], f[3], f[4])
            except new.RejectedSQL as e:
                msg = str(e)
            pr["讀法不明＋系統 schema 後接非 ASCII（T-039 T37V-1）" if "sql_mode 不明" in msg
               else "NUL（T36V-1）" if "NUL" in msg else "系統 schema 非 ASCII（T36V-2）" if "非 ASCII 字元（" in msg
               else "connection_control（T36V-3）" if "connection_control" in msg
               else "折疊後命中系統表（T36V-2）" if "不允許查系統檢視" in msg
               else "數字黏字" if "數字後面直接黏著" in msg else "MSSQL 鎖提示（T-034 T33V-3）" if "表提示" in msg
               else "語法樹對不上（T-035）" if "語法樹裡沒有對應" in msg else "其他:" + msg[:50]] += 1
    print("PASS->REJ", dict(pr))
    json.dump(flips, open(sys.argv[3], "w"), ensure_ascii=False)

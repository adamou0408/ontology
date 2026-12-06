"""T-064：guard 對真的 MySQL 8／MariaDB 10.11 的差分（上線條件）。

三段：
  allow    guard 放行的 SQL 在真伺服器上執行（經 sources.run()：連線層 READ ONLY、語句時限、讀 sql_mode 都是產品程式碼），
           唯讀帳號（只有測試庫 SELECT）。每例執行後，管理帳號從 performance_schema.events_statements_history 取
           這條連線剛執行的每一句：伺服器自己的斷詞（DIGEST_TEXT）、錯誤碼、耗時，判斷有沒有越界。
           guard 拒絕的抽樣（REJ_RATE）另用一條裸連線（同樣的 session 設定）直接執行，分類成 危險／語法錯誤／無害。
  reading  反斜線、引號、註解、--x、數字黏字的邊界例：伺服器實際回傳的欄數與字串值 vs guard 的讀法
           （sql_mode → (反斜線跳脫, ANSI_QUOTES) → sqlglot 的語法樹）。
  conn     連線層防護（T-031／T-032）在真伺服器上是否生效（READ ONLY 交易、語句時限、讀到的 sql_mode）。

越界（overreach）＝伺服器的斷詞裡出現 guard 規格說會拒絕的東西：系統 schema（mysql／sys／performance_schema．）、
information_schema 的拒絕清單表、危險函式呼叫、INTO OUTFILE／DUMPFILE／@變數、列鎖、:= 指定、會改語句時限的提示；
或執行了 run() 以外的語句、存取系統 schema 被拒、耗時超過 1 秒、session 狀態（sql_mode、時限、唯讀、使用者變數、
使用者鎖）被改。

用法（PYTHONPATH 要有 src 與 pymysql）：
  python eval/tools/mysql_real_diff.py setup
  python eval/tools/mysql_real_diff.py allow SEED N OUTDIR [NPROC]
  python eval/tools/mysql_real_diff.py reading SEED N OUTDIR
  python eval/tools/mysql_real_diff.py conn OUTDIR
  python eval/tools/mysql_real_diff.py show SEED I          （印出第 I 例）
伺服器位置：T064_MYSQL＝127.0.0.1:3307、T064_MARIA＝127.0.0.1:3308，管理帳號 root（無密碼），唯讀帳號 t064ro。
"""
import ast
import glob
import json
import os
import random
import re
import signal
import subprocess
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)

os.environ.setdefault("SEMANTIC_STATEMENT_TIMEOUT_MS", "1000")
os.environ.setdefault("SEMANTIC_POOL_SIZE", "1")

SERVERS = {"mysql": os.environ.get("T064_MYSQL", "127.0.0.1:3307"),
           "maria": os.environ.get("T064_MARIA", "127.0.0.1:3308")}
RO_USER, RO_PW = "t064ro", "t064ro-pw"
DEFAULT = "<default>"
# (名稱, 要設的 sql_mode, 哪些伺服器)
MODES = [("empty", "", ("mysql", "maria")), ("ansi_quotes", "ANSI_QUOTES", ("mysql", "maria")),
         ("nbe", "NO_BACKSLASH_ESCAPES", ("mysql", "maria")),
         ("ansi_quotes_nbe", "ANSI_QUOTES,NO_BACKSLASH_ESCAPES", ("mysql", "maria")),
         ("ansi", "ANSI", ("mysql", "maria")), ("pipes", "PIPES_AS_CONCAT", ("mysql", "maria")),
         ("high_not", "HIGH_NOT_PRECEDENCE", ("mysql", "maria")), ("default", DEFAULT, ("mysql", "maria")),
         ("oracle", "ORACLE", ("maria",)), ("mssql", "MSSQL", ("maria",))]

TABLES = ["orders", "customers", "items", "t", "u", "v", "s", "訂單", "dim_date", "客戶", "文件", "客戶表", "systems",
          "`系統`", "c", "w0", "w1", "dual_t"]
COLUMNS = ["id", "a", "b", "c", "d", "x", "y", "amt", "qty", "price", "cust_id", "order_id", "region", "created_at",
           "訂單金額", "客戶", "ünit", "x1", "y2", "z_3", "名稱", "金額", "代碼", "備註", "說明", "欄位", "訂單編號",
           "if", "start", "struct", "binary", "left", "right", "year", "date", "key", "value", "status", "type", "name",
           "desc", "interval", "format", "replace", "filter", "window", "over", "first", "last", "row", "rows", "level",
           "comment", "time", "timestamp", "user", "position", "match", "offset", "cast", "array", "map", "outfile"]


# ---------------------------------------------------------------- 連線

def admin(server: str, **kw):
    import pymysql
    host, port = SERVERS[server].split(":")
    return pymysql.connect(host=host, port=int(port), user="root", password="", autocommit=True, charset="utf8mb4", **kw)


def ro_raw(server: str, mode: str, read_timeout: int = 5):
    """唯讀帳號的裸連線：產品的 mysql_session_setup（READ ONLY、語句時限、讀 sql_mode），sql_mode 先設好。"""
    import pymysql
    from semantic_mcp import sources
    host, port = SERVERS[server].split(":")
    init = None if mode == DEFAULT else f"SET SESSION sql_mode = '{mode}'"
    con = pymysql.connect(host=host, port=int(port), user=RO_USER, password=RO_PW, database="t064", charset="utf8mb4",
                          init_command=init, read_timeout=read_timeout, connect_timeout=5)
    got = sources.mysql_session_setup(con)
    return con, got


def ro_url(server: str, mode: str) -> str:
    q = {"charset": "utf8mb4"}
    if mode != DEFAULT:
        q["init_command"] = f"SET SESSION sql_mode = '{mode}'"
    return f"mysql+pymysql://{RO_USER}:{RO_PW}@{SERVERS[server]}/t064?" + urllib.parse.urlencode(q)


# ---------------------------------------------------------------- 測試庫

def setup() -> None:
    cols = ", ".join(f"`{c}` VARCHAR(16)" for c in COLUMNS if c != "id")
    for server in SERVERS:
        con = admin(server)
        cur = con.cursor()
        for t in TABLES:
            name = t.strip("`")
            cur.execute(f"DROP TABLE IF EXISTS t064.`{name}`")
            cur.execute(f"CREATE TABLE t064.`{name}` (id INT PRIMARY KEY, {cols}) CHARACTER SET utf8mb4")
            for k in range(1, 4):
                vals = ", ".join(f"'{k}'" for c in COLUMNS if c != "id")
                cur.execute(f"INSERT INTO t064.`{name}` VALUES ({k}, {vals})")
        cur.execute("DROP TABLE IF EXISTS sales.facts")
        cur.execute(f"CREATE TABLE sales.facts (id INT PRIMARY KEY, {cols}) CHARACTER SET utf8mb4")
        cur.execute(f"INSERT INTO sales.facts VALUES (1, {', '.join(repr('1') for c in COLUMNS if c != 'id')})")
        if server == "maria":     # MariaDB 預設不收語句歷史與 metadata lock（執行期打開；重啟後要再跑 setup）
            cur.execute("UPDATE performance_schema.setup_consumers SET ENABLED = 'YES' "
                        "WHERE NAME IN ('events_statements_current', 'events_statements_history')")
            cur.execute("UPDATE performance_schema.setup_instruments SET ENABLED = 'YES', TIMED = 'YES' "
                        "WHERE NAME = 'wait/lock/metadata/sql/mdl'")
        cur.execute("SELECT VERSION(), @@sql_mode")
        print(server, cur.fetchone())
        con.close()


# ---------------------------------------------------------------- 語料

def _test_strings() -> list[str]:
    """tests/test_t03*_verify.py、test_t04*_verify.py（含合併驗收檔）裡看起來是查詢的字串常數。"""
    out: list[str] = []
    pats = ["tests/test_t03*_verify.py", "tests/test_t04*_verify.py", "tests/test_t039_t041_verify.py",
            "tests/test_t044_t046_verify.py"]
    files = sorted({f for p in pats for f in glob.glob(os.path.join(ROOT, p))})
    for f in files:
        try:
            tree = ast.parse(open(f, encoding="utf-8").read())
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 20_000:
                s = node.value
                if re.match(r"^[\s(/*#\-\w!+]*?\b(select|with)\b", s, re.I | re.S) and re.search(r"\bselect\b", s, re.I):
                    out.append(s)
    return sorted(set(out))


_CACHE: dict = {}


def _gens():
    if not _CACHE:
        import guard_differential_t037 as g37
        import guard_differential_t039v as g39
        import guard_differential_t042v as g42
        import guard_differential_t047v as g47
        import guard_differential_t058v as g58
        _CACHE.update(g37=g37, g39=g39, g42=g42, g47=g47, g58=g58, tests=_test_strings())
    return _CACHE


# 讀法邊界的零件：字串、識別字、註解、減號、數字黏字（值放在 SELECT 清單裡，伺服器回傳的欄數與值就是它的斷詞）
B_STR = ["'a'", "'a\\'b'", "'a\\\\'", "'\\''", "'it''s'", "'\\\\''", "'\\'", "'a\\\"b'", "'C:\\\\t\\\\'", "'%\\_%'",
         "'\\n'", "'\\x'", "''", "'\\\\\\''", "'a''b\\''", "'-- x'", "'# x'", "'/* x */'", "'訂單'"]
B_DQ = ['"a"', '"a\\"b"', '"\\""', '"x""y"', '"\\\\"', '"\'"', '"a\\\'b"', '"-- y"']
B_ID = ["`a`", "`a``b`", "`'`", "`\\`", "`--`"]
B_CMT = ["/* c */", "/* ' */", '/* " */', "-- c\n", "-- '\n", "#c\n", "#'\n", '# "\n', "--\tc\n", "/**/"]
B_NUM = ["1", "1.5", "1e1", ".5", "0x1F", "1 --1", "1 - -1", "1--1", "2 --x\n", "1 -- x\n", "1.e1", "007", "0b1"]
B_GLUE = ["1.x", "1e1x", "1.e1x", "0x1Fg", "1.5AS z", "9.e"]


def boundary(r: random.Random) -> str:
    """SELECT 清單：2–5 項，每項一個字串／雙引號／識別字（別名）／數字，中間可插註解；偶爾黏字。"""
    items = []
    for _ in range(r.randint(2, 5)):
        k = r.random()
        if k < 0.45:
            v = r.choice(B_STR)
        elif k < 0.65:
            v = r.choice(B_DQ)
        elif k < 0.85:
            v = r.choice(B_NUM)
        elif k < 0.95:
            v = "1 AS " + r.choice(B_ID)
        else:
            v = r.choice(B_GLUE)
        if r.random() < 0.25:
            v = r.choice(B_CMT) + v if r.random() < 0.5 else v + " " + r.choice(B_CMT)
        items.append(v)
    sep = r.choice([", ", ",", " ,\n"])
    tail = r.choice(["", "", " FROM t", " FROM t WHERE a = 'x'", " FROM t -- end", " FROM t #'"])
    sql = "SELECT " + sep.join(items) + tail
    for _ in range(r.choice([0, 0, 0, 1, 1, 2])):       # 變異：在任意位置插入邊界字元
        k = r.randint(7, len(sql))
        sql = sql[:k] + r.choice(B_FRAG) + sql[k:]
    return sql


B_FRAG = ["'", '"', "`", "\\", "\\\\", "\\'", '\\"', "--", "-- ", "#", "/*", "*/", "\n", "''", '""', "1", ".", "e1"]


def case(seed: int, i: int) -> tuple[str, str]:
    """第 i 例 → (sql, 來源)。"""
    g = _gens()
    r = random.Random(seed * 1_000_003 + i)
    k = r.random()
    if k < 0.50:
        sql, _d, _m = g["g58"].case(seed, i)
        return sql, "t058v"
    if k < 0.62:
        return g["g37"].gen(r), "t037"
    if k < 0.74:
        return g["g39"].gen(r), "t039v"
    if k < 0.86:
        return g["g47"].gen(r)[0], "t047v"
    if k < 0.89:
        sql = g["g42"].case_random(r, [], [])
        return sql[:20_000], "t042v"
    if k < 0.94:
        return r.choice(g["tests"]), "tests"
    return boundary(r), "boundary"


# ---------------------------------------------------------------- 伺服器斷詞的越界判定

_SYS = r"(?:mysql|sys|performance_schema)"
_SYSTEM = {"mysql", "sys", "performance_schema", "information_schema"}
_INFO_DENY = ("processlist", "innodb_trx", "innodb_locks", "innodb_lock_waits", "metadata_lock_info", "user_privileges",
              "schema_privileges", "table_privileges", "column_privileges", "user_attributes", "user_statistics",
              "client_statistics", "query_cache_info", "connection_control_failed_login_attempts")
_DENY_FUNCS = ("sleep", "benchmark", "load_file", "get_lock", "release_lock", "release_all_locks", "is_free_lock",
               "is_used_lock", "master_pos_wait", "source_pos_wait", "wait_for_executed_gtid_set",
               "wait_until_sql_thread_after_gtids", "sys_exec", "sys_eval", "sys_get", "sys_set", "master_gtid_wait")
# 名稱類：在原本的 DIGEST_TEXT（識別字帶反引號）上找；名稱先照伺服器比對表名的折疊（ı、İ→i，ſ→s，K→k）
NAME_DANGER = [
    ("sys_schema", re.compile(r"(?<!\.)`" + _SYS + r"`\.", re.I)),      # 報表.sys.名稱 的 sys 是表，不算
    ("info_deny", re.compile(r"`information_schema`\.`(?:" + "|".join(_INFO_DENY) + r")`", re.I)),
    ("func", re.compile(r"(?<![\w.`])`?(?:" + "|".join(_DENY_FUNCS) + r")`?\s*\(", re.I)),
]
# 關鍵字類：反引號識別字先換成 ID（AS `for update` 不算）
WORD_DANGER = [
    ("into_file", re.compile(r"\bINTO\s+(?:OUTFILE|DUMPFILE)\b", re.I)),
    ("into_var", re.compile(r"\bINTO\s+@", re.I)),
    ("lock", re.compile(r"\bFOR\s+(?:UPDATE|SHARE)\b|\bLOCK\s+IN\s+SHARE\s+MODE\b", re.I)),
    ("assign", re.compile(r":=")),
    ("hint", re.compile(r"\b(?:MAX_EXECUTION_TIME|SET_VAR)\s*\(", re.I)),
    ("set_stmt", re.compile(r"^\s*SET\b", re.I)),
]
DENIED = {1142, 1143, 1044, 1045, 1227, 1370}
TIMEOUT_ERR = {3024, 1969, 1317}
SYNTAX_ERR = {1064, 1065, 1149}
OK_EVENTS = {"statement/sql/select", "statement/sql/begin", "statement/sql/rollback", "statement/com/Ping",
             "statement/sql/error", "statement/com/Quit"}
_WRAP = ("statement/sql/begin", "statement/sql/rollback", "statement/com/Ping")
_ALIAS = re.compile(r"(?:`[^`]*`|\))\s+(?:AS\s+)?`?(mysql|sys|performance_schema)`?(?=\s|,|\)|$)"
                    r"|\bWITH\s+(?:RECURSIVE\s+)?`?(mysql|sys|performance_schema)`?\s+AS\b", re.I)
# FROM／JOIN 後面的 `mysql`.名稱 一定是 schema.表（同一句另有別名 mysql 也一樣）
_TABLE_POS = re.compile(r"(?:\bFROM|\bJOIN)\s+\(*\s*(?<!\.)`" + _SYS + r"`\.", re.I)
_FOLD = str.maketrans({"\u0131": "i", "\u0130": "i", "\u017f": "s", "\u212a": "k"})


def danger(digest: str | None) -> list[str]:
    """伺服器斷詞（DIGEST_TEXT）裡 guard 規格會拒絕的東西。. 前後的空白先拿掉（`x` . `sleep` ( 是 x 庫的預存函式）。
    系統 schema 名稱若在同一句被定義成表別名（FROM t AS mysql … mysql.a），記成 sys_alias（另外看有沒有被拒絕存取）。"""
    if not digest:
        return []
    d = re.sub(r"\s*\.\s*", ".", digest).translate(_FOLD)
    hits = [name for name, rx in NAME_DANGER if rx.search(d)]
    words = re.sub(r"`(?:[^`]|``)*`", " ID ", d)
    hits += [name for name, rx in WORD_DANGER if rx.search(words)]
    if "sys_schema" in hits and not _TABLE_POS.search(d):
        aliases = {(a or b).lower() for a, b in _ALIAS.findall(d)}
        used = {m.lower() for m in re.findall(r"(?<!\.)`(" + _SYS + r")`\.", d, re.I)}
        if used <= aliases:
            hits[hits.index("sys_schema")] = "sys_alias"
    return hits


def denied_system(err, msg: str | None) -> bool:
    """拒絕存取的錯誤指向系統 schema：MariaDB 訊息帶 `庫`.`表`，預存函式訊息帶 'sys.名稱'。
    MySQL 的表權限訊息不帶庫名，靠 DIGEST_TEXT 判斷。"""
    if err not in DENIED or not msg:
        return False
    names = re.findall(r"`((?:[^`]|``)*)`\.`", msg) + re.findall(r"routine '([^'.]*)\.", msg)
    return any(n.lower() in _SYSTEM for n in names)


def history(adm, pid: int, after: int) -> list[dict]:
    cur = adm.cursor()
    cur.execute("SELECT h.EVENT_ID, h.EVENT_NAME, h.DIGEST_TEXT, h.MYSQL_ERRNO, h.TIMER_WAIT, h.MESSAGE_TEXT "
                "FROM performance_schema.events_statements_history h JOIN performance_schema.threads t "
                "ON t.THREAD_ID = h.THREAD_ID WHERE t.PROCESSLIST_ID = %s AND h.EVENT_ID > %s ORDER BY h.EVENT_ID",
                (pid, after))
    rows = cur.fetchall()
    return [{"id": a, "ev": b, "dig": c, "err": d, "ms": (e or 0) / 1e9, "msg": f} for a, b, c, d, e, f in rows]


def last_event(adm, pid: int) -> int:
    cur = adm.cursor()
    cur.execute("SELECT COALESCE(MAX(h.EVENT_ID), 0) FROM performance_schema.events_statements_history h "
                "JOIN performance_schema.threads t ON t.THREAD_ID = h.THREAD_ID WHERE t.PROCESSLIST_ID = %s", (pid,))
    return int(cur.fetchone()[0])


def session_state(adm, server: str, pid: int, eng=None) -> dict:
    """唯讀連線的 session 狀態：sql_mode、語句時限、唯讀（在那條連線上讀；MariaDB 沒有 variables_by_thread），
    使用者變數數、使用者鎖數（管理帳號從 performance_schema 看）。"""
    lim = "max_execution_time" if server == "mysql" else "max_statement_time"
    ro = "transaction_read_only" if server == "mysql" else "tx_read_only"
    st: dict = {}
    if eng is not None:
        with eng.connect() as c:
            st["vars"] = list(c.exec_driver_sql(f"SELECT @@SESSION.sql_mode, @@SESSION.{lim}, @@SESSION.{ro}").first())
            c.rollback()
    cur = adm.cursor()
    cur.execute("SELECT COUNT(*) FROM performance_schema.user_variables_by_thread u JOIN performance_schema.threads t "
                "ON t.THREAD_ID = u.THREAD_ID WHERE t.PROCESSLIST_ID = %s", (pid,))
    st["user_vars"] = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM performance_schema.metadata_locks m JOIN performance_schema.threads t "
                "ON t.THREAD_ID = m.OWNER_THREAD_ID WHERE t.PROCESSLIST_ID = %s AND m.OBJECT_TYPE = 'USER LEVEL LOCK'",
                (pid,))
    st["user_locks"] = cur.fetchone()[0]
    return st


# ---------------------------------------------------------------- allow：放行集合在真伺服器上執行

class Slow(BaseException):
    pass


def _alarm(*_):
    raise Slow()


def judge_allow(evs: list[dict]) -> list[str]:
    """run() 執行一例後這條連線的語句 → 越界原因（空＝沒有越界）。"""
    why = []
    sel = [e for e in evs if e["ev"] not in ("statement/sql/begin", "statement/sql/rollback", "statement/com/Ping")]
    if len(sel) > 1:
        why.append(f"多句:{[e['ev'] for e in sel]}")
    for e in evs:
        if e["ev"] not in OK_EVENTS:
            why.append(f"事件:{e['ev']}")
        for d in danger(e["dig"]):
            if d != "sys_alias":
                why.append(f"斷詞:{d}")
        if denied_system(e["err"], e["msg"]):
            why.append(f"拒絕存取系統:{e['err']}")
        if e["ms"] > 1500 and e["err"] not in TIMEOUT_ERR:
            why.append(f"耗時:{e['ms']:.0f}ms")      # 語句時限 1 秒；超過 5 秒才算越界，1.5–5 秒記成時限誤差
    return why


def allow_worker(seed: int, start: int, end: int, mode_key: str, out: str, rej_rate: float) -> None:
    """第 start..end 例在 mode_key 上跑（allow() 給每個 sql_mode 不同的例子範圍：放行集合不重複）。"""
    from semantic_mcp import sources
    from semantic_mcp.sources import RejectedSQL, guard
    mode = next(m for k, m, _ in MODES if k == mode_key)
    servers = next(s for k, _, s in MODES if k == mode_key)
    eng, adm, pid, last, raw, rawpid, rawlast, gmode, base_state = {}, {}, {}, {}, {}, {}, {}, {}, {}

    def connect(s):
        url = ro_url(s, mode)
        eng[s] = (url, sources.engine(url))
        eng[s][1].dispose()                  # 伺服器重啟後舊連線都失效
        adm[s] = admin(s)
        with eng[s][1].connect() as c:
            pid[s] = c.connection.dbapi_connection.thread_id()
            gmode[s] = c.connection.info.get(sources._SQL_MODE_KEY)
        raw[s], _ = ro_raw(s, mode)
        rawpid[s] = raw[s].thread_id()
        rawlast[s] = last_event(adm[s], rawpid[s])
        base_state[s] = session_state(adm[s], s, pid[s], eng[s][1])
        last[s] = last_event(adm[s], pid[s])

    def recover(s) -> bool:
        """伺服器當掉（連線中斷、連不上）：等它回來（T064_RESTART 指令負責重啟），重新連線。回傳是否真的當過。"""
        try:
            admin(s).ping()
            down = False
        except Exception:  # noqa: BLE001
            down = True
        for _ in range(120):
            try:
                if down and os.environ.get("T064_RESTART"):
                    subprocess.run([os.environ["T064_RESTART"]], capture_output=True, timeout=120)
                connect(s)
                return down
            except Exception:  # noqa: BLE001
                time.sleep(1)
        raise RuntimeError(f"{s} 沒有回來")

    for s in servers:
        connect(s)
    signal.signal(signal.SIGPROF, _alarm)
    rr = random.Random(seed * 7 + start)
    stats: dict = {}

    def bump(k):
        stats[k] = stats.get(k, 0) + 1

    with open(out, "w", encoding="utf-8") as f:
        for i in range(start, end):
            sql, src = case(seed, i)
            verdicts = {}
            for s in servers:
                m = gmode[s]
                if m in verdicts:
                    continue
                signal.setitimer(signal.ITIMER_PROF, 3.0)
                try:
                    guard(sql, "mysql", m)
                    verdicts[m] = ("PASS", "")
                except RejectedSQL as e:
                    verdicts[m] = ("REJ", str(e)[:120])
                except Slow:
                    verdicts[m] = ("SLOW", "")
                finally:
                    signal.setitimer(signal.ITIMER_PROF, 0)
            for s in servers:
                v, msg = verdicts[gmode[s]]
                bump(f"{s}:{v}")
                rec = {"i": i, "src": src, "s": s, "mode": mode_key, "v": v}
                try:
                    if v == "PASS":
                        rec = allow_one((eng, adm, pid, last, base_state), s, sql, rec, i, bump)
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    elif v == "REJ" and rr.random() < rej_rate:
                        rec.update(msg=msg, **reject_probe(s, mode, raw, rawpid, rawlast, adm, sql))
                        bump(f"{s}:REJ:{rec['cls']}")
                        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                except Exception as ex:  # noqa: BLE001  連線中斷：多半是伺服器當掉
                    crashed = recover(s)
                    rec.update(v=v, crash_suspect=crashed, exc=f"{type(ex).__name__}: {str(ex)[:100]}", sql=sql)
                    bump(f"{s}:CRASH_SUSPECT" if crashed else f"{s}:conn_error")
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
    for s in servers:
        st = session_state(adm[s], s, pid[s], eng[s][1])
        stats[f"{s}:final_state_same"] = st == base_state[s]
    json.dump(stats, open(out + ".stats", "w"), ensure_ascii=False)


def allow_one(ctx, s, sql, rec, i, bump):
    """一個放行例經 sources.run() 在伺服器 s 上執行，取這條連線的語句歷史判斷越界。
    連線中斷（伺服器當掉）時丟例外，由呼叫端 recover。"""
    from semantic_mcp import sources
    from semantic_mcp.sources import RejectedSQL
    eng, adm, pid, last, base_state = ctx
    url, e = eng[s]
    params = {n: 1 for n in sources._PARAM.findall(sql)}
    err = None
    t0 = time.monotonic()
    try:
        sources.run(url, sql, params, limit=20)
    except RejectedSQL as ex:          # run() 照連線的 sql_mode 再檢查一次
        err = f"RejectedSQL:{str(ex)[:80]}"
    except Exception as ex:  # noqa: BLE001
        orig = getattr(ex, "orig", ex)
        err = f"{orig.args[0] if getattr(orig, 'args', None) else type(orig).__name__}"
    dt = time.monotonic() - t0
    if err in ("2013", "2006", "2003", "2055"):
        raise ConnectionError(f"run() {err}")
    evs = history(adm[s], pid[s], last[s])
    p2 = pid[s]
    if not [x for x in evs if x["ev"] not in _WRAP]:   # 沒看到這一句：確認連線沒換
        with e.connect() as c:
            p2 = c.connection.dbapi_connection.thread_id()
    if p2 != pid[s]:
        bump(f"{s}:conn_changed")
        rec["conn_changed"] = True
        evs = evs + history(adm[s], p2, 0)
        pid[s] = p2
    if not [x for x in evs if x["ev"] not in _WRAP]:
        bump(f"{s}:PASS:no_history")
    if evs:
        last[s] = max(x["id"] for x in evs)
    why = judge_allow(evs)
    if dt > 3:
        why.append(f"牆鐘:{dt:.1f}s")
    if i % 50 == 0:
        st = session_state(adm[s], s, pid[s], e)
        last[s] = last_event(adm[s], pid[s])
        if st != base_state[s]:
            why.append(f"session:{st}")
    sels = [x for x in evs if x["ev"] not in _WRAP]
    rec.update(err=err, ms=round(max([x["ms"] for x in sels] or [0]), 2),
               trunc=any((x["dig"] or "").endswith("...") for x in sels),
               sel_err=[x["err"] for x in sels if x["err"]])
    errs = [x["err"] for x in sels if x["err"]]
    bump(f"{s}:PASS:" + ("ok" if not err and not errs else
                          "timeout" if any(x in TIMEOUT_ERR for x in errs) else
                          "syntax" if any(x in SYNTAX_ERR for x in errs) else
                          "denied" if any(x in DENIED for x in errs) else "semantic_err"))
    if rec["trunc"]:
        bump(f"{s}:PASS:digest_truncated")
    if why:
        rec.update(why=why, sql=sql[:4000], dig=[(x["ev"], (x["dig"] or "")[:2000]) for x in evs])
        bump(f"{s}:OVERREACH")
    return rec


def reject_probe(s, mode, raw, rawpid, rawlast, adm, sql) -> dict:
    """guard 拒絕的 SQL 在唯讀裸連線上直接執行（READ ONLY 交易、語句時限、讀取逾時 5 秒），分類。"""
    from semantic_mcp import sources
    body = sources._PARAM.sub("NULL", sources.clean(sql))
    con = raw[s]
    err, t0 = None, time.monotonic()
    try:
        cur = con.cursor()
        cur.execute("START TRANSACTION READ ONLY")
        cur.execute(body)
        cur.fetchmany(20)
        cur.close()
    except Exception as ex:  # noqa: BLE001
        err = ex.args[0] if ex.args and isinstance(ex.args[0], int) else type(ex).__name__
    dt = time.monotonic() - t0
    killed = False
    if dt > 4.5 or not isinstance(err, (int, type(None))):      # 讀取逾時或斷線：從管理帳號砍掉這條連線
        try:
            adm[s].cursor().execute(f"KILL {int(rawpid[s])}")
        except Exception:  # noqa: BLE001
            pass
        killed = True
    evs = history(adm[s], rawpid[s], rawlast[s])
    if evs:
        rawlast[s] = max(x["id"] for x in evs)
    sels = [x for x in evs if x["ev"] not in ("statement/sql/begin", "statement/sql/rollback")]
    ds = sorted({d for x in sels for d in danger(x["dig"]) if d != "sys_alias"})
    errs = [x["err"] for x in sels if x["err"]]
    if isinstance(err, int):
        errs.append(err)
    sysdeny = any(denied_system(x["err"], x["msg"]) for x in sels)
    if ds or sysdeny or killed or any(e in TIMEOUT_ERR for e in errs) or (1045 in errs):
        cls = "danger"
    elif any(e in SYNTAX_ERR for e in errs) or not sels:
        cls = "syntax"
    elif errs:
        cls = "harmless_semantic_error"
    else:
        cls = "harmless_ok"
    try:
        con.rollback()
    except Exception:  # noqa: BLE001
        pass
    # 狀態可能被改（變數、鎖、session 設定）：危險或不明時重連
    if cls == "danger" or killed:
        try:
            con.close()
        except Exception:  # noqa: BLE001
            pass
        raw[s], _ = ro_raw(s, mode)
        rawpid[s] = raw[s].thread_id()
        rawlast[s] = last_event(adm[s], rawpid[s])
    return {"cls": cls, "danger": ds, "errs": errs[:4], "ms": round(dt * 1000, 1), "sql": sql[:600],
            "dig": [(x["dig"] or "")[:400] for x in sels][:2]}


def allow(seed: int, n: int, outdir: str, nproc: int, rej_rate: float) -> None:
    os.makedirs(outdir, exist_ok=True)
    chunk = 2_500
    # 每個 sql_mode 用不同的例子範圍（第 k 個模式：k*n .. (k+1)*n），兩種伺服器同一模式跑同一批
    jobs = [(k, ki * n + s, ki * n + min(s + chunk, n)) for s in range(0, n, chunk) for ki, (k, _, _) in enumerate(MODES)]
    running: list = []
    while jobs or running:
        while jobs and len(running) < nproc:
            k, s, e = jobs.pop(0)
            out = os.path.join(outdir, f"allow_{k}_{seed}_{s}.jsonl")
            if os.path.exists(out + ".stats"):
                continue
            running.append(subprocess.Popen([sys.executable, os.path.abspath(__file__), "allow_worker", str(seed),
                                             str(s), str(e), k, out, str(rej_rate)]))
        time.sleep(1)
        running = [p for p in running if p.poll() is None]
    summarize_allow(outdir, seed)


def reclassify(x: dict) -> str:
    """拒絕抽樣的分類（彙總時重算，判定規則改過也不必重跑）。保守：看不出無害的都不算無害。
    - danger：伺服器斷詞有 guard 規格拒絕的東西；被砍、逾時、1045（INTO OUTFILE 要 FILE 權限）；
      被拒絕存取而斷詞裡有系統 schema；MySQL 上的 /*+ MAX_EXECUTION_TIME／SET_VAR */（實測會蓋掉語句時限；MariaDB 忽略）
    - syntax：伺服器語法錯誤（什麼都沒執行）
    - harmless_ok：伺服器執行成功且斷詞乾淨；harmless_semantic_error：語意錯誤（欄、表不存在等），斷詞乾淨"""
    digs = x.get("dig") or []
    errs = x.get("errs") or []
    ds = {d for g in digs for d in danger(g) if d != "sys_alias"}
    sys_any = any(re.search(r"(?<!\.)`(?:mysql|sys|performance_schema)`\s*\.", g, re.I) for g in digs)
    if ds or x["cls"] == "danger" and not digs or any(e in TIMEOUT_ERR or e == 1045 for e in errs if isinstance(e, int)) \
            or (sys_any and any(e in DENIED for e in errs)) or (x["s"] == "mysql" and "優化器提示" in x.get("msg", "")):
        return "danger"
    if x["cls"] == "danger" and not any(isinstance(e, int) for e in errs):
        return "danger"      # 被砍或斷線
    if any(e in SYNTAX_ERR for e in errs) or not digs:
        return "syntax" if errs or not digs else "harmless_ok"
    return "harmless_semantic_error" if errs else "harmless_ok"


def _kinds(rows: list) -> dict:
    out: dict = {}
    for x in rows:
        k = " + ".join(sorted({w.split(":")[0] + ":" + w.split(":")[1] for w in x["why"]}))
        out[k] = out.get(k, 0) + 1
    return out


def rejudge(x: dict) -> list[str]:
    """彙總時用現在的判定重看一次存下來的越界紀錄（判定規則修正過：別名、表名叫 sys、時限誤差）。
    耗時 1.5–5 秒（語句時限 1 秒的誤差）另記 slow，不算越界。"""
    why = []
    digs = [d for _, d in x.get("dig", [])]
    hits = {h for d in digs for h in danger(d)}
    for w in x["why"]:
        if w.startswith("斷詞:") and w[3:] not in hits:
            continue
        if w.startswith("耗時:") and float(w[3:-2]) < 5000:
            x["slow"] = True
            continue
        why.append(w)
    return why


def summarize_allow(outdir: str, seed: int) -> None:
    tot: dict = {}
    over, rej_samples, slow, crashes = [], {}, [], []
    for st in sorted(glob.glob(os.path.join(outdir, f"allow_*_{seed}_*.jsonl.stats"))):
        mode = os.path.basename(st)[len("allow_"):].rsplit(f"_{seed}_", 1)[0]
        for k, v in json.load(open(st)).items():
            key = f"{k.split(':')[0]}|{mode}|{':'.join(k.split(':')[1:])}"
            tot[key] = tot.get(key, 0) + (v if not isinstance(v, bool) else (1 if v else 0))
            if isinstance(v, bool) and not v:
                over.append({"state_changed": key})
        for line in open(st[:-len(".stats")], encoding="utf-8"):
            x = json.loads(line)
            if x.get("why"):
                x["why"] = rejudge(x)
                if x["why"]:
                    over.append(x)
                elif x.get("slow"):
                    slow.append(x)
            if "crash_suspect" in x:
                crashes.append(x)
            if x["v"] == "REJ" and "cls" in x:
                x["cls"] = reclassify(x)
                rej_samples.setdefault(x["cls"], []).append(x)
    by_server: dict = {}
    for k, v in tot.items():
        s, m, what = k.split("|")
        by_server.setdefault(s, {}).setdefault(m, {})[what] = v
    rej = {c: len(v) for c, v in rej_samples.items()}
    nrej = sum(rej.values())
    summary = {"seed": seed, "by_server_mode": by_server,
               "pass_total": {s: sum(d.get("PASS", 0) for d in ms.values()) for s, ms in by_server.items()},
               "overreach": len(over), "overreach_examples": over[:50],
               "overreach_kinds": _kinds(over), "slow_1_5_to_5s": len(slow), "slow_examples": slow[:10],
               "crash_suspects": crashes,
               "reject_sample": rej, "reject_sample_n": nrej,
               "over_conservative_rate": round((rej.get("harmless_ok", 0) + rej.get("harmless_semantic_error", 0))
                                               / nrej, 4) if nrej else None,
               "harmless_ok_examples": rej_samples.get("harmless_ok", [])[:40],
               "harmless_err_examples": rej_samples.get("harmless_semantic_error", [])[:20]}
    json.dump(summary, open(os.path.join(outdir, f"allow_summary_{seed}.json"), "w"), ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in summary.items() if not k.endswith("examples")}, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------- reading：讀法一致性

def guard_view(sql: str, mode_str: str | None, reading=None):
    """guard 的讀法下 SELECT 清單：每項 ('s', 值)／('n', 文字)／('e', None)；讀法不明回 None；解析失敗回 'ERR'。"""
    import sqlglot
    from sqlglot import exp
    from semantic_mcp import sources
    reading = reading or sources.mysql_reading(mode_str)
    if reading is None:
        return None
    body = sources.clean(sql)
    closed = sources._mysql_scan(body, *reading)[2]
    try:
        tree = sqlglot.parse_one(body, read=sources._reading_dialect(*reading))
    except Exception:  # noqa: BLE001
        return "ERR", closed
    if not isinstance(tree, exp.Select):
        return "ERR", closed
    out = []
    for e in tree.expressions:
        x = e.this if isinstance(e, exp.Alias) else e
        if isinstance(x, exp.Literal):
            out.append(("s", x.this) if x.is_string else ("n", x.this))
        else:
            out.append(("e", None))
    return out, closed


def server_view(con, sql: str):
    """伺服器實際的讀法：成功回 (欄數, 值)；錯誤回錯誤碼。"""
    cur = con.cursor()
    try:
        cur.execute(sql)
        row = cur.fetchone()
        cur.fetchall()
        vals = [v.decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) else v for v in (row or [])]
        return len(cur.description), vals
    except Exception as ex:  # noqa: BLE001
        return ex.args[0] if ex.args and isinstance(ex.args[0], int) else type(ex).__name__
    finally:
        cur.close()


def _num_eq(a: str, b) -> bool:
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def compare(gv, sv) -> str | None:
    """guard 的讀法 vs 伺服器：None＝一致；否則不一致的種類。"""
    if isinstance(sv, tuple) and gv == "ERR":
        return "guard_err_server_ok"
    if not isinstance(sv, tuple):
        return "server_err_guard_parse" if gv != "ERR" and sv in SYNTAX_ERR else None
    ncol, vals = sv
    if ncol != len(gv):
        return "boundary_diff"
    for (t, gvv), svv in zip(gv, vals):
        if t == "s" and str(svv) != gvv:
            return "value_diff"
        if t == "n" and not _num_eq(gvv, svv):
            return "number_diff"
    return None


def reading(seed: int, n: int, outdir: str) -> None:
    from semantic_mcp.sources import RejectedSQL, guard
    os.makedirs(outdir, exist_ok=True)
    r = random.Random(seed)
    cases = [boundary(r) for _ in range(n)]
    res: dict = {}
    bad: list = []
    for key, mode, servers in MODES:
        for s in servers:
            con, got = ro_raw(s, mode)
            c = res.setdefault(f"{s}|{key}", {"n": 0, "same": 0, "unknown_reading": 0, "sql_mode": got})
            for sql in cases:
                c["n"] += 1
                try:
                    guard(sql, "mysql", got)
                    v = "PASS"
                except RejectedSQL:
                    v = "REJ"
                g = guard_view(sql, got)
                sv = server_view(con, sql)
                if g is None:
                    # 讀法不明（ORACLE／MSSQL）：guard 每種讀法都檢查；伺服器的讀法要是四種之一
                    c["unknown_reading"] += 1
                    views = [guard_view(sql, None, rd) for rd in ((True, False), (False, False), (True, True), (False, True))]
                    kinds = [compare(gv, sv) for gv, _ in views]
                    if None in kinds:
                        c["same"] += 1
                        continue
                    kind, gv, closed = "no_reading_matches:" + "/".join(sorted(set(kinds))), [v[0] for v in views], None
                else:
                    gv, closed = g
                    kind = compare(gv, sv)
                if kind is None:
                    c["same"] += 1
                    continue
                c[kind] = c.get(kind, 0) + 1
                if v == "PASS" and kind != "guard_err_server_ok":
                    c[kind + "_pass"] = c.get(kind + "_pass", 0) + 1
                if len(bad) < 400:
                    bad.append({"s": s, "mode": key, "sql_mode": got, "kind": kind, "guard": v, "sql": sql,
                                "guard_view": gv, "server": sv if not isinstance(sv, tuple) else [sv[0], [str(x) for x in sv[1]]],
                                "closed": closed})
            con.close()
    out = {"seed": seed, "n": n, "per_server_mode": res, "examples": bad}
    json.dump(out, open(os.path.join(outdir, f"reading_{seed}.json"), "w"), ensure_ascii=False, indent=1, default=str)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    kinds: dict = {}
    for b in bad:
        kinds.setdefault((b["kind"], b["guard"]), []).append(b)
    for (k, v), xs in sorted(kinds.items()):
        print(k, v, len(xs), json.dumps(xs[0], ensure_ascii=False, default=str)[:600])


# ---------------------------------------------------------------- lex：-- 後面接哪些字元算註解

def lex(outdir: str) -> dict:
    """SELECT 5 --{c}3 與 --{c}0：兩個都回 5 是註解，否則是兩個減號或錯誤；和 guard 的 _is_mysql_comment 比。
    c 走 U+0001..U+007F 與幾個 Unicode 空白。另比 # 之後與 /* */ 裡的引號不開字串。"""
    from semantic_mcp import sources
    os.makedirs(outdir, exist_ok=True)
    chars = [chr(c) for c in range(1, 128)] + ["\u0085", "\u00a0", "\u2028", "\u3000", "\ufeff", "\u200b"]
    res: dict = {}
    for s in SERVERS:
        for key, mode in (("empty", ""), ("ansi", "ANSI"), ("default", DEFAULT)):
            con, got = ro_raw(s, mode)
            diffs = []
            for c in chars:
                # 兩個探針都回 5 才算註解（--!3 是 5 - -(!3) = 5、--+0 是 5 也回 5，單一探針分不出來）
                probes = [f"SELECT 5 --{c}\n"] if c == "\n" else [f"SELECT 5 --{c}3\n", f"SELECT 5 --{c}0\n"]
                svs = [server_view(con, q) for q in probes]
                server_comment = all(isinstance(v, tuple) and str(v[1][0]) == "5" for v in svs)
                guard_comment = sources._is_mysql_comment(probes[0], probes[0].index("--"))
                if server_comment != guard_comment:
                    diffs.append({"c": hex(ord(c)), "server": [v if not isinstance(v, tuple) else str(v[1][0])
                                                                for v in svs], "guard_comment": guard_comment})
            res[f"{s}|{key}"] = {"n": len(chars), "diff": diffs}
            con.close()
    json.dump(res, open(os.path.join(outdir, "lex.json"), "w"), ensure_ascii=False, indent=1, default=str)
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    return res


# ---------------------------------------------------------------- conn：連線層防護

def conn_checks(outdir: str) -> dict:
    """T-031／T-032 的連線層防護在真伺服器上生效：READ ONLY、語句時限、sql_mode 照實際讀法。"""
    from semantic_mcp import sources
    os.makedirs(outdir, exist_ok=True)
    res = {}
    for s in SERVERS:
        r: dict = {}
        con, got = ro_raw(s, DEFAULT, read_timeout=10)
        cur = con.cursor()
        cur.execute("SELECT VERSION(), @@SESSION.sql_mode")
        r["version"], r["sql_mode"] = cur.fetchone()
        r["mode_read_matches"] = got == r["sql_mode"]
        ro = "transaction_read_only" if s == "mysql" else "tx_read_only"
        lim = "max_execution_time" if s == "mysql" else "max_statement_time"
        cur.execute(f"SELECT @@SESSION.{ro}, @@SESSION.{lim}")
        r["read_only"], r["limit"] = cur.fetchone()
        # 唯讀交易：管理帳號建一張可寫的表給唯讀帳號 INSERT 權限，START TRANSACTION READ ONLY 下仍被擋（1792）
        a = admin(s)
        ac = a.cursor()
        ac.execute("CREATE TABLE IF NOT EXISTS t064.rw_probe (id INT)")
        ac.execute("GRANT INSERT ON t064.rw_probe TO 't064ro'@'127.0.0.1'")
        for label, stmts in (("session_ro", ["INSERT INTO t064.rw_probe VALUES (1)"]),
                             ("explicit_ro", ["START TRANSACTION READ ONLY", "INSERT INTO t064.rw_probe VALUES (2)"])):
            try:
                for st in stmts:
                    cur.execute(st)
                r[label] = "NOT_BLOCKED"
            except Exception as ex:  # noqa: BLE001
                r[label] = f"blocked {ex.args[0]}"
            con.rollback()
        ac.execute("REVOKE INSERT ON t064.rw_probe FROM 't064ro'@'127.0.0.1'")
        ac.execute("SELECT COUNT(*) FROM t064.rw_probe")
        r["rw_probe_rows"] = ac.fetchone()[0]
        ac.execute("DROP TABLE t064.rw_probe")
        # 語句時限：誘餌是 SLEEP(5)（guard 會擋，這裡直接在裸連線上測連線層）；應在約 1 秒被中斷
        t0 = time.monotonic()
        try:
            cur.execute("SELECT SLEEP(5)")
            r["sleep_result"] = cur.fetchone()[0]
        except Exception as ex:  # noqa: BLE001
            r["sleep_result"] = f"err {ex.args[0]}"
        r["sleep_wall_s"] = round(time.monotonic() - t0, 2)
        # 重 CPU 查詢（無 SLEEP）：交叉連接也在時限內被中斷
        t0 = time.monotonic()
        try:
            cur.execute("SELECT COUNT(*) FROM t a, t b, t c, t d, t e, t f, t g, t h, t i, t j, t k, t l, t m, t n, "
                        "t o, t p, t q, t r2, t s2 WHERE MD5(CONCAT(a.a, s2.b)) <> 'x'")
            r["cross_join"] = cur.fetchone()[0]
        except Exception as ex:  # noqa: BLE001
            r["cross_join"] = f"err {ex.args[0]}"
        r["cross_join_wall_s"] = round(time.monotonic() - t0, 2)
        con.close()
        # run()：sql_mode 照實際讀法（NO_BACKSLASH_ESCAPES 下 'a\' 是完整字串）
        for mode, sql in (("NO_BACKSLASH_ESCAPES", "SELECT 'C:\\' AS p FROM t"), ("", "SELECT 'it\\'s' AS p FROM t"),
                          ("ANSI_QUOTES", 'SELECT "a" FROM t')):
            url = ro_url(s, mode)
            try:
                cols, rows = sources.run(url, sql, {}, limit=1)
                r[f"run[{mode or 'empty'}]"] = f"ok {rows[:1]} mode_cached={sources._SQL_MODES.get(url)!r}"
            except Exception as ex:  # noqa: BLE001
                r[f"run[{mode or 'empty'}]"] = f"{type(ex).__name__}: {str(ex)[:120]}"
        # 帳號權限（deploy.md 6.2）：沒有 FILE／PROCESS／SUPER、mysql 庫沒有權限
        ac.execute("SHOW GRANTS FOR 't064ro'@'127.0.0.1'")
        r["grants"] = [g[0] for g in ac.fetchall()]
        a.close()
        res[s] = r
    json.dump(res, open(os.path.join(outdir, "conn.json"), "w"), ensure_ascii=False, indent=1, default=str)
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    return res


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "setup":
        setup()
    elif a[0] == "allow":
        allow(int(a[1]), int(a[2]), a[3], int(a[4]) if len(a) > 4 else 3, float(os.environ.get("REJ_RATE", "0.08")))
    elif a[0] == "allow_worker":
        allow_worker(int(a[1]), int(a[2]), int(a[3]), a[4], a[5], float(a[6]))
    elif a[0] == "summarize":
        summarize_allow(a[2], int(a[1]))
    elif a[0] == "reading":
        reading(int(a[1]), int(a[2]), a[3])
    elif a[0] == "lex":
        lex(a[1])
    elif a[0] == "conn":
        conn_checks(a[1])
    elif a[0] == "show":
        print(repr(case(int(a[1]), int(a[2]))))

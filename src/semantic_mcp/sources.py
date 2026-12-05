"""連線到原生系統，唯讀執行 SQL。參數一律是一組值，依方言展開（D-013）。

唯讀有三層，任一層失守其他層仍然擋得住（T-002 驗收發現的漏洞）：
1. 語法層：只接受「單一段」SELECT／WITH／UNION；多段語句、PRAGMA、ATTACH、VACUUM、DDL、DML 一律拒絕
2. 連線層：PostgreSQL 以 default_transaction_read_only=on 連線；SQLite 以 mode=ro 開檔
3. 交易層：每次執行後 rollback

另外擋下「讀得到伺服器檔案、拖住連線、連到別的資料庫」的函式（pg_read_file、pg_sleep、dblink、lo_import…），
以及「把字串當 SQL 再執行一次」的函式（ts_stat、ts_rewrite、query_to_xml…；字串裡的 SQL 不經過語法層檢查，T-010 R-06）。
結構規則：任何函式的字串參數只要看起來是一段查詢（SELECT／WITH／VALUES／TABLE 開頭）就拒絕，名單沒列到的也擋得住。
系統檢視 pg_stat_activity、pg_shadow、pg_authid 等（看得到別人的查詢與密碼雜湊）也拒絕（R-19）。

PostgreSQL 連線：statement_timeout（預設 30 秒，SEMANTIC_STATEMENT_TIMEOUT_MS）、connect_timeout（預設 5 秒，
SEMANTIC_CONNECT_TIMEOUT_S）、pool_pre_ping（R-13）。第一次連線時檢查角色：superuser 或屬於
pg_read_server_files／pg_write_server_files／pg_execute_server_program 就拒絕連線（UnsafeRole），
除非 SEMANTIC_ALLOW_SUPERUSER=1（只給開發環境；R-06）。
取 limit 列時把 LIMIT 下推到資料庫（PostgreSQL 包成子查詢），不在用戶端緩衝整個結果（R-07）。
回給用戶端的資料庫錯誤要經 safe_error：去掉引號裡的值、主機與埠；完整錯誤只寫進伺服器日誌（R-14）。

方言差異只放在這個檔案（T-007）：連線方式（engine）、讀實體結構（columns）、識別字引號（quote）。
其他模組不得自己判斷是哪一種資料庫。
"""
from __future__ import annotations

import logging
import os
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlalchemy import bindparam, create_engine, inspect, text
from sqlalchemy.engine import Engine

from .entities import Source

log = logging.getLogger("semantic_mcp")

_PARAM = re.compile(r"(?<!:):([A-Za-z_][A-Za-z0-9_]*)")
_READ_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)
_FORBIDDEN = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
              exp.Pragma, exp.Transaction, exp.Commit, exp.Rollback, exp.Set, exp.Into)
# 名稱以這些開頭的函式一律拒絕（全部小寫比對）
_DENY_FUNC_PREFIXES = ("pg_read", "pg_ls_", "pg_stat_file", "pg_sleep", "pg_file", "pg_logdir", "lo_", "dblink",
                       "set_config", "pg_terminate", "pg_cancel", "pg_reload", "pg_rotate", "pg_switch", "pg_create",
                       "pg_drop", "pg_advisory", "pg_promote", "pg_backup", "pg_start", "pg_stop", "pg_import",
                       "pg_notify", "pg_try_advisory", "query_to_xml", "table_to_xml", "cursor_to_xml", "database_to_xml",
                       "schema_to_xml", "load_extension", "readfile", "writefile", "fts3_tokenizer", "edit", "copy",
                       # 把字串當 SQL 執行（R-06）：字串裡的查詢不會經過這裡的檢查
                       "ts_stat", "ts_rewrite", "query_to_", "cursor_to_", "table_to_", "database_to_", "schema_to_",
                       "xmlexists", "pg_exec", "pg_logical", "pg_replication",
                       "pg_current_logfile", "pg_hba", "pg_ident", "pg_config", "pg_show_all_file", "pg_read_binary")
# 這些系統表／檢視看得到別人的 SQL、密碼雜湊、伺服器設定檔（R-19）
_DENY_TABLES = {"pg_stat_activity", "pg_shadow", "pg_authid", "pg_user_mapping", "pg_user_mappings",
                "pg_hba_file_rules", "pg_ident_file_mappings", "pg_file_settings", "pg_stat_statements",
                "pg_stat_ssl", "pg_stat_gssapi", "pg_largeobject", "pg_largeobject_metadata"}
# 函式的字串參數長得像一段查詢 → 拒絕（不論函式叫什麼名字）
_SQL_TEXT = re.compile(r"^\s*\(*\s*(select|with|values|table|explain|declare|execute)\b", re.I)
_DIALECT = {"postgresql": "postgres", "sqlite": "sqlite", "mssql": "tsql", "mysql": "mysql", "oracle": "oracle"}


def parse_dialect(dialect: str | None) -> str | None:
    """Source.dialect（或 SQLAlchemy 方言名）→ sqlglot 方言；沒寫就用 sqlglot 的通用解析（不假設是哪一種資料庫）。"""
    return _DIALECT.get(dialect, dialect) if dialect else None


class RejectedSQL(ValueError):
    """不是單一段唯讀查詢，拒絕執行。"""


def clean(sql: str) -> str:
    """去掉結尾的分號與空白（包裝成子查詢前用）。"""
    return sql.strip().rstrip(";").rstrip()


def guard(sql: str, dialect: str | None = None) -> str:
    """確認是單一段唯讀查詢；不是就丟 RejectedSQL。回傳清理後的 SQL。"""
    body = clean(sql)
    probe = _PARAM.sub("NULL", body)  # :param 先換掉，讓解析器看得懂
    try:
        stmts = [s for s in sqlglot.parse(probe, read=parse_dialect(dialect)) if s is not None]
    except sqlglot.errors.ParseError as e:
        raise RejectedSQL(f"無法解析，拒絕執行：{str(e).splitlines()[0]}") from e
    if len(stmts) != 1:
        raise RejectedSQL(f"只能有一段查詢，這裡有 {len(stmts)} 段")
    root = stmts[0]
    if not isinstance(root, _READ_ROOTS):
        raise RejectedSQL(f"只能執行 SELECT，這是 {type(root).__name__}")
    for node in root.walk():
        if isinstance(node, _FORBIDDEN):
            raise RejectedSQL(f"查詢裡含有不允許的 {type(node).__name__}")
        if isinstance(node, exp.Func):
            fname = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if fname.startswith(_DENY_FUNC_PREFIXES):
                raise RejectedSQL(f"查詢裡含有不允許的函式 {fname}（會讀伺服器檔案、執行字串裡的 SQL、佔住連線或連到別處）")
            for arg in node.iter_expressions():
                if isinstance(arg, (exp.Literal, exp.RawString)) and arg.is_string and _SQL_TEXT.match(arg.name):
                    raise RejectedSQL(f"函式 {fname} 的字串參數是一段 SQL；字串裡的查詢不經過唯讀檢查，拒絕執行")
        if isinstance(node, exp.Table) and node.name.lower() in _DENY_TABLES:
            raise RejectedSQL(f"不允許查系統檢視 {node.name.lower()}（看得到別人的查詢、帳號或伺服器設定）")
    return body


def _escape_literal_colons(sql: str) -> str:
    """字串常數裡的 :word 不是參數；跳脫成 \\: 讓 SQLAlchemy text() 不把它當 bind 參數。"""
    out, i, quote = [], 0, ""
    while i < len(sql):
        ch = sql[i]
        if quote:
            if ch == quote:
                if i + 1 < len(sql) and sql[i + 1] == quote:   # '' 或 "" 是跳脫
                    out.append(ch * 2)
                    i += 2
                    continue
                quote = ""
            elif ch == ":" and i + 1 < len(sql) and (sql[i + 1].isalnum() or sql[i + 1] == "_"):
                out.append("\\")
        elif ch in ("'", '"'):
            quote = ch
        out.append(ch)
        i += 1
    return "".join(out)


def _timeout_ms() -> int:
    try:
        return max(1000, int(os.environ.get("SEMANTIC_STATEMENT_TIMEOUT_MS", "30000")))
    except ValueError:
        return 30000


def _connect_timeout_s() -> int:
    try:
        return max(1, int(os.environ.get("SEMANTIC_CONNECT_TIMEOUT_S", "5")))
    except ValueError:
        return 5


def _pool_size() -> int:
    """每個 server 行程的連線池大小（SEMANTIC_POOL_SIZE，預設 2；每人一個行程時 50 人就是 50×(2+3) 條連線上限）。"""
    try:
        return max(1, int(os.environ.get("SEMANTIC_POOL_SIZE", "2")))
    except ValueError:
        return 2


def url_for(src: Source, base: Path) -> str:
    if src.url_env and os.environ.get(src.url_env):
        return os.environ[src.url_env]
    if os.environ.get("SEMANTIC_ALLOW_DEV_URL", "0") != "1":
        # 預設（正式環境）：連線字串只能來自伺服器端的環境變數，不能用語意檔裡寫的 dev_url（任何人都能提案修改語意檔）。
        # 開發與測試要明確設 SEMANTIC_ALLOW_DEV_URL=1（T-010 R-04：預設關閉）
        raise RuntimeError(f"Source {src.id} 沒有連線：請設定環境變數 {src.url_env or '(Source 未指定 url_env)'}"
                           "（語意檔裡的 dev_url 只在 SEMANTIC_ALLOW_DEV_URL=1 的開發環境使用）")
    url = src.dev_url
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        url = "sqlite:///" + str((base / url[len("sqlite:///"):]).resolve())
    if not url:
        raise RuntimeError(f"Source {src.id} 沒有連線：請設定環境變數 {src.url_env or '(未指定)'}")
    return url


class UnsafeRole(RuntimeError):
    """資料庫帳號權限太大（superuser 或能讀寫伺服器檔案、執行伺服器程式），拒絕連線。"""


_DANGEROUS_ROLES = ("pg_read_server_files", "pg_write_server_files", "pg_execute_server_program")
_ROLE_SQL = text(
    "SELECT r.rolsuper, ARRAY(SELECT b.rolname::text FROM pg_roles b WHERE b.rolname IN "
    "('pg_read_server_files', 'pg_write_server_files', 'pg_execute_server_program') "
    "AND pg_has_role(current_user, b.oid, 'MEMBER') ORDER BY 1) FROM pg_roles r WHERE r.rolname = current_user")


def _check_role(eng: Engine) -> None:
    """PostgreSQL 帳號不可是 superuser，也不可屬於能讀寫伺服器檔案的內建角色（R-06）。
    SEMANTIC_ALLOW_SUPERUSER=1 時只記警告（開發環境的 mock 帳號是 superuser）。"""
    with eng.connect() as con:
        row = con.execute(_ROLE_SQL).first()
        con.rollback()
    sup, roles = (bool(row[0]), list(row[1] or [])) if row else (False, [])
    if not sup and not roles:
        return
    what = "superuser" if sup else "、".join(roles)
    if os.environ.get("SEMANTIC_ALLOW_SUPERUSER", "0") == "1":
        log.warning("資料庫帳號是 %s；SEMANTIC_ALLOW_SUPERUSER=1，只允許在開發環境", what)
        return
    raise UnsafeRole(f"資料庫帳號權限太大（{what}），拒絕連線：正式環境請用只有 SELECT 權限的角色（見 docs/deploy.md）；"
                     "開發環境可設 SEMANTIC_ALLOW_SUPERUSER=1")


@lru_cache(maxsize=None)
def engine(url: str) -> Engine:
    """連線（同一個連線字串只建一次）。PostgreSQL 第一次建立時檢查帳號權限，不合格丟 UnsafeRole（不快取，下次再檢查）。"""
    if url.startswith("sqlite:///"):
        path = url[len("sqlite:///"):]
        return create_engine(f"sqlite:///file:{path}?mode=ro&uri=true")
    if url.startswith("postgresql"):
        eng = create_engine(url, pool_pre_ping=True, pool_size=_pool_size(), max_overflow=3, connect_args={
            "connect_timeout": _connect_timeout_s(),
            "options": f"-c default_transaction_read_only=on -c statement_timeout={_timeout_ms()}"})
        try:
            _check_role(eng)
        except BaseException:
            eng.dispose()
            raise
        return eng
    return create_engine(url, pool_pre_ping=True)


_QUOTED = re.compile(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'')


def safe_error(e: BaseException) -> str:
    """回給用戶端的資料庫錯誤（R-14）：只留第一行；資料類錯誤（SQLSTATE 22／23）去掉引號裡的值；
    連線錯誤只說「連不上」，不帶主機與埠。完整錯誤寫進伺服器日誌。"""
    log.warning("資料庫錯誤：%s", e, exc_info=False)
    if isinstance(e, (RejectedSQL, UnsafeRole)):
        return str(e)
    orig = getattr(e, "orig", None) or e
    state = str(getattr(orig, "sqlstate", "") or "")
    msg = str(orig).strip().splitlines()[0] if str(orig).strip() else type(orig).__name__
    low = msg.lower()
    if state.startswith("08") or any(k in low for k in ("connection to server", "could not connect", "connection refused",
                                                          "timeout expired", "could not translate host",
                                                          "server closed the connection", "connection failed")):
        return "資料庫連不上（詳細原因記在伺服器日誌）"
    if state.startswith(("22", "23")):   # 資料類錯誤會把值放在引號裡（例如 CAST 失敗），可拿來偷看資料
        msg = _QUOTED.sub('"…"', msg)
    msg = re.sub(r"\b(?:host|hostaddr|port)\s*[=:]\s*\S+", "", msg)
    return msg


def _app_name() -> str:
    """PostgreSQL application_name：semantic_mcp:<目前身分>（HTTP 模式來自 token，stdio 來自 SEMANTIC_USER）。"""
    user = None
    try:
        from .auth import current_user_name
        user = current_user_name()
    except Exception:  # noqa: BLE001  沒有 auth 模組或不在請求裡
        user = None
    user = user or os.environ.get("SEMANTIC_USER") or "anonymous"
    return ("semantic_mcp:" + re.sub(r"[^\w.@-]", "_", user))[:63]


AS_OF = "as_of"


def as_of_date(today: str | date | None = None) -> date:
    """基準日（T-012、D-037）：給的值 > SEMANTIC_TODAY > 系統日期。格式不對丟 ValueError。"""
    v = today if today is not None else (os.environ.get("SEMANTIC_TODAY") or None)
    if v is None:
        return date.today()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip())
    except ValueError as e:
        raise ValueError(f"基準日要是 YYYY-MM-DD：{v!r}（SEMANTIC_TODAY）") from e


def as_of_value(dialect: str, today: str | date | None = None):
    """:as_of 綁定的值：PostgreSQL 綁 date（date - date 得天數），其他方言綁 ISO 字串。"""
    d = as_of_date(today)
    return d if dialect == "postgresql" else d.isoformat()


def run(url: str, sql: str, params: dict | None = None, limit: int | None = None) -> tuple[list[str], list[tuple]]:
    """唯讀執行一段 SELECT。params 的值若是 list，會展開成 IN (...)。limit=0 代表只驗證、不取資料。
    SQL 用到 :as_of 而 params 沒給時，自動綁基準日（SEMANTIC_TODAY 或今天；T-012）。"""
    eng = engine(url)
    body = guard(sql, eng.dialect.name)
    params = dict(params or {})
    escaped = _escape_literal_colons(body)
    names = set(_PARAM.findall(re.sub(r"\\:[A-Za-z_][A-Za-z0-9_]*", "", escaped)))
    if AS_OF in names and AS_OF not in params:
        params[AS_OF] = as_of_value(eng.dialect.name)
    if limit is not None and limit >= 0 and eng.dialect.name == "postgresql":
        # LIMIT 下推（R-07）：psycopg 預設把整個結果抓到用戶端才 fetchmany；包成子查詢讓資料庫只送 limit 列。
        # 換行包住原 SQL：原 SQL 結尾若是 -- 註解也不會吃掉右括號
        escaped = f"SELECT * FROM (\n{escaped}\n) AS _q LIMIT {int(limit)}"
    stmt = text(escaped)
    binds = [bindparam(n, expanding=True) for n in names if isinstance(params.get(n), (list, tuple, set))]
    if binds:
        stmt = stmt.bindparams(*binds)
        params = {k: list(v) if isinstance(v, (set, tuple)) else v for k, v in params.items()}
    with eng.connect() as con:
        if eng.dialect.name == "postgresql":   # 誰在查：DBA 在 pg_stat_activity 看得到（交易內有效，rollback 後還原）
            con.execute(text("SELECT set_config('application_name', :n, true)"), {"n": _app_name()})
        if eng.dialect.name not in ("postgresql", "sqlite"):
            con = con.execution_options(stream_results=True)   # 其他方言用伺服器端游標，不整批緩衝
        res = con.execute(stmt, params)
        cols = list(res.keys())
        if limit is None:
            rows = res.fetchall()
        else:
            rows = res.fetchmany(limit) if limit > 0 else []
        con.rollback()
    return cols, [tuple(r) for r in rows]


# ------------------------------------------------------------ 方言差異（T-007：集中在這裡）

_COLUMNS_SQL = {
    "sqlite": ("SELECT m.name, p.name, p.type FROM sqlite_master m JOIN pragma_table_info(m.name) p "
               "WHERE m.type IN ('table', 'view') AND m.name NOT LIKE 'sqlite_%' ORDER BY m.name, p.cid"),
    "postgresql": ("SELECT table_name, column_name, data_type FROM information_schema.columns "
                   "WHERE table_schema = current_schema() ORDER BY table_name, ordinal_position"),
}


def dialect_of(url: str) -> str:
    """連線字串的方言名稱（postgresql、sqlite、mssql…）。"""
    return engine(url).dialect.name


class Tables(dict):
    """{小寫表名: [(欄位名, 型別)]}；real 是 {小寫表名: 資料庫裡的實際表名}（大小寫、空白照原樣，加引號時要用它）。"""

    def __init__(self):
        super().__init__()
        self.real: dict[str, str] = {}

    def add(self, table: str, col: str, typ: str) -> None:
        self.real.setdefault(table.lower(), table)
        self.setdefault(table.lower(), []).append((col, typ))


def columns(url: str) -> Tables:
    """實體表（含檢視）與欄位：{小寫表名: [(欄位名, 型別)]}，.real 查實際表名。
    PostgreSQL 讀 information_schema（目前 schema）；SQLite 讀 pragma_table_info；其他方言用 SQLAlchemy inspector。"""
    out = Tables()
    sql = _COLUMNS_SQL.get(dialect_of(url))
    if sql:
        for t, c, typ in run(url, sql)[1]:
            out.add(str(t), str(c), str(typ))
        return out
    insp = inspect(engine(url))
    for t in [*insp.get_table_names(), *insp.get_view_names()]:
        for c in insp.get_columns(t):
            out.add(t, c["name"], str(c["type"]))
        out.real.setdefault(t.lower(), t)
        out.setdefault(t.lower(), [])
    return out


def zero_rows_sql(sql: str) -> str:
    """只驗證能不能執行、不取資料的寫法（各方言都接受 WHERE 1 = 0；換行包住，結尾的 -- 註解不會吃掉右括號）。"""
    return f"SELECT * FROM (\n{clean(sql)}\n) q WHERE 1 = 0"


def quote(url: str, name: str) -> str:
    """依方言加上識別字引號（一律加，表名、欄位名裡的特殊字元也安全）。"""
    return engine(url).dialect.identifier_preparer.quote_identifier(name)


def sample_sql(url: str, table: str, cols: list[str], n: int) -> str:
    """抽樣前 n 列的 SELECT（限制列數的寫法依方言：LIMIT／TOP／FETCH FIRST）。"""
    d = dialect_of(url)
    body = f"{', '.join(quote(url, c) for c in cols)} FROM {quote(url, table)}"
    if d == "mssql":
        return f"SELECT TOP {int(n)} {body}"
    if d == "oracle":
        return f"SELECT {body} FETCH FIRST {int(n)} ROWS ONLY"
    return f"SELECT {body} LIMIT {int(n)}"


# ------------------------------------------------------------ 時間粒度與比較（T-011 compute 用；方言差異只在這裡）
# 回傳 sqlglot 運算式（D-037：compute 用 AST 組 SQL），產生 SQL 時再依方言輸出（例如 TimeToStr → to_char／strftime）。

GRAINS = ("day", "month", "quarter", "year")


def _date_positions(fmt: str) -> tuple[int, int, int]:
    """字串日期格式裡 YYYY、MM、DD 的位置（0 起算）；不是「年、月、日依序且位置固定」的格式就丟 ValueError。"""
    y, m, d = fmt.find("YYYY"), fmt.find("MM"), fmt.find("DD")
    if y < 0 or m < 0 or not (y < m and (d < 0 or m < d)):
        raise ValueError(f"日期格式 {fmt!r} 不能依字串比較期間（要年、月、日依序且位置固定，例如 YYYYMMDD、YYYY-MM-DD）")
    return y, m, d


def _num(n: int) -> exp.Expression:
    return exp.Literal.number(n)


def _quarter(year: exp.Expression, month: exp.Expression) -> exp.Expression:
    q = exp.Div(this=exp.Paren(this=exp.Add(this=exp.cast(month, "int"), expression=_num(2))), expression=_num(3),
                typed=True)
    return exp.DPipe(this=exp.DPipe(this=year, expression=exp.Literal.string("Q")), expression=exp.cast(q, "text"))


def time_bucket(col: exp.Expression, grain: str, fmt: str = "", base: str = "string") -> exp.Expression:
    """時間欄 → 粒度桶位運算式。桶位一律是字串：day=YYYYMMDD、month=YYYYMM、quarter=YYYYQn、year=YYYY。
    fmt 是字串日期的格式（例如 YYYYMMDD，用 substr 取位置）；base="date" 或沒有 fmt 代表資料庫的日期型別。"""
    if grain not in GRAINS:
        raise ValueError(f"不支援的時間粒度 {grain}；可用：{'、'.join(GRAINS)}")
    if base == "date" or not fmt:
        def f(p: str) -> exp.Expression:
            return exp.TimeToStr(this=col.copy(), format=exp.Literal.string(p))
        if grain == "quarter":
            return _quarter(f("%Y"), f("%m"))
        return f({"day": "%Y%m%d", "month": "%Y%m", "year": "%Y"}[grain])
    y, m, d = _date_positions(fmt)

    def sub(start: int, n: int) -> exp.Expression:
        return exp.Substring(this=col.copy(), start=_num(start + 1), length=_num(n))
    if grain == "year":
        return sub(y, 4)
    if grain == "quarter":
        return _quarter(sub(y, 4), sub(m, 2))
    month = exp.DPipe(this=sub(y, 4), expression=sub(m, 2))
    if grain == "month":
        return month
    if d < 0:
        raise ValueError(f"日期格式 {fmt!r} 沒有日，不能用 day 粒度")
    return exp.DPipe(this=month, expression=sub(d, 2))


def time_bound(dialect: str, d, fmt: str = "", base: str = "string"):
    """期間邊界或基準日（datetime.date）→ 綁定的參數值，用欄位原生格式（D-037：不對欄位套函式，索引仍可用）。
    字串日期依 fmt 排版；日期型別在 PostgreSQL 綁 date、其他方言綁 ISO 字串。"""
    if base == "date" or not fmt:
        return d if dialect == "postgresql" else d.isoformat()
    _date_positions(fmt)
    out = fmt.replace("YYYY", f"{d.year:04d}").replace("MM", f"{d.month:02d}")
    return out.replace("DD", f"{d.day:02d}") if "DD" in fmt else out


def null_safe_eq(a: exp.Expression, b: exp.Expression) -> exp.Expression:
    """兩邊都是 NULL 也算相等（PostgreSQL：IS NOT DISTINCT FROM；SQLite：IS）。"""
    return exp.NullSafeEQ(this=a, expression=b)

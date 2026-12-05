"""連線到原生系統，唯讀執行 SQL。參數一律是一組值，依方言展開（D-013）。

唯讀有三層，任一層失守其他層仍然擋得住（T-002 驗收發現的漏洞）：
1. 語法層：只接受「單一段」SELECT／WITH／UNION；多段語句、PRAGMA、ATTACH、VACUUM、DDL、DML 一律拒絕
2. 連線層：PostgreSQL 以 default_transaction_read_only=on 連線；SQLite 以 mode=ro 開檔
3. 交易層：每次執行後 rollback

另外擋下「讀得到伺服器檔案、拖住連線、連到別的資料庫」的函式（pg_read_file、pg_sleep、dblink、lo_import…），
PostgreSQL 連線加上 statement_timeout（預設 30 秒，環境變數 SEMANTIC_STATEMENT_TIMEOUT_MS）。
正式環境的帳號仍應是只有 SELECT 權限的一般角色，不可用 superuser（T-003 驗收發現開發用帳號是 superuser）。

方言差異只放在這個檔案（T-007）：連線方式（engine）、讀實體結構（columns）、識別字引號（quote）。
其他模組不得自己判斷是哪一種資料庫。
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlalchemy import bindparam, create_engine, inspect, text
from sqlalchemy.engine import Engine

from .entities import Source

_PARAM = re.compile(r"(?<!:):([A-Za-z_][A-Za-z0-9_]*)")
_READ_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)
_FORBIDDEN = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
              exp.Pragma, exp.Transaction, exp.Commit, exp.Rollback, exp.Set, exp.Into)
# 名稱以這些開頭的函式一律拒絕（全部小寫比對）
_DENY_FUNC_PREFIXES = ("pg_read", "pg_ls_", "pg_stat_file", "pg_sleep", "pg_file", "pg_logdir", "lo_", "dblink",
                       "set_config", "pg_terminate", "pg_cancel", "pg_reload", "pg_rotate", "pg_switch", "pg_create",
                       "pg_drop", "pg_advisory", "pg_promote", "pg_backup", "pg_start", "pg_stop", "pg_import",
                       "pg_notify", "pg_try_advisory", "query_to_xml", "table_to_xml", "cursor_to_xml", "database_to_xml",
                       "schema_to_xml", "load_extension", "readfile", "writefile", "fts3_tokenizer", "edit", "copy")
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
                raise RejectedSQL(f"查詢裡含有不允許的函式 {fname}（會讀伺服器檔案、佔住連線或連到別處）")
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


def url_for(src: Source, base: Path) -> str:
    if src.url_env and os.environ.get(src.url_env):
        return os.environ[src.url_env]
    if os.environ.get("SEMANTIC_ALLOW_DEV_URL", "1") == "0":
        # 正式環境：連線字串只能來自伺服器端的環境變數，不能用語意檔裡寫的 dev_url（任何人都能提案修改語意檔）
        raise RuntimeError(f"Source {src.id} 沒有連線：正式環境必須設定環境變數 {src.url_env or '(Source 未指定 url_env)'}")
    url = src.dev_url
    if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
        url = "sqlite:///" + str((base / url[len("sqlite:///"):]).resolve())
    if not url:
        raise RuntimeError(f"Source {src.id} 沒有連線：請設定環境變數 {src.url_env or '(未指定)'}")
    return url


@lru_cache(maxsize=None)
def engine(url: str) -> Engine:
    if url.startswith("sqlite:///"):
        path = url[len("sqlite:///"):]
        return create_engine(f"sqlite:///file:{path}?mode=ro&uri=true")
    if url.startswith("postgresql"):
        return create_engine(url, connect_args={
            "options": f"-c default_transaction_read_only=on -c statement_timeout={_timeout_ms()}"})
    return create_engine(url)


def run(url: str, sql: str, params: dict | None = None, limit: int | None = None) -> tuple[list[str], list[tuple]]:
    """唯讀執行一段 SELECT。params 的值若是 list，會展開成 IN (...)。limit=0 代表只驗證、不取資料。"""
    eng = engine(url)
    body = guard(sql, eng.dialect.name)
    params = dict(params or {})
    escaped = _escape_literal_colons(body)
    stmt = text(escaped)
    names = set(_PARAM.findall(re.sub(r"\\:[A-Za-z_][A-Za-z0-9_]*", "", escaped)))
    binds = [bindparam(n, expanding=True) for n in names if isinstance(params.get(n), (list, tuple, set))]
    if binds:
        stmt = stmt.bindparams(*binds)
        params = {k: list(v) if isinstance(v, (set, tuple)) else v for k, v in params.items()}
    with eng.connect() as con:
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


def columns(url: str) -> dict[str, list[tuple[str, str]]]:
    """實體表（含檢視）與欄位：{小寫表名: [(欄位名, 型別)]}。
    PostgreSQL 讀 information_schema（目前 schema）；SQLite 讀 pragma_table_info；其他方言用 SQLAlchemy inspector。"""
    out: dict[str, list[tuple[str, str]]] = {}
    sql = _COLUMNS_SQL.get(dialect_of(url))
    if sql:
        for t, c, typ in run(url, sql)[1]:
            out.setdefault(str(t).lower(), []).append((str(c), str(typ)))
        return out
    insp = inspect(engine(url))
    for t in [*insp.get_table_names(), *insp.get_view_names()]:
        out[t.lower()] = [(c["name"], str(c["type"])) for c in insp.get_columns(t)]
    return out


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

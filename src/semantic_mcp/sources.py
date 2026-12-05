"""連線到原生系統，唯讀執行 SQL。參數一律是一組值，依方言展開（D-013）。

唯讀有三層，任一層失守其他層仍然擋得住（T-002 驗收發現的漏洞）：
1. 語法層：只接受「單一段」SELECT／WITH／UNION；多段語句、PRAGMA、ATTACH、VACUUM、DDL、DML 一律拒絕
2. 連線層：PostgreSQL 以 default_transaction_read_only=on 連線；SQLite 以 mode=ro 開檔
3. 交易層：每次執行後 rollback
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.engine import Engine

from .entities import Source

_PARAM = re.compile(r"(?<!:):([A-Za-z_][A-Za-z0-9_]*)")
_READ_ROOTS = (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)
_FORBIDDEN = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
              exp.Pragma, exp.Transaction, exp.Commit, exp.Rollback, exp.Set, exp.Into)
_DIALECT = {"postgresql": "postgres", "sqlite": "sqlite", "mssql": "tsql", "mysql": "mysql", "oracle": "oracle"}


class RejectedSQL(ValueError):
    """不是單一段唯讀查詢，拒絕執行。"""


def clean(sql: str) -> str:
    """去掉結尾的分號與空白（包裝成子查詢前用）。"""
    return sql.strip().rstrip(";").rstrip()


def guard(sql: str, dialect: str = "postgresql") -> str:
    """確認是單一段唯讀查詢；不是就丟 RejectedSQL。回傳清理後的 SQL。"""
    body = clean(sql)
    probe = _PARAM.sub("NULL", body)  # :param 先換掉，讓解析器看得懂
    try:
        stmts = [s for s in sqlglot.parse(probe, read=_DIALECT.get(dialect, dialect)) if s is not None]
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
    return body


def url_for(src: Source, base: Path) -> str:
    if src.url_env and os.environ.get(src.url_env):
        return os.environ[src.url_env]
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
        return create_engine(url, connect_args={"options": "-c default_transaction_read_only=on"})
    return create_engine(url)


def run(url: str, sql: str, params: dict | None = None, limit: int | None = None) -> tuple[list[str], list[tuple]]:
    """唯讀執行一段 SELECT。params 的值若是 list，會展開成 IN (...)。limit=0 代表只驗證、不取資料。"""
    eng = engine(url)
    body = guard(sql, eng.dialect.name)
    params = dict(params or {})
    stmt = text(body)
    names = set(_PARAM.findall(body))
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

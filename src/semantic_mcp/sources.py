"""連線到原生系統，唯讀執行 SQL。參數一律是一組值，依方言展開（D-013）。"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

from sqlalchemy import bindparam, create_engine, event, text
from sqlalchemy.engine import Engine

from .entities import Source

_PARAM = re.compile(r"(?<!:):([A-Za-z_][A-Za-z0-9_]*)")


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
    eng = create_engine(url)
    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _ro(dbapi_con, _):  # 唯讀
            dbapi_con.execute("PRAGMA query_only = ON")
    return eng


def run(url: str, sql: str, params: dict | None = None, limit: int | None = None) -> tuple[list[str], list[tuple]]:
    """唯讀執行一段 SELECT。params 的值若是 list，會展開成 IN (...)。"""
    params = dict(params or {})
    stmt = text(sql)
    names = set(_PARAM.findall(sql))
    binds = [bindparam(n, expanding=True) for n in names if isinstance(params.get(n), (list, tuple, set))]
    if binds:
        stmt = stmt.bindparams(*binds)
        params = {k: list(v) if isinstance(v, (set, tuple)) else v for k, v in params.items()}
    eng = engine(url)
    with eng.connect() as con:
        if eng.dialect.name == "postgresql":
            con.exec_driver_sql("SET TRANSACTION READ ONLY")
        res = con.execute(stmt, params)
        cols = list(res.keys())
        rows = res.fetchmany(limit) if limit else res.fetchall()
        con.rollback()
    return cols, [tuple(r) for r in rows]

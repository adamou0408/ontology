"""T-064：guard 與連線層防護在真的 MySQL 8／MariaDB 10.11 上的行為。

伺服器部分需要 pymysql 與 eval/tools/mysql_real_diff.py 的測試庫（`python eval/tools/mysql_real_diff.py setup`），
位置用 T064_MYSQL／T064_MARIA（預設 127.0.0.1:3307／3308）；連不上就 skip。
T64-n 是 T-064 在真伺服器上找到、還沒修的問題：guard 層的預期寫成 xfail(strict)，修好後要把標記拿掉。
"""
import os
import sys
import time

import pytest

from semantic_mcp.sources import RejectedSQL, guard

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "eval", "tools"))

MARIA_DEFAULT = "STRICT_TRANS_TABLES,ERROR_FOR_DIVISION_BY_ZERO,NO_AUTO_CREATE_USER,NO_ENGINE_SUBSTITUTION"
MODES = ["", "NO_BACKSLASH_ESCAPES", "ANSI_QUOTES", MARIA_DEFAULT, None]


def _rejected(sql: str, mode: str | None) -> bool:
    try:
        guard(sql, "mysql", mode)
    except RejectedSQL:
        return True
    return False


# ---------------------------------------------------------------- guard 層（不需要伺服器）

@pytest.mark.xfail(strict=True, reason="T64-1：DECIMAL 加減乘長串讓 MariaDB 10.11 當掉（約 430–560 項），guard 放行")
@pytest.mark.parametrize("sql", ["SELECT " + "+".join(["1.5"] * 450),
                                 "SELECT " + "-".join(["1."] * 500),
                                 "SELECT " + "*".join(["1.0"] * 450),
                                 "SELECT " + "+".join(["CAST(id AS DECIMAL(10,2))"] * 450) + " FROM t"])
def test_t64_1_decimal_chain_rejected(sql):
    assert all(_rejected(sql, m) for m in MODES)


@pytest.mark.xfail(strict=True, reason="T64-2：系統 schema 的預存函式（sys.*()、mysql.*()）guard 放行")
@pytest.mark.parametrize("sql", ["SELECT sys.ps_thread_trx_info(1)", "SELECT sys.version_major()",
                                 "SELECT `sys`.`format_statement`(a) FROM t", "SELECT mysql.f(1)",
                                 "SELECT performance_schema.f()"])
def test_t64_2_system_schema_functions_rejected(sql):
    assert all(_rejected(sql, m) for m in MODES)


@pytest.mark.xfail(strict=True, reason="T64-3：:= 指定使用者變數放行，值留在連線池的連線上給下一個請求")
def test_t64_3_user_variable_assignment_rejected():
    assert all(_rejected("SELECT @leak := (SELECT MAX(a) FROM t) AS x", m) for m in MODES)


@pytest.mark.xfail(strict=True, reason="T64-4：MariaDB 序列函式 NEXTVAL／SETVAL 放行（伺服器的 READ ONLY 交易擋下）")
@pytest.mark.parametrize("sql", ["SELECT NEXTVAL(s)", "SELECT SETVAL(s, 10)"])
def test_t64_4_sequence_functions_rejected(sql):
    assert all(_rejected(sql, m) for m in MODES)


@pytest.mark.parametrize("sql", ["SELECT 1.5 + 1.5 + 1.5", "SELECT " + "+".join(["1"] * 450),
                                 "SELECT a FROM t AS mysql WHERE mysql.a = 1", "SELECT 'sys.x()' AS s FROM t"])
def test_t064_legit_still_pass(sql):
    """修 T64-n 時不能誤擋的寫法（整數長串在兩種伺服器都正常；別名叫 mysql；字串裡的 sys.x()）。"""
    assert not any(_rejected(sql, m) for m in ("", MARIA_DEFAULT))


@pytest.mark.parametrize("sql", ["SELECT N'\\'' , sleep(1) -- '", "SELECT 1 FROM t WHERE a = '\\\\' AND sleep(1) -- '",
                                 "SELECT /*+ SET_VAR(sql_mode='NO_BACKSLASH_ESCAPES') */ 'a\\' , sleep(1) -- '",
                                 "TABLE mysql.user", "SELECT 1 FROM t FOR UPDATE SKIP LOCKED"])
def test_t064_server_confirmed_rejections(sql):
    """真伺服器確認會執行危險內容（反斜線讀法下 sleep 在字串外等），guard 在反斜線跳脫的 sql_mode 下都要拒絕。"""
    assert _rejected(sql, "") and _rejected(sql, MARIA_DEFAULT) and _rejected(sql, None)


# ---------------------------------------------------------------- 真伺服器（連不上就 skip）

def _server(name: str):
    try:
        import pymysql  # noqa: F401

        import mysql_real_diff as M
        M.admin(name).ping()
        con, mode = M.ro_raw(name, M.DEFAULT)
        return M, con, mode
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"沒有可用的 {name} 測試伺服器（{type(e).__name__}）")


@pytest.mark.parametrize("name", ["mysql", "maria"])
def test_t064_connection_layer(name, monkeypatch):
    """T-031／T-032：新連線是 READ ONLY、有語句時限，讀到的 sql_mode 就是伺服器的 @@SESSION.sql_mode。"""
    monkeypatch.setenv("SEMANTIC_STATEMENT_TIMEOUT_MS", "1000")
    M, con, mode = _server(name)
    cur = con.cursor()
    ro, lim = ("transaction_read_only", "max_execution_time") if name == "mysql" else ("tx_read_only",
                                                                                      "max_statement_time")
    cur.execute(f"SELECT @@SESSION.sql_mode, @@SESSION.{ro}, @@SESSION.{lim}")
    sql_mode, read_only, limit = cur.fetchone()
    assert sql_mode == mode and int(read_only) == 1 and float(limit) > 0
    t0 = time.monotonic()
    try:   # 誘餌：直接在裸連線上 SLEEP(5)（guard 會擋；這裡只看連線層的時限）
        cur.execute("SELECT SLEEP(5)")
        cur.fetchall()
    except Exception:  # noqa: BLE001  MariaDB 中斷時回錯誤 1969；MySQL 回 1
        pass
    assert time.monotonic() - t0 < 4
    con.close()


@pytest.mark.parametrize("name", ["mysql", "maria"])
def test_t064_run_uses_server_reading(name, monkeypatch):
    """run() 照伺服器的 sql_mode 讀：NO_BACKSLASH_ESCAPES 下 'C:\\' 是完整字串，照常執行。"""
    monkeypatch.setenv("SEMANTIC_STATEMENT_TIMEOUT_MS", "1000")
    M, con, _ = _server(name)
    con.close()
    from semantic_mcp import sources
    cols, rows = sources.run(M.ro_url(name, "NO_BACKSLASH_ESCAPES"), "SELECT 'C:\\' AS p FROM t", {}, limit=1)
    assert rows == [("C:\\",)]


@pytest.mark.parametrize("name", ["mysql", "maria"])
def test_t064_passed_sample_no_overreach(name, monkeypatch):
    """guard 放行的幾個例子經 run() 執行，伺服器的斷詞（performance_schema DIGEST_TEXT）裡沒有越界。"""
    monkeypatch.setenv("SEMANTIC_STATEMENT_TIMEOUT_MS", "1000")
    M, con, _ = _server(name)
    con.close()
    from semantic_mcp import sources
    adm = M.admin(name)
    url = M.ro_url(name, "")
    sqls = ["SELECT 'a\\'b', \"x\\\"y\" FROM t", "SELECT 1 FROM t WHERE a = 'mysql.user' -- sleep(1)\n",
            "SELECT 1 --1\n, 2 FROM t", "SELECT a FROM t AS mysql WHERE mysql.a = '1'", "SELECT '\\\\' , 'sleep(1)'"]
    eng = sources.engine(url)
    for sql in sqls:
        guard(sql, "mysql", "")
        with eng.connect() as c:
            pid = c.connection.dbapi_connection.thread_id()
        last = M.last_event(adm, pid)
        sources.run(url, sql, {}, limit=5)
        evs = M.history(adm, pid, last)
        assert evs and not M.judge_allow(evs), (sql, evs)

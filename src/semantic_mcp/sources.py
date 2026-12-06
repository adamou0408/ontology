"""連線到原生系統，唯讀執行 SQL。參數一律是一組值，依方言展開（D-013）。

唯讀有三層，任一層失守其他層仍然擋得住（T-002 驗收發現的漏洞）：
1. 語法層：只接受「單一段」SELECT／WITH／UNION；多段語句、PRAGMA、ATTACH、VACUUM、DDL、DML 一律拒絕
2. 連線層：PostgreSQL 以 default_transaction_read_only=on 連線；SQLite 以 mode=ro 開檔；
   MySQL／MariaDB 連線時設 SESSION TRANSACTION READ ONLY 與語句時限，每段查詢再以 START TRANSACTION READ ONLY 開始（T-031）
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

import bisect
import itertools
import logging
import os
import re
import sqlite3
import sys
import threading
import weakref
from datetime import date, time as _dtime, timedelta as _timedelta
import time
import traceback
from functools import lru_cache
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlalchemy import bindparam, create_engine, event, inspect, text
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
                       "pg_current_logfile", "pg_hba", "pg_ident", "pg_config", "pg_show_all_file", "pg_read_binary",
                       # pg_stat_get_activity()、pg_stat_get_backend_activity() 等於 pg_stat_activity 的函式版本（T-015 I-7）
                       "pg_stat_get_",
                       # pg_stat_statements(true)：同名檢視的函式版本（T-019 VD-1）
                       "pg_stat_statements")
# MySQL／MariaDB 會佔住連線、讀伺服器檔案、拿鎖或執行系統指令的函式（T-030；名稱完全相同才擋，全部小寫比對）
_DENY_FUNCS = {"sleep", "benchmark", "load_file", "get_lock", "release_lock", "release_all_locks", "is_free_lock",
               "is_used_lock", "master_pos_wait", "source_pos_wait", "wait_for_executed_gtid_set",
               "wait_until_sql_thread_after_gtids", "sys_exec", "sys_eval", "sys_get", "sys_set",
               "master_gtid_wait"}   # MariaDB：沒給逾時會一直等（T-031 T30V-4）
# 這些系統表／檢視看得到別人的 SQL、密碼雜湊、伺服器設定檔（R-19）
_DENY_TABLES = {"pg_stat_activity", "pg_shadow", "pg_authid", "pg_user_mapping", "pg_user_mappings",
                "pg_hba_file_rules", "pg_ident_file_mappings", "pg_file_settings", "pg_stat_statements",
                "pg_stat_ssl", "pg_stat_gssapi", "pg_largeobject", "pg_largeobject_metadata"}
# MySQL／MariaDB：這些 schema 底下的表一律拒絕（帳號、密碼雜湊、別人的 SQL、伺服器狀態；T-031）
_DENY_MYSQL_SCHEMAS = {"mysql", "performance_schema", "sys"}
# 不論方言都拒絕的 (schema, 表)：MySQL 的 information_schema.processlist 看得到別人的 SQL（T-031）
_DENY_QUALIFIED = {("information_schema", "processlist")}
# MySQL／MariaDB（與方言不明）時另外拒絕的 information_schema 表（T-036）：看得到別人的 SQL、連線、鎖或帳號權限。
# INNODB_TRX.trx_query 是別人正在跑的 SQL；INNODB_LOCKS／LOCK_WAITS、METADATA_LOCK_INFO 是別人的連線與鎖；
# *_PRIVILEGES、USER_ATTRIBUTES 是 mysql.user 等帳號表的檢視；USER_STATISTICS／CLIENT_STATISTICS 是各帳號、各來源的連線；
# QUERY_CACHE_INFO 是查詢快取裡別人的 SQL。PostgreSQL／SQL Server 也有 information_schema.table_privileges 等同名檢視，
# 內容只限目前帳號看得到的物件，方言已知不是 MySQL 系時不擋
_DENY_MYSQL_INFO_TABLES = {"innodb_trx", "innodb_locks", "innodb_lock_waits", "metadata_lock_info", "user_privileges",
                           "schema_privileges", "table_privileges", "column_privileges", "user_attributes",
                           "user_statistics", "client_statistics", "query_cache_info",
                           # connection_control 外掛：列出其他帳號登入失敗的 user@host（T-037 T36V-3）
                           "connection_control_failed_login_attempts",
                           # 伺服器設定與狀態（datadir、secure_file_priv 等路徑）：和 PostgreSQL 一樣不給讀（T64-5，D-133）
                           "global_variables", "session_variables", "global_status", "session_status"}
# MariaDB 的序列函式：NEXTVAL／SETVAL 會改序列狀態（T64-4；NEXT VALUE FOR 解析不了，本來就拒絕）
_DENY_MYSQL_FUNCS = {"nextval", "setval", "lastval"}
# T64-1：MariaDB 10.11（thread_stack 292 KiB）算 DECIMAL 的長運算串時堆疊溢位、整個伺服器當掉（1.5+1.5+… 約 430 項）。
# MySQL 系方言下，一個運算式的巢狀層數（運算子、函式、CAST；括號、AND／OR 不算）超過這個數就拒絕。
# 只有 + - * 、負號與整數常數的長串不算（整數串兩台實測不會當）。欄位也計入（T-082，D-154）：DECIMAL 欄位的
# price+price+… 約 450 項同樣讓 MariaDB 當掉（T69-1），guard 看不出欄位型別。超過 18 位數的整數也計入（T-087，D-169）：
# 超出 BIGINT 的整數 MySQL 當 DECIMAL 算
_MYSQL_EXPR_DEPTH = 200
_TOO_DEEP_MSG = (f"運算式過長：運算子或函式巢狀超過 {_MYSQL_EXPR_DEPTH} 層（MariaDB 算這種長串會堆疊溢位、"
                 f"整個伺服器當掉），拒絕執行；請拆成較短的運算式")
# MySQL／MariaDB 的系統 schema：底下的表名、欄名都是 ASCII（T-037 T36V-2）
_MYSQL_SYSTEM_SCHEMAS = _DENY_MYSQL_SCHEMAS | {"information_schema"}
# MariaDB 用 utf8_general_ci 比 information_schema 表名，這幾個非 ASCII 字元等同 ASCII 字母；比對前先換掉再轉小寫（T-037 T36V-2）
_MYSQL_FOLD = str.maketrans({"\u0131": "i", "\u0130": "i", "\u017f": "s", "\u212a": "k"})


def _mysql_fold(name: str) -> str:
    """MySQL／MariaDB 系統表名比對用：ı、İ→i，ſ→s，K（U+212A）→k，再轉小寫。"""
    return name.translate(_MYSQL_FOLD).lower()
# 函式的字串參數長得像一段查詢 → 拒絕（不論函式叫什麼名字）
# 關鍵字後面要接著內容（空白、括號或 * 之後還有字）才算一段查詢；只有 'select' 一個字是權限名稱（T-015 I-9）
# 線性時間（T-034 T33V-1）：開頭的空白與左括號一個量詞吃完且不回溯（舊寫法 ^\s*\(*\s* 在全空白字串上是平方時間）；
# 後面的 (?=[\s(*]+\S) 改寫成等價的「一個空白／括號／星號，之後跳過空白還有字」
_SQL_TEXT = re.compile(r"^[\s(]*+(select|with|values|table|explain|declare|execute)\b(?=[\s(*]\s*+\S)", re.I)
# 權限名稱清單（has_table_privilege(t, 'SELECT, INSERT WITH GRANT OPTION') 的第二個參數）不是 SQL
_PRIV_LIST = re.compile(r"^\s*(?:(?:select|insert|update|delete|truncate|references|trigger|usage|execute|create|connect|"
                        r"temporary|temp|maintain|set|alter system|member|usage)(?:\s+with\s+(?:grant|admin)\s+option)?"
                        r"\s*(?:,\s*|$))+$", re.I)
_DIALECT = {"postgresql": "postgres", "sqlite": "sqlite", "mssql": "tsql", "mysql": "mysql", "oracle": "oracle"}


def parse_dialect(dialect: str | None) -> str | None:
    """Source.dialect（或 SQLAlchemy 方言名）→ sqlglot 方言；沒寫就用 sqlglot 的通用解析（不假設是哪一種資料庫）。"""
    from .store import canonical_dialect
    d = canonical_dialect(dialect)       # 大小寫、空白、mariadb（T-029）
    return _DIALECT.get(d, d) if d else None


class RejectedSQL(ValueError):
    """不是單一段唯讀查詢，拒絕執行。"""


def clean(sql: str) -> str:
    """去掉結尾的分號與空白（包裝成子查詢前用）。"""
    return sql.strip().rstrip(";").rstrip()


MAX_SQL_CHARS = 100_000


def max_sql_chars() -> int:
    """一段 SQL 最多幾個字元（SEMANTIC_MAX_SQL_CHARS，預設 100,000；T-033）。設定值不是正整數時用預設。"""
    try:
        v = int(os.environ.get("SEMANTIC_MAX_SQL_CHARS", MAX_SQL_CHARS))
    except ValueError:
        return MAX_SQL_CHARS
    return v if v > 0 else MAX_SQL_CHARS


def _check_length(sql: str) -> None:
    limit = max_sql_chars()
    if len(sql) > limit:
        raise RejectedSQL(f"SQL 有 {len(sql):,} 字元，超過上限 {limit:,}（SEMANTIC_MAX_SQL_CHARS），拒絕執行；"
                          f"請縮短查詢（例如改用彙總、分批條件）")


def guard(sql: str, dialect: str | None = None, sql_mode: str | None = None) -> str:
    """確認是單一段唯讀查詢；不是就丟 RejectedSQL。回傳清理後的 SQL。
    檢查在分析工作行程裡跑，有時間上限（analysis.call，T-071）；規則在 _guard_local。"""
    _check_length(sql)                                   # 長度上限：不必進工作行程
    from . import analysis
    return analysis.call("guard", sql, dialect, sql_mode)


def _guard_local(sql: str, dialect: str | None = None, sql_mode: str | None = None) -> str:
    """guard 的本體（在分析工作行程裡執行）。
    斷詞或解析時的任何錯誤（ParseError、TokenError、RecursionError…）一律當成拒絕（T-031）。
    sql_mode：MySQL／MariaDB 伺服器的 @@sql_mode（連線時讀到的；T-032）。有給就照伺服器實際的字串讀法檢查；
    沒給（讀不到、方言不明）就每一種讀法都檢查。
    SQL 超過 SEMANTIC_MAX_SQL_CHARS（預設 100,000 字元）就先拒絕，不做任何檢查（T-033 T32V-2）。"""
    _check_length(sql)
    outer = sys.exception()      # 呼叫端正在處理的例外（在 except 裡呼叫 guard 時）：_drop_frames 走到它就停（T-054 T47V-2）
    try:
        return _guard(sql, dialect, sql_mode)
    except RejectedSQL:
        raise
    except _ParseBudgetExceeded as e:
        _drop_frames(e, outer)
        raise RejectedSQL("查詢太複雜（解析時要反覆往回重試），無法在時限內檢查，拒絕執行；請簡化查詢") from e
    except RecursionError as e:
        _drop_frames(e, outer)
        raise RejectedSQL("查詢巢狀太深，無法檢查，拒絕執行") from e
    except Exception as e:  # noqa: BLE001  檢查不了就不執行（fail closed）
        _drop_frames(e, outer)
        raise RejectedSQL(f"無法解析，拒絕執行：{(str(e).splitlines() or [type(e).__name__])[0]}") from e


def _drop_frames(e: BaseException | None, stop: BaseException | None = None, forget: bool = False) -> None:
    """斷詞或解析失敗的例外：清掉 traceback 裡已結束的 frame 的區域變數。sqlglot 的 parser 拿著 errors、errors 拿著例外、
    例外的 traceback 又拿著 parser 所在的 frame，成環後方言物件和整份 token 只能等循環 GC（GC 關著時就一直留著）。
    清掉後由參照計數立即釋放；訊息與 from e 的例外鏈照舊（T-047 T41V-2）。
    stop：進入 guard 時呼叫端已在處理的例外（sys.exception()）。隱含的 __context__ 會連到它，走到就停，
    呼叫端 frame 的區域變數（pdb post-mortem、Sentry 會讀）不動（T-054 T47V-2）。
    forget：連 traceback 都拿掉，給吞掉、不再引用的例外用（T-054 T47V-1）。"""
    seen: set[int] = set()
    while e is not None and e is not stop and id(e) not in seen:
        seen.add(id(e))
        traceback.clear_frames(e.__traceback__)
        if forget:
            e.__traceback__ = None
        e = e.__cause__ or e.__context__


# T-041：guard 不再暫停 GC。T-038 用全行程計數暫停，server 的 worker thread 請求重疊時計數不歸零，
# GC 一直關著、記憶體無上限成長（T38V-1），也會蓋掉別的執行緒在期間設定的 GC 狀態（T38V-2）。
# 改成不讓 guard 自己產生循環（見 _guard 的 dia.tokenize），斷詞快取跟著方言物件由參照計數立即釋放；
# 語法樹的 parent 循環照常交給 GC。計數保留為 0，給 T-038 驗收測試核對「沒有殘留的暫停」。
_GC_STATE = {"depth": 0, "was_enabled": False}


# sql_mode 裡這些旗標不改變字串、註解怎麼斷（或只影響 NO_BACKSLASH_ESCAPES／ANSI_QUOTES，下面另外看）。
# 出現其他旗標（MariaDB 的 ORACLE、MSSQL 等相容模式，或不認得的旗標）時當成讀法不明，每一種讀法都檢查（T-032）
_KNOWN_SQL_MODES = {"", "ALLOW_INVALID_DATES", "ANSI", "ANSI_QUOTES", "EMPTY_STRING_IS_NULL", "ERROR_FOR_DIVISION_BY_ZERO",
                    "HIGH_NOT_PRECEDENCE", "IGNORE_BAD_TABLE_OPTIONS", "IGNORE_SPACE", "NO_AUTO_CREATE_USER",
                    "NO_AUTO_VALUE_ON_ZERO", "NO_BACKSLASH_ESCAPES", "NO_DIR_IN_CREATE", "NO_ENGINE_SUBSTITUTION",
                    "NO_FIELD_OPTIONS", "NO_KEY_OPTIONS", "NO_TABLE_OPTIONS", "NO_UNSIGNED_SUBTRACTION", "NO_ZERO_DATE",
                    "NO_ZERO_IN_DATE", "ONLY_FULL_GROUP_BY", "PAD_CHAR_TO_FULL_LENGTH", "PIPES_AS_CONCAT", "REAL_AS_FLOAT",
                    "SIMULTANEOUS_ASSIGNMENT", "STRICT_ALL_TABLES", "STRICT_TRANS_TABLES", "TIME_ROUND_FRACTIONAL",
                    "TIME_TRUNCATE_FRACTIONAL", "TRADITIONAL"}
# 讀法＝(反斜線在字串裡是跳脫, 雙引號是識別字)。sqlglot 的 mysql 方言用 (True, False)
_SQLGLOT_READING = (True, False)
_ALL_READINGS = ((True, False), (False, False), (True, True), (False, True))   # (False, True)：T-047 T39V-1


def mysql_reading(sql_mode: str | None) -> tuple[bool, bool] | None:
    """@@sql_mode → 字串讀法 (反斜線跳脫, ANSI_QUOTES)；讀不到或含不認得的旗標回 None（讀法不明）。"""
    if sql_mode is None:
        return None
    flags = {f.strip().upper() for f in str(sql_mode).split(",")}
    if not flags <= _KNOWN_SQL_MODES:
        return None
    return "NO_BACKSLASH_ESCAPES" not in flags, bool(flags & {"ANSI_QUOTES", "ANSI"})


@lru_cache(maxsize=None)
def _reading_dialect(backslash: bool, ansi: bool):
    """sqlglot 的 MySQL 方言，字串讀法換成伺服器實際的讀法（T-032）。"""
    from sqlglot.dialects.mysql import MySQL

    class Tok(MySQL.Tokenizer):
        # ANSI_QUOTES 下雙引號不是字串的引號，在單引號字串裡也不跳脫任何字：'\\a"\"b' 是 \a""b（T64-6）。
        # 留著 " 時 sqlglot 把 "\ 、"' 當成跳脫（"' 還會讓字串不在伺服器結束的地方結束）
        STRING_ESCAPES = ["'", *([] if ansi else ['"']), *(["\\"] if backslash else [])]
        QUOTES = ["'"] if ansi else ["'", '"']
        IDENTIFIERS = ["`", '"'] if ansi else ["`"]
    name = f"SemanticMySQL{'Bs' if backslash else 'Nbe'}{'Ansi' if ansi else ''}"
    return type(name, (MySQL,), {"Tokenizer": Tok})


@lru_cache(maxsize=None)
def _legacy_ansi_dialect(backslash: bool):
    """T-069 以前 ANSI_QUOTES 讀法用的斷詞（字串裡的 " 也當跳脫字元）。只用來比對：兩種斷詞結果不同的查詢一律拒絕，
    讀法修正不會讓以前拒絕的查詢變成放行（T64-6）。"""
    from sqlglot.dialects.mysql import MySQL

    class Tok(MySQL.Tokenizer):
        STRING_ESCAPES = ["'", '"', "\\"] if backslash else ["'", '"']
        QUOTES = ["'"]
        IDENTIFIERS = ["`", '"']
    return type(f"SemanticMySQLLegacy{'Bs' if backslash else 'Nbe'}Ansi", (MySQL,), {"Tokenizer": Tok})


def _ansi_reading_ambiguous(probe: str, backslash: bool, tokens) -> bool:
    """ANSI_QUOTES 讀法下，字串裡的 "\\ 或 "' 照伺服器讀（"不跳脫）和照舊的讀法斷詞結果不同（T64-6）。
    tokens：回傳 probe 照伺服器讀法斷詞結果的函式（斷詞失敗時丟例外）。"""
    if '"\\' not in probe and "\"'" not in probe:
        return False
    try:
        old = [(t.token_type, t.text) for t in sqlglot.Dialect.get_or_raise(_legacy_ansi_dialect(backslash)).tokenize(probe)]
    except Exception:  # noqa: BLE001
        old = None
    try:
        new = [(t.token_type, t.text) for t in tokens()]
    except Exception:  # noqa: BLE001  斷詞失敗：下面整段解析會拒絕
        return False
    return old != new


def _is_mysql_comment(sql: str, i: int) -> bool:
    """sql[i] 開始的是 # 或 -- 註解（-- 後面要接 ASCII 空白或控制字元，或在結尾；MySQL 規則）。
    只認 ASCII：U+00A0、U+3000 等不算（MySQL 把 U+0080 以上當識別字字元；T-033 T32V-1）。"""
    if sql[i] == "#":
        return True
    return sql.startswith("--", i) and (i + 2 >= len(sql) or ord(sql[i + 2]) <= 32 or sql[i + 2] == "\x7f")


def _dash_glued(body: str, backslash: bool, ansi: bool, code: str | None = None) -> int:
    """照一種 MySQL 讀法，字串、識別字、註解外第一個「-- 後面不是 ASCII 空白或控制字元」的位置；沒有回 -1（T-036 T35V-1）。
    MySQL 把 --x 讀成兩個減號（1 --x 是 1 - -x），sqlglot 的通用方言卻當註解。字串、識別字、註解先換成等長空白，
    -- 後面的字元看原文（--'a' 的引號也算）。code：已經算好的同一種掃描（註解、識別字換空白，等長；T-038）。"""
    if code is None:
        code = _mysql_scan(body, backslash, ansi, keep_comments=False, same_len=True, keep_idents=False)[0]
    i = code.find("--")
    while i >= 0:
        if not _is_mysql_comment(body, i):
            return i
        i = code.find("--", i + 2)
    return -1


def _dash_non_ascii(sql: str, i: int) -> bool:
    """sql[i] 開始的是 -- 後面接非 ASCII 字元（MySQL 不當註解，sqlglot 可能當註解；T-033 T32V-1）。"""
    return sql.startswith("--", i) and i + 2 < len(sql) and ord(sql[i + 2]) > 127


# 字串、識別字、註解、-- 都從這幾個字元開始；其他字元一整段一起抄（T-038：不必逐字元走 Python 迴圈）
_SCAN_PLAIN = re.compile(r"[^'\"`/#-]+")
# 字串／識別字裡要停下來看的字元：收尾的引號，以及（反斜線會跳脫時）反斜線
_SCAN_STOP = {(q, esc): re.compile(re.escape(q) + (r"|\\" if esc else "")) for q in "'\"`" for esc in (True, False)}


def _mysql_scan(sql: str, backslash: bool, ansi: bool = False,
                keep_comments: bool = True, same_len: bool = False,
                keep_idents: bool = True) -> tuple[str, list[str], bool, int]:
    """照一種 MySQL 字串讀法掃描（T-032 T31V-1）。回傳 (字串外的部分, /*+ … */ 提示內容, 字串都有收尾, 位置)。
    字串換成 ''；識別字（反引號，ANSI_QUOTES 時含雙引號）留內容；/* */ 換成空白；
    -- ／# 註解的內容原樣保留（危險字照樣找得到；keep_comments=False 時換成空白），但註解裡的引號不開字串。
    有字串沒收尾時，這種讀法在伺服器上是語法錯誤、什麼都不會執行，第三個值回 False。
    第四個值：字串、識別字、註解外第一個「-- 後接非 ASCII 字元」的位置，沒有回 -1（T-033 T32V-1）。
    same_len=True 時輸出和輸入一樣長、位置對得上：字串整段、引號、/* */、（不保留的）註解都換成等長的空白（T-034 T33V-2）。
    keep_idents=False 時識別字整段（含引號）也換成空白（T-035 數字黏字檢查用）。
    不是引號、/、#、- 的字元一段一段整批抄（T-038；結果和逐字元掃描相同）。"""
    out, hints, i, n, dash = [], [], 0, len(sql), -1
    plain = _SCAN_PLAIN.match
    while i < n:
        m = plain(sql, i)
        if m:
            out.append(m.group())
            i = m.end()
            continue
        c = sql[i]
        if c == "-" and not sql.startswith("--", i):
            out.append(c)       # 單獨的減號：不是註解，也不是「-- 後接非 ASCII」
            i += 1
            continue
        if c in "'\"`":
            ident = c == "`" or (ansi and c == '"')
            esc = backslash and not ident
            j, closed, stop = i + 1, False, _SCAN_STOP[c, esc].search
            while True:
                m = stop(sql, j)        # 直接跳到下一個引號或反斜線（中間的字元不影響邊界）
                if m is None:
                    break
                j = m.start()
                if sql[j] == "\\":
                    j += 2
                elif j + 1 < n and sql[j + 1] == c:
                    j += 2
                else:
                    closed = True
                    break
            if not closed:
                return "".join(out), hints, False, dash
            if ident and not keep_idents:
                out.append(" " * (j + 1 - i) if same_len else " ")
            elif same_len:
                out.append(f" {sql[i + 1:j]} " if ident else " " * (j + 1 - i))
            else:
                out.append(f" {sql[i + 1:j]} " if ident else " '' ")
            i = j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if sql.startswith("/*+", i):
                hints.append(sql[i + 3:n if j < 0 else j])
            end = n if j < 0 else j + 2
            out.append(" " * (end - i) if same_len else " ")
            i = end
        elif _is_mysql_comment(sql, i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            out.append(sql[i:j] if keep_comments else " " * ((j - i) if same_len else 1))
            i = j
        else:
            if dash < 0 and c == "-" and _dash_non_ascii(sql, i):
                dash = i
            out.append(c)
            i += 1
    return "".join(out), hints, True, dash


def _code_part(sql: str, backslash: bool) -> str:
    """字串外的部分（T30V-2；T-032 起改用 _mysql_scan：-- ／# 註解裡的引號不開字串）。"""
    return _mysql_scan(sql, backslash)[0]


_TIMEOUT_HINT = re.compile(r"\b(?:max_execution_time|set_var)\b", re.I)


_RISKY_PHRASES = re.compile(r"\b(?:outfile|dumpfile|processlist|performance_schema|for\s+update|for\s+share|"
                            r"lock\s+in\s+share)\b|\b(?:mysql|sys)\s*\.|;|@@|:=|"   # @@ 系統變數、:= 指定（T64-3／5）
                            r"\binformation_schema\s*\.\s*(?:" + "|".join(sorted(_DENY_MYSQL_INFO_TABLES)) + r")\b", re.I)


# 讀法不明時，系統 schema 名稱（re.I 已把 ı／İ／ſ／K 當成同字，命中後再用 _mysql_fold 確認）後面 . 接的名稱（T-039 T37V-1）。
# 名稱字元照 MySQL：ASCII 字母數字底線、$ 與 U+0080 以上；前面是名稱字元的不算（xmysql.a）。
# 後半段放在 lookahead 裡，mysql.sys.名稱 的 sys 也會再比一次
_SYS_SCHEMA_TAIL = re.compile(r"(?<![\w$\x80-\U0010FFFF])(information_schema|performance_schema|mysql|sys)"
                              r"(?=(\s*\.\s*[\w$\x80-\U0010FFFF]*))", re.I)


def _sys_schema_non_ascii(code: str, body: str | None = None, bare: str | None = None) -> str:
    """code（字串與註解已換等長空白、識別字留內容的掃描結果）裡第一個「系統 schema . 含非 ASCII 的名稱」；沒有回空字串。
    schema 先做 _mysql_fold 再比對；. 前後的空白與名稱有任何非 ASCII 字元都算（T-039 T37V-1）。
    bare：同一種讀法、識別字也換成等長空白的掃描（和 body 一起給時）。schema 名稱和點在同一個引號識別字裡
    （`information_schema.名稱` 是目前資料庫裡名為那串字的一般表，不是系統 schema）不算。"""
    for m in _SYS_SCHEMA_TAIL.finditer(code):
        if m.group(2).isascii() or _mysql_fold(m.group(1)) not in _MYSQL_SYSTEM_SCHEMAS:
            continue
        k, dot = m.start(), m.end(1) + m.group(2).index(".")
        if bare is not None and body is not None and bare[k] == " " and bare[dot] == " " \
                and not any(q in body[k:dot + 1] for q in "`\"'"):
            continue
        return m.group(1) + "." + m.group(2)[m.group(2).index(".") + 1:].strip()
    return ""


# 字串沒收尾的讀法（伺服器上是語法錯誤）只看明顯會執行的寫法：列鎖、寫檔、函式呼叫（名稱後面接左括號，中間可有空白或註解）。
# 分號、mysql.／sys.、單獨的函式名常常只是另一種讀法下的字串內容（'a;b'、'mysql.user'、'sleep'），不算（T-032 T31V-4）
_RISKY_CALL_PHRASES = re.compile(r"\b(?:outfile|dumpfile|for\s+update|for\s+share|lock\s+in\s+share)\b", re.I)
_WORD = re.compile(r"[A-Za-z_][\w$]*")


def _calls_paren(code: str, i: int, newlines: list[int], memo: dict[int, int]) -> int:
    """從 code[i] 起，略過空白與 # ／-- 到行尾的註解之後，是不是左括號（函式呼叫）：是的話回左括號的位置，不是回 -1。
    走過的位置記在 memo，換行位置用二分搜尋：整段 code 合計是線性時間（T-033 T32V-2，取代會回溯的 _CALL_GAP 正規式）。"""
    from bisect import bisect_left
    n, path, res = len(code), [], -1
    while True:
        if i in memo:
            res = memo[i]
            break
        path.append(i)
        while i < n and code[i].isspace():
            i += 1
        if i < n and (code[i] == "#" or code.startswith("--", i)):
            k = bisect_left(newlines, i)
            if k == len(newlines):
                res = -1                # 註解到結尾，後面沒有左括號
                break
            i = newlines[k] + 1
            continue
        res = i if i < n and code[i] == "(" else -1
        break
    for p in path:
        memo[p] = res
    return res


def _risky_hits(code: str, strict: bool = True, calls_only: bool = False):
    """_risky_words 的每一個命中：(字, 位置清單)。位置清單是這個命中在 code 裡的字元位置
    （片語：每個非空白字元；函式呼叫：名稱的每個字元與左括號）。依序產生，線性時間（T-034 T33V-2）。"""
    for m in (_RISKY_PHRASES if strict else _RISKY_CALL_PHRASES).finditer(code):
        yield " ".join(m.group(0).split()), [k for k in range(m.start(), m.end()) if not code[k].isspace()]
    if strict and not calls_only:
        for w in _WORD.finditer(code):
            if w.group(0).lower() in _DENY_FUNCS:
                yield w.group(0), list(range(w.start(), w.end()))
        return
    newlines = [k for k, ch in enumerate(code) if ch == "\n"]
    memo: dict[int, int] = {}
    for w in _WORD.finditer(code):
        if w.group(0).lower() in _DENY_FUNCS:
            paren = _calls_paren(code, w.end(), newlines, memo)
            if paren >= 0:
                yield w.group(0), [*range(w.start(), w.end()), paren]


def _risky_words(code: str, strict: bool = True, calls_only: bool = False) -> str:
    """_code_part 的結果裡第一個危險的字（_DENY_FUNCS、INTO OUTFILE、列鎖、MySQL 系統表、分號）；沒有回空字串。
    strict=False 時只看 _RISKY_CALL_PHRASES 與 _DENY_FUNCS 的函式呼叫（T-032）。
    calls_only=True 時 _DENY_FUNCS 也只看函式呼叫（名稱後面接左括號），不看單獨的名稱（欄名 sleep 不算；T-033）。
    線性時間（T-033 T32V-2）。"""
    return next((w for w, _ in _risky_hits(code, strict, calls_only)), "")


# sqlglot 的字串類 token：伺服器當程式碼、sqlglot 當字串的地方，AST 檢查看不到（T-034 T33V-2）
_STRING_TOKENS = {"STRING", "NATIONAL_STRING", "RAW_STRING", "BIT_STRING", "HEX_STRING", "BYTE_STRING",
                  "HEREDOC_STRING", "UNICODE_STRING"}


def _unseen_risky(body: str, backslash: bool, ansi: bool, read) -> str:
    """_split_risky 的第一個值：sqlglot 沒有當成程式碼看到的第一個危險命中；沒有回空字串。"""
    return _split_risky(body, backslash, ansi, read)[0]


def _split_risky(body: str, backslash: bool, ansi: bool, read, code: str | None = None,
                 tokens=None) -> tuple[str, list[tuple[str, list[int]]]]:
    """讀法已知時的 strict 掃描（T-033 B1）：照伺服器的註解規則掃描，找危險寫法。
    回傳 (第一個 sqlglot 沒有當成程式碼看到的命中, sqlglot 看到的命中清單)。
    sqlglot 當成字串、註解或沒斷到的命中直接拒絕（T-034 T33V-2）；看到的命中交給 _ast_unexplained，
    要語法樹裡真的有對應的節點才算數（T-035 T34V-1：sqlglot 斷詞和伺服器不同時，看到的 token 可能被解析成別的東西）。
    函式呼叫要名稱和左括號都被 sqlglot 看到、而且中間沒有別的 token；分號要被 sqlglot 斷成分號。斷詞失敗時全部都算（fail closed）。
    T-038：code 是已經算好的同一種掃描；tokens 是回傳 body 用 read 斷詞結果的函式（斷詞失敗時丟例外），guard 用它共用一次斷詞。"""
    from bisect import bisect_right
    if code is None:
        code = _mysql_scan(body, backslash, ansi, keep_comments=False, same_len=True)[0]
    hits = _risky_hits(code, strict=True, calls_only=True)
    first = next(hits, None)
    if first is None:
        return "", []                    # 沒有命中就不必再斷詞（長查詢上省一次 sqlglot 斷詞）
    outer = sys.exception()      # 呼叫端正在處理的例外：例外鏈走到它就停（T47V-2）
    try:
        toks = tokens() if tokens is not None else sqlglot.tokenize(body, read=read)
    except Exception as e:  # noqa: BLE001
        # 吞掉的斷詞例外不經 guard 的 _drop_frames：清掉它 traceback 上已結束的 frame（probe_tokens 拿著 memo、
        # memo 又拿著這個例外，成環後整份 token 要等循環 GC；T-054 T47V-1）。本函式的 frame 還在執行、清不掉，
        # 清過的 frame 也仍以 f_back 連到 _guard 的 frame（拿著 memo），所以整條鏈的 traceback 一併拿掉。
        # 這條路徑一定拒絕（toks 是空的，命中全算），例外不會再被引用
        _drop_frames(e, outer, forget=True)
        toks = []
    starts = [t.start for t in toks]

    def tok(k: int) -> int:
        """位置 k 落在哪個 token 裡（全部 token 的索引）；不在 token 裡或在字串 token 裡回 -1。"""
        j = bisect_right(starts, k) - 1
        ok = j >= 0 and k <= toks[j].end and toks[j].token_type.name not in _STRING_TOKENS
        return j if ok else -1

    seen = []
    for word, pos in itertools.chain([first], hits):
        idx = [tok(k) for k in pos]
        if any(j < 0 for j in idx):
            return word, seen
        if word.lower() in _DENY_FUNCS and idx[-1] != idx[-2] + 1:
            return word, seen            # 名稱和左括號之間 sqlglot 還看到別的 token：伺服器的呼叫 sqlglot 沒看成呼叫
        if word == ";" and toks[idx[0]].token_type.name != "SEMICOLON":
            return word, seen            # 伺服器的分號 sqlglot 沒當成分號（沒有切成兩段，下面的「只能一段」看不到）
        seen.append((word, pos))
    return "", seen


# 數字後面直接黏著識別字字元（T-035 T34V-1）：MySQL 把 1.FROM、1e1FROM、.5FROM 斷成「數字＋關鍵字」，
# sqlglot 的 mysql 方言卻併成一個識別字 token，後面的 FROM 子句（系統表）語法樹看不到。
# 只算帶小數點或指數的數字（1FROM、1eFROM、0x1FROM 兩邊都當識別字，不算）；前面是識別字字元或點的是識別字的一部分（t1.x、t.5x）
_NUM_GLUE = re.compile(r"(?<![\w$.])(?:\d++\.\d*+(?:[eE][+-]?\d++)?+|\.\d++(?:[eE][+-]?\d++)?+|\d++[eE][+-]?\d++)"
                       r"(?=[A-Za-z_$\x80-\U0010FFFF])")


def _num_glue(body: str, backslash: bool, ansi: bool, code: str | None = None) -> str:
    """照一種 MySQL 讀法，字串、識別字、註解外第一個「數字黏識別字字元」的寫法；沒有回空字串（T-035）。
    code：已經算好的同一種掃描（和 _dash_glued 相同；T-038）。"""
    if code is None:
        code = _mysql_scan(body, backslash, ansi, keep_comments=False, same_len=True, keep_idents=False)[0]
    m = _NUM_GLUE.search(code)
    return code[m.start():m.end() + 8].split()[0] if m else ""


_LOCK_HITS = ("for update", "for share", "lock in share")
_FILE_HITS = ("outfile", "dumpfile")


def _scope_sources(node: exp.Expression) -> tuple[set[str], set[tuple[str, str]]]:
    """node 所在的每一層 SELECT 的 FROM／JOIN 來源：(別名或表名, (schema, 表名))，全部小寫。"""
    names: set[str] = set()
    qualified: set[tuple[str, str]] = set()
    sel = node.find_ancestor(exp.Select)
    while sel is not None:
        frm = sel.args.get("from_") or sel.args.get("from")
        srcs = ([frm.this] if frm is not None else []) + [j.this for j in sel.args.get("joins") or []]
        for src in srcs:
            if src.alias_or_name:
                names.add(src.alias_or_name.lower())
            if isinstance(src, exp.Table):
                names.add(src.name.lower())
                if src.db:
                    qualified.add((src.db.lower(), src.name.lower()))
        sel = sel.find_ancestor(exp.Select)
    return names, qualified


def _column_resolves(col: exp.Column) -> bool:
    """欄位的限定名（t.c、db.t.c）指得到同一層或外層 SELECT 的 FROM／JOIN 來源。沒有限定名算指得到。"""
    table = col.table.lower()
    if not table:
        return True
    if col.args.get("catalog") is not None:
        return False
    names, qualified = _scope_sources(col)
    db = col.db.lower()
    return (db, table) in qualified if db else table in names


def _ident_role_ok(ident: exp.Identifier, qualifier: bool) -> bool:
    """命中的識別字在語法樹裡的角色說得通（T-035）。qualifier=True：命中是 mysql.／sys. 這種「名稱加點」，
    只能是表的 schema（系統表檢查會擋）、指得到 FROM 來源的欄位限定名、或函式的 schema（sys.version_major()）。
    其他命中（performance_schema、processlist、outfile、dumpfile）另外可以是表名、欄名、別名。"""
    parent, key = ident.parent, ident.arg_key
    if isinstance(parent, exp.Table):
        return key in ("db", "catalog") or not qualifier
    if isinstance(parent, exp.Column):
        if qualifier and key == "this":
            return False
        return _column_resolves(parent)
    if isinstance(parent, exp.Dot):
        return key == "this" and isinstance(parent.expression, exp.Func)
    if isinstance(parent, (exp.TableAlias, exp.Alias)):
        return not qualifier
    return False


def _ast_unexplained(root: exp.Expression, probe_toks, seen: list[tuple[str, list[int]]], to_probe) -> str:
    """_unseen_risky 交給語法樹的命中，語法樹裡真的有對應節點嗎（T-035 T34V-1）；第一個沒有的回傳，都有回空字串。
    - 危險函式：要有同名的 Func／Anonymous（有的話上面的函式檢查已經擋下）
    - 列鎖：要有 Lock 節點（同上），或整段在一個加引號的識別字裡（`for update` 是欄名）
    - 寫檔：要有 INTO OUTFILE／DUMPFILE token（同上），或命中的位置是一個角色說得通的識別字（s.outfile）
    - 系統 schema（mysql.／sys.／performance_schema／processlist）：命中的位置是一個角色說得通的識別字
    - 分號：_unseen_risky 已確認 sqlglot 在那裡切段，交給「只能有一段」
    to_probe：body 的位置 → 語法樹（probe）的位置；落在 :param 換掉的範圍裡回 -1。"""
    from sqlglot.tokens import TokenType
    spans = sorted((n.meta["start"], n.meta["end"], n) for n in root.find_all(exp.Identifier)
                   if isinstance(n.meta.get("start"), int) and isinstance(n.meta.get("end"), int))

    # 包含位置 k 的第一個識別字（依起點排序）：起點 ≤ k 的前綴裡，第一個終點 ≥ k 的（終點的前綴最大值二分；T58V-2）
    starts = [a for a, _, _ in spans]
    reach = list(itertools.accumulate((b for _, b, _ in spans), max))

    def ident_at(k: int):
        k = to_probe(k)
        if k < 0:
            return None
        i = bisect.bisect_left(reach, k, 0, bisect.bisect_right(starts, k))
        return spans[i][2] if i < len(spans) and spans[i][0] <= k else None

    funcs = {(n.name if isinstance(n, exp.Anonymous) else n.sql_name()).lower()
             for n in root.find_all(exp.Func)}
    has_lock = root.find(exp.Lock) is not None
    into_file = any(a.token_type == TokenType.INTO and b.text.upper() in ("OUTFILE", "DUMPFILE")
                    for a, b in zip(probe_toks, probe_toks[1:]))
    for word, pos in seen:
        w = word.lower()
        if w == ";":
            continue
        if w in _DENY_FUNCS:
            if w not in funcs:
                return word
            continue
        if w in _LOCK_HITS:
            idents = {id(ident_at(k)) for k in pos}
            one = ident_at(pos[0])
            if not has_lock and not (one is not None and one.quoted and idents == {id(one)}):
                return word
            continue
        if w in _FILE_HITS and into_file:
            continue
        ident = ident_at(pos[0])
        qualifier = w.endswith(".")
        if ident is None or not _ident_role_ok(ident, qualifier) or \
                any(ident_at(k) is not ident for k in pos if not (qualifier and k == pos[-1])):
            return word
    return ""


def _mssql_lock_hint(node: exp.Expression, canon: str | None) -> str:
    """SQL Server 表提示 WITH (UPDLOCK, HOLDLOCK…)：會拿鎖或把共用鎖留到交易結束（T-032）。
    只看表提示本身的直接項目，不看別名、INDEX(…) 裡的索引名（T-033 T32V-3）。
    方言不明時 t (TABLOCKX) 會被解析成函式呼叫 t(…)：mssql／方言不明時也看這個括號裡的名稱。"""
    if isinstance(node, exp.WithTableHint):
        items = node.expressions
    elif isinstance(node, exp.Table) and canon in ("mssql", None) and isinstance(node.this, exp.Anonymous):
        items = node.this.expressions
    elif canon in ("mssql", None) and isinstance(node, exp.TableAlias) and isinstance(node.parent, exp.Table):
        # 方言不明時 t x (UPDLOCK) 被解析成別名 x 的欄位清單，OPTION (TABLE HINT(t, UPDLOCK)) 被解析成
        # 別名 OPTION、欄位 TABLE 型別 HINT(t, UPDLOCK)：看欄位名稱與型別參數（T-034 T33V-3）。
        # mssql 的 t AS x (HOLDLOCK)、t x (NOLOCK, XLOCK) 也是這樣解析；T-SQL 的實體表別名不能帶欄位清單，一起看
        items = []
        for col in node.columns:
            items.append(col.this if isinstance(col, exp.ColumnDef) else col)
            kind = col.args.get("kind") if isinstance(col, exp.ColumnDef) else None
            if isinstance(kind, exp.DataType):
                items += [p.this if isinstance(p, exp.DataTypeParam) else p for p in kind.expressions]
    else:
        return ""
    return next((v.name.upper() for v in items
                 if isinstance(v, (exp.Var, exp.Identifier, exp.Column)) and v.name.upper() in _MSSQL_LOCK_HINTS), "")


_LOCK_WORDS = ("FOR UPDATE", "FOR SHARE", "LOCK IN SHARE MODE")
# SQL Server 會拿鎖（或把共用鎖留到交易結束）的表提示；NOLOCK、READPAST、ROWLOCK、PAGLOCK、INDEX(…) 等不另外拿鎖，放行（T-032）
_MSSQL_LOCK_HINTS = {"UPDLOCK", "XLOCK", "TABLOCK", "TABLOCKX", "HOLDLOCK", "SERIALIZABLE", "REPEATABLEREAD"}


# T-058 T42V-1：sqlglot 是遞迴下降、會往回退的解析器。IF（可當函式也可當名稱）這類字連成的短串，每個字都先試一種讀法、
# 失敗再退回，時間隨長度指數成長（SELECT IF - IF - … 26 個就要數分鐘）。guard 在 server 的 worker thread 裡同步執行，
# 不能沒有時限：整段解析時數解析器移動 token 位置（_advance，前進與退回都算）的次數，超過「token 數的倍數＋常數」
# 就拒絕（fail closed）。不認特定寫法，任何往回退造成的超量都擋（IF 之外還有 x JOIN y, x JOIN y, …、JOIN START …、
# STRUCT ( STRUCT ( …、MySQL 的 BINARY(BINARY(…）。正常查詢每個 token 約 1–2 次、短查詢最多幾百次；
# 上限每個 token 5 次＋2 萬次。倍數越大，長查詢裡能藏的回退越多（10 萬字元的最壞情況見 docs/performance.md）
_PARSE_STEPS_PER_TOKEN = 5
_PARSE_STEPS_BASE = 20_000


class _ParseBudgetExceeded(Exception):
    """整段解析的步數超過上限（不是 ValueError／ParseError：sqlglot 內部會攔那兩種往回退）。"""


@lru_cache(maxsize=None)
def _step_limited(cls):
    """cls 的子類別：每次 _advance 從共用的剩餘步數扣一，扣完丟 _ParseBudgetExceeded（T-058）。
    剩餘步數放在方言物件上（t058_left，一個元素的 list）：解析器建立時拿走，連同解析器裡面另外拿著的解析器
    （athena 把 parse 轉給內部的 trino／hive 解析器）一起換成有上限的類別、共用同一份。
    hint 這類由 dialect.parser() 另外建立的解析器也走這裡，扣同一份。"""
    if getattr(cls, "t058_limited", False):
        return cls

    base_advance = cls._advance   # 每個 token 都會呼叫：不經 super() 查找（10 萬字元的查詢要呼叫 10 萬次以上）

    class Limited(cls):
        t058_limited = True
        t058_left = None

        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            left = getattr(self.dialect, "t058_left", None)
            if left is not None:
                _share_budget(self, left)

        def _advance(self, times=1):
            left = self.t058_left
            if left is not None:
                left[0] -= 1
                if left[0] < 0:
                    raise _ParseBudgetExceeded("parse step budget exceeded")
            base_advance(self, times)
    Limited.__name__ = Limited.__qualname__ = f"StepLimited{cls.__name__}"
    return Limited


def _share_budget(parser, left: list) -> None:
    """parser 和它屬性裡的解析器（遞迴）都換成有上限的類別，共用 left。"""
    from sqlglot.parser import Parser
    todo, seen = [parser], set()
    while todo:
        p = todo.pop()
        if id(p) in seen:
            continue
        seen.add(id(p))
        if not getattr(type(p), "t058_limited", False):
            p.__class__ = _step_limited(type(p))
        p.t058_left = left
        todo.extend(v for v in vars(p).values() if isinstance(v, Parser))


# T-042：「SELECT 運算元 ± 運算元 ± …」的長串（例如 MySQL 讀成 1 - -x - -x … 的 SELECT 1 --x\n×25000）
# 語法樹只會有 Select、加減、負號、欄位、常數，guard 一定放行；10 萬字元時建語法樹（10 萬個節點）要 0.4 秒以上，
# 加上建立期間的循環 GC。這種斷詞結果先在 token 上認出來，每種不同的運算元各用真的解析器解析一小段確認形狀，
# 對得上就不建整棵語法樹。認不出來或任何一小段形狀不對就照原本整段解析（判定與訊息不變）
_CHAIN_MIN_TOKENS = 1_000          # 短的照常解析（省不了多少時間）
_CHAIN_MAX_UNARY = 4               # 一個運算元前面最多幾個正負號（太多時照常解析，交給原本的遞迴深度處理）
_CHAIN_MAX_KINDS = 8               # 不同的運算元寫法最多幾種
_CHAIN_NODES = (exp.Select, exp.Add, exp.Sub, exp.Neg, exp.Column, exp.Identifier, exp.Literal)


@lru_cache(maxsize=None)
def _backtrack_parser(cls):
    """記下解析時往回退最遠幾個 token 的解析器（T-042 _plain_chain 確認運算元用）。"""
    class Tracking(cls):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.t042_back = 0
            self.t042_steps = 0

        def _advance(self, times=1):
            self.t042_steps += 1
            if -times > self.t042_back:
                self.t042_back = -times
            super()._advance(times)
    return Tracking


def _plain_chain(toks, dia) -> bool:
    """toks 是 SELECT 後面接一串用 + - 連起來的運算元（數字或一般名稱，前面可有幾個正負號），
    而且每種運算元用 dia 的解析器解析出來都只有 Select／加減／負號／欄位／常數（guard 一定放行）時回 True（T-042）。"""
    from sqlglot.tokens import Token, TokenType
    n = len(toks)
    if n < _CHAIN_MIN_TOKENS or toks[0].token_type != TokenType.SELECT:
        return False
    ops, leaves = (TokenType.PLUS, TokenType.DASH), (TokenType.NUMBER, TokenType.VAR)
    kinds: dict[tuple, list] = {}
    i = 1
    while True:
        j = i
        while j < n and toks[j].token_type in ops:
            j += 1
        if j - i > _CHAIN_MAX_UNARY or j >= n or toks[j].token_type not in leaves:
            return False
        key = tuple((t.token_type, t.text, bool(t.comments)) for t in toks[i:j + 1])
        if key not in kinds:
            if len(kinds) >= _CHAIN_MAX_KINDS:
                return False
            kinds[key] = toks[i:j + 1]
        i = j + 1
        if i == n:
            break
        if toks[i].token_type not in ops:
            return False
        i += 1

    def copy(t):   # 解析器會改 token 的 comments，不動斷詞快取裡的那一份
        return Token(t.token_type, t.text, t.line, t.col, t.start, t.end, list(t.comments))

    def op(tt):
        return Token(tt, "-" if tt == TokenType.DASH else "+")
    head, parser_cls = toks[0], _backtrack_parser(dia.parser_class)
    for unit in kinds.values():
        # 每種運算元都放在 SELECT 後第一個、中間、最後，前後接 - 與 + 的四種組合：解析一個運算元時往後看到的只會是 + - 或結尾。
        # 解析器若往後多吃（例如 if 會試著把後面整串當條件、失敗再退回），長串上會變成遞迴或平方時間，
        # 退回的距離超過一個運算元加一個運算子就不走快速路徑
        for a, b in itertools.product((TokenType.DASH, TokenType.PLUS), repeat=2):
            mini = [copy(head), *map(copy, unit), op(a), *map(copy, unit), op(b), *map(copy, unit)]
            parser = parser_cls(dialect=dia)
            try:
                stmts = [s for s in parser.parse(mini, "") if s is not None]
            except Exception:  # noqa: BLE001  解析不了就照原本整段解析（會拒絕）
                return False
            # 追蹤要真的生效：athena 這類把 parse 轉給內部另一個解析器物件的方言，這裡的 _advance 不會被呼叫，
            # t042_back 永遠是 0，看不出往回退；至少要走過每個 token 才算數，否則照原本整段解析（T-058 T42V-2）
            if parser.t042_steps < len(mini) or parser.t042_back > len(unit) + 1 or len(stmts) != 1 or \
                    not isinstance(stmts[0], exp.Select) or \
                    len(stmts[0].expressions) != 1:
                return False
            # 形狀要是左結合的 ((u a u) b u)，三個 u 都不含加減
            top = stmts[0].expressions[0]
            binary = {TokenType.DASH: exp.Sub, TokenType.PLUS: exp.Add}
            if type(top) is not binary[b] or type(top.this) is not binary[a]:
                return False
            leaves = (top.this.this, top.this.expression, top.expression)
            if any(x is None for x in leaves):
                return False
            for leaf in leaves:
                nodes = list(leaf.walk())
                if not all(isinstance(x, _CHAIN_NODES) and not isinstance(x, (exp.Add, exp.Sub, exp.Select))
                           for x in nodes) or sum(isinstance(x, (exp.Column, exp.Literal)) for x in nodes) != 1:
                    return False
    return True


def _chain_depth(toks) -> str:
    """_plain_chain 認得的長串（MySQL 系方言）和 T64-1 巢狀上限的關係：
    "ok"：運算元全是 18 位數以內的整數常數（不受上限；T-087），或運算元少到一定不超過上限，快速路徑放行；
    "deep"：有整數常數以外的運算元（欄位、1.5、1e0…；T-082 起欄位也算）而且一定超過上限，直接拒絕
    （左結合的 n 項長串最外層至少 n-1 層；訊息和整段解析的 _mysql_depth_check 相同）；
    "parse"：介於兩者之間（運算元前的正負號也算層數），交給整段解析判定。"""
    from sqlglot.tokens import TokenType
    leaves = [t for t in toks[1:] if t.token_type in (TokenType.NUMBER, TokenType.VAR)]
    if all(t.token_type == TokenType.NUMBER and _plain_int(t.text) for t in leaves):
        return "ok"
    if len(leaves) - 1 > _MYSQL_EXPR_DEPTH:
        return "deep"
    return "ok" if len(leaves) - 1 + _CHAIN_MAX_UNARY <= _MYSQL_EXPR_DEPTH else "parse"


# T64-1：只有這些節點、葉子是整數常數的運算式不受巢狀上限限制（欄位也計入：T-082，D-154）
_PLAIN_ARITH = (exp.Add, exp.Sub, exp.Mul, exp.Neg, exp.Paren)
# 算巢狀層數的節點：運算子、函式、述詞（括號、AND／OR、a.b 不算：伺服器把 AND／OR 攤平成清單）
_DEPTH_NODES = (exp.Binary, exp.Unary, exp.Func, exp.Predicate)
_DEPTH_SKIP = (exp.Connector, exp.Paren, exp.Dot)


# 純整數白名單的位數上限：18 位數以內一定在 BIGINT 範圍；更長的整數 MySQL 當 DECIMAL 運算，
# 長串和 DECIMAL 欄位一樣會讓伺服器當掉，所以計入巢狀上限（T-087 T82V-1，D-169）
_PLAIN_INT_DIGITS = 18


def _plain_int(text: str) -> bool:
    return text.isdigit() and len(text) <= _PLAIN_INT_DIGITS


def _plain_leaf(node: exp.Expression) -> bool:
    if isinstance(node, exp.Literal):
        return not node.is_string and _plain_int(node.this)
    return isinstance(node, _PLAIN_ARITH)


def _mysql_depth_check(root: exp.Expression) -> None:
    """T64-1：運算式的巢狀層數（_DEPTH_NODES）超過 _MYSQL_EXPR_DEPTH，而且不是只有整數常數的加減乘，就拒絕。
    逐層由下往上算（不遞迴：T-042 的長串有幾萬層）。"""
    nodes = list(root.walk(bfs=True))           # 父節點一定在子節點前面；反過來走就是先子後父
    info: dict[int, tuple[int, bool]] = {}      # id(node) → (子樹裡最深的層數, 子樹全是整數常數的加減乘)
    for node in reversed(nodes):
        depth, plain = info.pop(id(node), (0, True))
        plain = plain and _plain_leaf(node)
        if isinstance(node, _DEPTH_NODES) and not isinstance(node, _DEPTH_SKIP):
            depth += 1
            if depth > _MYSQL_EXPR_DEPTH and not plain:
                raise RejectedSQL(_TOO_DEEP_MSG)
        parent = node.parent
        if parent is not None:
            d, p = info.get(id(parent), (0, True))
            info[id(parent)] = (max(d, depth), p and plain)


def _mysql_node_check(node: exp.Expression) -> None:
    """MySQL／MariaDB（與方言不明）另外拒絕的寫法（T64-2～T64-5）。"""
    if isinstance(node, exp.PropertyEQ):
        # @v := …：值留在連線上，共用連線池時下一個請求讀得到；和 INTO @x 一樣拒絕（T64-3）
        raise RejectedSQL("查詢裡含有不允許的變數指定（:=）：值會留在連線上給下一個請求，拒絕執行")
    if isinstance(node, exp.SessionParameter) or (isinstance(node, exp.Parameter) and
                                                   isinstance(node.this, exp.Parameter)):
        # @@datadir、@@global.secure_file_priv：伺服器路徑與設定（T64-5，D-133；和 PostgreSQL 一致）
        raise RejectedSQL("查詢裡含有不允許的系統變數（@@…）：看得到伺服器路徑與設定，拒絕執行")
    if isinstance(node, exp.Dot) and isinstance(node.expression, exp.Func):
        # sys.ps_thread_trx_info(1)、mysql.f()：系統 schema 的預存函式（有 EXECUTE 權限時看得到別人的交易與 SQL；T64-2）
        q = node.this.expression if isinstance(node.this, exp.Dot) else node.this
        name = q.name if isinstance(q, (exp.Identifier, exp.Column, exp.Var)) else ""
        if _mysql_fold(name) in _MYSQL_SYSTEM_SCHEMAS:
            raise RejectedSQL(f"不允許呼叫系統 schema 的函式 {name}.…()（看得到別人的查詢、帳號或伺服器設定）")
    if isinstance(node, exp.Func):
        fname = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
        if fname in _DENY_MYSQL_FUNCS:
            raise RejectedSQL(f"查詢裡含有不允許的序列函式 {fname}（會改序列狀態）")
    if isinstance(node, exp.Column) and node.table and node.name.lower() == "nextval":
        # MariaDB sql_mode=ORACLE 的 s.nextval 等於 NEXTVAL(s)（T64-4）
        raise RejectedSQL("查詢裡含有不允許的序列寫法 .nextval（會改序列狀態）")


def _guard(sql: str, dialect: str | None, sql_mode: str | None = None) -> str:
    from sqlglot.tokens import TokenType

    from .store import canonical_dialect, mysql_exec_comment
    body = clean(sql)
    if "\x00" in body:
        # NUL：sqlglot 把它併進識別字（innodb_trx\x00），系統表比對不到；字串邊界又依方言與 sql_mode 而不同，
        # 不分字串內外、不分方言一律拒絕（T-037 T36V-1）
        raise RejectedSQL(f"第 {body.count(chr(10), 0, body.index(chr(0))) + 1} 行含 NUL 字元（\\x00），拒絕執行")
    canon = canonical_dialect(dialect)
    mysqlish = canon in ("mysql", None)
    read = parse_dialect(dialect)
    deferred: list[tuple[str, list[int]]] = []   # 讀法已知時 sqlglot 看得到、要語法樹對得上的危險命中（T-035）
    if mysqlish and mysql_exec_comment(body):
        # MySQL 會執行 /*! … */、/*M! … */ 的內容，sqlglot 卻當註解略過：內容不經檢查，一律拒絕（T-030）
        raise RejectedSQL("含 MySQL 可執行註解 /*! … */ 或 /*M! … */（裡面的 SQL 會被執行但不經唯讀檢查），拒絕執行")
    known = mysql_reading(sql_mode) if canon == "mysql" else None
    if known and known != _SQLGLOT_READING:
        read = _reading_dialect(*known)   # 伺服器的讀法和 sqlglot 預設不同：用伺服器的讀法解析，下面的檢查都照它（T-032）
    # :param 先換掉，讓解析器看得懂；記下換掉的位置，body 的位置才對得到語法樹的位置（T-035）
    shifts: list[tuple[int, int, int]] = []      # (body 起點, body 終點, 到這裡為止的長度差)

    def _sub(m: re.Match) -> str:
        delta = (shifts[-1][2] if shifts else 0) + len("NULL") - (m.end() - m.start())
        shifts.append((m.start(), m.end(), delta))
        return "NULL"
    probe = _PARAM.sub(_sub, body)

    def to_probe(k: int) -> int:
        i = bisect.bisect_right(shifts, k, key=lambda s: s[0]) - 1     # 起點 ≤ k 的最後一段（T58V-2：不線性掃）
        if i < 0:
            return k
        a, b, delta = shifts[i]
        return -1 if k < b else k + delta

    # 同一段 SQL 只斷詞一次（T-038）：probe 的斷詞結果記下來，讀法已知的 strict 掃描（body 和 probe 相同時）、
    # INTO 檢查、解析都用這一份。解析透過 dia.tokenize 拿到同一份 token；斷詞失敗時每次都丟出同一個例外
    dia = sqlglot.Dialect.get_or_raise(read)     # 每次呼叫都是新的方言物件，下面改它的 tokenize 不影響別人
    memo: dict[str, object] = {}
    # 不用 dia.tokenize（綁定方法會參照 dia，放回 dia 上就成了 dia→lambda→dia 的循環，連帶 memo 裡整份 token
    # 只能等循環 GC 回收；T-041 T38V-1）。改用弱參照：guard 結束、dia 沒人用了就由參照計數立即釋放
    dia_ref, cls_tokenize = weakref.ref(dia), type(dia).tokenize

    def plain_tokenize(text, dialect=None):
        return cls_tokenize(dia_ref(), text, dialect)

    def probe_tokens():
        if "toks" not in memo and "err" not in memo:
            try:
                memo["toks"] = plain_tokenize(probe)
            except Exception as e:  # noqa: BLE001  斷詞失敗時解析也會失敗並拒絕
                traceback.clear_frames(e.__traceback__)   # tokenizer 的 frame 先清掉，memo 不拿著它們（T-054 T47V-1）
                memo["err"] = e
        if "err" in memo:
            raise memo["err"]
        return memo["toks"]
    dia.tokenize = lambda text, dialect=None: probe_tokens() if text is probe else plain_tokenize(text, dialect)
    if known and known[1] and _ansi_reading_ambiguous(probe, known[0], probe_tokens):
        raise RejectedSQL("sql_mode 有 ANSI_QUOTES：單引號字串裡的 \"\\ 或 \"' 容易讀錯（伺服器不把 \" 當跳脫字元），"
                          "拒絕執行；請改寫這段字串")
    if mysqlish:
        # 讀法不明時：沒有反斜線就不必分反斜線讀法、沒有雙引號就不必分 ANSI_QUOTES，掃描結果相同的讀法只掃一次（T-037）
        readings = [known] if known else list(dict.fromkeys(
            (bs if "\\" in body else True, ansi if '"' in body else False) for bs, ansi in _ALL_READINGS))
        for bs, ansi in readings:
            code, hints, closed, dash = _mysql_scan(body, bs, ansi)
            # 註解與識別字都換成等長空白的掃描：_dash_glued 和 _num_glue 共用一次（T-038）
            bare = _mysql_scan(body, bs, ansi, keep_comments=False, same_len=True, keep_idents=False)[0]
            if dash >= 0:
                # MySQL 的 -- 後面要接 ASCII 空白或控制字元才是註解；接 U+00A0、U+3000 等不是註解（是兩個減號加識別字），
                # sqlglot 卻當註解略過，後面的 SLEEP 會執行但不經檢查（T-033 T32V-1）。'-- 說明'（-- 後接一般空白）照常放行
                raise RejectedSQL(f"第 {body.count(chr(10), 0, dash) + 1} 行的 -- 後面直接接著非 ASCII 字元"
                                  f"（{body[dash + 2]!r}）：MySQL 不把它當註解，拒絕執行；註解請寫成「-- 說明」（-- 後加一般空白）")
            if canon is None:
                dash = _dash_glued(body, bs, ansi, bare)
                if dash >= 0:
                    # 方言不明時 sqlglot 用通用方言，-- 後面不接空白也當註解；MySQL 讀成兩個減號，
                    # 1 --x FROM mysql.user 的 FROM 子句檢查器看不到（T-036 T35V-1）。和 MySQL 的規則一致
                    raise RejectedSQL(f"第 {body.count(chr(10), 0, dash) + 1} 行的 -- 後面直接接著 {body[dash + 2]!r}："
                                      f"MySQL 不把它當註解、方言不明時無法確定怎麼讀，拒絕執行；"
                                      f"註解請寫成「-- 說明」（-- 後加一般空白），減號請分開寫")
            glue = _num_glue(body, bs, ansi, bare)
            if glue:
                # 1.FROM、1e1FROM：MySQL 斷成數字加關鍵字，sqlglot 併成一個識別字，後面的 FROM 子句（系統表）
                # 語法樹看不到（T-035 T34V-1）。數字和後面的字之間請加空白
                raise RejectedSQL(f"數字後面直接黏著文字（{glue}）：MySQL 和檢查器斷詞不同，拒絕執行；"
                                  f"請在數字和後面的字之間加空白")
            if known:
                # 讀法已知時也用和 MySQL 一樣的註解規則再掃一次（註解內容不看）：sqlglot 斷詞和伺服器不同時，
                # 被 sqlglot 當註解、伺服器會執行的危險寫法在這裡找得到（T-033 T32V-1）；
                # sqlglot 看得到的命中留到下面，要語法樹真的有對應節點才放行（T-035 T34V-1）
                bad, deferred = _split_risky(body, bs, ansi, read, None, probe_tokens if probe == body else None)
                if bad:
                    raise RejectedSQL(f"照伺服器的讀法（sql_mode），字串與註解外有 {bad}，拒絕執行")
            if any(_TIMEOUT_HINT.search(h) for h in hints):
                # MySQL 最外層 SELECT 的 /*+ MAX_EXECUTION_TIME(…) */、/*+ SET_VAR(max_execution_time=…) */
                # 會蓋掉連線設的語句時限（T-032 T31V-2）
                raise RejectedSQL("含會改語句時限的優化器提示 /*+ MAX_EXECUTION_TIME ／ SET_VAR */，拒絕執行")
            if not known and closed and "\\" in body and not body.isascii():
                # 讀法不明時，sqlglot 讀成字串、這種讀法讀成程式碼的部分語法樹看不到，T-037 的「系統 schema 底下名稱含
                # 非 ASCII 就拒絕」也沒套用到；只靠 _RISKY_PHRASES（re.I 不等於伺服器的折疊）。每種讀法的掃描結果裡
                # 系統 schema 後面 . 接含非 ASCII 的名稱就拒絕（T-039 T37V-1）。只看字串都有收尾的讀法：沒收尾時伺服器會
                # 語法錯誤，命中多半是另一種讀法下的字串內容（'it\\'s', 'sys.設定'），和 _risky_words(strict=closed) 一致（T-047 T39V-2）。
                # 字串邊界只有反斜線會讓讀法之間不同
                # （和下面的 _risky_words 同一個條件），沒有反斜線時程式碼部分就是語法樹看到的部分；全是 ASCII 時不會有
                idents = _mysql_scan(body, bs, ansi, keep_comments=False, same_len=True)[0]
                bad = _sys_schema_non_ascii(idents, body, bare)
                if bad:
                    raise RejectedSQL(f"sql_mode 不明，照其中一種字串讀法，系統 schema 底下的名稱含非 ASCII 字元（{bad}），"
                                      f"拒絕執行")
            if not known and "\\" in body:
                # 讀法不明時，伺服器 sql_mode 含 NO_BACKSLASH_ESCAPES／ANSI_QUOTES 會讓反斜線不跳脫，字串在哪裡結束
                # 跟 sqlglot 的讀法不同，SLEEP、INTO OUTFILE 可以藏在「字串」裡（T-031 T30V-2）。每種讀法下字串外
                # 都要看不到危險的字（函式、INTO OUTFILE、列鎖、系統表、分號），否則拒絕
                # 這種讀法下有字串沒收尾時，伺服器會回語法錯誤、什麼都不執行；但掃描不一定和伺服器的斷詞完全一樣，
                # 仍擋明顯會執行的寫法（函式呼叫、列鎖、寫檔），不擋常是字串內容的分號、系統表名（T-032 T31V-4）
                bad = _risky_words(code, strict=closed)
                if bad:
                    raise RejectedSQL(f"字串裡的反斜線讓字串邊界依伺服器設定（NO_BACKSLASH_ESCAPES／ANSI_QUOTES）而不同，"
                                      f"另一種讀法下字串外有 {bad}，拒絕執行；單引號請改用 '' 跳脫")
    toks = probe_tokens()                 # 斷詞失敗時丟出原本的例外（下面 guard 包成「無法解析」）
    for a, b in zip(toks, toks[1:]):
        # 只看 INTO 關鍵字：字串 'into' 後面接別名 outfile 不算（T-031 T30V-5）
        if a.token_type == TokenType.INTO and b.text.upper() in ("OUTFILE", "DUMPFILE"):   # MySQL 寫伺服器檔案（T-030）
            raise RejectedSQL(f"查詢裡含有不允許的 INTO {b.text.upper()}（會寫伺服器檔案）")
    if not deferred and _plain_chain(toks, dia):
        depth = _chain_depth(toks) if mysqlish else "ok"
        if depth == "ok":
            return body                  # 只有加減、負號、欄位、常數的長串：不建整棵語法樹（T-042）
        if depth == "deep":
            raise RejectedSQL(_TOO_DEEP_MSG)   # 欄位或小數的長串超過巢狀上限：不建整棵語法樹就拒絕（T-082）
    # 整段解析有步數上限（T-058）：dia 是這次呼叫自己的方言物件，改它的 parser_class 不影響別人
    dia.t058_left = [_PARSE_STEPS_PER_TOKEN * len(toks) + _PARSE_STEPS_BASE]
    dia.parser_class = _step_limited(type(dia).parser_class)
    # 解析時沿用同一次斷詞：同一段 SQL 在一次 guard 裡只斷詞一次（T-038）
    stmts = [s for s in sqlglot.parse(probe, read=dia) if s is not None]
    if len(stmts) != 1:
        raise RejectedSQL(f"只能有一段查詢，這裡有 {len(stmts)} 段")
    root = stmts[0]
    if not isinstance(root, _READ_ROOTS):
        raise RejectedSQL(f"只能執行 SELECT，這是 {type(root).__name__}")
    fold = mysqlish and not body.isascii()   # 全是 ASCII 時名稱不會有非 ASCII 字元，也不必折疊（T-037）
    for node in root.walk():
        if isinstance(node, _FORBIDDEN):
            raise RejectedSQL(f"查詢裡含有不允許的 {type(node).__name__}")
        if isinstance(node, exp.Lock) and canon != "postgresql":
            # FOR UPDATE／FOR SHARE／LOCK IN SHARE MODE 會拿列鎖直到交易結束（T-031）。
            # PostgreSQL 的唯讀交易本身就會拒絕（錯誤訊息帶 read-only），交給連線層
            raise RejectedSQL(f"查詢裡含有不允許的列鎖（{'／'.join(_LOCK_WORDS)}），會鎖住別人要用的資料")
        # 只有表提示、表、表別名會有鎖提示（_mssql_lock_hint 對其他節點回空字串；先判斷型別省一次呼叫，T-038）
        hint = _mssql_lock_hint(node, canon) if isinstance(node, (exp.WithTableHint, exp.Table, exp.TableAlias)) else ""
        if hint:
            raise RejectedSQL(f"查詢裡含有不允許的表提示 {hint}（會拿鎖或把鎖留到交易結束，鎖住別人要用的資料）")
        if mysqlish:
            _mysql_node_check(node)
        if isinstance(node, exp.Func):
            fname = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if fname.startswith(_DENY_FUNC_PREFIXES) or fname in _DENY_FUNCS:
                raise RejectedSQL(f"查詢裡含有不允許的函式 {fname}（會讀伺服器檔案、執行字串裡的 SQL、佔住連線或連到別處）")
            for arg in node.iter_expressions():
                if isinstance(arg, (exp.Literal, exp.RawString)) and arg.is_string and _SQL_TEXT.match(arg.name) \
                        and not _PRIV_LIST.match(arg.name):
                    raise RejectedSQL(f"函式 {fname} 的字串參數是一段 SQL；字串裡的查詢不經過唯讀檢查，拒絕執行")
        if fold and isinstance(node, (exp.Table, exp.Column)):
            # 系統 schema（mysql、sys、performance_schema、information_schema）底下的表名、欄名都是 ASCII；
            # 含非 ASCII 字元時伺服器可能用 utf8_general_ci 折疊成某張敏感表，一律拒絕（T-037 T36V-2）
            parts = [node.catalog or "", node.db or "", node.name] if isinstance(node, exp.Table) else \
                [node.catalog or "", node.db or "", node.table or "", node.name]
            # 欄位只看 schema.表.欄 的 schema 位置：兩段的 sys.名稱 是表（或別名）sys 的欄，不是系統 schema
            for k, part in enumerate(parts[:-1] if isinstance(node, exp.Table) else parts[:2]):
                if _mysql_fold(part) in _MYSQL_SYSTEM_SCHEMAS and not all(x.isascii() for x in parts[k + 1:]):
                    shown = ".".join(x for x in parts if x)
                    raise RejectedSQL(f"系統 schema {part} 底下的名稱含非 ASCII 字元（{shown}），拒絕執行")
        if isinstance(node, exp.Table):
            name, db, cat = node.name.lower(), (node.db or "").lower(), (node.catalog or "").lower()
            if fold:
                name, db, cat = _mysql_fold(node.name), _mysql_fold(node.db or ""), _mysql_fold(node.catalog or "")
            # 三段名稱 performance_schema.threads.p：sqlglot 把第一段放在 catalog，一起看（T-035）
            if name in _DENY_TABLES or (db, name) in _DENY_QUALIFIED or (cat, db) in _DENY_QUALIFIED or \
                    (mysqlish and (db in _DENY_MYSQL_SCHEMAS or cat in _DENY_MYSQL_SCHEMAS)) or \
                    (mysqlish and ((db == "information_schema" and name in _DENY_MYSQL_INFO_TABLES) or
                                   (cat == "information_schema" and db in _DENY_MYSQL_INFO_TABLES))):
                shown = ".".join(x for x in (cat, db, name) if x)
                raise RejectedSQL(f"不允許查系統檢視 {shown}（看得到別人的查詢、帳號或伺服器設定）")
    if mysqlish:
        _mysql_depth_check(root)
    if deferred:
        bad = _ast_unexplained(root, toks, deferred, to_probe)
        if bad:
            raise RejectedSQL(f"照伺服器的讀法（sql_mode），字串與註解外有 {bad}，但檢查器的語法樹裡沒有對應的寫法"
                              f"（伺服器和檢查器的斷詞不同），拒絕執行")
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
    if not dev_mode():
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


def compute_url_for(src: Source, base: Path) -> str:
    """受控計算（compute）用的連線字串（D-065，T-022 N-3）：Source 寫了 compute_url_env 而且環境變數有設就用它
    （較高權限、讀得到機密欄位的角色，只跑已核可指標的 SQL）；沒寫或沒設就沿用一般連線（url_for）。
    query／fanout／profile 一律用 url_for 的受限角色，不可呼叫這個函式。"""
    if src.compute_url_env and os.environ.get(src.compute_url_env):
        return os.environ[src.compute_url_env]
    return url_for(src, base)


def dev_mode() -> bool:
    """開發環境（SEMANTIC_ALLOW_DEV_URL=1）。"""
    return os.environ.get("SEMANTIC_ALLOW_DEV_URL", "0") == "1"


def may_execute(src: Source) -> bool:
    """可以連這個 Source 執行 SQL 嗎：已核可，或開發環境（T-015 I-11）。
    propose／check／評估遇到還沒核可的 Source 只做語法檢查、不連線：草稿 Source 的連線設定誰都能提案。"""
    return src.status == "approved" or dev_mode()


class UnsafeRole(RuntimeError):
    """資料庫帳號權限太大（superuser 或能讀寫伺服器檔案、執行伺服器程式），拒絕連線。"""


# pg_read_all_data／pg_write_all_data 繞過欄位 REVOKE（deploy.md 1.1）；pg_monitor、pg_read_all_settings、
# pg_read_all_stats 看得到伺服器路徑設定與別人的 SQL（T-015 I-12）
_DANGEROUS_ROLES = ("pg_read_server_files", "pg_write_server_files", "pg_execute_server_program",
                    "pg_read_all_data", "pg_write_all_data", "pg_monitor", "pg_read_all_settings", "pg_read_all_stats")
_ROLE_SQL = text(
    "SELECT r.rolsuper, ARRAY(SELECT b.rolname::text FROM pg_roles b WHERE b.rolname IN "
    f"({', '.join(repr(n) for n in _DANGEROUS_ROLES)}) "
    "AND pg_has_role(current_user, b.oid, 'MEMBER') ORDER BY 1) FROM pg_roles r WHERE r.rolname = current_user")


def _check_role(eng: Engine) -> None:
    """PostgreSQL 帳號不可是 superuser，也不可屬於 _DANGEROUS_ROLES 裡的內建角色（R-06、T-015 I-12）。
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
        # 連線被判定失效（資料庫重啟、斷線後重建連線）時，機密欄位權限要重新檢查（T-022 N-4）
        event.listen(eng, "invalidate", lambda *_a, **_k: mark_stale(url))
        mark_stale(url)
        return eng
    if is_mysql_url(url):
        driver = url.split(":", 1)[0].partition("+")[2].lower()
        args = {"connect_timeout": _connect_timeout_s()} if driver in _MYSQL_TIMEOUT_DRIVERS else {}
        eng = create_engine(url, pool_pre_ping=True, pool_size=_pool_size(), max_overflow=3, connect_args=args)
        event.listen(eng, "connect", lambda dbapi_con, rec: mysql_session_setup(dbapi_con, rec, url))
        return eng
    return create_engine(url, pool_pre_ping=True)


# 這些驅動接受 connect_timeout（秒）；其他驅動（mysql-connector 等）參數名稱不同，不傳
_MYSQL_TIMEOUT_DRIVERS = ("", "pymysql", "mysqldb", "mariadbconnector")


def is_mysql_url(url: str) -> bool:
    """mysql://、mariadb://（含 +驅動）連線字串。"""
    from .store import canonical_dialect
    return ":" in url and canonical_dialect(url.split(":", 1)[0]) == "mysql"


def mysql_session_statements(version: str) -> list[str]:
    """MySQL／MariaDB 每條新連線要送的設定（T-031）：之後的交易一律唯讀，並設語句時限（SEMANTIC_STATEMENT_TIMEOUT_MS）。
    MySQL 用 max_execution_time（毫秒，只管 SELECT）；MariaDB 用 max_statement_time（秒，可有小數）。"""
    ms = _timeout_ms()
    limit = f"max_statement_time = {ms / 1000:g}" if "mariadb" in (version or "").lower() else f"max_execution_time = {ms}"
    return ["SET SESSION TRANSACTION READ ONLY", f"SET SESSION {limit}"]


_SQL_MODE_KEY = "semantic_sql_mode"
# 每個 Source（連線字串）最近一條新連線讀到的 @@sql_mode；讀不到存 None（T-032）
_SQL_MODES: dict[str, str | None] = {}


def mysql_session_setup(dbapi_con, record=None, url: str | None = None) -> str | None:
    """連線（DB-API 連線物件）建立時呼叫：查版本分辨 MySQL／MariaDB，送 mysql_session_statements。
    任一句失敗就讓連線失敗（不在沒有唯讀與時限的連線上執行查詢）。
    之後讀 @@SESSION.sql_mode（guard 照伺服器實際的字串讀法檢查；T-032），存在這條連線（record.info）與 Source 的快取；
    讀不到就存 None（guard 改成每種讀法都檢查），不讓連線失敗。回傳讀到的 sql_mode。"""
    cur = dbapi_con.cursor()
    try:
        cur.execute("SELECT VERSION()")
        row = cur.fetchone()
        for st in mysql_session_statements(str(row[0]) if row else ""):
            cur.execute(st)
        try:
            cur.execute("SELECT @@SESSION.sql_mode")
            row = cur.fetchone()
            mode = None if not row or row[0] is None else (
                row[0].decode() if isinstance(row[0], (bytes, bytearray)) else str(row[0]))
        except Exception:  # noqa: BLE001  讀不到：讀法不明，guard 每種讀法都檢查
            log.warning("讀不到 MySQL @@sql_mode，查詢檢查改用所有字串讀法")
            mode = None
    finally:
        cur.close()
    if record is not None:
        record.info[_SQL_MODE_KEY] = mode
    if url is not None:
        _SQL_MODES[url] = mode
    return mode


_QUOTED = re.compile(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'')
_HEX = re.compile(r"\b0x[0-9a-f]{2,}\b", re.I)
_DIGITS = re.compile(r"[-+]?\d+(?:[.,:]\d+)*")
_DATA_STATES = ("22", "23", "54")
_NAME_STATES = ("42",)   # 只有這一類保留訊息裡的數字（T-021 V3-01）
_CONN_WORDS = ("connection to server", "could not connect", "connection refused", "timeout expired",
               "could not translate host", "server closed the connection", "connection failed",
               "failed to resolve host", "name or service not known", "nodename nor servname",
               "temporary failure in name resolution", "no route to host", "network is unreachable")
# SQLSTATE 類別 → 給 agent 的提示（不帶任何資料）
_STATE_HINT = {"0A": "資料庫不支援這個功能", "21": "子查詢回傳的列數不對", "22": "資料值錯誤：型別轉換、除以零、超出範圍",
               "23": "違反限制條件", "25": "交易狀態不允許（連線是唯讀的）", "2B": "權限相依", "3F": "schema 不存在",
               "40": "交易被回滾", "42": "語法、名稱或權限錯誤", "53": "資料庫資源不足", "54": "超過資料庫的程式限制",
               "57": "查詢逾時或被取消", "58": "資料庫系統錯誤", "XX": "資料庫內部錯誤"}


class ResultTooLarge(RuntimeError):
    """結果超過位元組上限（SEMANTIC_MAX_RESULT_BYTES），停止取資料（T-015 I-4）。"""


class QueryTimeout(RuntimeError):
    """超過語句時限（SQLite 用 progress_handler 中斷，T-015 I-8），或 SQLite 單一字串／blob 超過大小上限（T-019 VT-1）。"""


def safe_error(e: BaseException, sql: str | None = None) -> str:
    """回給用戶端的資料庫錯誤（R-14，T-015 I-3、I-6 加強）：
    - 只留第一行；引號裡的片段一律換成 "…"，除非它原樣出現在使用者自己的 SQL 裡（例如不存在的欄名，agent 才能自己修）
      而且不是資料類錯誤（SQLSTATE 22／23／54）。資料值（例如 regclass、current_setting 轉型失敗）不在 SQL 裡，所以不會回傳
    - 資料類錯誤（SQLSTATE 22／23／54）的訊息裡所有數字換成 …：chr／make_date／get_byte 的錯誤不加引號就帶出值（T-019 VE-1）；
      有 SQLSTATE 而且不是 42 類（名稱、語法、權限）的錯誤也一樣（XX000 內部錯誤帶得出值，T-021 V3-01）
    - 0x 開頭的位元組序列去掉；主機、埠去掉
    - 連線階段的錯誤（SQLSTATE 08／28、DNS 失敗、PostgreSQL 驅動沒有 SQLSTATE 的錯誤）只說「連不上」
    - 附上 SQLSTATE 與類別提示
    完整錯誤只寫進伺服器日誌。sql 沒給時用例外帶的語句（SQLAlchemy 的 e.statement）。"""
    log.warning("資料庫錯誤：%s", e, exc_info=False)
    if isinstance(e, (RejectedSQL, UnsafeRole, ResultTooLarge, QueryTimeout)):
        return str(e)
    orig = getattr(e, "orig", None) or e
    state = str(getattr(orig, "sqlstate", "") or "")
    text_ = str(orig).strip()
    msg = text_.splitlines()[0] if text_ else type(orig).__name__
    low = msg.lower()
    # PostgreSQL 驅動的 OperationalError 沒有 SQLSTATE = 還沒連上伺服器（DNS、TCP、TLS），訊息可能帶主機名
    pg_conn = type(orig).__module__.startswith(("psycopg", "asyncpg", "pg8000")) and not state and \
        any(c.__name__ in ("OperationalError", "InterfaceError") for c in type(orig).__mro__)
    if state.startswith(("08", "28")) or any(k in low for k in _CONN_WORDS) or pg_conn:
        return "資料庫連不上（詳細原因記在伺服器日誌）"
    if "interrupted" == low.strip() or state == "57014":
        return "查詢超過時限被中斷（SEMANTIC_STATEMENT_TIMEOUT_MS）；請加條件縮小範圍或改用彙總"
    stmt = (sql if sql is not None else str(getattr(e, "statement", "") or "")).lower()
    # 資料類錯誤（22 資料值、23 限制條件、54 程式限制）的訊息會帶出資料值（chr(單價+…) → 「… 2002080」，T-019 VE-1）
    data_error = state.startswith(_DATA_STATES)
    # 數字一律去掉：除了 42 類（語法、名稱、權限：查詢還沒執行，訊息不帶資料，agent 要靠它自己修）之外的任何類別。
    # XX000（pg_describe_object(單價::int, 0, 0) → 「unrecognized object class: 1771000」）、58 等內部錯誤也帶得出值（T-021 V3-01）
    strip_digits = bool(state) and not state.startswith(_NAME_STATES)

    def keep(m: re.Match) -> str:
        q = m.group(0)
        inner = q[1:-1].replace(q[0] * 2, q[0])
        if not data_error and inner.strip() and stmt and inner.lower() in stmt:
            return q
        return '"…"'
    msg = _QUOTED.sub(keep, msg)
    msg = _HEX.sub("0x…", msg)
    msg = re.sub(r"\b(?:host|hostaddr|port)\s*[=:]\s*\S+", "", msg)
    if data_error or strip_digits:   # 只留錯誤種類的文字，數字一律去掉（不論有沒有引號）
        msg = _DIGITS.sub("…", msg)
    if state:
        hint = _STATE_HINT.get(state[:2])
        msg += f"（SQLSTATE {state}" + (f"，{hint}" if hint else "") + "）"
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
MAX_RESULT_BYTES = 20 * 1024 * 1024   # 一次查詢最多取回的位元組（SEMANTIC_MAX_RESULT_BYTES，T-015 I-4）
_FETCH_MAX = 2000                     # 每次 FETCH 最多幾列


def max_result_bytes() -> int:
    try:
        v = int(os.environ.get("SEMANTIC_MAX_RESULT_BYTES", MAX_RESULT_BYTES))
        return v if v > 0 else MAX_RESULT_BYTES
    except ValueError:
        return MAX_RESULT_BYTES


_time_types = (_dtime, _timedelta)


def _row_bytes(row) -> int:
    """一列大約佔多少位元組：字串、位元組算長度；None、bool、int、float、日期算 16；
    其他（Decimal、range、dict、list、未知型別）算 len(str(v))（10 萬位的 numeric 不會只算 16，T-019 VB-1）。"""
    n = 0
    for v in row:
        if isinstance(v, (str, bytes, bytearray)):
            n += len(v)
        elif isinstance(v, memoryview):
            n += v.nbytes
        elif v is None or isinstance(v, (bool, float, date, _time_types)) or \
                (isinstance(v, int) and -(1 << 63) <= v < (1 << 63)):
            n += 16
        else:
            n += max(16, len(str(v)))
    return n


def _fetch(fetch, limit: int | None) -> list[tuple]:
    """分次取資料，累計位元組超過上限就丟 ResultTooLarge（不在記憶體裡堆出整個大結果）。
    每次取的列數從 1 開始，依目前最大的一列與剩下的額度調整（一列很寬時一次只取一列）。"""
    cap = max_result_bytes()
    rows: list[tuple] = []
    total = biggest = 0
    n = 1
    while limit is None or len(rows) < limit:
        want = n if limit is None else min(n, limit - len(rows))
        chunk = fetch(want)
        for r in chunk:
            b = _row_bytes(r)
            total += b
            biggest = max(biggest, b)
            if total > cap:
                raise ResultTooLarge(
                    f"結果超過 {cap / 1024 / 1024:g} MB 上限（SEMANTIC_MAX_RESULT_BYTES），已停止取資料；"
                    "請只選需要的欄位、加條件縮小範圍，或改用 GROUP BY／SUM 等彙總")
            rows.append(tuple(r))
        if len(chunk) < want:
            break
        n = max(1, min(n * 4, _FETCH_MAX, (cap - total) // max(biggest, 1)))
    return rows


def _sqlite_deadline(con):
    """SQLite 沒有 statement_timeout：用 progress_handler 每 10000 個指令檢查一次，超過時限就中斷（T-015 I-8）。
    回傳還原用的函式（連線會回到連線池，要把 handler 拿掉）。"""
    raw = con.connection.driver_connection
    deadline = time.monotonic() + _timeout_ms() / 1000
    raw.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    # progress_handler 只在指令之間檢查：單一個很慢的字串函式（巢狀 replace(hex(zeroblob(N)))）要跑完才中斷。
    # 再限制單一字串／blob 的大小（SQLITE_LIMIT_LENGTH＝結果位元組上限），超過時 SQLite 立刻報錯（T-019 VT-1）
    old = None
    if hasattr(raw, "setlimit"):
        old = raw.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, max(1_000_000, max_result_bytes()))

    def restore():
        raw.set_progress_handler(None, 0)
        if old is not None:
            raw.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, old)
    return restore


def run(url: str, sql: str, params: dict | None = None, limit: int | None = None) -> tuple[list[str], list[tuple]]:
    """唯讀執行一段 SELECT。params 的值若是 list，會展開成 IN (...)。limit=0 代表只驗證、不取資料。
    SQL 用到 :as_of 而 params 沒給時，自動綁基準日（SEMANTIC_TODAY 或今天；T-012）。
    取回的位元組超過 SEMANTIC_MAX_RESULT_BYTES 就丟 ResultTooLarge；SQLite 超過語句時限丟 QueryTimeout。"""
    from .store import canonical_dialect
    eng = engine(url)
    my = canonical_dialect(eng.dialect.name) == "mysql"
    mode = _SQL_MODES.get(url) if my else None
    try:
        body = guard(sql, eng.dialect.name, mode)
    except RejectedSQL:
        if not my or url in _SQL_MODES:
            raise
        # 還沒連線過、不知道伺服器的 sql_mode，每種讀法都檢查時被擋：先連線讀 sql_mode，照實際讀法再檢查一次（T-032）
        try:
            with eng.connect():
                pass
        except Exception:  # noqa: BLE001  連不上：維持原本的拒絕
            pass
        if url not in _SQL_MODES:
            raise
        mode = _SQL_MODES.get(url)
        body = guard(sql, eng.dialect.name, mode)
    ensure_privileges(url)
    params = dict(params or {})
    escaped = _escape_literal_colons(body)
    names = set(_PARAM.findall(re.sub(r"\\:[A-Za-z_][A-Za-z0-9_]*", "", escaped)))
    if AS_OF in names and AS_OF not in params:
        params[AS_OF] = as_of_value(eng.dialect.name)
    pg = eng.dialect.name == "postgresql"
    if limit is not None and limit >= 0 and pg:
        # LIMIT 下推（R-07）：psycopg 預設把整個結果抓到用戶端才 fetchmany；包成子查詢讓資料庫只送 limit 列。
        # 換行包住原 SQL：原 SQL 結尾若是 -- 註解也不會吃掉右括號
        escaped = f"SELECT * FROM (\n{escaped}\n) AS _q LIMIT {int(limit)}"
    cursor = pg and limit != 0
    if cursor:
        # 伺服器端游標（T-015 I-4）：分次 FETCH，位元組超過上限就停，不讓一次查詢把整個結果送進記憶體
        escaped = f"DECLARE _semantic_cur NO SCROLL CURSOR FOR\n{escaped}"
    stmt = text(escaped)
    binds = [bindparam(n, expanding=True) for n in names if isinstance(params.get(n), (list, tuple, set))]
    if binds:
        stmt = stmt.bindparams(*binds)
        params = {k: list(v) if isinstance(v, (set, tuple)) else v for k, v in params.items()}
    with eng.connect() as con:
        restore = None
        try:
            if pg:   # 誰在查：DBA 在 pg_stat_activity 看得到（交易內有效，rollback 後還原）
                con.execute(text("SELECT set_config('application_name', :n, true)"), {"n": _app_name()})
            elif eng.dialect.name == "sqlite":
                restore = _sqlite_deadline(con)
            else:
                if my:   # 唯讀交易（T-031）：連線層已設 SESSION TRANSACTION READ ONLY，這裡每段查詢再明確開一次
                    con_mode = con.connection.info.get(_SQL_MODE_KEY, mode)
                    if con_mode != mode:   # 這條連線的 sql_mode 和檢查時用的不同：照這條連線的讀法再檢查一次（T-032）
                        guard(sql, eng.dialect.name, con_mode)
                    con.exec_driver_sql("START TRANSACTION READ ONLY")
                con = con.execution_options(stream_results=True)   # 其他方言用伺服器端游標，不整批緩衝
            if cursor:
                con.execute(stmt, params)
                cols: list[str] = []

                def fetch(k: int) -> list:
                    r = con.execute(text(f"FETCH FORWARD {int(k)} FROM _semantic_cur"))
                    cols[:] = cols or list(r.keys())
                    return r.fetchall()
                rows = _fetch(fetch, limit)
            else:
                res = con.execute(stmt, params)
                cols = list(res.keys())
                rows = _fetch(res.fetchmany, limit) if limit != 0 else []
        except Exception as e:
            if restore and "interrupted" in str(e).lower():
                raise QueryTimeout(f"查詢超過時限 {_timeout_ms()} ms 被中斷（SEMANTIC_STATEMENT_TIMEOUT_MS）；"
                                   "請加條件縮小範圍或改用彙總") from e
            if restore and "too big" in str(e).lower():
                raise QueryTimeout("查詢中的字串或 blob 超過大小上限（SEMANTIC_MAX_RESULT_BYTES）被中斷；"
                                   "請加條件縮小範圍或改用彙總") from e
            raise
        finally:
            if restore:
                restore()
        con.rollback()
    return cols, rows


# ------------------------------------------------------------ 方言差異（T-007：集中在這裡）

_COLUMNS_SQL = {
    "sqlite": ("SELECT m.name, p.name, p.type FROM sqlite_master m JOIN pragma_table_info(m.name) p "
               "WHERE m.type IN ('table', 'view') AND m.name NOT LIKE 'sqlite_%' ORDER BY m.name, p.cid"),
    "postgresql": ("SELECT table_name, column_name, data_type FROM information_schema.columns "
                   "WHERE table_schema = current_schema() ORDER BY table_name, ordinal_position"),
}


# 連線角色對哪些欄位有 SELECT 權（表層級或欄位層級都算；T-019）。表或欄位不存在的不列（不報錯）
# 表名不分大小寫比對（加引號的部分照原樣），可帶 schema；沒帶 schema 時只找 search_path 看得到的表（T-021 V3-03）。
# 每個輸入回一列：n＝符合的欄位數（0＝表或欄找不到）、r＝其中讀得到的數
_COLUMN_PRIV_SQL = {
    "postgresql": text(
        "SELECT x.i, count(a.attnum) AS n, "
        "count(a.attnum) FILTER (WHERE has_column_privilege(k.oid, a.attnum, 'SELECT')) AS r "
        "FROM unnest(CAST(:ss AS text[]), CAST(:ts AS text[]), CAST(:cs AS text[]), CAST(:qs AS bool[]), "
        "CAST(:qt AS bool[])) WITH ORDINALITY AS x(s, t, c, qs, qt, i) "
        "LEFT JOIN pg_namespace ns ON x.s <> '' AND (ns.nspname = x.s OR NOT x.qs AND lower(ns.nspname) = lower(x.s)) "
        "LEFT JOIN pg_class k ON k.relkind IN ('r', 'v', 'm', 'p', 'f') "
        "AND (k.relname = x.t OR NOT x.qt AND lower(k.relname) = lower(x.t)) "
        "AND (CASE WHEN x.s = '' THEN pg_table_is_visible(k.oid) ELSE k.relnamespace = ns.oid END) "
        "LEFT JOIN pg_attribute a ON a.attrelid = k.oid AND lower(a.attname) = lower(x.c) AND a.attnum > 0 "
        "AND NOT a.attisdropped "
        "GROUP BY x.i ORDER BY x.i"),
}


def _split_name(name: str) -> tuple[str, bool, str, bool]:
    """'schema.table'、'"Sch"."Tbl"'、'TBL' → (schema, schema 有引號, 表, 表有引號)。"""
    parts = re.findall(r'"((?:[^"]|"")*)"|([^."]+)', name.strip())
    items = [(q.replace('""', '"'), True) if q else (u.strip(), False) for q, u in parts]
    if not items:
        return "", False, name, False
    (t, qt) = items[-1]
    (s, qs) = items[-2] if len(items) >= 2 else ("", False)
    return s, qs, t, qt


class Readable(list):
    """readable_columns 的結果：讀得到的 [(表, 欄)]；unresolved＝資料庫裡找不到（無法確認權限）的 [(表, 欄)]。"""

    def __init__(self, items=(), unresolved=()):
        super().__init__(items)
        self.unresolved = list(unresolved)


def readable_columns(url: str, cols: list[tuple[str, str]]) -> list[tuple[str, str]] | None:
    """cols＝[(實體表, 實體欄)] 裡，目前連線角色讀得到（有 SELECT 權）的那些（回傳 Readable；.unresolved 是表或欄
    找不到、無法確認的那些，呼叫端要當成失敗，T-021 V3-03）。表名不分大小寫、可帶 schema。
    資料庫沒有欄位權限（SQLite）或不支援這項檢查的方言回傳 None。連不上照常丟例外。"""
    if not cols:
        return Readable()
    sql = _COLUMN_PRIV_SQL.get(dialect_of(url))
    if sql is None:
        return None
    names = [_split_name(t) for t, _ in cols]
    with engine(url).connect() as con:
        rows = con.execute(sql, {"ss": [n[0] for n in names], "qs": [n[1] for n in names],
                                 "ts": [n[2] for n in names], "qt": [n[3] for n in names],
                                 "cs": [c for _, c in cols]}).fetchall()
        con.rollback()
    got = {int(i): (int(n), int(r)) for i, n, r in rows}
    ok, unknown = [], []
    for i, (t, c) in enumerate(cols, start=1):
        n, r = got.get(i, (0, 0))
        if n == 0:
            unknown.append((t, c))
        elif r > 0:
            ok.append((t, c))
    return Readable(ok, unknown)


def dialect_of(url: str) -> str:
    """連線字串的方言名稱（postgresql、sqlite、mssql…）。"""
    return engine(url).dialect.name


class Tables(dict):
    """{小寫表名: [(欄位名, 型別)]}；real 是 {小寫表名: 資料庫裡的實際表名}（大小寫、空白照原樣，加引號時要用它）。"""

    def __init__(self):
        super().__init__()
        self.real: dict[str, str] = {}
        self.clash: set[str] = set()   # 小寫後撞名的表（PG 的 agents 與 "Agents"）：欄位混在一起，不能用這個鍵取值（T-055）

    def note(self, table: str) -> None:
        if self.real.setdefault(table.lower(), table) != table:
            self.clash.add(table.lower())

    def add(self, table: str, col: str, typ: str) -> None:
        self.note(table)
        self.setdefault(table.lower(), []).append((col, typ))


def search_schemas(url: str) -> tuple[str, ...] | None:
    """PostgreSQL 連線未限定表名依序找的（存在的）schema：current_schemas(false)（T-060 T55V-1，遮罩用）。
    其他方言回 None；連不上、查詢失敗照常丟例外（呼叫端當成不知道、多遮）。"""
    if dialect_of(url) != "postgresql":
        return None
    with engine(url).connect() as con:
        v = con.execute(text("SELECT current_schemas(false)")).scalar()
        con.rollback()
    return tuple(str(x) for x in v) if isinstance(v, (list, tuple)) else None


def pg_identity(url: str) -> str | None:
    """PostgreSQL 連線實際連到的資料庫識別（T-061 T60V-4，遮罩判斷「同一個實體庫」用）：
    伺服器啟動時間＋埠＋庫名（任何角色都查得到，不看連線字串怎麼寫：service file、主機名稱、hostaddr、socket 都一樣）。
    其他方言回 None；連不上、查詢失敗照常丟例外（呼叫端當成「可能是任何一個庫」、多遮）。"""
    if dialect_of(url) != "postgresql":
        return None
    with engine(url).connect() as con:
        # T-083（T70V-4）：查身分的語句時限＝連線逾時（不用一般查詢的 statement_timeout）
        con.execute(text(f"SET LOCAL statement_timeout = {identity_timeout_s() * 1000}"))
        row = con.execute(text("SELECT pg_postmaster_start_time()::text, current_setting('port'), "
                               "current_database()")).one()
        con.rollback()
    return "pgid:" + "|".join(str(x) for x in row)


def identity_timeout_s() -> int:
    """查身分（db_identity）的讀寫／語句逾時（秒，T-083 T70V-4）：沿用連線逾時 SEMANTIC_CONNECT_TIMEOUT_S。"""
    return _connect_timeout_s()


def _mysql_identity_row(url: str, sql: str) -> tuple:
    """MySQL／MariaDB 查身分：用 engine 的方言另開一條帶 read_timeout／write_timeout 的連線（不進連線池），
    伺服器收了連線卻不回應時握手也會逾時（T-083 T70V-4；一般查詢的 engine 沒有讀取逾時）。"""
    eng = engine(url)
    cargs, cparams = eng.dialect.create_connect_args(eng.url)
    if eng.url.get_driver_name().lower() in _MYSQL_TIMEOUT_DRIVERS:
        t = identity_timeout_s()
        for k in ("connect_timeout", "read_timeout", "write_timeout"):
            cparams.setdefault(k, t)
    con = eng.dialect.connect(*cargs, **cparams)
    try:
        cur = con.cursor()
        cur.execute(sql)
        row = cur.fetchone()
        cur.close()
    finally:
        con.close()
    if row is None:
        raise RuntimeError("查不到資料庫身分")
    return tuple(row)


_IDENTITY_SQL = {
    # MySQL／MariaDB：伺服器主機名＋埠＋目前的庫（server_uuid MariaDB 沒有；兩者都有這三個）
    "mysql": ("myid:", "SELECT @@hostname, @@port, DATABASE()"),
    # SQL Server：執行個體名稱＋目前的庫
    "mssql": ("msid:", "SELECT COALESCE(@@SERVERNAME, CAST(SERVERPROPERTY('ServerName') AS nvarchar(256))), DB_NAME()"),
}


def db_identity(url: str) -> str | None:
    """連線實際連到的資料庫識別（T-070，遮罩判斷「同一個實體庫」用，不看連線字串怎麼寫主機名）：
    PostgreSQL 見 pg_identity；MySQL／MariaDB 用 @@hostname＋@@port＋DATABASE()；SQL Server 用 @@SERVERNAME＋DB_NAME()。
    其他方言回 None；連不上、查詢失敗照常丟例外。只能對伺服器本來就會連的正式連線字串呼叫（呼叫端負責）。"""
    from sqlalchemy.engine import make_url
    backend = make_url(url).get_backend_name().lower()
    backend = {"postgres": "postgresql", "mariadb": "mysql"}.get(backend, backend)
    if backend == "postgresql":
        return pg_identity(url)
    if backend not in _IDENTITY_SQL:
        return None
    prefix, sql = _IDENTITY_SQL[backend]
    if backend == "mysql":
        row = _mysql_identity_row(url, sql)
    else:
        with engine(url).connect() as con:
            row = con.execute(text(sql)).one()
            con.rollback()
    if any(x is None for x in row):
        return None
    return prefix + "|".join(str(x).lower() for x in row)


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
        out.note(t)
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


ROC_OFFSET = 1911   # 民國年＝西元年－1911


def _date_layout(fmt: str) -> tuple[int, int, int, int]:
    """字串日期格式 → (年位置, 年位數, 月位置, 日位置)（0 起算，沒有日為 -1）。
    YYYY 是西元年；YYY 是民國三位年（補零，例如 1151201＝2026-12-01，T-020）。
    不是「年、月、日依序且位置固定」的格式就丟 ValueError；年之前或年月日之間有其他格式字（例如時分秒在前）也丟。"""
    y, ylen = fmt.find("YYYY"), 4
    if y < 0:
        y, ylen = fmt.find("YYY"), 3
    m, d = fmt.find("MM"), fmt.find("DD")
    ordered = y >= 0 and m >= 0 and y < m and (d < 0 or m < d)
    # 年之前、年月日之間只能是固定的分隔文字：'hh:mm:ss YYYY-MM-DD' 的時分秒在前面，邊界字串會把格式字當字面值（T-021 V3-07）
    fixed = [fmt[:y], fmt[y + ylen:m], fmt[m + 2:d] if d >= 0 else ""] if ordered else []
    if not ordered or any(re.search(r"[A-Za-z]", x) for x in fixed):
        raise ValueError(f"日期格式 {fmt!r} 不能依字串比較期間（要年、月、日依序且位置固定，"
                         "例如 YYYYMMDD、YYYY-MM-DD；民國年用 YYYMMDD、YYY/MM/DD）")
    return y, ylen, m, d


def _date_positions(fmt: str) -> tuple[int, int, int]:
    y, _, m, d = _date_layout(fmt)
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
    y, ylen, m, d = _date_layout(fmt)

    def sub(start: int, n: int) -> exp.Expression:
        return exp.Substring(this=col.copy(), start=_num(start + 1), length=_num(n))
    if ylen == 4:
        year = sub(y, 4)
    else:   # 民國年：桶位仍用西元（與其他指標一致），只在分組運算式換算，期間條件不套函式
        year = exp.cast(exp.Paren(this=exp.Add(this=exp.cast(sub(y, ylen), "int"), expression=_num(ROC_OFFSET))),
                        "text")
    if grain == "year":
        return year
    if grain == "quarter":
        return _quarter(year, sub(m, 2))
    month = exp.DPipe(this=year.copy(), expression=sub(m, 2))
    if grain == "month":
        return month
    if d < 0:
        raise ValueError(f"日期格式 {fmt!r} 沒有日，不能用 day 粒度")
    return exp.DPipe(this=month, expression=sub(d, 2))


def time_bound(dialect: str, d, fmt: str = "", base: str = "string"):
    """期間邊界或基準日（datetime.date）→ 綁定的參數值，用欄位原生格式（D-037：不對欄位套函式，索引仍可用）。
    字串日期依 fmt 排版，只排到日（或月）為止：格式後面的時分秒（例如 'YYYY-MM-DD hh:mm:ss'）不放進邊界，
    字串比較時 '2026-11-30 23:59:59' < '2026-12-01'，所以半開區間 [起, 迄) 照樣正確（T-017）。
    日期型別（含原生 timestamp）在 PostgreSQL 綁 date（與 timestamp 比較時視為當天 0 點）、其他方言綁 ISO 字串。"""
    if base == "date" or not fmt:
        return d if dialect == "postgresql" else d.isoformat()
    y, ylen, m, dd = _date_layout(fmt)
    if ylen == 4:
        yy = f"{d.year:04d}"
    else:
        roc = d.year - ROC_OFFSET
        if not 0 < roc < 1000:
            raise ValueError(f"{d.isoformat()} 無法寫成民國三位年（格式 {fmt!r}）")
        yy = f"{roc:03d}"
    out = fmt[:y] + yy + fmt[y + ylen:m] + f"{d.month:02d}"
    return out + fmt[m + 2:dd] + f"{d.day:02d}" if dd >= 0 else out


def null_safe_eq(a: exp.Expression, b: exp.Expression) -> exp.Expression:
    """兩邊都是 NULL 也算相等（PostgreSQL：IS NOT DISTINCT FROM；SQLite：IS）。"""
    return exp.NullSafeEQ(this=a, expression=b)


# ------------------------------------------------------------ 機密欄位權限：啟動後持續檢查（T-022 N-4；D-058）

class SensitiveReadable(UnsafeRole):
    """受限角色讀得到（或無法確認讀不到）機密／個資欄位：fail closed，拒絕在這個連線上執行。"""


RECHECK_MIN = 10   # 預設每 10 分鐘重新檢查一次（SEMANTIC_PRIV_RECHECK_MIN；0＝只在連線重建時檢查）


def recheck_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("SEMANTIC_PRIV_RECHECK_MIN", RECHECK_MIN))) * 60
    except ValueError:
        return RECHECK_MIN * 60.0


class SensitiveField(tuple):
    """sensitive_fields 的一項：(實體表, 實體欄, 欄位全名)，另帶 deprecated（欄位已停用；T25V-2）。
    仍是 3 元 tuple，原本的拆包寫法不變。"""

    def __new__(cls, table: str, column: str, full: str, deprecated: bool = False):
        obj = super().__new__(cls, (table, column, full))
        obj.deprecated = deprecated
        return obj


def sensitive_problems(url: str, fields: list[tuple[str, str, str]]) -> list[str] | None:
    """fields＝[(實體表, 實體欄, 欄位全名)]；回傳連線角色讀得到或無法確認讀不到的「表.欄（全名）」清單。
    停用（deprecated）欄位在資料庫裡找不到時只警告、不列入（欄位已刪就沒有外洩；讀得到仍列入，T25V-2）。
    資料庫沒有欄位權限（SQLite）回 None。連不上照常丟例外。"""
    readable = readable_columns(url, [(t, c) for t, c, _ in fields])
    if readable is None:
        return None
    got = {(t.lower(), c.lower()) for t, c in readable}
    out = [f"{t}.{c}（{ff}）" for t, c, ff in fields if (t.lower(), c.lower()) in got]
    unknown = {(t.lower(), c.lower()) for t, c in getattr(readable, "unresolved", [])}
    missing = [f for f in fields if (f[0].lower(), f[1].lower()) in unknown]
    gone = [f for f in missing if getattr(f, "deprecated", False)]
    if gone:
        print("警告：停用的機密／個資欄位 " + "、".join(f"{t}.{c}（{ff}）" for t, c, ff in gone)
              + " 在資料庫裡找不到（可能已刪除），不擋這個 Source；若欄位仍在請修正語意的 table／column",
              file=sys.stderr)
    out += [f"{t}.{c}（{ff}，資料庫裡找不到這個表或欄，無法確認權限）" for t, c, ff in
            (f for f in missing if not getattr(f, "deprecated", False))]
    return out


def unreadable_columns(url: str, fields: list[tuple[str, str, str]]) -> list[str] | None:
    """compute 角色的檢查（D-065）：fields 裡讀不到或找不到的「表.欄（全名）」；SQLite 回 None。
    停用（deprecated）欄位在資料庫裡找不到時只警告、不列入（與 sensitive_problems 一致，T26V-2：指標用 `別名.*`
    時停用欄位也算「用到」，欄位已刪就沒有要讀的東西）。"""
    readable = readable_columns(url, [(t, c) for t, c, _ in fields])
    if readable is None:
        return None
    got = {(t.lower(), c.lower()) for t, c in readable}
    unknown = {(t.lower(), c.lower()) for t, c in getattr(readable, "unresolved", [])}
    gone = [f for f in fields if getattr(f, "deprecated", False) and (f[0].lower(), f[1].lower()) in unknown]
    if gone:
        print("警告：停用的機密／個資欄位 " + "、".join(f"{t}.{c}（{ff}）" for t, c, ff in gone)
              + " 在資料庫裡找不到（可能已刪除），compute 角色檢查不擋；若欄位仍在請修正語意的 table／column",
              file=sys.stderr)
    return [f"{t}.{c}（{ff}）" for t, c, ff in fields
            if (t.lower(), c.lower()) not in got and (t, c, ff) not in gone]


class _PrivGuard:
    """一個受限連線的機密欄位權限檢查：連線（重）建後第一次執行前、以及每 SEMANTIC_PRIV_RECHECK_MIN 分鐘重跑。
    讀得到就 fail closed（丟 SensitiveReadable），直到權限修好（之後每次執行前都重查，修好就恢復）。"""

    def __init__(self, url: str, fields, label: str):
        self.url = url
        self.fields = fields            # 呼叫時才算（核可新的機密欄位後也會納入）
        self.label = label
        self.stale = True
        self.checked_at = 0.0
        self.bad: str | None = None
        self.lock = threading.Lock()

    def due(self) -> bool:
        every = recheck_seconds()
        return self.stale or self.bad is not None or (every > 0 and time.monotonic() - self.checked_at >= every)

    def ensure(self) -> None:
        if not self.due():
            return
        with self.lock:
            if not self.due():
                return
            self.stale = False
            try:
                problems = sensitive_problems(self.url, list(self.fields()))
            except Exception:
                self.stale = True       # 連不上：下次再查（這次的查詢本來也會失敗）
                raise
            self.checked_at = time.monotonic()
            if not problems:
                self.bad = None
                return
            listed = "、".join(problems)
            if os.environ.get("SEMANTIC_ALLOW_SENSITIVE_READ", "0") == "1":
                self.bad = None
                print(f"警告：{self.label} 的資料庫帳號讀得到機密／個資欄位 {listed}；SEMANTIC_ALLOW_SENSITIVE_READ=1 已放行",
                      file=sys.stderr)
                return
            missing = [p for p in problems if "找不到這個表或欄" in p]
            readable = [p for p in problems if p not in missing]
            parts = []   # 讀得到→REVOKE；找不到→修欄名或結構（T-024 T22V-7：訊息依原因分開）
            if readable:
                parts.append(f"讀得到機密／個資欄位 {'、'.join(readable)}（REVOKE 之後會自動恢復）")
            if missing:
                parts.append(f"無法確認讀不到機密／個資欄位 {'、'.join(missing)}（核可欄位的表名或欄名與資料庫不符；"
                             "修正語意的 table／column 或資料庫結構後會自動恢復）")
            self.bad = (f"{self.label} 的資料庫帳號{'；'.join(parts)}，拒絕在這個連線上執行（docs/deploy.md 1.1）")
            log.error("%s", self.bad)
        if self.bad:
            raise SensitiveReadable(self.bad)


_GUARDS: dict[str, _PrivGuard] = {}


def register_privilege_guard(url: str, fields, label: str = "Source") -> None:
    """正式模式啟動時（deploy.prepare）登記受限連線要持續檢查的機密欄位；fields 是回傳 [(表, 欄, 全名)] 的函式。"""
    _GUARDS[url] = _PrivGuard(url, fields, label)


def clear_privilege_guards() -> None:
    _GUARDS.clear()


def mark_stale(url: str) -> None:
    g = _GUARDS.get(url)
    if g is not None:
        g.stale = True


def ensure_privileges(url: str) -> None:
    """run() 執行前呼叫：有登記的受限連線到期就重查權限（開發模式略過）。"""
    g = _GUARDS.get(url)
    if g is None or dev_mode():
        return
    if g.bad is None and not g.due():
        return
    g.ensure()


# ------------------------------------------------------------ 執行計畫（T-067：只讀計畫，不執行查詢；方言差異只在這裡）
# PostgreSQL：EXPLAIN (FORMAT JSON)，不加 ANALYZE（不執行）；SQLite：EXPLAIN QUERY PLAN（不執行）。其他方言回 None（不支援）。
# SQL 先經 guard（被拒絕的不會送去 EXPLAIN），在唯讀交易裡取計畫，結束一律 rollback。

EXPLAIN_DIALECTS = ("postgresql", "sqlite")
_SQLITE_PLAN = re.compile(r"^(SCAN|SEARCH)\s+(?:TABLE\s+)?(\S+)(?:\s+AS\s+(\S+))?(.*)$")


def explain_plan(url: str, sql: str, params: dict | None = None) -> list[dict] | None:
    """一段 SELECT 的執行計畫裡讀資料表的節點：[{"name": 計畫裡的表名或別名, "relation": 實際表名（PG）或 None,
    "full": 是否整張掃描, "inner": 是否在巢狀迴圈內層或關聯子查詢裡（外層每一列重跑一次）, "detail": 原始描述}]。
    不支援的方言回 None。參數照 run() 的規則綁定（:as_of 沒給就綁基準日；list 展開成 IN）。"""
    eng = engine(url)
    d = eng.dialect.name
    if d not in EXPLAIN_DIALECTS:
        return None
    body = guard(sql, d)            # guard 拒絕就丟 RejectedSQL，不會 EXPLAIN
    ensure_privileges(url)
    params = dict(params or {})
    escaped = _escape_literal_colons(body)
    names = set(_PARAM.findall(re.sub(r"\\:[A-Za-z_][A-Za-z0-9_]*", "", escaped)))
    if AS_OF in names and AS_OF not in params:
        params[AS_OF] = as_of_value(d)
    pg = d == "postgresql"
    # 前面加 EXPLAIN、換行後接原 SQL，不改原 SQL 的內容
    stmt = text(("EXPLAIN (FORMAT JSON)\n" if pg else "EXPLAIN QUERY PLAN\n") + escaped)
    binds = [bindparam(n, expanding=True) for n in names if isinstance(params.get(n), (list, tuple, set))]
    if binds:
        stmt = stmt.bindparams(*binds)
        params = {k: list(v) if isinstance(v, (set, tuple)) else v for k, v in params.items()}
    with eng.connect() as con:
        restore = None
        try:
            if pg:
                # 交易第一句明確設成唯讀（連線層已有 default_transaction_read_only=on，這裡再保證一次）
                con.execute(text("SET TRANSACTION READ ONLY"))
                plan = con.execute(stmt, params).scalar()
            else:
                restore = _sqlite_deadline(con)     # 檔案以 mode=ro 開啟
                plan = [tuple(r) for r in con.execute(stmt, params).fetchall()]
        finally:
            if restore:
                restore()
            con.rollback()
    return _pg_scans(plan) if pg else _sqlite_scans(plan)


def _pg_scans(plan) -> list[dict]:
    import json as _json
    if isinstance(plan, str):
        plan = _json.loads(plan)
    out: list[dict] = []

    def walk(node: dict, inner: bool) -> None:
        typ = node.get("Node Type", "")
        rel = node.get("Relation Name")
        if rel:
            out.append({"name": str(node.get("Alias") or rel), "relation": str(rel), "inner": inner,
                        "full": typ == "Seq Scan", "detail": f"{typ} on {rel}"})
        for i, child in enumerate(node.get("Plans") or []):
            # Nested Loop 的第二個子節點：外層每一列重跑；SubPlan（關聯子查詢）也是；InitPlan 只跑一次
            again = (typ == "Nested Loop" and i >= 1) or child.get("Parent Relationship") == "SubPlan"
            walk(child, inner or again)

    for top in plan or []:
        walk(top.get("Plan") or {}, False)
    return out


def _sqlite_scans(rows: list[tuple]) -> list[dict]:
    nodes = {r[0]: (r[1], str(r[3])) for r in rows}
    first: dict[int, int] = {}       # 每個父節點底下第一個 SCAN／SEARCH（最外層迴圈）；之後的都是內層
    out: list[dict] = []
    for rid, parent, _, detail in rows:
        m = _SQLITE_PLAN.match(str(detail))
        if not m:
            continue
        op, name, alias, rest = m.group(1), m.group(2), m.group(3), m.group(4)
        auto = "AUTOMATIC" in rest       # SQLite 臨時建索引：每次查詢都要整張讀一次
        inner = parent in first or auto
        first.setdefault(parent, rid)
        p = parent
        while p in nodes:                # 在關聯子查詢底下：外層每一列重跑
            pp, pd = nodes[p]
            if pd.startswith("CORRELATED"):
                inner = True
                break
            p = pp
        out.append({"name": alias or name, "relation": None, "inner": inner,
                    "full": op == "SCAN" or auto, "detail": str(detail)})
    return out


def table_stats(url: str, tables: list[str]) -> dict[str, dict]:
    """估計列數與既有索引（只讀系統目錄與 B-tree 末端，不掃表）：{小寫表名: {"name": 實際表名, "rows": 估計列數或 None,
    "indexes": [(第 1 欄, 第 2 欄, …)]}}。找不到的表不列。
    PostgreSQL：pg_class.reltuples（沒 ANALYZE 過是 None）、pg_index；
    SQLite：sqlite_stat1（ANALYZE 過）或 max(rowid)、pragma_index_list／pragma_index_info。"""
    d = dialect_of(url)
    out: dict[str, dict] = {}
    if d not in EXPLAIN_DIALECTS:
        return out
    with engine(url).connect() as con:
        try:
            if d == "postgresql":
                con.execute(text("SET TRANSACTION READ ONLY"))
                for t in dict.fromkeys(tables):
                    row = con.execute(text("SELECT c.oid, c.relname, c.reltuples FROM pg_catalog.pg_class c "
                                           "WHERE c.oid = to_regclass(quote_ident(:t))"), {"t": t}).first()
                    if row is None:
                        continue
                    idx: dict[int, list[str]] = {}
                    for iid, _, col in con.execute(text(
                            "SELECT i.indexrelid::bigint, k.n, pg_catalog.pg_get_indexdef(i.indexrelid, k.n, true) "
                            "FROM pg_catalog.pg_index i, generate_series(1, i.indnkeyatts) AS k(n) "
                            "WHERE i.indrelid = :oid AND i.indisvalid ORDER BY 1, 2"), {"oid": row[0]}):
                        idx.setdefault(iid, []).append(str(col).strip('"'))
                    est = float(row[2]) if row[2] is not None else -1.0
                    out[t.lower()] = {"name": str(row[1]), "rows": int(est) if est >= 0 else None,
                                      "indexes": [tuple(v) for v in idx.values()]}
            else:
                real = {str(n).lower(): str(n) for (n,) in con.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'table'"))}
                for t in dict.fromkeys(tables):
                    name = real.get(t.lower())
                    if name is None:
                        continue
                    rows = None
                    if "sqlite_stat1" in real:
                        s = con.execute(text("SELECT stat FROM sqlite_stat1 WHERE tbl = :t LIMIT 1"), {"t": name}).scalar()
                        if s:
                            rows = int(str(s).split()[0])
                    if rows is None:
                        q = '"' + name.replace('"', '""') + '"'
                        try:
                            rows = int(con.execute(text(f"SELECT max(rowid) FROM {q}")).scalar() or 0)
                        except Exception:  # noqa: BLE001  WITHOUT ROWID 的表：不知道
                            rows = None
                    idx2: dict[str, list[str]] = {}
                    for iname, _, col in con.execute(text(
                            "SELECT il.name, ii.seqno, ii.name FROM pragma_index_list(:t) il "
                            "JOIN pragma_index_info(il.name) ii ORDER BY il.name, ii.seqno"), {"t": name}):
                        idx2.setdefault(str(iname), []).append(str(col))
                    pk = [(str(r[0]), str(r[1]).upper()) for r in con.execute(
                        text("SELECT name, type FROM pragma_table_info(:t) WHERE pk > 0"), {"t": name})]
                    if len(pk) == 1 and pk[0][1] == "INTEGER":     # INTEGER PRIMARY KEY 就是 rowid，本身可當索引
                        idx2["(rowid)"] = [pk[0][0]]
                    out[t.lower()] = {"name": name, "rows": rows, "indexes": [tuple(v) for v in idx2.values()]}
        finally:
            con.rollback()
    return out

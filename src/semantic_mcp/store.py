"""語意內容的儲存：semantics/<語意包>/<資料夾>/<id>.yaml。

載入時依元模型驗證，並建立：全域索引、同義詞索引、反向索引、共通規則展開。
所有規則都從 entities.py 的宣告推得（RefTo、Gap、Executable），這裡沒有任何特定物件的寫死邏輯。
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import ValidationError

from . import entities  # noqa: F401  註冊所有 entity
from .derived import derived_problems
from .meta import (REGISTRY, Semantic, by_folder, iter_content_hashes, iter_executables, iter_gaps, iter_refs,
                   iter_sections, norm_term)

ASSET_FOLDER = "docs"   # 語意包裡放原始文件的資料夾（不是 YAML，不載入成物件）
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_\-]*")   # 語意包名稱與 id：不得含「.」


@dataclass
class Problem:
    where: str
    message: str
    level: str = "error"   # error：擋下；warning：提醒；gap：草稿的空格

    def __str__(self):
        return f"{self.where}: {self.message}"


@dataclass
class Package:
    name: str
    imports: list[str] = field(default_factory=list)
    description: str = ""
    approvals_required: int = 1
    approvers: list[str] | None = None      # 可核可的身分（正規化後）；None＝不限（T-012）
    require_eval: bool = False              # true：沒有驗收題覆蓋的物件不得核可（T-012）


# PG lexer：識別字與 $tag$ 可用任何非 ASCII 字元（不只字母：全形數字、emoji、U+3000、・都算；T-024 T22V-5）
_IDENT_CHAR = re.compile("[A-Za-z0-9_$\u0080-\U0010FFFF]")
# 引號裡的「簡單名稱」：Unicode 識別字（中文、日文、全形字母都算；T-043），不含空白、運算子、引號，不會被當成條件
_SIMPLE_IDENT = re.compile(r"[^\W\d][\w$]*")
_DOLLAR_TAG = re.compile("\\$([A-Za-z_\u0080-\U0010FFFF][A-Za-z0-9_\u0080-\U0010FFFF]*)?\\$")
_QMARK = "\x01"          # 雙引號識別字的暫時標記（norm_sql 用）
_IMARK = "\x02"          # 反引號、[..] 識別字的暫時標記（norm_sql 用；SQLite 不會把它們當字串，T-030 T29V-2）


def _ident_token(inner: str, mark: str) -> str:
    """引號識別字的正規化寫法：簡單名稱留名稱（前後加標記），其他（含空白、運算子、引號）換成固定的雜湊名稱，
    讓識別字的內容不會被當成 SQL 條件（T-021 T20V-2；T-030 T29V-2）。"""
    if _SIMPLE_IDENT.fullmatch(inner):
        return mark + inner + mark
    import hashlib
    return " qid_" + hashlib.sha1(inner.encode("utf-8")).hexdigest()[:10] + " "


def _close(sql: str, i: int, end: str) -> int:
    """從 sql[i]（開頭的引號）找對應的結尾位置；end 連寫兩次是跳脫。找不到回 len(sql)。"""
    j, n = i + 1, len(sql)
    while j < n:
        if sql[j] == end:
            if j + 1 < n and sql[j + 1] == end:
                j += 2
                continue
            return j
        j += 1
    return n


def _scan(sql: str, mode: str = "std", mark_idents: bool = False, brackets: list | None = None) -> str:
    """依方言掃描 SQL：去掉註解（換成一個空白），字串常數與引號識別字原樣保留（T-020；T-021 T20V-1）。
    mode：std＝標準 SQL（'' 跳脫、註解不巢狀；SQLite 也是）；pg＝PostgreSQL（另有巢狀 /* */、E'…' 反斜線跳脫、
    $tag$…$tag$ 字串）。PostgreSQL 的 E 字串與 $ 字串改寫成標準的 '…'（內容相同）。
    mark_idents：雙引號識別字改成 _QMARK 標記（簡單名稱）或固定的雜湊名稱（含空白、運算子、引號的名稱），
    讓識別字的內容不會被當成 SQL 條件（T-021 T20V-2）。
    反引號識別字（MySQL、SQLite）兩種 mode 都認；[..] 識別字（SQL Server、SQLite）只有 std 認（PostgreSQL 的 [ 是陣列下標）。
    識別字裡的 --、/*、引號不算註解或字串；mark_idents 時改成 _IMARK 標記或雜湊名稱（T-030 T29V-2）。
    mark_idents＝False 時識別字原樣保留。brackets 給了清單時，把每個 [..] 識別字的內容加進去。"""
    out: list[str] = []
    i, n = 0, len(sql)

    def std_string(inner: str) -> str:
        return "'" + inner.replace("'", "''") + "'"
    while i < n:
        c = sql[i]
        prev_ident = i > 0 and bool(_IDENT_CHAR.match(sql[i - 1]))
        if mode == "pg" and c in "eE" and sql.startswith("'", i + 1) and not prev_ident:
            j, buf = i + 2, []
            while j < n:
                if sql[j] == "\\" and j + 1 < n:
                    buf.append(sql[j + 1])
                    j += 2
                    continue
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    break
                buf.append(sql[j])
                j += 1
            out.append(std_string("".join(buf)))
            i = j + 1
        elif mode == "pg" and c == "$" and not prev_ident and (m := _DOLLAR_TAG.match(sql, i)):
            tag = m.group(0)
            j = sql.find(tag, m.end())
            body = sql[m.end():] if j < 0 else sql[m.end():j]
            out.append(std_string(body))
            i = n if j < 0 else j + len(tag)
        elif c in ("'", '"'):
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:   # '' 或 "" 是跳脫，不是結尾
                        j += 2
                        continue
                    break
                j += 1
            tok = sql[i:j + 1]
            if c == '"' and mark_idents:
                inner = tok[1:-1].replace('""', '"') if tok.endswith('"') and len(tok) > 1 else tok[1:]
                tok = _ident_token(inner, _QMARK)
            out.append(tok)
            i = j + 1
        elif c == "`" or (c == "[" and mode != "pg"):
            end = "`" if c == "`" else "]"
            j = _close(sql, i, end)
            tok = sql[i:j + 1]
            if brackets is not None and c == "[":
                brackets.append(tok[1:-1] if j < n else tok[1:])
            if mark_idents:
                inner = tok[1:j - i].replace(end * 2, end) if j < n else tok[1:]
                tok = _ident_token(inner, _IMARK)
            out.append(tok)
            i = j + 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            out.append(" ")
            i = n if j < 0 else j
        elif sql.startswith("/*", i):
            if mode == "pg":                  # PostgreSQL 的區塊註解可以巢狀
                depth, j = 1, i + 2
                while j < n and depth:
                    if sql.startswith("/*", j):
                        depth, j = depth + 1, j + 2
                    elif sql.startswith("*/", j):
                        depth, j = depth - 1, j + 2
                    else:
                        j += 1
                i = j
            else:
                j = sql.find("*/", i + 2)
                i = n if j < 0 else j + 2
            out.append(" ")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def strip_sql_comments(sql: str, dialect: str | None = None) -> str:
    """去掉 SQL 註解（-- 到行尾、/* … */），字串常數與引號識別字裡的不動（T-020：註解不能讓規則檢查通過）。
    註解換成一個空白，避免前後兩段黏成一個詞。dialect＝postgresql 時另外處理巢狀註解、E'' 與 $tag$ 字串。"""
    return _scan(sql, "pg" if dialect == "postgresql" else "std")


_CMP = r"(?:<>|<=|>=|=|<|>)"


def _norm_one(sql: str, mode: str) -> str:
    s = _scan(sql, "pg" if mode == "pg" else "std", mark_idents=True)
    s = " ".join(s.lower().split())
    s = re.sub(r" ?(<>|!=|<=|>=|=|<|>) ?", r" \1 ", s)            # tg023='Y' 與 tg023 = 'Y' 視為相同
    # 上一行空白已合併成單一空格，用 " ?" 與原本的 \s* 等價；\s* 在長串空白上是平方時間（T-034 順手掃描）
    s = s.replace("!=", "<>")
    if mode == "sqlite":
        # SQLite 把找不到欄位的 "X" 當字串：比較運算子後面、IN (…) 清單裡的 "X" 與 'X' 等價（T-021）
        q = re.escape(_QMARK)
        s = re.sub(rf"({_CMP}) {q}([^{q}]*){q}", r"\1 '\2'", s)
        s = re.sub(rf"\bin \(([^()]*)\)",
                   lambda m: "in (" + re.sub(rf"{q}([^{q}]*){q}", r"'\1'", m.group(1)) + ")", s)
    s = s.replace(_QMARK, "").replace(_IMARK, "")
    s = s.replace(". qid_", ".qid_")   # 帶引號的複雜名稱（雜湊名稱前後有空白）前面的別名也要能去掉
    # 去表別名（g.tg023 → tg023；p.本公司承保比例 → 本公司承保比例；"p"."欄"、[p].[欄] 同上）。
    # 別名與欄名都用 Unicode 識別字規則（T-043）；字串常數裡的「a.b」不動。
    return "".join(part if part.startswith("'") else _ALIAS_PREFIX.sub("", part) for part in _STRING_LIT.split(s))


_STRING_LIT = re.compile(r"('(?:[^']|'')*'?)")
_ALIAS_PREFIX = re.compile(r"(?<![\w$])[^\W\d][\w$]*\.(?=[^\W\d])")


# MySQL 的 /*! … */ 與 MariaDB 的 /*M! … */ 都會執行（T-029 T28V-2）
_EXEC_COMMENT = re.compile(r"/\*M?!")
# 方言不明時 [..] 裡出現這些就算歧義（T-030 T29V-2）
_BRACKET_RISKY = ("'", '"', "`", "--", "/*", "*/", "$")


def _skeleton(sql: str, backslash: bool) -> str:
    """去掉字串常數、引號識別字、註解後剩下的 SQL（字串換成 ''、註解換成空白），用來比對兩種字串解讀的邊界（T-029 T28V-3）。
    backslash＝True 時 '' 與 "" 裡的反斜線當跳脫（MySQL 的解讀）；兩種解讀的註解規則相同，只比字串邊界。"""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c in "'\"`":
            j = i + 1
            while j < n:
                if backslash and c != "`" and sql[j] == "\\":
                    j += 2
                elif sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                    else:
                        break
                else:
                    j += 1
            out.append(c + c)
            i = j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            out.append(" ")
            i = n if j < 0 else j + 2
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            out.append(" ")
            i = n if j < 0 else j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _mysql_markers(sql: str, backslash: bool, dashes: bool = True) -> bool:
    """字串常數、引號識別字、一般註解之外，有沒有 /*!（或 MariaDB 的 /*M!）或後面不接空白的 --（MySQL 與標準解讀不同的寫法，T25V-3）。
    backslash＝True 時字串裡的反斜線當跳脫（MySQL 的解讀）；呼叫端兩種都試，任一種找到就算。
    dashes＝False（T-030，guard 用）：只找 /*! 與 /*M!，照 MySQL 的讀法——--x 不是註解、# 到行尾是註解。"""
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c in "'\"`":
            j = i + 1
            while j < n:
                if backslash and sql[j] == "\\":
                    j += 2
                elif sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                    else:
                        break
                else:
                    j += 1
            i = j + 1
        elif _EXEC_COMMENT.match(sql, i):
            return True
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c == "#" and not dashes:
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
        elif sql.startswith("--", i):
            if i + 2 >= n or not sql[i + 2].isspace():
                if dashes:
                    return True
                i += 2                        # MySQL：--x 是兩個減號，不是註解，後面照樣要看
                continue
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
        else:
            i += 1
    return False


def mysql_exec_comment(sql: str) -> bool:
    """字串常數、引號識別字、一般註解之外有沒有 MySQL 的 /*! … */ 或 MariaDB 的 /*M! … */（會執行的註解）。
    反斜線跳脫與否兩種解讀都試，任一種找到就算（T-030：guard 一律拒絕）。"""
    return bool(_EXEC_COMMENT.search(sql)) and (_mysql_markers(sql, True, False) or _mysql_markers(sql, False, False))


def sql_comments_ambiguous(sql: str, dialect: str | None) -> bool:
    """依方言判斷不了哪段是註解時回 True（呼叫端要 fail closed）。postgresql 有專屬掃描，不會歧義。
    MySQL 另有 # 註解、反斜線跳脫、/*! */（會執行），且 -- 後面要接空白才是註解（--1 是兩個減號）：沒有專屬掃描，
    出現就算歧義（T-022 T21V-6；T-025 T24V-2）。其他方言（含不知道）：標準規則與 PostgreSQL 規則解讀不同就算歧義。"""
    if dialect == "postgresql":
        return False
    if dialect == "mysql" and (any(x in sql for x in ("#", "\\")) or mysql_exec_comment(sql)
                               or re.search(r"--(?!\s)", sql)):
        return True
    if not dialect and ("/*" in sql or "--" in sql) and (_mysql_markers(sql, False) or _mysql_markers(sql, True)):
        return True                  # 方言不明（T-028 T25V-3）：可能是 MySQL，/*! */ 會執行、--1 是兩個減號
    if not dialect and "\\" in sql and _skeleton(sql, False) != _skeleton(sql, True):
        return True                  # 方言不明（T-029 T28V-3）：反斜線讓 MySQL 與標準的字串邊界不同
    if "[" in sql and not dialect:
        # 方言不明（T-030 T29V-2）：[..] 在 SQL Server／SQLite 是識別字，在 PostgreSQL 是陣列下標；
        # 裡面有引號或註解符號時，兩種讀法的字串與註解邊界可能不同 → 判斷不了
        inner: list[str] = []
        _scan(sql, "std", brackets=inner)
        if any(any(x in b for x in _BRACKET_RISKY) for b in inner):
            return True
    # 識別字原樣保留來比（標記只在 std 認 [..] 時才會不同，不能因此算歧義）
    return _scan(sql, "std") != _scan(sql, "pg")



_NAME_QUOTES = {'"': '"', "[": "]", "`": "`"}


def _name_parts(physical: str):
    r"""physical 的各段，依序產生 (引號種類或 "", 內容)。和舊的正規式
    "((?:[^"]|"")*)"|\[((?:[^\]]|\]\])*)\]|`((?:[^`]|``)*)`|([^."\[`]+) 的 finditer 結果相同，但是線性時間：
    沒收尾的 [ 之後再出現的 [ 不必重掃到結尾（T-034 T33V-1 順手掃描；舊寫法在一長串 [ 上是平方時間）。"""
    n, i, unclosed = len(physical), 0, set()
    while i < n:
        c = physical[i]
        if c in _NAME_QUOTES:
            close = _NAME_QUOTES[c]
            end, pair, j = -1, -1, i + 1
            if close not in unclosed:
                while j < n:
                    if physical[j] == close:
                        if j + 1 < n and physical[j + 1] == close:
                            pair = j
                            j += 2
                            continue
                        end = j
                        break
                    j += 1
                if end < 0:
                    end = pair           # 正規式回溯：最後一組成對的收尾字元，前一個當收尾
            if end < 0:
                unclosed.add(close)      # 後面沒有收尾字元：之後同種引號開頭都不會收尾
                i += 1
                continue
            yield c, physical[i + 1:end]
            i = end + 1
        elif c == ".":
            i += 1
        else:
            j = i
            while j < n and physical[j] not in '."[`':
                j += 1
            yield "", physical[i:j]
            i = j


def physical_table_name(physical: str) -> str:
    """physical（可帶 schema、資料庫，各段可加 ""、[..]、`` 引號）的最後一段，小寫、去掉引號。
    引號裡的點是名稱的一部分：'"erp.ch_dan"' → 'erp.ch_dan'（T-031 T30V-3）。"""
    last = ""
    for q, part in _name_parts(physical or ""):
        if q:
            last = part.replace(_NAME_QUOTES[q] * 2, _NAME_QUOTES[q])
        elif part.strip():
            last = part.strip()
    return last.lower()


_MYSQL_SCHEMES = ("mysql", "mariadb")
# 別名（sqlglot 等工具的寫法）→ Source.dialect 的標準名稱（T-030）
_DIALECT_ALIASES = {"postgres": "postgresql", "tsql": "mssql"}


def canonical_dialect(d: str | None) -> str | None:
    """方言名稱正規化（T-029）：去掉前後空白、轉小寫，mariadb 當 mysql。空的回 None。
    T-030：postgres → postgresql、tsql → mssql，去掉 +驅動 後綴。"""
    d = (d or "").strip().lower().split("+", 1)[0].strip()     # mysql+pymysql 這類驅動寫法只看方言（T-030）
    return None if not d else "mysql" if d in _MYSQL_SCHEMES else _DIALECT_ALIASES.get(d, d)


def source_dialect(src) -> str | None:
    """規則比對用的方言（T-028 T25V-3）：Source.dialect 有寫就用它；沒寫時看連線網址（url_env 的環境變數、dev_url），
    任一個是 mysql://、mariadb://（含 mysql+pymysql:// 等驅動寫法）就當 mysql。其他網址不推斷、回 None：
    dev_url 與正式庫可能不同種，推成 sqlite／postgresql 反而會放寬註解判斷；None 會照「方言不明」fail closed。"""
    if src is None:
        return None
    d = canonical_dialect(getattr(src, "dialect", "") or "")
    if d:
        return d
    env = getattr(src, "url_env", "") or ""
    for url in (os.environ.get(env, "") if env else "", getattr(src, "dev_url", "") or ""):
        scheme = url.split(":", 1)[0].split("+", 1)[0].strip().lower() if ":" in url else ""
        if scheme in _MYSQL_SCHEMES:
            return "mysql"
    return None


def norm_sql(sql: str, dialect: str | None = None) -> str:
    """規則覆蓋檢查用：去掉註解、小寫、空白合併、去掉表別名前綴（g.tg023 → tg023）。
    依 Source 方言掃描（T-021 T20V-1）：postgresql 用 PostgreSQL 的規則（巢狀註解、E''、$tag$）；其他方言（含不知道）
    用標準規則，但如果 PostgreSQL 規則的解讀不同（出現 E''、$$、巢狀 /* 等寫法），無法確定哪段是註解，就回傳一個
    不含任何條件的標記，當成「條件缺少」（fail closed）。sqlite 另外把比較運算子後、IN 清單裡的 "X" 當成 'X'。
    雙引號識別字不會被當成條件（T20V-2）。"""
    if dialect == "postgresql":
        return _norm_one(sql, "pg")
    if sql_comments_ambiguous(sql, dialect):
        import hashlib
        return "\x00ambiguous:" + hashlib.sha1(sql.encode("utf-8")).hexdigest() + "\x00"
    return _norm_one(sql, "sqlite" if dialect == "sqlite" else "std")


def sql_uses_param(sql: str, dialect: str | None, name: str) -> bool | None:
    """SQL 的語法樹裡有沒有綁定參數 :name（字串常數、註解裡的 ':name'、:name_x 都不算，T43V-4）；解析不了回傳 None。
    在分析工作行程裡跑（T-071）；超過時限也回 None（當成解析不了）。"""
    from . import analysis
    try:
        return analysis.call("sql_uses_param", sql, dialect, name)
    except analysis.AnalysisTimeout:
        return None


def _sql_uses_param_local(sql: str, dialect: str | None, name: str) -> bool | None:
    import sqlglot
    from sqlglot import exp

    from .sources import parse_dialect
    try:
        tree = sqlglot.parse_one((sql or "").strip().rstrip(";"), read=parse_dialect(dialect))
    except Exception:  # noqa: BLE001
        return None
    return any(isinstance(n, exp.Placeholder) and n.name == name for n in tree.walk())


SNAPSHOT_MODE_MISSING = "存量型（additivity: snapshot）沒有宣告 snapshot_mode，compute 會拒絕（存量算法以宣告為準，D-104）"


def snapshot_mode_problems(obj, dialect: str | None) -> list[str]:
    """指標 snapshot_mode 宣告的自相矛盾（T-043；T-048 T43V-5 起存檔、載入時就檢查，不等到 compute）。
    時間欄要從 outputs 推（compute 才知道），這裡只查不必連線、不必推時間欄就能確定的錯。"""
    mode = getattr(obj, "snapshot_mode", "") or ""
    if getattr(obj, "kind", "") != "metric":
        return []
    if not mode:   # 存量型必須宣告（D-104、T-053）；只宣告 snapshot_field（實體快照表）等於宣告 last
        if obj.additivity == "snapshot" and not obj.snapshot_field:
            return [f"{SNAPSHOT_MODE_MISSING}；可寫 as_of（時間欄是事件日、sql 用 :as_of 算期末存量）、"
                    "event（依期間篩事件日）或 last（時間欄是快照日）"]
        return []
    out = []
    if obj.additivity != "snapshot":
        out.append(f"宣告了 snapshot_mode（{mode}），additivity 要是 snapshot（現在是 {obj.additivity}）")
    if obj.snapshot_field and mode != "last":
        out.append(f"宣告了 snapshot_field（實體快照表），snapshot_mode 只能是 last（現在是 {mode}）")
    if mode == "as_of" and obj.sql and sql_uses_param(obj.sql, dialect, "as_of") is False:
        out.append("snapshot_mode 是 as_of，但 sql 沒有用到 :as_of 參數（字串、註解裡的不算），算不到期末的存量")
    return out


def _gaps(obj):
    """核可前必填的空格；衍生指標不寫 sql，不要求 sql（DM-I1）。"""
    exempt = {"sql"} if getattr(obj, "derived", None) is not None else set()
    return [(p, label) for p, label in iter_gaps(obj) if p not in exempt]


class Store:
    def __init__(self, root: Path | str, overrides: dict[str, dict | None] | None = None):
        """overrides：以「語意包/資料夾/id.yaml」為鍵，用給定內容取代（None 代表刪除）磁碟上的檔案，
        不寫檔就能載入「套用變更後」的語意（governance 的驗證與核可前試算用）。"""
        self.root = Path(root)
        self.overrides = dict(overrides or {})
        self.packages: dict[str, Package] = {}
        self.objects: dict[str, Semantic] = {}       # 全名 pkg.id → 物件
        self.files: dict[str, Path] = {}
        self.problems: list[Problem] = []
        self.refs: dict[str, list[tuple[str, str, str]]] = {}  # 參照者 → [(欄位, 被參照者全名, 種類)]
        self.used_by: dict[str, list[tuple[str, str]]] = {}    # 被參照者 → [(參照者, 欄位)]
        self.terms: dict[tuple[str, str, str], set[str]] = {}  # (pkg, 層, 正規化詞) → {擁有者}
        self._sections: dict[str, list] = {}                    # 文件全名 → 段落（快取）
        self.load()

    # ------------------------------------------------------------ 載入

    def _where(self, full: str) -> str:
        return str(self.files[full].relative_to(self.root))

    def _yaml(self, f: Path):
        where = str(f.relative_to(self.root))
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            self.problems.append(Problem(where, f"YAML 格式錯誤：{e}"))
            return None
        if data is None:
            return {}
        if not isinstance(data, dict):
            self.problems.append(Problem(where, f"最外層必須是鍵值對（mapping），這裡是 {type(data).__name__}"))
            return None
        return data

    def load(self):
        folders = by_folder()
        if not self.root.is_dir():
            self.problems.append(Problem(str(self.root), "語意目錄不存在"))
            return
        for pdir in sorted(p for p in self.root.iterdir() if p.is_dir() and not p.name.startswith(".")):
            if not _NAME.fullmatch(pdir.name):
                self.problems.append(Problem(pdir.name, "語意包名稱只能用英數字、底線、連字號，且不得含「.」"))
                continue
            meta = self._yaml(pdir / "package.yaml") if (pdir / "package.yaml").exists() else {}
            if meta is None:
                meta = {}
            imports = meta.get("imports", [])
            if not isinstance(imports, list) or not all(isinstance(i, str) for i in imports):
                self.problems.append(Problem(f"{pdir.name}/package.yaml", "imports 必須是語意包名稱的清單"))
                imports = []
            approvers = meta.get("approvers")
            if approvers is not None and (not isinstance(approvers, list) or not all(isinstance(a, str) for a in approvers)):
                self.problems.append(Problem(f"{pdir.name}/package.yaml", "approvers 必須是身分名稱的清單"))
                approvers = []                  # 寫壞了就沒人能核可（fail closed）
            if approvers is not None:
                approvers = [unicodedata.normalize("NFKC", a).strip().casefold() for a in approvers if a.strip()]
            self.packages[pdir.name] = Package(pdir.name, imports, meta.get("description", ""),
                                               int(meta.get("approvals_required", 1)), approvers,
                                               meta.get("require_eval") is True)
            pk = self.packages[pdir.name]
            if pk.approvers is not None and len(set(pk.approvers)) < pk.approvals_required:   # T-020：永遠湊不齊核可人數
                self.problems.append(Problem(f"{pdir.name}/package.yaml",
                                             f"approvers 只有 {len(set(pk.approvers))} 人，少於 approvals_required "
                                             f"{pk.approvals_required}：任何變更都無法生效", "warning"))
            seen: set[str] = set()
            for sub in sorted(p for p in pdir.iterdir() if p.is_dir() and not p.name.startswith(".")):
                if sub.name == ASSET_FOLDER:
                    continue
                cls = folders.get(sub.name)
                if cls is None:
                    self.problems.append(Problem(str(sub.relative_to(self.root)),
                                                 "不認得的資料夾；可用的有 " + "、".join(sorted(folders))))
                    continue
                for f in sorted(sub.iterdir()):
                    if f.suffix == ".yml":
                        self.problems.append(Problem(str(f.relative_to(self.root)), "副檔名請用 .yaml，.yml 不會被載入"))
                    elif f.suffix == ".yaml":
                        rel = f.relative_to(self.root).as_posix()
                        seen.add(rel)
                        if rel not in self.overrides:
                            self._load_file(self.packages[pdir.name], cls, f)
                        elif self.overrides[rel] is not None:
                            self._load_file(self.packages[pdir.name], cls, f, dict(self.overrides[rel]))
            for rel, raw in sorted(self.overrides.items()):  # 磁碟上還沒有的檔案（新增）
                parts = rel.split("/")
                if raw is None or rel in seen or len(parts) != 3 or parts[0] != pdir.name or parts[1] not in folders:
                    continue
                self._load_file(self.packages[pdir.name], folders[parts[1]], self.root / rel, dict(raw))
        self._check_packages()
        self._resolve()

    def _load_file(self, pkg: Package, cls: type[Semantic], f: Path, raw: dict | None = None):
        where = str(f.relative_to(self.root))
        raw = self._yaml(f) if raw is None else raw
        if raw is None:
            return
        raw.setdefault("id", f.stem)
        if raw["id"] != f.stem:
            self.problems.append(Problem(where, f"id「{raw['id']}」必須和檔名相同"))
            return
        if not _NAME.fullmatch(str(raw["id"])):
            self.problems.append(Problem(where, "id 只能用英數字、底線、連字號，且不得含「.」"))
            return
        try:
            obj = cls.model_validate(raw)
        except ValidationError as e:
            for err in e.errors():
                loc = ".".join(str(x) for x in err["loc"])
                self.problems.append(Problem(where, f"{loc}：{err['msg']}"))
            return
        if not obj.name.strip():
            self.problems.append(Problem(where, "name 不可為空"))
        full = f"{pkg.name}.{obj.id}"
        if full in self.objects:
            self.problems.append(Problem(where, f"id 與 {self._where(full)} 重複（同一語意包內 id 不可重複）"))
            return
        self.objects[full] = obj
        self.files[full] = f

    def _check_packages(self):
        for pkg in self.packages.values():
            for imp in pkg.imports:
                if imp not in self.packages:
                    self.problems.append(Problem(f"{pkg.name}/package.yaml", f"引用了不存在的語意包 {imp}"))
                elif imp == pkg.name:
                    self.problems.append(Problem(f"{pkg.name}/package.yaml", "不能引用自己"))
            # 循環引用
            stack, seen = [(pkg.name, [pkg.name])], set()
            while stack:
                cur, path = stack.pop()
                for nxt in self.packages.get(cur, Package(cur)).imports:
                    if nxt == pkg.name and len(path) > 1:
                        self.problems.append(Problem(f"{pkg.name}/package.yaml", "循環引用：" + " → ".join(path + [nxt])))
                        stack = []
                        break
                    if nxt not in seen and nxt in self.packages:
                        seen.add(nxt)
                        stack.append((nxt, path + [nxt]))

    # ------------------------------------------------------------ 參照、同義詞、反向索引

    def package_of(self, full: str) -> str:
        return full.split(".", 1)[0]

    def visible(self, pkg: str) -> list[str]:
        """這個語意包看得到的語意包：自己＋引用的（遞迴）。"""
        seen, todo = [], [pkg]
        while todo:
            p = todo.pop(0)
            if p in seen or p not in self.packages:
                continue
            seen.append(p)
            todo.extend(self.packages[p].imports)
        return seen

    def resolve(self, ref: str, from_pkg: str) -> str | None:
        """依可見範圍解析參照；全名（pkg.id）也必須在可見範圍內。"""
        vis = self.visible(from_pkg)
        if "." in ref:
            p = ref.split(".", 1)[0]
            return ref if p in vis and ref in self.objects else None
        for p in vis:
            if f"{p}.{ref}" in self.objects:
                return f"{p}.{ref}"
        return None

    def _resolve(self):
        for full, obj in self.objects.items():
            pkg = self.package_of(full)
            where = self._where(full)
            for path, marker, ref in iter_refs(obj):
                target = self.resolve(ref, pkg)
                if target is None:
                    hint = "（不在這個語意包引用的範圍內）" if "." in ref and ref in self.objects else ""
                    self.problems.append(Problem(where, f"{path} 指到不存在的「{ref}」{hint}"))
                    continue
                kind = self.objects[target].kind
                if marker.target != "*" and kind != marker.target:
                    self.problems.append(Problem(where, f"{path} 應該指到 {marker.target}，但「{ref}」是 {kind}"))
                    continue
                self.refs.setdefault(full, []).append((path, target, kind))
                self.used_by.setdefault(target, []).append((full, path))
            self._check_status(full, obj, where)
            # 驗收題不進任何同義詞層（DQ-R5，T-081-4）：名稱可與指標相同，也不會被 search／context 比對到
            owner_terms = set() if obj.kind == "question" else {norm_term(t) for t in obj.terms if t.strip()}
            for t in owner_terms:
                self.terms.setdefault((pkg, obj.layer, t), set()).add(full)
            if obj.kind == "codeset":
                self._check_codeset(full, obj, pkg)
        for (pkg, layer, term), owners in self.terms.items():
            if len(owners) > 1:
                names = "、".join(sorted(owners))
                self.problems.append(Problem(f"語意包 {pkg}（{layer} 層）", f"「{term}」同時是 {names} 的名稱或同義詞（H-002 R6）"))
        self._check_replacements()
        self._check_rule_coverage()
        self._check_snapshot_modes()
        self._check_derived()
        self._check_assets()

    def _check_status(self, full: str, obj: Semantic, where: str):
        if obj.status == "deprecated" and not (obj.replaced_by or "").strip():
            self.problems.append(Problem(where, "停用（deprecated）的物件要寫 replaced_by"))
        if obj.status == "approved":
            for path, label in _gaps(obj):
                self.problems.append(Problem(where, f"已核可但「{label}」（{path}）還是空的"))

    def _check_codeset(self, full: str, obj, pkg: str):
        where = self._where(full)
        codes: dict[str, str] = {}
        seen: dict[str, str] = {}
        for v in obj.values:
            if v.code in codes:
                self.problems.append(Problem(where, f"代碼 {v.code} 重複（{codes[v.code]}、{v.label}）"))
            codes[v.code] = v.label
            for t in {norm_term(x) for x in [v.label, *v.aliases] if x.strip()}:
                if t in seen and seen[t] != v.code:
                    self.problems.append(Problem(where, f"「{t}」同時指向代碼 {seen[t]} 與 {v.code}"))
                seen[t] = v.code
                # 代碼值也是業務用語：和其他業務用語撞名要擋，但同一個代碼表內不重複計
                self.terms.setdefault((pkg, "business", t), set()).add(f"{full}={v.code}")

    def _check_replacements(self):
        for full, obj in self.objects.items():
            if not obj.replaced_by:
                continue
            target = self.resolve(obj.replaced_by, self.package_of(full))
            if not target:
                continue  # 不存在已在 _resolve 回報
            where = self._where(full)
            if target == full:
                self.problems.append(Problem(where, "replaced_by 不能指向自己"))
            elif self.objects[target].kind != obj.kind:
                self.problems.append(Problem(where, f"replaced_by 必須是同一種物件（{obj.kind}），「{obj.replaced_by}」是 {self.objects[target].kind}"))
            seen, cur = {full}, target
            while cur:
                if cur in seen:
                    self.problems.append(Problem(where, "replaced_by 形成循環"))
                    break
                seen.add(cur)
                nxt = self.objects[cur].replaced_by
                cur = self.resolve(nxt, self.package_of(cur)) if nxt else None

    def _check_rule_coverage(self):
        """受規則約束的物件，SQL 必須真的含有規則的條件（規則文字與 SQL 不會各說各話）。"""
        for full, obj in self.objects.items():
            if not obj.accepts_rules:
                continue
            execs = [(sql, self.dialect_of(full, sf)) for _, sql, sf in iter_executables(obj)]
            if not execs:
                continue
            for rfull in self.rules_for(full):
                frags = self.objects[rfull].sql_any
                if frags and self.rule_binds_sql(full, rfull) and not any(norm_sql(f, d) in norm_sql(sql, d) for sql, d in execs for f in frags):
                    self.problems.append(Problem(self._where(full),
                                                 f"受規則 {rfull} 約束，但 SQL 裡沒有它要求的條件（{' 或 '.join(self.objects[rfull].sql_any)}）"))

    def _check_snapshot_modes(self):
        """snapshot_mode 宣告錯誤（T43V-5）：載入時出 warning（fly check 看得到）；propose／update／approve 時當錯誤擋下。"""
        for full, obj in self.objects.items():
            for msg in snapshot_mode_problems(obj, self.dialect_of(full)):
                self.problems.append(Problem(self._where(full), msg, "warning"))

    def _check_derived(self):
        """衍生指標的格式（T-081-3A）：載入時當錯誤（fly check 紅、propose／update 擋下）。"""
        for full in self.objects:
            for msg in derived_problems(self, full):
                self.problems.append(Problem(self._where(full), msg))

    def _physical_name(self, table_full: str) -> str:
        """表的實體名（小寫、去掉 schema 與引號），規則覆蓋比對用。"""
        return physical_table_name(self.objects[table_full].physical)

    def _sql_tables(self, sql: str, dialect: str | None, names: set[str]) -> set[str]:
        """names 裡哪些實體表名以完整的詞出現在 SQL（去註解後）中。
        判斷不了哪段是註解時（與 norm_sql 同一套歧義判斷）不去註解、直接在原文找，等於各種解讀取聯集（T24V-2）。"""
        sql = sql or ""
        s = (sql if sql_comments_ambiguous(sql, dialect) else strip_sql_comments(sql, dialect)).lower()
        return {n for n in names if re.search(rf"(?<![\w$]){re.escape(n)}(?![\w$])", s)}

    def rule_tables(self, rfull: str) -> set[str]:
        """規則約束的實體表（D-071）：applies_to 的表、欄位所在的表；指標／概念等則是它自己 SQL 用到的表與它參照的表。"""
        rule = self.objects[rfull]
        all_tables = {self._physical_name(t) for t in self.of_kind("table")}
        out: set[str] = set()
        for a in rule.applies_to:
            t = self.resolve(a, self.package_of(rfull))
            if not t or t not in self.objects:
                continue
            obj = self.objects[t]
            if obj.kind == "table":
                out.add(self._physical_name(t))
                continue
            if obj.kind == "field":
                tt = self.resolve(obj.table, self.package_of(t))
                if tt in self.objects:
                    out.add(self._physical_name(tt))
                continue
            for _, sql, sf in iter_executables(obj):
                out |= self._sql_tables(sql, self.dialect_of(t, sf), all_tables)
            for _, target, kind in self.refs.get(t, []):
                if kind == "table":
                    out.add(self._physical_name(target))
        return out

    def rule_binds_sql(self, full: str, rfull: str) -> bool:
        """規則是否要求這個物件的 SQL 含 sql_any（D-071）：物件本身是 applies_to 的目標、uses 直接寫了這條規則，
        或自己的可執行 SQL（去註解後）用到規則約束的表。只經 uses 間接連到、自己 SQL 沒碰那些表的物件不要求。
        判斷不了約束哪些表時保守要求。"""
        rule = self.objects[rfull]
        if full in {self.resolve(a, self.package_of(rfull)) for a in rule.applies_to}:
            return True
        if any(target == rfull for _, target, _ in self.refs.get(full, [])):
            return True
        tables = self.rule_tables(rfull)
        if not tables:
            return True
        obj = self.objects[full]
        return any(self._sql_tables(sql, self.dialect_of(full, sf), tables) for _, sql, sf in iter_executables(obj))

    def sql_binds_rule(self, sql: str, dialect: str | None, rfull: str) -> bool:
        """一段獨立的 SQL（例如驗收題的標準答案）是否要含規則的 sql_any（D-071 延伸到 gold，T-024）：
        SQL（去註解後）用到規則約束的表才要求；判斷不了約束哪些表時保守要求。"""
        tables = self.rule_tables(rfull)
        return not tables or bool(self._sql_tables(sql, dialect, tables))

    def dialect_of(self, full: str, src_field: str = "source") -> str | None:
        """物件的 SQL 跑在哪種資料庫（它的 Source 的 dialect）；不知道回傳 None（規則比對用，T-021）。"""
        ref = getattr(self.objects.get(full), src_field, None)
        src = self.resolve(ref, self.package_of(full)) if ref else None
        return source_dialect(self.objects.get(src)) if src else None

    def asset_path(self, full: str, rel: str) -> Path | None:
        """語意包內 docs/ 資料夾裡的檔案；路徑跑出 docs/ 之外回傳 None。"""
        pdir = (self.root / self.package_of(full)).resolve()
        p = (pdir / rel).resolve()
        return p if p.is_relative_to(pdir / ASSET_FOLDER) else None

    def sections(self, full: str):
        """文件物件的段落（見 documents.py）；檔案不存在或格式不支援會丟出例外。"""
        from .documents import sections
        cache = self._sections
        if full not in cache:
            obj = self.objects[full]
            hashes = list(iter_content_hashes(obj))
            if not hashes:
                raise KeyError(f"{full} 不是文件")
            path = self.asset_path(full, hashes[0][2])
            if path is None or not path.is_file():
                raise FileNotFoundError(f"{full} 的檔案不存在：{hashes[0][2]}")
            cache[full] = sections(path)
        return cache[full]

    def _check_assets(self):
        """文件類物件：檔案要在語意包的 docs/ 裡、雜湊不符就提醒改版；basis 的段落要存在。"""
        from .documents import UnsupportedDocument, find_section, sha256
        for full, obj in self.objects.items():
            where = self._where(full)
            for path, recorded, rel in iter_content_hashes(obj):
                f = self.asset_path(full, rel) if rel else None
                if f is None:
                    self.problems.append(Problem(where, f"檔案路徑「{rel}」必須在語意包的 {ASSET_FOLDER}/ 資料夾裡"))
                    continue
                if not f.is_file():
                    self.problems.append(Problem(where, f"找不到檔案 {rel}"))
                    continue
                if obj.kind == "document":
                    try:
                        self.sections(full)
                    except UnsupportedDocument as e:
                        self.problems.append(Problem(where, f"文件無法切段：{e}"))
                actual = sha256(f)
                if recorded and recorded != actual:
                    users = "、".join(f"{u}（{p}）" for u, p in self.impact(full, transitive=True)) or "（目前沒有物件引用）"
                    self.problems.append(Problem(where, f"文件已變更（{path} 不符，現在是 {actual}）。請重新核對引用它的物件：{users}；"
                                                        f"核對後把 {path} 更新為新值", "warning"))
        for full, obj in self.objects.items():
            for path, sec, ref in iter_sections(obj):
                doc = self.resolve(ref, self.package_of(full)) if ref else None
                if not doc or self.objects[doc].kind != "document":
                    continue  # 參照錯誤已在 _resolve 回報
                try:
                    secs = self.sections(doc)
                except (FileNotFoundError, UnsupportedDocument):
                    continue  # 檔案問題已在上面回報
                if find_section(secs, sec) is None:
                    ids = "、".join(s.id for s in secs)
                    self.problems.append(Problem(self._where(full), f"{path}「{sec}」不在 {doc} 裡（有的段落：{ids}）"))

    # ------------------------------------------------------------ 查詢

    def errors(self) -> list[Problem]:
        return [p for p in self.problems if p.level == "error"]

    def warnings(self) -> list[Problem]:
        out = [p for p in self.problems if p.level == "warning"]
        for full, obj in self.objects.items():
            if obj.status != "approved":
                continue
            for path, target, _ in self.refs.get(full, []):
                if path == "replaced_by":
                    continue
                st = self.objects[target].status
                if st != "approved":
                    out.append(Problem(full, f"已核可，但 {path} 用到的 {target} 是 {st}", "warning"))
        return out

    def gaps(self) -> list[Problem]:
        out = []
        for full, obj in self.objects.items():
            if obj.status == "draft":
                for path, label in _gaps(obj):
                    out.append(Problem(full, f"缺「{label}」（{path}）", "gap"))
        return out

    def find(self, term: str, pkg: str | None = None) -> list[str]:
        """依名稱或同義詞找物件（含引用的語意包）。業務用語優先，其次語意型別、結構；
        同一個詞在不同語意包有不同意思時回傳全部候選。代碼值以「代碼表全名=代碼」表示。
        pkg 沒給：SEMANTIC_PACKAGE 或唯一的語意包（見 pick_package）。"""
        pkg = pkg or pick_package(self)
        t = norm_term(term)
        out: list[str] = []
        for layer in ("business", "type", "schema"):
            for p in self.visible(pkg):
                for o in sorted(self.terms.get((p, layer, t), set())):
                    if o not in out:
                        out.append(o)
        return out

    def closure(self, full: str) -> list[str]:
        """沿參照（不含 replaced_by）遞迴走到的所有物件，包含自己；有循環也會停。"""
        if full not in self.objects:
            raise KeyError(f"沒有這個語意物件：{full}（請用全名：語意包.id）")
        seen, todo = [full], [full]
        while todo:
            cur = todo.pop()
            if cur != full and self.objects[cur].kind == "rule":
                continue  # 規則的 applies_to 是掛載點，不是依賴；不從規則往外走
            for path, target, _ in self.refs.get(cur, []):
                if path == "replaced_by" or target in seen:
                    continue
                seen.append(target)
                todo.append(target)
        return seen

    def rules_for(self, full: str) -> list[str]:
        """適用於這個物件的共通規則：規則套用的目標，落在這個物件的參照閉包裡（含多層間接）。
        只有 accepts_rules 的物件會被套用；草稿與停用的規則不套用。"""
        obj = self.objects.get(full)
        if obj is None:
            raise KeyError(f"沒有這個語意物件：{full}（請用全名：語意包.id）")
        if not obj.accepts_rules:
            return []
        reach = set(self.closure(full))
        out = []
        for rfull, robj in self.objects.items():
            if robj.kind != "rule" or robj.status != "approved":
                continue
            if rfull in reach:  # 直接寫在 uses 裡的規則
                out.append(rfull)
                continue
            targets = {self.resolve(a, self.package_of(rfull)) for a in robj.applies_to}
            if targets & reach:
                out.append(rfull)
        return out

    def impact(self, full: str, transitive: bool = False) -> list[tuple[str, str]]:
        """刪除或改名前看影響範圍：誰參照了它；transitive=True 時包含間接參照（H-002 R8）。"""
        if full not in self.objects:
            raise KeyError(f"沒有這個語意物件：{full}（請用全名：語意包.id）")
        out = list(self.used_by.get(full, []))
        if transitive:
            seen = {full} | {u for u, _ in out}
            todo = [u for u, _ in out]
            while todo:
                cur = todo.pop()
                for u, path in self.used_by.get(cur, []):
                    if u not in seen:
                        seen.add(u)
                        out.append((u, f"間接（經 {cur}）"))
                        todo.append(u)
        return out

    def can_delete(self, full: str) -> tuple[bool, list[tuple[str, str]]]:
        """還有人參照就不能刪（H-002 R8）；回傳 (可否刪除, 擋住它的參照者)。"""
        users = [(u, p) for u, p in self.impact(full) if u != full]
        return (not users, users)

    def of_kind(self, kind: str) -> dict[str, Semantic]:
        if kind not in REGISTRY:
            raise KeyError(kind)
        return {k: v for k, v in self.objects.items() if v.kind == kind}


# ------------------------------------------------------------ 預設語意包與 Source（T-007：不寫死任何名稱）

def pick_package(store: Store, package: str | None = None) -> str:
    """要用的語意包：呼叫端指定 > 環境變數 SEMANTIC_PACKAGE > 只有一個語意包時用它。
    都沒有（或有多個語意包卻沒指定）就丟 ValueError 並列出可選的，不猜。"""
    pkg = package or os.environ.get("SEMANTIC_PACKAGE") or None
    names = sorted(store.packages)
    if pkg is None:
        if len(names) == 1:
            return names[0]
        if not names:
            raise ValueError(f"語意目錄 {store.root} 裡沒有任何語意包；先建一個資料夾並放 package.yaml")
        raise ValueError(f"有多個語意包（{'、'.join(names)}），請用環境變數 SEMANTIC_PACKAGE 指定要用哪一個")
    if pkg not in store.packages:
        raise ValueError(f"沒有語意包 {pkg}；有的：{'、'.join(names) or '（無）'}")
    return pkg


def visible_sources(store: Store, package: str) -> list[str]:
    vis = store.visible(package)
    return sorted(f for f in store.of_kind("source") if store.package_of(f) in vis)


def pick_source(store: Store, package: str, source: str | None = None) -> str:
    """要連的 Source（全名）：有指定就在可見範圍解析；沒指定時可見範圍只有一個就用它，
    沒有或有多個就丟 ValueError（多個時列出可選的），不猜。"""
    if source:
        full = store.resolve(source, package)
        if not full or store.objects[full].kind != "source":
            raise ValueError(f"沒有這個 Source：{source}；可用的：{'、'.join(visible_sources(store, package)) or '（無）'}")
        return full
    srcs = visible_sources(store, package)
    if len(srcs) == 1:
        return srcs[0]
    if not srcs:
        raise ValueError(f"語意包 {package} 看得到的範圍裡還沒有 Source；先用 propose(kind=\"source\", …) 建一個")
    raise ValueError(f"有多個 Source（{'、'.join(srcs)}），請用 source 參數指定要用哪一個")

"""敏感欄位遮罩（T-010 R-03，D-034；T-015 補強整列參照與別名欄位清單；T-019 補 star 欄位清單與表函式）。

規則：輸出欄位的運算式裡直接用到敏感欄位（直接選取、CAST、運算、CASE、MIN／MAX、string_agg、視窗函式…）就遮罩成 ***；
只在 SUM／AVG／COUNT／STDDEV／VARIANCE（非視窗）裡用到的不遮罩（彙總數字允許）。
經過 CTE、子查詢、UNION 改名的欄位會追到底（名稱層級：改名後的別名也當成敏感）。SELECT * 依結果欄名比對。

「沾到敏感欄位的關係」（受污染關係）：實體表（這裡不知道實體表有哪些欄位，一律算）、內容沾到敏感欄位的
CTE／子查詢、參數沾到敏感欄位的表函式（unnest、json_each、jsonb_each_text、generate_series…）、VALUES、LATERAL。
以下一律當成沾到敏感欄位、遮罩（不確定就遮，安全的一側）：
- 整列參照：把受污染關係的名稱當欄位用（`SELECT c FROM coptd c`、`row_to_json(c)`、`json_agg(c)`、
  `to_jsonb(c) -> 'x'`），以及出現在運算式裡的 `c.*`、`*`（`to_jsonb(c.*)`、`ROW(c.*)`）。COUNT(*) 不算。
  沒沾到敏感欄位的表函式別名（`generate_series('2026-01-01'::date, …) m` 的 m）不算整列參照（T-019：不過度遮罩）
- 實體表的別名欄位清單（`coptd AS c(a, b, …)`）：這裡不知道實體欄位順序，清單裡的名字全部當成敏感
- CTE／子查詢的欄位清單套在含 `*` 的查詢上（`WITH x(a, …, g) AS (SELECT * FROM coptd)`）：`*` 之後位置對不上，
  從 `*` 起的名字全部當成敏感；UNION 某一段有 `*` 時同理（T-019 VM-1、VM-2）
- 受污染的表函式：別名、別名欄位都當成敏感；`別名.欄` 一律遮；沒有欄位清單時（`json_each(json_array(amt))`
  的 value、`unnest(ARRAY[amt])` 的 unnest），同一層 SELECT 裡沒有指明來源的欄位一律遮（T-019 VM-3）

這是應用層的縱深防禦，擋不住所有繞法（例如 WHERE 條件逐步試值、以唯一鍵 GROUP BY 再 SUM）；
真正的防線是資料庫：各部門角色對敏感欄位 REVOKE SELECT（docs/deploy.md 1.1；正式模式啟動時檢查，T-019）。
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import sqlglot
from sqlglot import exp

from .sources import _PARAM, db_identity, dev_mode, identity_timeout_s, parse_dialect, search_schemas, url_for

MASKED_SENSITIVITY = {"confidential", "pii"}   # 這兩級的欄位遮罩（D-034）；server／compute 都從這裡取


# ------------------------------------------------------------ 哪些欄位要遮（T-046：query、compute、profile、get 共用）
#
# 規則（宣告優先、名稱層級、寧可多遮）：
# 1. 欄位自己宣告 sensitivity: confidential／pii → 遮。
# 2. 同一個 Source 裡，有任何欄位（含草稿）宣告機密／個資，且實體欄名相同（不分大小寫）→ 也遮。
#    query 的遮罩是在 SQL 的名稱層級判斷（masked_columns 不知道結果欄來自哪張表），
#    `SELECT 姓名 FROM 業務員` 會因為「被保險人.姓名」標 pii 而遮；compute 以同欄當維度、profile 回樣本值也必須遮，
#    否則同一個值一條路徑遮、另一條明文（T-046）。沒有依欄名字面（「姓名」「phone」…）猜的啟發式。
#
# T-049 依表精確遮罩（選用：SEMANTIC_MASK_PRECISE=1 開啟；預設關閉＝D-099 名稱層級，D-120）：
# 2'. get／compute 維度／profile：只有「同一個 Source、同一張實體表（schema＋表名）、同一個實體欄」有欄位宣告機密才遮。
#     query：結果欄能沿著純欄位參照（改名、子查詢、CTE、每段都追得到的 UNION）追到「已宣告的實體表＋欄」時，
#     依該欄宣告決定；追不到（運算式、JOIN 沒指明表、SELECT *、表函式、LATERAL、未宣告的表或 view…）
#     一律照 2. 名稱層級多遮（fail closed）。
#
# T-060：
# - 共用實體連線（T-051，OQ-040）：連到同一個實體資料庫（正規化後的 sqlite 路徑／PG DSN，或同一個連線環境變數）
#   的多個 Source 合併判斷：任一個 Source 宣告機密／個資，其他 Source 讀同一張表、同名欄也遮。
# - PG 未限定的表名（T55V-1）：只有 search_path 解析結果（sources.search_schemas）只有 public 時才當成 public；
#   否則（或查不到）未限定的表名一律當成未宣告 → 名稱層級多遮。schema 名照識別字規則比對（T55V-2，"PUBLIC" ≠ public）。

PRECISE_ENV = "SEMANTIC_MASK_PRECISE"
_DEFAULT_SCHEMAS = {"", "public", "main", "dbo"}          # 方言規則不明時（照寫法原樣比）當成預設 schema 的名字
_DIALECT_DEFAULT_SCHEMA = {"sqlite": "main", "postgres": "public"}   # 已照 _ident 正規化後比對（T55V-2）


def precise_enabled() -> bool:
    """T-049 依表精確遮罩是否開啟：預設關閉（D-120，D-099 名稱層級），SEMANTIC_MASK_PRECISE=1／true／yes／on 開啟。"""
    return os.environ.get(PRECISE_ENV, "0").strip().lower() in {"1", "true", "yes", "on"}


_PRECISE_DIALECTS = {"sqlite", "postgresql"}


def _scheme(url: str) -> str | None:
    """連線字串的後端（canonical：postgresql、sqlite、mysql、mssql…）；看不出來回 None。"""
    from .store import canonical_dialect
    u = (url or "").strip()
    return canonical_dialect(u.split(":", 1)[0]) if ":" in u else None


def _source_urls(store, source_full: str, wide: bool = False) -> list[str]:
    """這個 Source 可能用到的連線字串：url_env、compute_url_env 的環境變數值；dev_url 只在開發環境（wide＝True 時一律算）。"""
    src = store.objects.get(source_full)
    if src is None:
        return []
    out = [os.environ[e] for e in (getattr(src, "url_env", None), getattr(src, "compute_url_env", None))
           if e and os.environ.get(e)]
    dev = getattr(src, "dev_url", None)
    if dev and (wide or dev_mode()):
        out.append(dev)
    return out


def precise_dialect(store, source_full: str) -> str | None:
    """T-063 T61V-3：精確遮罩可用的方言。Source.dialect 與實際會用到的連線網址都確定是同一個，而且是 sqlite 或
    postgresql 時回 "sqlite"／"postgresql"；沒寫又看不出網址、彼此不一致、其他方言（mssql、mysql…）一律 None
    （名稱層級；識別字大小寫、search_path 規則只對這兩種確定）。"""
    from .store import canonical_dialect
    src = store.objects.get(source_full)
    if src is None:
        return None
    cands = set()
    if d := canonical_dialect(getattr(src, "dialect", "") or ""):
        cands.add(d)
    for u in _source_urls(store, source_full):
        cands.add(_scheme(u) or "?")
    return next(iter(cands)) if len(cands) == 1 and cands <= _PRECISE_DIALECTS else None


def precise_for(store, source_full: str) -> bool:
    """這個 Source 用依表精確遮罩嗎：開關開啟，而且方言確定是 sqlite／PostgreSQL（T-063 T61V-3）；否則名稱層級。"""
    return precise_enabled() and precise_dialect(store, source_full) is not None


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_FOLDING = {"sqlite", "postgres"}   # 識別字大小寫規則確定的方言（T-055）；其他方言名字只能照原樣比


def _fold(name: str) -> str:
    """只把 ASCII 字母轉小寫（sqlite、PostgreSQL 的識別字規則；Python 的 lower() 會連 Ä→ä 一起轉，T49V-1）。"""
    return name.translate(_ASCII_LOWER)


def _ident(node, dialect: str | None) -> str:
    """識別字比對用的正規化：sqlite 只對 ASCII 不分大小寫；PostgreSQL 未加引號只把 ASCII 轉小寫、加引號照原樣；
    其他方言照寫法原樣（對不上就當成未宣告的表 → 名稱層級多遮，安全的一側）。"""
    if node is None:
        return ""
    name = node.name if isinstance(node, exp.Identifier) else str(node)
    quoted = isinstance(node, exp.Identifier) and node.quoted
    if dialect == "sqlite" or (dialect == "postgres" and not quoted):
        return _fold(name)
    return name


def _cte_ident(cte) -> exp.Identifier | None:
    ta = cte.args.get("alias")
    return ta.this if isinstance(ta, exp.TableAlias) and isinstance(ta.this, exp.Identifier) else None


class _CteIndex:
    """_cte_scope 用的查表（T58V-5）：名字 → CTE（照出現順序）、每個 WITH 裡 CTE 的位置。每段 SQL 建一次，
    不必每個表參照都掃全部 CTE。"""

    def __init__(self, ctes: list, dialect: str | None):
        self.loose: dict[str, list] = {}
        self.keyed: dict[str, list] = {}
        for c in ctes:
            self.loose.setdefault((c.alias_or_name or "").lower(), []).append(c)
            if dialect in _FOLDING and (i := _cte_ident(c)) is not None:
                self.keyed.setdefault(_ident(i, dialect), []).append(c)
        self._pos: dict[int, dict[int, int]] = {}

    def position(self, w: exp.With) -> dict[int, int]:
        p = self._pos.get(id(w))
        if p is None:
            p = self._pos[id(w)] = {id(c): k for k, c in enumerate(w.expressions)}
        return p


def _cte_scope(t: exp.Table, ctes: list, dialect: str | None, index: _CteIndex | None = None):
    """表參照 t 指到哪個 CTE（T-049；T-055 依方言改寫）：回傳 CTE；確定指實體表回 None；說不準丟 _Untraceable（呼叫端多遮）。
    - 名字比對照方言識別字規則（T49V-1）：sqlite／PG 用 _ident（只折 ASCII、PG 加引號區分大小寫）；
      其他方言有「不分大小寫相同、寫法不同」的 CTE 時說不準。
    - 範圍（T49V-2）：要在祖先 WITH 裡。非 RECURSIVE 的 WITH 中引用自己或同層排在後面的 CTE：
      sqlite 同層互相看得到（引用自己就是遞迴 → 說不準）；PG 看不到 → 指實體表；其他方言說不準。"""
    if not isinstance(t.this, exp.Identifier):
        return None
    ix = index if index is not None else _CteIndex(ctes, dialect)
    loose = ix.loose.get(t.name.lower(), [])
    if dialect in _FOLDING:
        same = ix.keyed.get(_ident(t.this, dialect), [])
    else:
        same = [c for c in loose if (c.alias_or_name or "") == t.name]
        if len(same) != len(loose):
            raise _Untraceable                    # 大小寫不同的 CTE 名：這個方言的規則不明
    if not same:
        return None
    if len(same) != 1 or t.args.get("db"):
        raise _Untraceable
    cte = same[0]
    w = cte.parent
    if not isinstance(w, exp.With) or w.args.get("recursive"):
        raise _Untraceable
    order = ix.position(w)
    node = t
    while node is not None:
        here = order.get(id(node))
        if here is not None:                      # 引用點在同一個 WITH 某個 CTE 的定義裡
            there = order[id(cte)]
            if here > there:
                return cte                        # 被引用的排在前面：各方言都看得到
            if dialect == "sqlite" and here != there:
                return cte                        # sqlite 同層互相看得到
            if dialect == "postgres":
                return None                       # PG：自己或排在後面的看不到 → 實體表
            raise _Untraceable                    # sqlite 引用自己（遞迴）、其他方言：說不準
        if node is w.parent:
            return cte
        node = node.parent
    raise _Untraceable


def _table_key(t, dialect: str | None, unqualified: str | None = "") -> tuple[str, str] | None:
    """實體表參照 → (schema, 表名)；預設 schema（sqlite 的 main、PG 的 public；其他方言 public／main／dbo）記成 ""。
    三段名（catalog）回 None。schema 名照方言識別字規則正規化後比對，不再 lower()（T55V-2：PG 的 "PUBLIC" 是另一個 schema）。
    unqualified：沒寫 schema 時用的 key（""）；None＝不知道未限定的名字會解析到哪個 schema（PG search_path 不是只有
    public，T55V-1）→ 回 None（當成未宣告，名稱層級多遮）。"""
    if not isinstance(t, exp.Table) or not isinstance(t.this, exp.Identifier) or t.args.get("catalog"):
        return None
    db = t.args.get("db")
    if db is None or (isinstance(db, exp.Identifier) and not db.name and not db.quoted):
        return None if unqualified is None else (unqualified, _ident(t.this, dialect))
    schema = _ident(db, dialect)
    default = _DIALECT_DEFAULT_SCHEMA.get(dialect or "")
    is_default = schema == default if default is not None else schema in _DEFAULT_SCHEMAS
    return ("" if is_default else schema, _ident(t.this, dialect))


def _physical_key(physical: str, dialect: str | None, unqualified: str | None = "") -> tuple[str, str] | None:
    try:
        return _table_key(exp.to_table(physical, dialect=dialect), dialect, unqualified)
    except Exception:  # noqa: BLE001  解析不了：當成未宣告（名稱層級多遮）
        return None


# ------------------------------------------------------------ T55V-1：PG 未限定表名照 search_path

SEARCH_PATH_TTL = 30.0        # 秒；DBA 新建「$user」schema 或改 search_path 後最多這麼久才生效（期間照舊判斷）
_SEARCH_PATH: dict[str, tuple[float, tuple[str, ...] | None]] = {}
_SP_LOCK = threading.Lock()


def pg_search_schemas(url: str) -> tuple[str, ...] | None:
    """這個 PG 連線未限定表名依序找的 schema（sources.search_schemas，只列存在的）；每個連線字串快取
    SEARCH_PATH_TTL 秒。連不上、權限檢查不過、查詢失敗回 None（呼叫端當成不知道 → 多遮）。"""
    now = time.monotonic()
    with _SP_LOCK:
        hit = _SEARCH_PATH.get(url)
    if hit is not None and now - hit[0] < SEARCH_PATH_TTL:
        return hit[1]
    val: tuple[str, ...] | None
    try:
        val = search_schemas(url)
    except Exception:  # noqa: BLE001
        val = None
    with _SP_LOCK:
        _SEARCH_PATH[url] = (now, val)
    return val


def clear_search_path_cache() -> None:
    """清掉 search_path 與 PG 連線識別（T-061）的快取。"""
    with _SP_LOCK:
        _SEARCH_PATH.clear()
        _ID_CACHE.clear()


def _unqualified_key(store, source_full: str, dialect: str | None, extra_urls=()) -> str | None:
    """未限定表名的 schema key：非 PG 一律 ""（預設 schema）；PG 只有這個 Source 的連線與 extra_urls（compute 傳入
    受控計算連線：指標 SQL 與維度 JOIN 在那個角色上跑，T-060、T-061 T60V-1）未限定表名都只會找 public 時才是 ""，
    否則 None（T55V-1，fail closed）。query／profile 路徑不碰受控計算連線（D-065）。"""
    if dialect != "postgres":
        return ""
    src = store.objects.get(source_full)
    if src is None:
        return None
    try:
        urls = {url_for(src, store.root.parent), *extra_urls}
    except Exception:  # noqa: BLE001  沒有連線：不知道 search_path
        return None
    for u in urls:
        if not u or pg_search_schemas(u) != ("public",):
            return None
    return ""


# ------------------------------------------------------------ T-051：同一個實體連線的多個 Source 合併遮罩（OQ-040）

_LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "[::1]"}
_DEFAULT_PORTS = {"postgresql": 5432, "mysql": 3306, "mssql": 1433}


def normalize_url(url: str, base: Path | None = None) -> str:
    """連線字串 → 實體資料庫的識別（不含帳號密碼、驅動）：sqlite 取真實路徑（相對路徑以 base 為準、解開 symlink）；
    其他取「後端://主機:埠/資料庫」（本機的各種寫法、預設埠一律視為相同）。解析不了回原字串。"""
    u = (url or "").strip()
    if u.lower().startswith("sqlite"):
        rest = u.partition(":///")[2].split("?", 1)[0]
        if rest.startswith("file:"):
            rest = rest[len("file:"):]
        if not rest or rest == ":memory:":
            return u
        p = Path(rest)
        if not p.is_absolute():
            p = (base or Path.cwd()) / p
        return "sqlite:" + os.path.realpath(p)
    try:
        from sqlalchemy.engine import make_url
        m = make_url(u)
        backend = m.get_backend_name().lower()
        backend = {"postgres": "postgresql", "mariadb": "mysql"}.get(backend, backend)
        q = dict(m.query)

        def one(v):
            return (v[0] if v else "") if isinstance(v, (list, tuple)) else (v or "")
        host = str(m.host or one(q.get("host"))).lower()
        if host in _LOCAL_HOSTS or host.startswith("/"):
            host = "local"
        port = m.port or one(q.get("port")) or _DEFAULT_PORTS.get(backend, "")
        db = m.database or one(q.get("dbname")) or (m.username if backend == "postgresql" else "") or ""
        return f"{backend}://{host}:{port}/{db}"
    except Exception:  # noqa: BLE001
        return u


_ID_CACHE: dict[str, tuple[float, str | None]] = {}


def _live_id(url: str) -> str | None:
    """連線實際連到的庫（sources.db_identity：PG、MySQL／MariaDB、SQL Server），快取 SEARCH_PATH_TTL 秒；
    連不上、角色不合格、查詢失敗、其他方言回 None。只能對伺服器本來就會連的連線呼叫（見 _conn_ids，T-070）。
    T-083（T70V-4）：在背景執行緒查，最多等 connect＋read 逾時（各 identity_timeout_s）再加 1 秒；逾時＝身分未知
    （回 None 並快取），一個不回應的伺服器不會卡住其他 Source 的查詢（驅動自己沒有逾時的也一樣）。"""
    now = time.monotonic()
    with _SP_LOCK:
        hit = _ID_CACHE.get(url)
    if hit is not None and now - hit[0] < SEARCH_PATH_TTL:
        return hit[1]
    box: dict[str, str | None] = {}

    def work() -> None:
        try:
            box["v"] = db_identity(url)
        except Exception:  # noqa: BLE001
            box["v"] = None
    th = threading.Thread(target=work, name="semantic-db-identity", daemon=True)
    th.start()
    th.join(2 * identity_timeout_s() + 1)
    val = box.get("v")
    with _SP_LOCK:
        _ID_CACHE[url] = (now, val)
    return val


def _sqlite_id(url: str, base: Path | None) -> str:
    """SQLite 連線實際開的檔案：engine 用 URI 模式（file:路徑?…），所以照 URI 規則在 ? 與 # 截斷、百分比解碼；
    檔案存在時以 (st_dev, st_ino) 識別（hardlink、symlink 都算同一個，T60V-4），不存在時用真實路徑。"""
    rest = url.partition(":///")[2]
    if rest.startswith("file:"):
        rest = rest[len("file:"):]
    rest = rest.split("?", 1)[0].split("#", 1)[0]
    if not rest or rest == ":memory:":
        return url
    if not rest.startswith("/"):                      # 和 sources.url_for 一樣先接上目錄，再由 SQLite 解碼整條路徑
        rest = str(base or Path.cwd()) + "/" + rest
    p = Path(unquote(rest))
    try:
        st = os.stat(p)
        return f"sqlite-ino:{st.st_dev}:{st.st_ino}"
    except OSError:
        return "sqlite:" + os.path.realpath(p)


_UNKNOWN = "?"     # 「可能是這個後端的任何一個庫」：正式連線的 PG 連不上時（T60V-4：判斷不了 → 當成可能相同、多遮）
_LIVE_BACKENDS = {"postgresql", "mysql", "mssql"}   # 會實際連線查身分的後端（T-070 O-1：MySQL、SQL Server 也查）
_UNIDENTIFIED = "!"   # MySQL／SQL Server 正式連線查不到身分（只照字串比對）：fly check 警告用的標記，不參與比對
_FOLD_DB = {"mysql", "mssql"}   # 庫名比對不分大小寫的後端（身分查詢也回小寫）


def _db_key(backend: str, db: str) -> str:
    """寬規則的「後端-db:庫名」鍵（T-070）。"""
    return f"{backend}-db:{db.lower() if backend in _FOLD_DB else db}"


def _url_ids(url: str, base: Path | None, live: bool = False, wide: bool = False) -> set[str]:
    """一個連線字串的實體庫識別。live：可以實際連線查身分（只有伺服器本來就會連的連線，T-070 T63V-1）；
    否則一律離線（SQLite 看檔案、其他用 normalize_url 字串）。wide：查到身分時也附上離線字串，讓離線比對的
    Source（dev_url、草稿）能和它比，另加「同後端同庫名」鍵（主機、埠寫法不同或範本 dev_url 連不上也合併；
    不同伺服器上同名的庫也會合併＝多遮，名稱層級可接受）。"""
    u = (url or "").strip()
    if not u:
        return set()
    if u.lower().startswith("sqlite"):
        return {_sqlite_id(u, base)}
    n = normalize_url(u, base)
    backend = n.split("://", 1)[0] if "://" in n else None
    offline = {n}
    if wide and backend:
        server, _, db = n.split("://", 1)[1].rpartition("/")
        # 庫名看不出來（PG service、MySQL ?database=、SQL Server DSN／odbc_connect…）：寬規則當成同後端任一庫，多遮（T-083 T70V-1b）
        offline.add(_db_key(backend, db) if db else _UNKNOWN + backend)
        if backend == "mysql":                    # MySQL／MariaDB 帳號可跨庫讀：寬規則以伺服器為單位（T-083 T70V-3）
            offline.add(f"mysql-srv:{server}")
    if not live or backend not in _LIVE_BACKENDS:
        return offline
    lid = _live_id(u)
    if lid:
        out = {lid}
        if wide:
            body = lid.split(":", 1)[1]
            out |= {x for x in offline if not x.startswith(_UNKNOWN)}
            out.add(_db_key(backend, body.rsplit("|", 1)[-1]))     # 身分裡的庫名（T-083 T70V-1a）
            if backend == "mysql":
                out.add("mysql-srv:" + "|".join(body.split("|", 2)[:2]))   # @@hostname|@@port
        return out
    if backend == "postgresql":
        out = {_UNKNOWN + "postgresql"}            # 連不上：可能是任何一個 PG 庫（T63V-2：只限正式連線）
    else:
        out = {n, _UNIDENTIFIED + backend}         # MySQL／SQL Server 查不到：照字串比對，check 警告（O-1）
    if wide:
        out |= offline
    return out


def _conn_ids(store, source_full: str, wide: bool = False) -> set[str]:
    """這個 Source 可能連到的實體資料庫識別：連線環境變數名、環境變數的值（與開發環境的 dev_url）連到的庫。
    T-070（T63V-1）：只對「伺服器本來就會連的連線」實際連線查身分＝已核可 Source 的環境變數，以及開發環境
    （SEMANTIC_ALLOW_DEV_URL=1，url_for 本來就用 dev_url）已核可 Source 的 dev_url。草稿／停用 Source、正式環境的
    dev_url 一律離線比對（SQLite 檔案 inode、其他照正規化連線字串）：語意檔誰都能提案，不能讓它決定伺服器連哪裡
    （T-010 R-04、T-015 I-11）。正式連線的 PG 連不上記成「?postgresql」（可能是任何一個 PG 庫）。
    正式環境的嚴格規則不用 dev_url（T60V-2：複製範本的 dev_url 相同不代表同庫）。
    wide（名稱層級用，T-063 T61V-1）：正式環境也離線比對 dev_url（只會多合併＝多遮）。"""
    src = store.objects.get(source_full)
    if src is None:
        return set()
    live = _approved(store, source_full)
    ids: set[str] = set()
    for env in (getattr(src, "url_env", None), getattr(src, "compute_url_env", None)):
        if env:
            ids.add("env:" + env)
            if os.environ.get(env):
                ids |= _url_ids(os.environ[env], None, live, wide)
    dev = getattr(src, "dev_url", None)
    if dev and (wide or dev_mode()):
        # 開發環境只對 url_for 實際會用的 dev_url 查身分：url_env 有設就不用 dev_url（T-083 T70V-2）
        used = dev_mode() and not (getattr(src, "url_env", None) and os.environ.get(src.url_env))
        ids |= _url_ids(dev, store.root.parent, live and used, wide)
    return ids


def _approved(store, f: str) -> bool:
    return getattr(store.objects.get(f), "status", None) == "approved"


def _backends(store, f: str, ids: set[str]) -> set[str]:
    """這個 Source 的後端：Source.dialect 加上實際連線識別看得出來的（T-063 T61V-2：dialect 可以不寫，網址才準）。"""
    from .store import canonical_dialect
    out = set()
    if d := canonical_dialect(getattr(store.objects.get(f), "dialect", None) or ""):
        out.add(d)
    for x in ids:
        if x.startswith(_UNKNOWN):
            out.add(x[len(_UNKNOWN):])
        elif x.startswith("pgid:"):
            out.add("postgresql")
        elif x.startswith("myid:"):
            out.add("mysql")
        elif x.startswith("msid:"):
            out.add("mssql")
        elif x.startswith(_UNIDENTIFIED):
            out.add(x[len(_UNIDENTIFIED):])
        elif x.startswith("sqlite"):
            out.add("sqlite")
        elif x.split(":", 1)[0].endswith(("-db", "-srv")):
            out.add(x.split(":", 1)[0].rsplit("-", 1)[0])
        elif "://" in x:
            out.add(x.split("://", 1)[0])
    return out


def _groups(store, ids_of: dict[str, set[str]], wide: bool = False) -> list[tuple[set[str], set[str]]]:
    """已核可的 Source 依確定的共同識別分組（遞移）。草稿 Source 不參與（T60V-2：不能用草稿把兩群 Source 串起來）。
    wide（名稱層級，T-063 T61V-1）：草稿、已停用的 Source 也參與（多合併只會多遮）。"""
    groups: list[tuple[set[str], set[str]]] = []
    for f, i in ids_of.items():
        if not wide and not _approved(store, f):
            continue
        sure = {x for x in i if not x.startswith((_UNKNOWN, _UNIDENTIFIED))}
        members, keys = {f}, set(sure)
        for g in [g for g in groups if g[1] & sure]:
            members |= g[0]
            keys |= g[1]
            groups.remove(g)
        groups.append((members, keys))
    return groups


def connection_groups(store) -> list[set[str]]:
    """連到同一個實體資料庫的（已核可）Source 分組（有共同確定識別就同組，遞移）。"""
    ids_of = {f: _conn_ids(store, f) for f in store.of_kind("source")}
    return [g[0] for g in _groups(store, ids_of)]


def connection_peers(store, source_full: str, wide: bool = False) -> set[str]:
    """和這個 Source 可能連到同一個實體資料庫的 Source（含自己）。peers 只用來「加」遮罩（T60V-2），所以判斷不了就算：
    - 確定識別相同（遞移）的已核可 Source；草稿 Source 自己也收（它查詢時一樣遮），但不當橋接別人。
    - 有一方是 PG 連不上（?postgresql）：當成可能和每一個 PG Source 同庫（不遞移）；後端看實際網址（T61V-2）。
    wide（名稱層級用，T-063 T61V-1）：草稿、已停用的 Source 也合併、正式環境也比對 dev_url（＝T-060 的寬規則；
    名稱層級多合併只會多遮）。精確模式的 declared_tables 用嚴格規則（wide=False）。"""
    sources = list(store.of_kind("source"))
    if len(sources) < 2 or source_full not in store.objects:
        return {source_full}
    ids_of = {f: _conn_ids(store, f, wide) for f in sources}
    mine = ids_of.get(source_full, set())
    sure = {x for x in mine if not x.startswith((_UNKNOWN, _UNIDENTIFIED))}
    wild = {x[len(_UNKNOWN):] for x in mine if x.startswith(_UNKNOWN)}
    out = {source_full}
    for members, keys in _groups(store, ids_of, wide):
        if source_full in members or keys & sure:
            out |= members
    me = _backends(store, source_full, mine)
    for f in sources:
        if f == source_full or (not wide and not _approved(store, f)):
            continue
        fwild = {x[len(_UNKNOWN):] for x in ids_of[f] if x.startswith(_UNKNOWN)}
        if _backends(store, f, ids_of[f]) & wild or me & fwild:
            out.add(f)
    return out


def shared_connection_warnings(store) -> list[str]:
    """fly check 用：多個 Source 連到同一個實體資料庫時提醒遮罩已合併（T-051）。不印連線字串（可能含密碼）。
    PG 連不上、判斷不了是不是同庫的 Source 也提醒（T-061：當成可能相同，遮罩合併）。"""
    out = [f"Source {'、'.join(sorted(g))} 連到同一個實體資料庫；遮罩已合併：任一個 Source 宣告機密／個資的欄，"
           "從其他 Source 讀同一張表（或名稱層級的同名欄）也遮（T-051）。若不是刻意的，請只留一個 Source"
           for g in connection_groups(store) if len(g) > 1]
    for f in sorted(store.of_kind("source")):
        others = connection_peers(store, f) - {f}
        if others and any(x.startswith(_UNKNOWN) for x in _conn_ids(store, f)):
            out.append(f"Source {f} 連不上資料庫，判斷不了是否和 {'、'.join(sorted(others))} 同庫；"
                       "遮罩當成可能相同而合併（多遮，T-061）")
    if len(list(store.of_kind("source"))) > 1:
        for f in sorted(store.of_kind("source")):
            if any(x.startswith(_UNIDENTIFIED) for x in _conn_ids(store, f)):
                out.append(f"Source {f}（MySQL／SQL Server）查不到資料庫伺服器身分，是否和其他 Source 同庫只照連線字串比對："
                           "同一台伺服器用不同主機名寫的 Source 不會合併遮罩（T-070 O-1）。請確認帳號能連線，"
                           "或讓連到同一個庫的 Source 用同一種寫法")
    return out


class DeclaredTables(dict):
    """declared_tables 的結果；unqualified 是未限定表名的 schema key（None＝不知道 search_path，未限定一律追不到）。"""
    unqualified: str | None = ""


def _source_dialect(store, source_full: str) -> str | None:
    """精確遮罩用的 sqlglot 方言：方言確定是 sqlite／PG 時用它（Source 沒寫 dialect、網址是 PG 也算，T61V-3：
    才會查 search_path、照 PG 規則折大小寫）；否則照 Source.dialect（呼叫端應先用 precise_for 退回名稱層級）。"""
    src = store.objects.get(source_full)
    if src is None:
        return None
    return parse_dialect(precise_dialect(store, source_full) or getattr(src, "dialect", None) or None)


def _table_name(store, ffull: str, dialect: str | None) -> str | None:
    """欄位所在表的實體表名（不看 schema、catalog；照方言識別字規則）；解析不了回 None。"""
    f = store.objects[ffull]
    t = _res(store, f.table, ffull)
    if not t or t not in store.objects:
        return None
    try:
        node = exp.to_table(store.objects[t].physical or store.objects[t].name, dialect=dialect)
    except Exception:  # noqa: BLE001
        return None
    return _ident(node.this, dialect) if isinstance(node.this, exp.Identifier) else None


def _field_table_key(store, ffull: str, dialect: str | None, unqualified: str | None = "") -> tuple[str, str] | None:
    f = store.objects[ffull]
    t = _res(store, f.table, ffull)
    if not t or t not in store.objects:
        return None
    tobj = store.objects[t]
    return _physical_key(tobj.physical or tobj.name, dialect, unqualified)


def declared_tables(store, source_full: str, extra_urls=()) -> DeclaredTables:
    """這個 Source 底下語意層宣告過、**已核可**的實體表：{(schema, 表名): {要遮的實體欄名小寫: 宣告的欄位全名}}。
    多個 Table 物件指到同一張實體表時合併。不在這裡的表（未宣告的表、view、草稿 Table、PG search_path 不是只有
    public 時未限定的宣告）只能名稱層級判斷（多遮）。
    - 表是否已宣告只看自己這個 Source 已核可的 Table（T-061 T60V-3：草稿 Table 不能讓名稱層級會遮的欄放行；
      T60V-2：連到同一個實體資料庫的其他 Source 不「借」表宣告給這個 Source）。
    - 要遮的欄含草稿欄位宣告，也含其他同庫 Source（T-051）的宣告：同表名（不分 schema，對方的 search_path 可能不同）
      的每個 key 都加上（只會多遮）。
    extra_urls：SQL 實際上在別的連線執行時也要一起確認 search_path（受控計算連線一律確認，見 _unqualified_key）。"""
    d = _source_dialect(store, source_full)
    peers = connection_peers(store, source_full)
    out = DeclaredTables()
    out.unqualified = unq = _unqualified_key(store, source_full, d, extra_urls)
    for tfull, t in store.of_kind("table").items():
        if (getattr(t, "status", None) == "approved" and _res(store, t.source, tfull) == source_full
                and (k := _physical_key(t.physical or t.name, d, unq))):
            out.setdefault(k, {})
    for ffull, f in store.of_kind("field").items():
        if f.sensitivity not in MASKED_SENSITIVITY or not f.column:
            continue
        fs = _field_source(store, ffull)
        col = f.column.lower()
        if fs == source_full:
            k = _field_table_key(store, ffull, d, unq)
            if k is not None:
                if k in out:
                    out[k].setdefault(col, ffull)
                continue
            name = _table_name(store, ffull, d)    # T61V-4：三段名等解析不了的寫法 → 加到同表名（認不出表名就全部）
            for kk in out:
                if name is None or kk[1] == name:
                    out[kk].setdefault(col, ffull)
        elif fs in peers:
            pk = _field_table_key(store, ffull, d, "")
            for k in out:
                if pk is None or k[1] == pk[1]:
                    out[k].setdefault(col, ffull)
    return out


def table_sensitive(store, source_full: str, physical: str, actual: bool = False) -> dict[str, str] | None:
    """profile 用：這張實體表要遮的欄 {實體欄名小寫: 宣告的欄位全名}；表沒宣告過回 None（呼叫端改用名稱層級）。
    actual=True：physical 是資料庫裡的實際表名（照原樣，等同加引號；PG 的 "Agents" 不是 agents，T49V-3）；
    否則照語意層 physical 的寫法解析。"""
    d = _source_dialect(store, source_full)
    dt = declared_tables(store, source_full)
    if actual:
        k = _table_key(exp.Table(this=exp.to_identifier(physical, quoted=True)), d, dt.unqualified)
    else:
        k = _physical_key(physical, d, dt.unqualified)
    return dt.get(k) if k else None

def _res(store, ref, from_full):
    return store.resolve(ref, store.package_of(from_full)) if ref else None


def _field_source(store, ffull: str) -> str | None:
    f = store.objects[ffull]
    t = _res(store, f.table, ffull)
    if not t or t not in store.objects:
        return None
    return _res(store, store.objects[t].source, t)


def sensitive_names(store, source_full: str) -> dict[str, str]:
    """這個 Source（與連到同一個實體資料庫的其他 Source，T-051）底下要遮罩的實體欄名：
    {實體欄名小寫: 宣告機密／個資的欄位全名}（同名多個時優先取這個 Source 自己的，再取第一個）。"""
    peers = connection_peers(store, source_full, wide=True)   # 名稱層級：寬規則（T-063 T61V-1）
    out: dict[str, str] = {}
    items = sorted(store.of_kind("field").items(), key=lambda kv: _field_source(store, kv[0]) != source_full)
    for ffull, f in items:
        if f.sensitivity in MASKED_SENSITIVITY and f.column and _field_source(store, ffull) in peers:
            out.setdefault(f.column.lower(), ffull)
    return out


def field_mask(store, ffull: str, extra_urls=()) -> dict | None:
    """欄位在 query／compute／profile 是否遮罩與依據；不遮回 None。
    extra_urls：compute 傳入受控計算連線（維度 JOIN 在那裡跑，它的 search_path 也要確認，T-061 T60V-1）。
    {"masked": True, "basis": "declared"|"same_column_name", "declared_by": 欄位全名}。"""
    f = store.objects.get(ffull)
    if f is None or getattr(f, "kind", None) != "field":
        return None
    if f.sensitivity in MASKED_SENSITIVITY:
        return {"masked": True, "basis": "declared", "declared_by": ffull}
    src = _field_source(store, ffull)
    if not f.column or src is None:
        return None
    if precise_for(store, src):   # T-049：同一張實體表的同一欄有欄位宣告機密才遮；表解析不了就退回名稱層級
        dt = declared_tables(store, src, extra_urls)
        k = _field_table_key(store, ffull, _source_dialect(store, src), dt.unqualified)
        if k is not None and k in dt:
            by = dt[k].get(f.column.lower())
            return {"masked": True, "basis": "same_physical_column", "declared_by": by} if by else None
    by = sensitive_names(store, src).get(f.column.lower())
    return {"masked": True, "basis": "same_column_name", "declared_by": by} if by else None


def mask_note(store, ffull: str) -> str | None:
    """遮罩依據的一句話說明（給 get、query、compute 的 warnings）。"""
    m = field_mask(store, ffull) if ffull else None
    if not m:
        return None
    if m["basis"] == "declared":
        return f"{ffull} 標為 {store.objects[ffull].sensitivity}，值遮罩成 ***"
    by = m["declared_by"]
    src, by_src = _field_source(store, ffull), _field_source(store, by)
    if by_src != src:   # T-051：宣告在連到同一個實體資料庫的另一個 Source
        what = "同一張實體表同一欄" if m["basis"] == "same_physical_column" else "同名實體欄"
        return (f"{ffull} 本身未標機密，但 Source {by_src} 與 {src} 連到同一個實體資料庫，{what}"
                f"（{store.objects[ffull].column}）的 {by}（{store.objects[by].sensitivity}）有宣告，值遮罩成 ***"
                "（T-051：同一個連線的遮罩合併）；彙總值照常可查")
    if m["basis"] == "same_physical_column":
        return (f"{ffull} 本身未標機密，但同一張實體表同一欄（{store.objects[ffull].column}）的 {by}"
                f"（{store.objects[by].sensitivity}）有宣告，值遮罩成 ***（T-049）；彙總值照常可查")
    return (f"{ffull} 本身未標機密，但同一個 Source 的 {by}（{store.objects[by].sensitivity}）實體欄名也是"
            f"「{store.objects[ffull].column}」；遮罩在欄名層級判斷、寧可多遮，所以 query、compute 維度、profile 樣本值都遮"
            "（T-046）；彙總值照常可查")


_SAFE_AGGS = tuple(getattr(exp, n) for n in ("Sum", "Avg", "Count", "Stddev", "StddevPop", "StddevSamp",
                                             "Variance", "VariancePop") if hasattr(exp, n))
_SETOP = getattr(exp, "SetOperation", exp.Union)


@dataclass
class _Ctx:
    names: set[str]                                   # 敏感欄名（含改名後的別名）
    rels: set[str] = field(default_factory=set)       # 受污染關係的名稱（整列參照會洩漏）
    fnrels: set[str] = field(default_factory=set)     # 受污染表函式的別名（別名.欄 一律遮）
    bare: set[int] = field(default_factory=set)       # id(SELECT)：FROM 有沒欄位清單的受污染表函式


def _leaks(node, names: set[str], rels: set[str] = frozenset(), safe: bool = True,
           fnrels: set[str] = frozenset(), bare: bool = False) -> bool:
    """運算式是否讓敏感欄位的值原樣（或可還原地）出現在結果裡。rels：受污染關係名稱（整列參照）；
    fnrels：受污染表函式的別名；bare：同一層 FROM 有沒欄位清單的受污染表函式（沒有指明來源的欄位一律算）。"""
    if isinstance(node, exp.Window):
        # 視窗的 PARTITION BY／ORDER BY 用到敏感欄位也算（RANK() OVER (ORDER BY 單價) 洩漏排序，T-021 V3-05）；
        # 視窗裡的 COUNT(*) 不是整列參照（T-021 V3-06）
        parts = [] if _is_count_star(node.this) else [node.this]
        parts += list(node.args.get("partition_by") or []) + [node.args.get("order")]
        return any(_leaks(p, names, rels, False, fnrels, bare) for p in parts if p is not None)
    if safe and isinstance(node, _SAFE_AGGS):
        return False
    if isinstance(node, exp.Column):
        if isinstance(node.this, exp.Star):           # 運算式裡的 c.*（整列）
            return True
        name = node.name.lower()
        if name in names:
            return True
        if not node.table and (bare or name in rels):  # 表名／別名當欄位用 = 整列
            return True
        if node.table and node.table.lower() in fnrels:
            return True
    if isinstance(node, exp.Star):                     # 運算式裡的 *（COUNT(*) 在上面已放行）
        return True
    if isinstance(node, exp.Dot) and isinstance(node.expression, exp.Identifier) \
            and node.expression.name.lower() in names:
        return True
    return any(_leaks(c, names, rels, safe, fnrels, bare) for c in node.iter_expressions())


def _is_count_star(node) -> bool:
    return isinstance(node, exp.Count) and isinstance(node.this, exp.Star)


def _branches(node) -> list:
    """UNION／INTERSECT／EXCEPT 的各段 SELECT（由左到右）；一般 SELECT 就是自己。"""
    if isinstance(node, exp.Subquery):
        return _branches(node.this)
    if isinstance(node, _SETOP):
        return _branches(node.left) + _branches(node.right)
    return [node] if isinstance(node, exp.Select) else []


def _is_star(p) -> bool:
    return isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star))


def _from_items(sel: exp.Select) -> list:
    """SELECT 的 FROM／JOIN 來源（表、子查詢、表函式、LATERAL、VALUES…）。"""
    f = sel.args.get("from_") or sel.args.get("from")
    items = [f.this] if f is not None and f.this is not None else []
    items += [j.this for j in sel.args.get("joins") or [] if j.this is not None]
    items += list(sel.args.get("laterals") or [])
    return items


def _query_body(item):
    """FROM 來源是子查詢（含 LATERAL 子查詢）而且裡面是 SELECT／UNION 時回傳查詢本體；VALUES 等回傳 None。"""
    if isinstance(item, exp.Lateral) and isinstance(item.this, exp.Subquery):
        item = item.this
    if isinstance(item, exp.Subquery) and _branches(item.this):
        return item.this
    return None


def _alias(item) -> tuple[str, list[str]]:
    ta = item.args.get("alias")
    if not isinstance(ta, exp.TableAlias):
        return "", []
    return (ta.name or "").lower(), [c.name.lower() for c in ta.args.get("columns") or []]


def _inline_named_windows(tree) -> None:
    """具名視窗（`OVER w … WINDOW w AS (ORDER BY 單價)`）：把定義的 PARTITION BY／ORDER BY 併進引用它的視窗函式，
    讓上面的視窗規則看得到（T-022 T21V-4）。定義可以再引用別的定義；找不到定義時保守地併入整個查詢所有的定義。"""
    every = [d for sel in tree.find_all(exp.Select) for d in sel.args.get("windows") or []]
    if not every:
        return

    def parts(d, defs, seen=()) -> tuple[list, list]:
        pb = list(d.args.get("partition_by") or [])
        od = [d.args["order"]] if d.args.get("order") else []
        ref = d.args.get("alias")        # `WINDOW w2 AS (w …)`：基底視窗放在 alias
        base = ref.name.lower() if isinstance(ref, exp.Identifier) else ""
        if base and base not in seen and base in defs:
            p2, o2 = parts(defs[base], defs, (*seen, base))
            pb, od = p2 + pb, o2 + od
        return pb, od

    for sel in list(tree.find_all(exp.Select)):
        wins = sel.args.get("windows") or []
        defs = {d.this.name.lower(): d for d in wins if isinstance(d.this, exp.Identifier) and d.this.name}
        for w in list(sel.find_all(exp.Window)):
            if any(w is d for d in wins):
                continue
            ref = w.args.get("alias")
            name = ref.name.lower() if isinstance(ref, exp.Identifier) else ""
            if not name:
                continue
            found = [defs[name]] if name in defs else every
            pb, od = list(w.args.get("partition_by") or []), [w.args["order"]] if w.args.get("order") else []
            for d in found:
                p2, o2 = parts(d, defs)
                pb, od = pb + p2, od + o2
            if pb:
                w.set("partition_by", [x.copy() for x in pb])
            if od:   # 多段 ORDER BY 合成一個（只用來判斷有沒有沾到敏感欄位）
                w.set("order", exp.Order(expressions=[e.copy() for o in od for e in o.expressions]))


def masked_columns(sql: str, dialect: str | None, sensitive: set[str], result_cols: list[str],
                   tables: dict[tuple[str, str], dict[str, str]] | None = None, strict: bool = False) -> list[int]:
    """結果裡要遮罩的欄位位置（規則在 _masked_columns_local；在分析工作行程裡跑，有時間上限，T-071）。
    超過時限：strict 時丟 AnalysisTimeout（query 整個拒絕），否則全部遮罩（安全的一側）。"""
    if not sensitive or not result_cols:
        return []
    from . import analysis
    try:
        return analysis.call("masked_columns", sql, dialect, sensitive, result_cols, tables)
    except analysis.AnalysisTimeout:
        if strict:
            raise
        return list(range(len(result_cols)))


def _masked_columns_local(sql: str, dialect: str | None, sensitive: set[str], result_cols: list[str],
                          tables: dict[tuple[str, str], dict[str, str]] | None = None) -> list[int]:
    """結果裡要遮罩的欄位位置。sensitive 是敏感欄位的實體欄名（小寫）。解析不了就全部遮罩（安全的一側）。
    tables（T-049，declared_tables 的結果）：給了就把「追得到已宣告實體表＋欄、且該欄沒宣告機密」的結果欄放行，
    追到宣告機密的欄一定遮；追不到的維持名稱層級。"""
    if not sensitive or not result_cols:
        return []
    try:
        tree = sqlglot.parse_one(_PARAM.sub("NULL", sql), read=parse_dialect(dialect))
    except Exception:  # noqa: BLE001
        return list(range(len(result_cols)))
    if tree is None:
        return list(range(len(result_cols)))
    try:
        named = _name_level(tree, sensitive, result_cols, parse_dialect(dialect))
        if tables is None:
            return named
        out = set(named)
        for i, verdict in enumerate(_precise_verdicts(tree, parse_dialect(dialect), tables, len(result_cols))):
            if verdict is True:
                out.add(i)
            elif verdict is False:
                out.discard(i)
        return sorted(out)
    except (RecursionError, _TooManyPasses):   # CTE 互相引用造成名稱層級無限遞迴（T55V O-1）、傳遞太多層：全部遮
        return list(range(len(result_cols)))


class _TooManyPasses(Exception):
    """名稱層級的污染要傳遞太多輪（照全部遮罩處理，T58V-5）。"""


MAX_TAINT_PASSES = 64


def _name_level(tree, sensitive: set[str], result_cols: list[str], dialect: str | None = None) -> list[int]:
    """名稱層級（D-034～D-099）的遮罩位置。
    T58V-5：body_tainted／item_tainted 在每一輪內記憶（污染只增不減，最後一輪沒有新增，記憶的值就是最終值）；
    cte_of 整段記憶、CTE 範圍查表；SELECT 照前序走（多數別名鏈一輪傳完）；超過 MAX_TAINT_PASSES 輪全部遮。"""
    _inline_named_windows(tree)
    cx = _Ctx({n.lower() for n in sensitive})
    ctes = {c.alias_or_name.lower(): c for c in tree.find_all(exp.CTE) if c.alias_or_name}
    cte_list = list(tree.find_all(exp.CTE))
    cte_index = _CteIndex(cte_list, dialect)
    cte_memo: dict[int, object] = {}
    memo: dict[int, bool] = {}

    def cte_of(item):
        """表參照指到的 CTE；確定指實體表回 None（T-055：大小寫、同層順序照方言規則，T49V-1／2）。
        說不準（遞迴、同名多個…）時照舊（D-099）以名字對 CTE，但只限寫法完全相同；大小寫不同就當實體表（多遮）。
        名稱層級對欄名本來就照名字遮，這裡只影響整列參照與 *。"""
        if id(item) in cte_memo:
            return cte_memo[id(item)]
        try:
            c = _cte_scope(item, cte_list, dialect, cte_index)
        except _Untraceable:
            c = ctes.get(item.name.lower())
            c = c if c is not None and c.alias_or_name == item.name else None
        cte_memo[id(item)] = c
        return c

    def leaks(node, sel=None) -> bool:
        return _leaks(node, cx.names, cx.rels, True, cx.fnrels, sel is not None and id(sel) in cx.bare)

    def add(s: set, new) -> bool:
        new = {a for a in new if a} - s
        s.update(new)
        return bool(new)

    def star_tainted(sel) -> bool:
        return any(item_tainted(i) for i in _from_items(sel))

    def body_tainted(body) -> bool:
        k = ("b", id(body))
        if k not in memo:
            memo[k] = any(_is_star(p) and star_tainted(b) or not _is_star(p) and leaks(p, b)
                          for b in _branches(body) for p in b.expressions)
        return memo[k]

    def item_tainted(item) -> bool:
        k = ("i", id(item))
        if k not in memo:
            memo[k] = _item_tainted(item)
        return memo[k]

    def _item_tainted(item) -> bool:
        if isinstance(item, exp.Table) and isinstance(item.this, exp.Identifier):
            cte = None if item.db else cte_of(item)
            return body_tainted(cte.this) if cte is not None else True   # 實體表：不知道欄位，算
        body = _query_body(item)
        if body is not None:
            return body_tainted(body)
        return any(leaks(c) for c in item.iter_expressions() if not isinstance(c, exp.TableAlias))

    def add_positional(bs, targets) -> bool:
        """欄位清單或 UNION 第一段的名稱：任一段同位置沾到敏感欄位就加入；某段有 * 時，從 * 起位置對不上，全部加入。"""
        hit = []
        for i, a in enumerate(targets):
            for b in bs:
                ps = b.expressions
                star = next((k for k, p in enumerate(ps) if _is_star(p)), None)
                if star is not None and i >= star:
                    if star_tainted(b):
                        hit.append(a)
                        break
                elif i < len(ps) and leaks(ps[i], b):
                    hit.append(a)
                    break
        return add(cx.names, hit)

    changed, passes = True, 0
    selects = list(tree.find_all(exp.Select, bfs=False))
    setops = list(tree.find_all(_SETOP))
    while changed:   # 別名、欄位清單、UNION 同位置欄位、受污染關係：加入後再掃，直到不再增加
        changed = False
        passes += 1
        if passes > MAX_TAINT_PASSES:
            raise _TooManyPasses
        memo.clear()
        for name, cte in ctes.items():
            if body_tainted(cte.this):
                changed |= add(cx.rels, [name])
            _, cols = _alias(cte)
            if cols:
                changed |= add_positional(_branches(cte.this), cols)
        for sel in selects:
            changed |= add(cx.names, (p.alias_or_name.lower() for p in sel.expressions if not _is_star(p) and leaks(p, sel)))
            for item in _from_items(sel):
                alias, cols = _alias(item)
                body = _query_body(item)
                if body is not None:
                    if cols:
                        changed |= add_positional(_branches(body), cols)
                    if alias and body_tainted(body):
                        changed |= add(cx.rels, [alias])
                    continue
                if not item_tainted(item):
                    continue
                if isinstance(item, exp.Table) and isinstance(item.this, exp.Identifier):
                    # 實體表（或 CTE）：整列參照；改名的欄位清單不知道實體欄位順序，清單裡的名字都當成敏感
                    changed |= add(cx.rels, [item.name.lower(), alias])
                    changed |= add(cx.names, cols)
                    continue
                # 表函式、unnest、VALUES、LATERAL 函式：別名與別名欄位都當成敏感；沒欄位清單時同層未指明來源的欄位都遮
                changed |= add(cx.rels, [alias]) | add(cx.fnrels, [alias]) | add(cx.names, [alias, *cols])
                if not cols and id(sel) not in cx.bare:
                    cx.bare.add(id(sel))
                    changed = True
        for node in setops:
            bs = _branches(node)
            if bs:
                changed |= add_positional(bs, [p.alias_or_name.lower() for p in bs[0].expressions])
    outer = _branches(tree)
    if not outer:
        return list(range(len(result_cols)))
    n = len(result_cols)
    out: set[int] = {i for i, c in enumerate(result_cols) if str(c).lower() in cx.names}
    for b in outer:
        ps = b.expressions
        stars = [i for i, p in enumerate(ps) if _is_star(p)]
        if not stars:
            out |= {i for i, p in enumerate(ps) if leaks(p, b)}
            continue
        out |= {i for i, p in enumerate(ps[:stars[0]]) if leaks(p, b)}       # * 前面的欄位位置固定
        tail = ps[stars[-1] + 1:]                                               # * 後面的欄位從結尾數
        out |= {n - len(tail) + j for j, p in enumerate(tail) if leaks(p, b)}
        if id(b) in cx.bare:                                                    # * 展開了沒欄位清單的受污染表函式
            out |= set(range(stars[0], n - len(tail)))
    return sorted(i for i in out if 0 <= i < n)


# ------------------------------------------------------------ T-049：結果欄追到唯一的實體表＋欄

_MAX_TRACE_DEPTH = 32


class _Untraceable(Exception):
    """追不到唯一來源（照名稱層級多遮）。"""


def _precise_verdicts(tree, dialect: str | None, tables: dict, n: int) -> list[bool | None]:
    """每個結果欄：True＝追到宣告機密的實體欄（一定遮）；False＝每個來源都追到已宣告實體表、且都不是機密欄（放行）；
    None＝追不到（維持名稱層級）。只追純欄位參照：投影是（可改名的）欄位，經子查詢、CTE、UNION 各段往下追。"""
    out: list[bool | None] = [None] * n
    branches = _branches(tree)
    if not branches or any(len(b.expressions) != n or any(_is_star(p) for p in b.expressions) for b in branches):
        return out
    rels = {t.this.name.lower() for t in tree.find_all(exp.Table) if isinstance(t.this, exp.Identifier)}
    rels |= {a.name.lower() for a in tree.find_all(exp.TableAlias) if a.name}
    tr = _Tracer(tree, dialect, tables, rels)
    for i in range(n):
        try:
            hits = [h for b in branches for h in tr.projection(b, i, 0)]
        except _Untraceable:
            continue
        if hits:
            out[i] = any(tables[k].get(c) for k, c in hits)
    return out


class _Tracer:
    def __init__(self, tree, dialect, tables, rels):
        self.d, self.tables, self.rels = dialect, tables, rels
        self.unq = getattr(tables, "unqualified", "")   # 一般 dict（單元測試）：未限定＝預設 schema
        self.ctes = list(tree.find_all(exp.CTE))
        self.cte_index = _CteIndex(self.ctes, dialect)

    def projection(self, sel, i: int, depth: int) -> list[tuple[tuple[str, str], str]]:
        """SELECT 第 i 個投影的來源實體欄 [((schema, 表), 欄小寫)]；追不到丟 _Untraceable。"""
        if depth > _MAX_TRACE_DEPTH or not isinstance(sel, exp.Select) or i >= len(sel.expressions) \
                or any(_is_star(x) for x in sel.expressions):
            raise _Untraceable
        p = sel.expressions[i]
        if isinstance(p, exp.Alias):
            p = p.this
        if not isinstance(p, exp.Column) or not isinstance(p.this, exp.Identifier):
            raise _Untraceable                     # 運算式（UPPER(姓名)、姓名||''、CASE、MIN、視窗…）：追不到
        return self.column(p, sel, depth)

    def column(self, col: exp.Column, sel, depth: int):
        if col.args.get("db") or col.args.get("catalog"):
            raise _Untraceable
        items = _from_items(sel)
        if not items or sel.args.get("laterals") or any(
                isinstance(it, exp.Lateral) or it.args.get("pivots") for it in items):
            raise _Untraceable
        name = col.this.name
        if col.table:
            hit = [it for it in items if (it.alias_or_name or "").lower() == col.table.lower()]
        else:
            if name.lower() in self.rels:            # 可能是整列參照（SELECT c FROM coptd c）
                raise _Untraceable
            hit = items if len(items) == 1 else []   # JOIN 時沒指明表：不知道是哪張表的欄
        if len(hit) != 1:
            raise _Untraceable
        return self.item(hit[0], name, sel, depth + 1)

    def item(self, it, name: str, sel, depth: int):
        _, cols = _alias(it)
        if isinstance(it, exp.Table) and isinstance(it.this, exp.Identifier):
            cte = self._cte(it, sel)
            if cte is not None:
                return self.body(cte.this, name, cols or _alias(cte)[1], depth)
            key = _table_key(it, self.d, self.unq)
            if cols or key is None or key not in self.tables:
                raise _Untraceable                    # 實體表的別名欄位清單（不知道欄位順序）、未宣告的表／view
            return [(key, name.lower())]
        if isinstance(it, exp.Subquery) and _branches(it.this):
            return self.body(it.this, name, cols, depth)
        raise _Untraceable                            # 表函式、VALUES、unnest…

    def body(self, body, name: str, cols: list[str], depth: int):
        bs = _branches(body)
        if not bs:
            raise _Untraceable
        if cols:
            pos = [k for k, c in enumerate(cols) if c == name.lower()]
        else:
            pos = [k for k, p in enumerate(bs[0].expressions) if (p.alias_or_name or "").lower() == name.lower()]
        if len(pos) != 1:
            raise _Untraceable
        return [h for b in bs for h in self.projection(b, pos[0], depth + 1)]

    def _cte(self, t: exp.Table, sel):
        """表參照指到 CTE 時回傳該 CTE；確定指實體表回 None；範圍不明（遞迴、不在祖先 WITH、同名多個、
        大小寫規則不明）丟 _Untraceable。規則在 _cte_scope（T-055）。"""
        return _cte_scope(t, self.ctes, self.d, self.cte_index)

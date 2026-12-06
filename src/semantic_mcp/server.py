"""P1 MCP server：唯讀工具（T-003；architecture 第 5 節）。

工具邏輯都寫在 `Tools` 的一般方法裡（可直接單元測試）；`build_server` 只把它們包成 MCP 工具。
設定只從環境變數讀：
  SEMANTIC_ROOT     語意目錄（預設 semantics）
  SEMANTIC_PACKAGE  agent 掛載的語意包（沒設時：只有一個語意包就用它，有多個就啟動失敗並列出）
  SEMANTIC_TODAY    「今天」（YYYY-MM-DD；預設系統日期）
  SEMANTIC_USER     寫入與核可用的身分（T-006；沒有時拒絕所有寫入）
  SEMANTIC_EVAL     驗收題檔案（預設 <語意目錄>/../eval/questions.yaml）
  SEMANTIC_ONBOARDING_DIR  上手引導的進度目錄（T-073；預設 <語意目錄>/../.onboarding，只記主題）
  SEMANTIC_GUIDE_ROLE      stdio 示範用：guide 以哪個角色（business／analyst／steward）說明；不改實際權限，HTTP 模式不看
各 Source 的正式連線字串一樣從環境變數讀（Source.url_env），沒有時用 dev_url。
"""
from __future__ import annotations

import base64
import math
import os
import re
import unicodedata
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from . import citation, matching
from .matching import spans as _spans
from .meta import Semantic, norm_term
from .compute import Computer
from .sources import RejectedSQL, UnsafeRole, as_of_value, columns, dialect_of, parse_dialect, run, safe_error, url_for
from .store import Store, norm_sql, pick_package, pick_source, source_dialect

try:  # T-004 做的串接展開；還沒有時不註冊 fanout 工具
    from . import fanout as _fanout_mod
except ImportError:  # pragma: no cover - 依 T-004 是否已合併
    _fanout_mod = None

INSTRUCTIONS = """這個 server 提供資料的語意層（指標口徑、業務用語、代碼、共通規則、表與欄位的意思）；讀取工具都是唯讀。
回答資料問題的步驟：
1. 先呼叫 context(問題)：拿到相關指標的定義、「不是什麼」、必須套用的規則、欄位意思與代碼、今天日期等全域規則，以及「指標與業務用語目錄」（每個一行定義）。
2. 選定義：context 的比對結果只是字面提示。問句用詞和名稱不同時（換了說法、同義字），從目錄依定義自己挑最符合的；不確定就用 get(id) 看完整定義，仍不確定就在答案裡說明採用的口徑。
3. 指標問題（某指標、期間、分組、篩選、排名、佔比、比較）先用 compute：metric 從目錄挑，再給 period、group_by、filters、top、ratio_to、compare；可用維度用 list_dimensions(metric) 查。
4. compute 表達不了時才自己寫 SQL，依簡報的 SQL 範本與規則用 query(sql) 執行；回應的 warnings 若說可能漏了規則，修正後再執行。
5. 答案裡說明走的是哪條路（compute 或 query）與採用的指標口徑。
6. 回答用到 compute、query 或 fanout 回應的數字時，答案最後必須原樣附上該回應的 citation_text（逐字照貼，不改寫、不摘要、不翻譯）；數字照回應裡的值引用，不得改寫或自行換算後冒充原值。
有疑義時：search(詞) 找同義詞與候選、get(id) 看完整定義與規則、describe_source 看實際的表與欄位、list_functions 看函式池。
不要猜代碼值與日期格式；簡報裡沒有的東西用 search／describe_source 查。
上手引導（T-073）：使用者是新手、問「怎麼用」「教我」「可以問什麼」，或連續答非所問時，先呼叫 guide()，照它回的 step 帶使用者做；一次只給一步，用 try_asking 裡他看得到的實際問題當例子，不要一次貼整份說明；他照做後再呼叫 guide() 拿下一步（進度伺服器會記住）。"""

FREE_SQL = {"path": "free_sql", "hint": "若是指標問題（某指標、期間、分組、篩選、排名、比較）請改用 compute，SQL 由伺服器組"}


def _env_int(name: str, default: int, lo: int = 1) -> int:
    try:
        return max(lo, int(os.environ.get(name, default)))
    except ValueError:
        return default


MAX_QUERY_ROWS = _env_int("SEMANTIC_MAX_QUERY_ROWS", 2_000)   # query 的 limit 夾在 [0, 這個值]（規模測試：預設 2000）
MAX_RESPONSE_BYTES = _env_int("SEMANTIC_MAX_RESPONSE_BYTES", 200_000)   # query 回應超過這個大小只回樣本＋總列數
RESPONSE_SAMPLE_ROWS = 50
MASK = "***"
MASKED_SENSITIVITY = {"confidential", "pii"}   # 這兩級的欄位在 query／fanout／profile 結果裡遮罩（D-034）
TOP_SUMMARY = 3   # 簡報開頭「最可能用到」列幾個
_PLAIN = (str, int, float, bool, type(None))


def jsonable(v: Any) -> Any:
    """資料庫值轉成 JSON 可序列化的值。"""
    if isinstance(v, float):
        return v if math.isfinite(v) else None   # NaN／Infinity 不是合法 JSON
    if isinstance(v, _PLAIN):
        return v
    if isinstance(v, Decimal):
        f = float(v) if v.is_finite() else math.nan
        return f if math.isfinite(f) else None
    if isinstance(v, (date, datetime, time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(v)).decode()
    return str(v)


def compact_json(v: Any) -> str:
    import json
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"), default=str)


# ------------------------------------------------------------ 敏感欄位遮罩（T-010 R-03，D-034；規則在 masking.py）

from .masking import field_mask, mask_note, masked_columns, sensitive_names  # noqa: E402,F401  （test_query_safety 從這裡匯入）
from .masking import declared_tables, precise_dialect, precise_for, table_sensitive  # noqa: E402



def cte_key(ident, dialect: str | None):
    """CTE 名稱／表名的比對鍵（T-032 T31V-3）。ident 是 sqlglot 的 Identifier（或 CTE、Table）。
    postgresql：沒加引號的轉小寫，加引號的照原樣（分大小寫）；mssql、sqlite：不分大小寫；
    mysql：照原樣（CTE 名稱大小寫規則依伺服器設定，比不出來就當真表）；方言不明：PostgreSQL 規則與原樣都要相同。"""
    from sqlglot import exp

    from .store import canonical_dialect
    if isinstance(ident, exp.CTE):
        ident = ident.args.get("alias")
    if isinstance(ident, (exp.TableAlias, exp.Table)):
        ident = ident.this
    name = ident.name if ident is not None else ""
    quoted = bool(isinstance(ident, exp.Identifier) and ident.quoted)
    d = canonical_dialect(dialect)
    pg = name if quoted else name.lower()
    if d == "postgresql":
        return pg
    if d in ("mssql", "sqlite"):
        return name.lower()
    if d == "mysql":
        return name
    return pg, name


def _real_table(t, ctes: set, dialect: str | None) -> bool:
    """FROM／JOIN 的這個表是真正的表，不是 CTE（T-031 T30V-1）。
    帶 schema／資料庫前綴的一律算真表（CTE 名稱不能加前綴）。沒有前綴、又和某個 CTE 同名時，看它所在位置看得到哪些 CTE：
    非遞迴 WITH 裡，CTE 內文只看得到排在它前面的 CTE（PostgreSQL、SQLite、MySQL），同名或排在後面的就是真表；
    WITH RECURSIVE（以及 SQL Server：CTE 引用自己就是遞迴）裡看得到自己。
    名稱比對用 cte_key（T-032 T31V-3：PostgreSQL 的引號識別字分大小寫）。"""
    from sqlglot import exp

    from .store import canonical_dialect
    name = cte_key(t, dialect)
    if t.args.get("db") or t.args.get("catalog") or name not in ctes:
        return True
    always_rec = canonical_dialect(dialect) == "mssql"
    child, node = t, t.parent
    while node is not None:
        if isinstance(node, exp.CTE) and isinstance(node.parent, exp.With):
            w = node.parent
            names = [cte_key(c, dialect) for c in w.expressions]
            if name in names:
                idx = next(i for i, c in enumerate(w.expressions) if c is node)
                visible = names[:idx + 1] if (w.args.get("recursive") or always_rec) else names[:idx]
                return name not in visible
            child, node = w, w.parent
            continue
        w = node.args.get("with_") or node.args.get("with")
        if isinstance(w, exp.With) and child is not w and name in {cte_key(c, dialect) for c in w.expressions}:
            return False
        child, node = node, node.parent
    return True

def _privileges_ok() -> bool:
    """T-066：命中快取前也跑一次連線權限檢查（sources 的 privilege guard；不到期時不連線）。
    任何受限連線目前 fail closed（讀得到機密欄位）就不用快取，改走一般路徑（照常回錯誤）。"""
    from . import sources
    for url in list(getattr(sources, "_GUARDS", {}) or {}):
        sources.ensure_privileges(url)      # 沒過丟 SensitiveReadable → 視為不命中
    return True


class Tools:
    """MCP 讀取工具的邏輯。每個方法回傳 JSON 可序列化的 dict。"""

    def __init__(self, store: Store, package: str | None = None, today: str | None = None):
        """package 沒給時：環境變數 SEMANTIC_PACKAGE，再沒有就用唯一的語意包（多個時丟 ValueError）。"""
        from .compute_cache import ComputeCache
        self.compute_cache = ComputeCache()   # T-066：compute 結果快取（只在記憶體；Store 一換就清）
        self.store = store
        self.package = pick_package(store, package)
        self._today = today or None

    @property
    def store(self) -> Store:
        return self._store

    @store.setter
    def store(self, value: Store) -> None:
        """換 Store（核可、停用、刪除、還原、重新載入；governance.reload）時整包清掉 compute 快取（T-066）。"""
        self._store = value
        self.compute_cache.clear()
        self.__dict__.pop("_guide_examples", None)   # T-073：上手引導的範例問題依語意內容產生，一起清

    @property
    def today(self) -> str:
        """基準日：建構時給的值（from_env 的 SEMANTIC_TODAY）；沒給就每次呼叫取當天（T12V-02：長駐 server 過午夜不凍結，
        和 sources.run 自動綁的 :as_of 一致）。"""
        return self._today or date.today().isoformat()

    # ------------------------------------------------------------ 共用

    @classmethod
    def from_env(cls) -> "Tools":
        root = os.environ.get("SEMANTIC_ROOT", "semantics")
        return cls(Store(root), None, os.environ.get("SEMANTIC_TODAY") or None)

    def _visible(self) -> list[str]:
        return self.store.visible(self.package)

    def _resolve(self, ref: str | None, from_full: str | None = None) -> str | None:
        if not ref:
            return None
        pkg = self.store.package_of(from_full) if from_full else self.package
        return self.store.resolve(ref, pkg)

    def _obj(self, full: str) -> Semantic:
        return self.store.objects[full]

    def _approved(self, full: str) -> bool:
        return full in self.store.objects and self._obj(full).status == "approved"

    def _summary(self, obj: Semantic) -> str:
        """一句定義。"""
        for attr in ("definition", "statement", "meaning", "grain", "use_when", "description"):
            v = getattr(obj, attr, "")
            if isinstance(v, str) and v.strip():
                return v.strip()
        if obj.kind == "codeset":
            return "、".join(f"{v.code}={v.label}" for v in obj.values)
        return obj.name

    def _brief(self, full: str) -> dict:
        obj = self._obj(full)
        out = {"id": full, "kind": obj.kind, "name": obj.name, "status": obj.status, "definition": self._summary(obj)}
        if obj.status == "deprecated" and obj.replaced_by:
            out["replaced_by"] = self._resolve(obj.replaced_by, full) or obj.replaced_by
        return out

    def _code_brief(self, key: str) -> dict:
        """代碼值的候選：key 形如 <語意包>.<代碼表>=<代碼>。"""
        cs_full, code = key.split("=", 1)
        cs = self._obj(cs_full)
        val = next((v for v in cs.values if v.code == code), None)
        label = val.label if val else code
        fields = [self._physical(u) for u, _ in self.store.used_by.get(cs_full, []) if self._obj(u).kind == "field"]
        where = "、".join(f"{f} = '{code}'" for f in fields if f)
        return {"id": key, "kind": "code_value", "name": label, "status": cs.status, "codeset": cs_full, "code": code,
                "definition": f"{cs.name}代碼 {code} = {label}" + (f"（{where}）" if where else "")}

    def _candidate(self, key: str) -> dict:
        return self._code_brief(key) if "=" in key else self._brief(key)

    def _physical(self, field_full: str) -> str:
        """欄位的實體名 table.column。"""
        f = self._obj(field_full)
        t = self._resolve(f.table, field_full)
        tp = self._obj(t).physical if t else "?"
        return f"{tp}.{f.column}"

    def _codes(self, field_full: str) -> list[dict]:
        f = self._obj(field_full)
        cs = self._resolve(getattr(f, "codeset", None), field_full)
        if not cs:
            return []
        return [{"code": v.code, "label": v.label, **({"aliases": v.aliases} if v.aliases else {})}
                for v in self._obj(cs).values]

    def _source_url(self, source: str | None) -> tuple[str | None, str]:
        """(Source 全名, 連線字串)；找不到、沒指定又有多個、或還沒核可時回傳 (None, 錯誤訊息)。連不上丟 RuntimeError。
        只連 status=approved 的 Source（T-010 R-04）：草稿 Source 的連線字串誰都能提案，不能拿來執行。"""
        try:
            full = pick_source(self.store, self.package, source)
        except ValueError as e:
            return None, str(e)
        if self._obj(full).status != "approved":
            return None, (f"Source {full} 的狀態是 {self._obj(full).status}，還沒核可，不能連線查詢；"
                          "請先 approve 這個 Source")
        return full, url_for(self._obj(full), self.store.root.parent)

    def sensitive_columns(self, source_full: str, table: str | None = None) -> dict[str, str]:
        """這個 Source 底下要遮罩的欄位：{實體欄名小寫: 欄位全名}（sensitivity 是 confidential 或 pii；規則在 masking.py，T-046）。
        給 table（資料庫裡的實際表名，照原樣、等同加引號，T-055）且開啟依表精確遮罩（T-049）、這張表有宣告時，
        只回這張表宣告機密的欄；否則名稱層級。"""
        if table and precise_for(self.store, source_full):
            exact = table_sensitive(self.store, source_full, table, actual=True)
            if exact is not None:
                return exact
        return sensitive_names(self.store, source_full)

    def mask(self, sql: str, source_full: str, cols: list[str], rows: list[list]) -> tuple[list[list], list[str]]:
        """把敏感欄位的值換成 ***；回傳 (列, 被遮罩的欄位名)。"""
        sens = self.sensitive_columns(source_full)
        if not sens:
            return rows, []
        precise = precise_for(self.store, source_full)   # T-049；方言確定是 sqlite／PG 才精確（T-063 T61V-3）
        tables = declared_tables(self.store, source_full) if precise else None
        d = precise_dialect(self.store, source_full) if precise else (self._obj(source_full).dialect or None)
        idx = set(masked_columns(sql, d, set(sens), cols, tables))
        if not idx:
            return rows, []
        rows = [[MASK if i in idx and v is not None else v for i, v in enumerate(r)] for r in rows]
        return rows, [cols[i] for i in sorted(idx)]

    def _global_rules(self) -> list[str]:
        """全域規則：沒有 applies_to，或只套用在語意型別上（例如日期格式）的已核可規則。"""
        out = []
        for full, obj in self.store.of_kind("rule").items():
            if obj.status != "approved" or self.store.package_of(full) not in self._visible():
                continue
            targets = [self._resolve(a, full) for a in obj.applies_to]
            if not targets or all(t and self._obj(t).kind == "semantic_type" for t in targets):
                out.append(full)
        return out

    def _index(self) -> matching.Index:
        """模糊比對索引：已核可、看得到的物件；語意重新載入（store 換了）就重建。"""
        if getattr(self, "_idx_store", None) is not self.store:
            vis = set(self._visible())
            self._idx = matching.Index({f: o for f, o in self.store.objects.items()
                                        if o.status == "approved" and self.store.package_of(f) in vis})
            self._idx_store = self.store
        return self._idx

    def _period_rules(self) -> list[str]:
        """期間類規則：已核可、套用到「指標期間欄位」或其語意型別的規則（例如日期格式、期間用語）。"""
        time_targets: set[str] = set()
        for mfull, m in self.store.of_kind("metric").items():
            tf = self._resolve(m.time_field, mfull) if m.time_field else None
            if tf:
                time_targets.add(tf)
                st = self._resolve(getattr(self._obj(tf), "semantic_type", None), tf)
                if st:
                    time_targets.add(st)
        out = []
        for full, obj in self.store.of_kind("rule").items():
            if obj.status != "approved" or self.store.package_of(full) not in self._visible():
                continue
            if {self._resolve(a, full) for a in obj.applies_to} & time_targets:
                out.append(full)
        return out

    # ------------------------------------------------------------ search

    def search(self, text: str, package: str | None = None) -> dict:
        """依名稱、同義詞、代碼值名稱找物件；找不到完全相符的再用子字串比對。"""
        pkg = package or self.package
        exact = self.store.find(text, pkg)
        t = norm_term(text)
        partial: list[str] = []
        if t:
            vis = self.store.visible(pkg)
            for (p, _layer, term), owners in sorted(self.store.terms.items()):
                if p in vis and term != t and (t in term or (len(term) >= 2 and term in t)):
                    for o in sorted(owners):
                        if o not in exact and o not in partial:
                            partial.append(o)
            for full, obj in self.store.objects.items():  # id 與實體表名也可以找
                if self.store.package_of(full) in vis and full not in exact and full not in partial:
                    if t in {obj.id.lower(), full.lower(), str(getattr(obj, "physical", "")).lower()}:
                        exact.append(full)
        cands = [{**self._candidate(k), "match": "exact"} for k in exact]
        cands += [{**self._candidate(k), "match": "partial"} for k in partial[:20]]
        if not cands and t and pkg == self.package:   # 換了說法：用 n-gram 重疊找可能相關的（T-009）
            for h in self._index().rank(text)[:matching.TOP_K]:
                cands.append({**self._brief(h.id), "match": "fuzzy", "score": round(h.score, 3), "fragments": h.fragments})
        out: dict = {"query": text, "package": pkg, "candidates": cands}
        exact_objs = {k.split("=", 1)[0] for k in exact}
        if len(exact_objs) > 1:
            out["note"] = "這個詞有多個意思；請依問題選一個，並在回答中說明用的是哪一個。"
        if not cands:
            out["note"] = "找不到；可以換個說法，或用 describe_source 看實際的表與欄位。"
        elif all(c["match"] == "fuzzy" for c in cands):
            out["note"] = "沒有完全相符的詞；以下是用字面重疊找到的可能相關物件，請用 get(id) 確認定義再用。"
        return out

    # ------------------------------------------------------------ get

    def get(self, id: str, detail: str = "brief") -> dict:
        """detail="brief"（預設）：定義本身（不含出處）＋規則一行說明；"full"：完整定義＋規則全文＋關聯（參照誰、被誰參照）。"""
        code = None
        if "=" in id:
            id, code = id.split("=", 1)
        full = self._resolve(id)          # 只在可見範圍解析（V-01：全名也不後備到看不到的語意包）
        if not full:
            return {"error": f"沒有這個語意物件：{id}", "candidates": self.search(id)["candidates"]}
        obj = self._obj(full)
        data = obj.model_dump(mode="json", exclude_none=True)
        data = {"id": full, "kind": obj.kind, "status": obj.status, **{k: v for k, v in data.items() if k != "id"}}
        if code is not None and obj.kind == "codeset":
            data["value"] = next((v.model_dump(mode="json") for v in obj.values if v.code == code), None)
        if obj.kind == "field":
            data["physical"] = self._physical(full)
            m = field_mask(self.store, full)   # query／compute／profile 是否遮罩它的值（T-046：三條路徑同一個判斷）
            if m:
                data["masked"] = True
                data["mask_note"] = mask_note(self.store, full)
        if detail != "full":
            data = {k: v for k, v in data.items() if k != "provenance" and v not in ("", [], {}, None)}
            data["status"] = obj.status
            data["rules"] = [f"{self._obj(r).name}（{r}）：{self._obj(r).statement}" for r in self.store.rules_for(full)]
            return data
        data["rules"] = [{"id": r, "name": self._obj(r).name, "statement": self._obj(r).statement,
                          **({"condition_sql": self._obj(r).condition_sql} if self._obj(r).condition_sql else {}),
                          **({"sql_any": self._obj(r).sql_any} if self._obj(r).sql_any else {})}
                         for r in self.store.rules_for(full)]
        data["related"] = {
            "references": [{"field": p, "id": t, "kind": k, "name": self._obj(t).name}
                           for p, t, k in self.store.refs.get(full, [])],
            "used_by": [{"id": u, "field": p, "kind": self._obj(u).kind, "name": self._obj(u).name}
                        for u, p in self.store.used_by.get(full, [])],
        }
        return data

    # ------------------------------------------------------------ list_functions / gaps

    def list_functions(self, input_type: str | None = None) -> dict:
        want = None
        if input_type:
            want = self._resolve(input_type)
            if not want:
                return {"error": f"沒有這個語意型別：{input_type}", "functions": []}
        out = []
        for full, fn in self.store.of_kind("function").items():
            if self.store.package_of(full) not in self._visible():
                continue
            params = [{"name": p.name, "type": self._resolve(p.type, full) or p.type, "description": p.description}
                      for p in fn.params]
            if want and not any(p["type"] == want for p in params):
                continue
            out.append({"id": full, "name": fn.name, "status": fn.status, "description": fn.description,
                        "source": self._resolve(fn.source, full) or fn.source, "params": params,
                        "outputs": [{"column": o.column, "type": self._resolve(o.type, full) if o.type else None,
                                     "description": o.description} for o in fn.outputs]})
        return {"functions": out, "fanout_available": _fanout_mod is not None}

    def gaps(self) -> dict:
        vis = set(self._visible())        # 只列看得到的語意包（V-02）
        gs = [g for g in self.store.gaps() if self.store.package_of(g.where) in vis]
        # 未命中問句：只列看得到的語意包、先遮個資樣式（身分證、電話、Email；T-022 N-5）；HTTP 模式只給 analyst／steward
        qs = [{**q, "question": redact_pii(q.get("question"))} for q in matching.recent_unmatched(self.store.root, 20)
              if isinstance(q, dict) and (q.get("package") in vis or not q.get("package"))]
        return {"count": len(gs), "gaps": [{"where": g.where, "message": g.message} for g in gs],
                "unmatched_questions": qs}

    # ------------------------------------------------------------ query

    def tables_in_sql(self, sql: str, source_full: str) -> list[str]:
        """SQL 在 FROM／JOIN 用到的語意表（用 sqlglot 解析；字串常值、註解、CTE 名稱都不算）。
        方言用 source_dialect（沒寫時看網址，T-029 T28V-1）。解析失敗或判斷不了哪段是註解時（sql_comments_ambiguous），
        另外在原文比對表名、取聯集（與 Store._sql_tables 一致，fail closed），不回空清單。"""
        import sqlglot
        from sqlglot import exp

        from .sources import _PARAM
        from .store import sql_comments_ambiguous
        dialect = source_dialect(self.store.objects.get(source_full)) if source_full else None
        mine = {full: t for full, t in self.store.of_kind("table").items() if self._resolve(t.source, full) == source_full}
        names: set[str] = set()
        fallback = sql_comments_ambiguous(sql, dialect)
        try:
            trees = sqlglot.parse(_PARAM.sub("NULL", sql), read=parse_dialect(dialect))
        except Exception:  # noqa: BLE001  解析不了：改在原文比對表名（執行時 guard 也會擋）
            trees, fallback = [], True
        for tree in trees:
            if tree is None:
                continue
            ctes = {cte_key(c, dialect) for c in tree.find_all(exp.CTE)}
            names |= {t.name.lower() for t in tree.find_all(exp.Table) if t.name and _real_table(t, ctes, dialect)}
        phys = {full: self.store._physical_name(full) for full in mine}   # 去掉 schema、引號、[..]（T-030 T29V-1）
        out = {full for full, p in phys.items() if p in names}
        if fallback:
            hit = self.store._sql_tables(sql, dialect, set(phys.values()))
            out |= {full for full, p in phys.items() if p in hit}
        return [full for full in mine if full in out]

    def rule_warnings(self, sql: str, source_full: str) -> list[str]:
        """SQL 用到的表受規則約束，但 SQL 裡沒有規則要求的任何一段條件 → 警告（不改寫 SQL）。"""
        d = source_dialect(self.store.objects.get(source_full)) if source_full else None   # 沒寫時看網址（T25V-3）
        s = norm_sql(sql, d)
        warned, out = set(), []
        for t in self.tables_in_sql(sql, source_full):
            for r in self.store.rules_for(t):
                rule = self._obj(r)
                if r in warned or not rule.sql_any:
                    continue
                if not any(norm_sql(f, d) in s for f in rule.sql_any):
                    warned.add(r)
                    out.append(f"可能漏了規則 {r}（{rule.name}）：{rule.statement}")
        return out

    def query(self, sql: str, limit: int = 1000, source: str | None = None) -> dict:
        try:
            src, url = self._source_url(source)
        except RuntimeError as e:
            return {"error": str(e)}
        if src is None:
            return {"error": url}
        try:
            limit = min(max(0, int(limit)), MAX_QUERY_ROWS)
        except (TypeError, ValueError):
            return {"error": f"limit 要是整數：{limit!r}"}
        try:
            binds = {"as_of": as_of_value(dialect_of(url), self.today)} if ":as_of" in sql else None   # 基準日（T-012）
            cols, rows = run(url, sql, binds, limit=limit + 1)
        except RejectedSQL as e:
            return {"error": f"拒絕執行（只允許單一段唯讀 SELECT）：{e}", "rejected": True}
        except Exception as e:  # noqa: BLE001  資料庫錯誤要讓 agent 看到並自己修正（去掉值與主機，R-14）
            return {"error": f"SQL 錯誤：{safe_error(e)}", "warnings": self.rule_warnings(sql, src), **FREE_SQL}
        truncated = len(rows) > limit
        out_rows, masked = self.mask(sql, src, cols, [[jsonable(v) for v in r] for r in rows[:limit]])
        out = {"columns": cols, "rows": out_rows, "row_count": len(out_rows),
               "truncated": truncated, "warnings": self.rule_warnings(sql, src), **FREE_SQL,
               "citation_text": citation.free_sql_text(sql, redact_pii)}   # T-072：自由查詢的固定提示
        size = len(compact_json(out_rows).encode())
        if size > MAX_RESPONSE_BYTES:   # 太大的結果 agent 用不了：只回樣本，提示改寫成彙總
            out["rows"] = out_rows[:RESPONSE_SAMPLE_ROWS]
            out["rows_omitted"] = len(out_rows) - len(out["rows"])
            out["note_size"] = (f"結果約 {size // 1000} KB（{len(out_rows)} 列），只回前 {len(out['rows'])} 列；"
                                "請改用 GROUP BY／SUM 等彙總，或加條件縮小範圍")
        if masked:
            out["masked"] = masked
            out["note"] = f"欄位 {'、'.join(masked)} 是機密／個資，值以 {MASK} 遮罩；彙總（SUM、AVG、COUNT）可以查"
            sens = self.sensitive_columns(src)   # 依據：哪個欄位宣告機密（名稱層級，同 Source 同名欄一起遮，T-046）
            basis = {c: sens[c.lower()] for c in masked if c.lower() in sens}
            if basis:
                out["mask_basis"] = basis
                if precise_for(self.store, src):   # T-049
                    out["note"] += ("；結果欄追得到來源實體表＋欄時依該欄的宣告遮罩，追不到（運算式、JOIN 沒指明表、"
                                    "SELECT *、未宣告的表…）時同一個 Source 有同名欄位標機密／個資就遮（見 mask_basis）")
                else:
                    out["note"] += ("；遮罩依實體欄名判斷：同一個 Source 裡只要有一個同名欄位標機密／個資，"
                                    "query、compute 維度、profile 樣本值都遮（見 mask_basis）")
        return out

    # ------------------------------------------------------------ describe_source

    def _physical_columns(self, url: str) -> dict[str, list[tuple[str, str]]]:
        return columns(url)   # 方言差異在 sources.py

    def _field_info(self, ffull: str) -> dict:
        f = self._obj(ffull)
        d = {"field": ffull, "name": f.name, "meaning": f.meaning or "未定義", "status": f.status}
        st = self._resolve(f.semantic_type, ffull) if f.semantic_type else None
        if st:
            d["semantic_type"] = st
        if f.format:
            d["format"] = f.format
        if f.aliases:
            d["aliases"] = f.aliases
        codes = self._codes(ffull)
        if codes:
            d["codeset"] = self._resolve(f.codeset, ffull)
            d["codes"] = codes
        if f.sensitivity != "internal":
            d["sensitivity"] = f.sensitivity
        m = field_mask(self.store, ffull)
        if m:
            d["masked"] = True
            if m["basis"] != "declared":
                d["mask_note"] = mask_note(self.store, ffull)
        return d

    def describe_source(self, source: str | None = None, table: str | None = None) -> dict:
        try:
            src, url = self._source_url(source)
        except RuntimeError as e:
            src, url = pick_source(self.store, self.package, source), None
            db_error = safe_error(e)
        else:
            db_error = None
        if src is None:
            return {"error": url}
        sobj = self._obj(src)
        physical: dict[str, list[tuple[str, str]]] = {}
        if url:
            try:
                physical = self._physical_columns(url)
            except Exception as e:  # noqa: BLE001
                db_error = f"讀不到資料庫結構：{safe_error(e)}"
        tables = {full: t for full, t in self.store.of_kind("table").items() if self._resolve(t.source, full) == src}
        fields_by_table: dict[str, list[str]] = {}
        for ffull, f in self.store.of_kind("field").items():
            t = self._resolve(f.table, ffull)
            if t in tables:
                fields_by_table.setdefault(t, []).append(ffull)
        if table:
            key = table.lower()
            pick = [full for full, t in tables.items()
                    if key in {full.lower(), t.id.lower(), t.physical.lower(), norm_term(t.name)}
                    or key in {norm_term(a) for a in t.aliases}]
            undefined = [] if pick else [p for p in physical if p == key]
        else:
            pick = list(tables)
            defined_phys = {t.physical.lower() for t in tables.values()}
            undefined = [p for p in physical if p not in defined_phys]
        out_tables = []
        for full in pick:
            t = tables[full]
            fields = {self._obj(f).column.lower(): f for f in fields_by_table.get(full, [])}
            cols = []
            seen = set()
            for col, typ in physical.get(t.physical.lower(), []):
                seen.add(col.lower())
                f = fields.get(col.lower())
                cols.append({"column": col, "data_type": typ, **(self._field_info(f) if f else {"meaning": "未定義"})})
            for col, f in fields.items():  # 語意裡有、資料庫讀不到（或沒連上）的欄位也列出
                if col not in seen:
                    cols.append({"column": self._obj(f).column, "data_type": None, **self._field_info(f),
                                 **({"note": "資料庫裡找不到這個欄位"} if physical else {})})
            if not table:  # 沒指定表：精簡清單，欄位明細請指定 table 再查
                defined = sum(1 for c in cols if "field" in c)
                out_tables.append({"table": full, "physical": t.physical, "name": t.name, "grain": t.grain or "未定義",
                                   "status": t.status, "column_count": len(cols), "defined_columns": defined,
                                   "undefined_columns": len(cols) - defined})
                continue
            out_tables.append({"table": full, "name": t.name, "aliases": t.aliases, "physical": t.physical,
                               "grain": t.grain or "未定義", "keys": t.keys, "status": t.status, "columns": cols})
        out: dict = {"source": {"id": src, "name": sobj.name, "dialect": sobj.dialect, "refreshed": sobj.refreshed,
                                "description": sobj.description},
                     "tables": out_tables}
        if undefined:
            real = getattr(physical, "real", {})   # 回報資料庫裡的實際表名（大小寫照原樣）
            out["undefined_tables"] = [{"physical": real.get(p, p),
                                        "columns": [{"column": c, "data_type": d, "meaning": "未定義"}
                                                    for c, d in physical[p]]} if table else
                                       {"physical": real.get(p, p), "column_count": len(physical[p]), "meaning": "未定義"}
                                       for p in undefined]
        if table and not pick and not undefined:
            out["error"] = f"這個 Source 沒有表「{table}」"
        if db_error:
            out["db_error"] = db_error
        return out

    # ------------------------------------------------------------ context

    def match_terms(self, question: str) -> list[tuple[str, str]]:
        """問題裡出現的名稱、同義詞、代碼值、id、實體表名：[(詞, 擁有者)]。被更長的詞完全蓋住的詞不算。"""
        q = norm_term(question)
        vis = self._visible()
        cands: dict[str, set[str]] = {}
        for (p, _layer, t), owners in self.store.terms.items():
            if p in vis and len(t) >= 2:
                cands.setdefault(t, set()).update(owners)
        for full, obj in self.store.objects.items():
            if self.store.package_of(full) in vis:
                for t in {obj.id.lower(), str(getattr(obj, "physical", "") or "").lower()} - {""}:
                    cands.setdefault(t, set()).add(full)
        spans = {t: _spans(t, q) for t in cands}
        spans = {t: s for t, s in spans.items() if s}
        out = []
        for t, ss in spans.items():
            covered = all(any(a <= s0 and e0 <= b and (b - a) > (e0 - s0)
                              for t2, ss2 in spans.items() if t2 != t for a, b in ss2) for s0, e0 in ss)
            if not covered:
                out.extend((t, o) for o in sorted(cands[t]))
        return sorted(out)

    def _relation_tables(self, rfull: str) -> set[str]:
        rel = self._obj(rfull)
        out = set()
        for f in [*rel.from_fields, *rel.to_fields]:
            ff = self._resolve(f, rfull)
            t = self._resolve(self._obj(ff).table, ff) if ff else None
            if t:
                out.add(t)
        return out

    def context(self, question: str) -> dict:
        """回答這個問題需要的語意：markdown 簡報＋比對到的物件。"""
        matches = self.match_terms(question)
        direct: list[str] = []
        code_hits: dict[str, list[str]] = {}       # 代碼表 → 問題提到的代碼
        drafts: list[str] = []
        for _t, owner in matches:
            full = owner.split("=", 1)[0]
            if not self._approved(full):
                if full not in drafts:
                    drafts.append(full)
                continue
            if "=" in owner:
                code_hits.setdefault(full, [])
                if owner.split("=", 1)[1] not in code_hits[full]:
                    code_hits[full].append(owner.split("=", 1)[1])
            if full not in direct:
                direct.append(full)

        # 展開：參照閉包（指標、概念用到的表、欄位、規則…）
        objs: list[str] = []
        for full in direct:
            for x in self.store.closure(full):
                if x not in objs and self._approved(x):
                    objs.append(x)
        kinds = lambda k: [x for x in objs if self._obj(x).kind == k]  # noqa: E731

        tables = set(kinds("table"))
        for f in kinds("field"):
            t = self._resolve(self._obj(f).table, f)
            if t:
                tables.add(t)
        for cs in kinds("codeset"):  # 代碼表 → 用到它的欄位所在的表
            for u, _ in self.store.used_by.get(cs, []):
                if self._obj(u).kind == "field" and self._approved(u):
                    tables.add(self._resolve(self._obj(u).table, u))
        relations = set(kinds("relation"))
        for r in relations:  # 直接提到的關聯：兩端的表都要附上
            tables |= self._relation_tables(r)
        tables.discard(None)
        for t in sorted(tables):  # 已核可欄位／關聯可能指到草稿表：不詳述，列在未核可
            if not self._approved(t):
                tables.discard(t)
                if t not in drafts:
                    drafts.append(t)
        for rfull in self.store.of_kind("relation"):
            ends = self._relation_tables(rfull)
            if self._approved(rfull) and ends and ends <= tables and rfull not in drafts:  # 兩端的表都在簡報裡才附上 JOIN 路徑
                relations.add(rfull)

        rules: list[str] = []
        for full in [*direct, *sorted(tables)]:
            if self._obj(full).kind == "rule" and full not in rules:
                rules.append(full)
            for r in self.store.rules_for(full):
                if r not in rules:
                    rules.append(r)
        global_rules = self._global_rules()

        # 期間：問句提到期間（或直接提到期間類規則）時，期間類規則全文單獨一節
        prules = self._period_rules()
        period = matching.mentions_period(question) or any(r in direct for r in prules)
        period_rules = prules if period else []
        global_rules = [r for r in global_rules if r not in period_rules]

        # 模糊比對（T-009）：完整命中＞同義詞部分命中＞定義命中
        exact: dict[str, list[str]] = {}
        for t, owner in matches:
            full = owner.split("=", 1)[0]
            if full in direct:
                exact.setdefault(full, []).append(t)
        ranked = self._index().rank(question, exact)
        detailed = set(objs) | tables | relations | set(rules) | set(global_rules) | set(period_rules)
        possible = [h for h in ranked if h.via != "exact" and h.id not in detailed][:matching.TOP_K]
        likely = [h for h in ranked if h.kind in ("metric", "concept")][:TOP_SUMMARY]

        # 指標與業務用語目錄（T-014）：全部列出，比對到的依名次在前，其餘和簡報內容有交集的在前
        anchor = set(direct) | tables
        rest = []
        for kind in ("metric", "concept"):
            for full in self.store.of_kind(kind):
                if self._approved(full) and self.store.package_of(full) in self._visible():
                    rest.append((-len(set(self.store.closure(full)) & anchor), full))
        first = [h.id for h in ranked if h.kind in ("metric", "concept")] + \
                [d for d in direct if self._obj(d).kind in ("metric", "concept")]
        catalog = matching.catalog_sequence([f for _, f in sorted(rest)], first)
        others = [f for f in catalog if f not in objs]

        # 回饋：沒有完整命中任何指標或業務用語時，記下問句（之後補同義詞用）
        logged = False
        if question.strip() and not any(self._obj(d).kind in ("metric", "concept") for d in direct):
            logged = matching.log_unmatched(self.store.root, question, self.package, [h.id for h in ranked[:matching.TOP_K]])

        md = self._render(question, matches, direct, objs, code_hits, sorted(tables), sorted(relations),
                          [r for r in rules if r not in global_rules and r not in period_rules], global_rules, drafts, others,
                          likely=likely, possible=possible, period_rules=period_rules, catalog=catalog)
        return {"question": question, "today": self.today, "markdown": md,
                "matched": [{"term": t, "id": o} for t, o in matches],
                "objects": sorted(detailed),
                "likely": [h.id for h in likely], "possible": [h.to_json() for h in possible],
                "period_rules": period_rules, "unmatched_logged": logged,
                "drafts_skipped": drafts, "other_candidates": others, "catalog": catalog}

    def _render(self, question, matches, direct, objs, code_hits, tables, relations, rules, global_rules, drafts,
                others, likely=(), possible=(), period_rules=(), catalog=()) -> str:
        S = self.store
        L: list[str] = [f"# 語意簡報：{question}", "",
                        "> 下面的比對結果只是字面提示。問句用詞不同時，從最後的「指標與業務用語目錄」依定義自己挑；"
                        "不確定就用 get(id) 看完整定義，仍不確定就在答案裡說明採用的口徑。"
                        "指標問題先用 compute（metric 從目錄挑，再給 period／group_by／filters／top／ratio_to／compare；"
                        "維度用 list_dimensions 查），compute 表達不了才用 query 寫 SQL；答案裡說明走哪條路。", ""]
        if likely:
            L += ["## 最可能用到的指標／業務用語", ""]
            how = {"exact": "完整命中", "term": "名稱部分相符", "definition": "定義相符"}
            for h in likely:
                o = self._obj(h.id)
                frag = f"「{'、'.join(h.fragments)}」" if h.fragments else ""
                L.append(f"- {o.name}（{h.id}）：{how[h.via]}{frag}")
            L.append("")
        L += ["## 全域規則", "", f"- 今天是 {self.today}。"]
        for src in sorted({x for x in objs if self._obj(x).kind == "source"} or
                          {s for s in S.of_kind("source") if self._approved(s) and S.package_of(s) in self._visible()}):
            so = self._obj(src)
            L.append(f"- 資料來源 {so.name}（{src}，{so.dialect}）：{so.description}" +
                     (f" 資料新鮮度：{so.refreshed}" if so.refreshed else ""))
        for r in global_rules:
            L.append(f"- **{self._obj(r).name}**（{r}）：{self._obj(r).statement}")
        L.append("")
        if period_rules:
            L += ["## 期間（問題提到期間；依各指標的期間欄位歸屬）", ""]
            for r in period_rules:
                ro = self._obj(r)
                L.append(f"- **{ro.name}**（{r}）：{ro.statement}" +
                         (f" SQL 必須含其中一段：{' 或 '.join(f'`{x}`' for x in ro.sql_any)}" if ro.sql_any else ""))
            L.append("")
        if matches:
            L += ["## 問題裡的用語", ""]
            L += [f"- 「{t}」→ {o}" for t, o in matches]
            L.append("")
        else:
            L += ["## 沒有比對到任何語意", "", "問題裡沒有已知的名稱或同義詞；請從最後的指標與業務用語目錄依定義挑，或用 search(詞) 換個說法找。", ""]

        for kind, title in (("metric", "指標"), ("concept", "業務用語")):
            items = [x for x in objs if self._obj(x).kind == kind]
            for full in items:
                o = self._obj(full)
                L += [f"## {title}：{o.name}（{full}）", ""]
                if o.aliases:
                    L.append(f"- 同義詞：{'、'.join(o.aliases)}")
                L.append(f"- 定義：{o.definition}")
                for n in o.not_:
                    L.append(f"- 不是：{n}")
                if kind == "metric":
                    tf = self._resolve(o.time_field, full) if o.time_field else None
                    L.append(f"- 彙總：{o.aggregate}（值欄位 {o.value_column}）" +
                             (f"；期間依 {self._obj(tf).name}（{self._physical(tf)}）歸屬" if tf else ""))
                rs = S.rules_for(full)
                if rs:
                    L.append("- 套用的規則：")
                    L += [f"  - {self._obj(r).name}（{r}）：{self._obj(r).statement}" for r in rs]
                if o.sql:
                    L += ["", "SQL 範本（每筆貢獻一列的明細，再依問題篩選與彙總）：" if kind == "metric"
                          else "SQL 範本（回傳符合的對象）：", "", "```sql", o.sql.strip(), "```"]
                for ex in o.examples:
                    L.append(f"- 例：{ex.question} → 對：{ex.correct}" + (f"；錯：{ex.wrong}" if ex.wrong else ""))
                L.append("")

        fns = [x for x in objs if self._obj(x).kind == "function"]
        if fns:
            L += ["## 函式", ""]
            for full in fns:
                fn = self._obj(full)
                ps = "、".join(f"{p.name}: {p.type}" for p in fn.params)
                outs = "、".join(f"{o.column}" + (f": {o.type}" if o.type else "") for o in fn.outputs)
                L += [f"- {fn.name}（{full}）參數 {ps} → {outs}", "", "```sql", fn.sql.strip(), "```", ""]

        if rules:
            L += ["## 套用的規則", ""]
            for r in rules:
                ro = self._obj(r)
                L.append(f"- **{ro.name}**（{r}）：{ro.statement}" +
                         (f" SQL 必須含其中一段：{' 或 '.join(f'`{x}`' for x in ro.sql_any)}" if ro.sql_any else ""))
            L.append("")

        if code_hits:
            L += ["## 問題提到的代碼", ""]
            for cs, codes in code_hits.items():
                co = self._obj(cs)
                fields = [u for u, _ in S.used_by.get(cs, []) if self._obj(u).kind == "field" and self._approved(u)]
                for c in codes:
                    v = next((v for v in co.values if v.code == c), None)
                    where = "、".join(f"`{self._physical(f)} = '{c}'`" for f in fields)
                    L.append(f"- {co.name}「{v.label if v else c}」→ 代碼 {c}" + (f"：{where}" if where else ""))
            L.append("")

        if relations:
            L += ["## 關聯（JOIN 路徑）", ""]
            for r in relations:
                ro = self._obj(r)
                fr = [self._resolve(f, r) for f in ro.from_fields]
                to = [self._resolve(f, r) for f in ro.to_fields]
                on = " AND ".join(f"{self._physical(a)} = {self._physical(b)}" for a, b in zip(fr, to) if a and b)
                L.append(f"- {ro.name}（{r}，{ro.cardinality}）：{on}。{ro.use_when}")
            L.append("")

        if tables:
            L += ["## 表與欄位", ""]
            fields_by: dict[str, list[str]] = {}
            for ffull, f in S.of_kind("field").items():
                if self._approved(ffull):
                    fields_by.setdefault(self._resolve(f.table, ffull), []).append(ffull)
            for t in tables:
                to = self._obj(t)
                L += [f"### {to.physical}：{to.name}（{t}）", "",
                      f"一列代表：{to.grain or '未定義'}" + (f"；鍵：{', '.join(to.keys)}" if to.keys else ""), ""]
                fs = sorted(fields_by.get(t, []), key=lambda x: self._obj(x).column)
                if fs:
                    L += ["| 欄位 | 名稱 | 意思 | 型別／格式 | 代碼 |", "| --- | --- | --- | --- | --- |"]
                    for ff in fs:
                        f = self._obj(ff)
                        typ = " ".join(x for x in [f.semantic_type or "", f.format] if x)
                        codes = "、".join(f"{c['code']}={c['label']}" for c in self._codes(ff))
                        L.append(f"| {f.column} | {f.name} | {f.meaning} | {typ} | {codes} |")
                    L.append("")
                L.append("其他欄位沒有語意定義；需要時用 describe_source 查。")
                L.append("")

        if possible:
            L += ["## 可能相關（問題沒有完整提到；字面相近，用 get(id) 確認定義再用）", ""]
            how = {"term": "名稱部分相符", "definition": "定義相符"}
            for h in possible:
                o = self._obj(h.id)
                frag = f"「{'、'.join(h.fragments)}」" if h.fragments else ""
                L.append(f"- {o.name}（{h.id}，{o.kind}，分數 {h.score:.2f}，{how[h.via]}{frag}）：{self._summary(o)}")
            L.append("")

        if catalog:
            lines, names_only = matching.catalog_lines([(f, self._obj(f)) for f in catalog])
            L += ["## 指標與業務用語目錄（比對到的在前；依定義挑，完整定義用 get(id)）", ""]
            if names_only:
                L += [f"共 {len(catalog)} 個，太多只列名稱；用 search(詞) 找候選、get(id) 看定義。", ""]
            L += lines
            L.append("")

        if drafts:
            L += ["## 未核可（不可當作定義使用）", ""]
            L += [f"- {d}（{self._obj(d).status}）：{self._obj(d).name}" for d in drafts]
            L.append("")
        L += ["---", "指標問題先用 compute；compute 表達不了才寫 SQL 用 query(sql) 執行（warnings 會提醒可能漏掉的規則）。"
              "答案裡說明走哪條路與採用的口徑。"]
        return "\n".join(L)

    # ------------------------------------------------------------ compute（T-011；邏輯在 compute.py）

    def compute(self, metric: str, period=None, group_by: list[str] | None = None, filters: dict | None = None,
                order: str | None = None, top: int | None = None, ratio_to: str | None = None, compare=None,
                fill_zero: bool = False, limit: int = 1000, via: list[str] | None = None) -> dict:
        # 遮罩在 compute.py 依維度判斷（D-034；T-016 V-07：只遮維度欄，彙總後的指標值不遮）
        store, today = self.store, self.today      # 同一次呼叫用同一個 Store 與基準日（快取 key 也用它們）

        def run_it() -> dict:
            try:
                return Computer(store, self.package, today).compute(
                    metric, period, group_by, filters, order, top, ratio_to, compare, fill_zero, limit, via)
            except RuntimeError as e:      # Source 沒有連線（url_for）等：回錯誤，不丟例外（T12V-08）
                return {"error": safe_error(e)}

        args = {"metric": metric, "period": period, "group_by": group_by, "filters": filters, "order": order,
                "top": top, "ratio_to": ratio_to, "compare": compare, "fill_zero": fill_zero, "limit": limit,
                "via": via}
        k = self.compute_cache.key(self.package, today, args)   # 沒有身分脈絡（不是經 ToolHook）時為 None：不快取
        return self.compute_cache.get_or_compute(k, run_it, before_hit=_privileges_ok)

    def list_dimensions(self, metric: str) -> dict:
        try:
            return Computer(self.store, self.package, self.today).list_dimensions(metric)
        except RuntimeError as e:
            return {"error": safe_error(e)}

    # ------------------------------------------------------------ fanout（T-004）

    def fanout(self, fn: str, inputs: dict[str, list], target: str | None = None, max_depth: int = 5,
               max_rows: int = 100_000) -> dict:
        """上限（R-09）：max_depth 夾在 0～5、max_rows 夾在 1～SEMANTIC_FANOUT_MAX_ROWS（預設 200000），
        整體時限 SEMANTIC_FANOUT_DEADLINE_S（預設 45 秒，超過回部分結果）；notes 會說明。參數錯誤回 {"error": …}。
        敏感欄位的值在回傳的 frames 裡遮罩（往下游串接時用的是原值，不外流）。"""
        if _fanout_mod is None:
            return {"error": "fanout 尚未提供（T-004）"}
        full = self._resolve(fn)
        if not full:
            return {"error": f"沒有這個函式：{fn}"}
        tgt = self._resolve(target) if target else None
        if target and not tgt:
            return {"error": f"沒有這個函式：{target}"}
        if not isinstance(inputs, dict):
            return {"error": "inputs 要是 {參數名: [值, …]}"}
        clamp = []
        try:
            d, n = int(max_depth), int(max_rows)
        except (TypeError, ValueError):
            return {"error": f"max_depth、max_rows 要是整數：{max_depth!r}、{max_rows!r}"}
        if not 0 <= d <= _fanout_mod.MAX_DEPTH:
            d = min(max(0, d), _fanout_mod.MAX_DEPTH)
            clamp.append(f"max_depth={max_depth} 超出範圍 0～{_fanout_mod.MAX_DEPTH}，改用 {d}")
        cap = _fanout_mod.max_rows_cap()
        if not 1 <= n <= cap:
            n = min(max(1, n), cap)
            clamp.append(f"max_rows={max_rows} 超出範圍 1～{cap}（SEMANTIC_FANOUT_MAX_ROWS），改用 {n}")
        try:
            res = _fanout_mod.fanout(self.store, full, inputs, target=tgt, max_depth=d, max_rows=n,
                                     deadline_s=_fanout_mod.deadline_s(), package=self.package)
        except (KeyError, ValueError, TypeError) as e:
            return {"error": str(e.args[0]) if e.args else str(e)}
        out = res.to_json()
        out["notes"] = clamp + out["notes"]
        for fn_full, frame in out["frames"].items():
            f = self.store.objects.get(fn_full)
            src = self._resolve(f.source, fn_full) if f is not None else None
            if src and src in self.store.objects:
                frame["rows"], masked = self.mask(f.sql, src, frame["columns"], frame["rows"])
                if masked:
                    frame["masked"] = masked
        if tgt:   # T-072：有 target 時附固定出處
            fr = out["frames"]
            m_all = sorted({c for f in fr.values() for c in f.get("masked", [])})
            out["citation_text"] = citation.fanout_text(full, tgt, self._obj(full).name, self._obj(tgt).name, m_all)
        return out


GOV_INSTRUCTIONS = """
建置與治理（T-006）：寫入只經這些工具，一律先驗證、存成草稿、記錄版本；核可前不生效。
建置順序：profile(source, table) 看資料 → gaps() 看空格 → propose／update 寫草稿 → 請人 approve。
approve 會先跑驗收題，退步就拒絕；要幾個不同身分核可由語意包的 package.yaml（approvals_required）決定。每個回應的 pending_count 是待核可筆數，pending() 看清單。
改錯了：history(id) 看版本，revert(id, version) 還原（還原後要重新核可）。文件：list_documents、read_document、collect。"""


# 個資樣式（T-022 N-5；T-024 T22V-6；T-025 T24V-4）：台灣身分證／新式與舊式居留證、手機、市話、Email、13～19 位卡號
_SEP = r"[-\s‐-―]"        # 分隔符：連字號、空白，以及 NFKC 不會轉換的 U+2010～U+2015（‐ ‑ ‒ – — ―）
_CARD = re.compile(rf"(?<!\d)\d(?:{_SEP}?\d){{12,}}(?!\d)")   # 整段數字（含分隔符），長度在 _card 裡判斷
# 手機專用分隔符（T-028 T25V-4）：另加 U+2212 減號（NFKC 不轉換）與點（0912.345.678）；只用在 09 開頭／+886 9 的手機樣式，
# 卡號、市話、日期區間仍用 _SEP，避免 1.234.567 這類金額、2026.12.05 這類日期被當成其他個資
_MSEP = r"[-\s‐-―−.]"
_MOBILE = re.compile(rf"(?<!\d)(?:(?:\+?886{_MSEP}?|0)9\d{{2}}{_MSEP}?\d{{3}}{_MSEP}?\d{{3}}"
                     rf"|\+?886{_MSEP}?9{_MSEP}\d{{4}}{_MSEP}\d{{4}})(?!\d)")   # 後者：+886 9 1234 5678
_DATE_RANGE = re.compile(rf"\d{{8}}(?:{_SEP}|~)\d{{8}}")
# Email（T26V-3）：local part 最多 64 字元、量詞不回溯，長英數串上是線性時間；local part 超過 64 字元時遮掉 @ 前 64 字元
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}+@[A-Za-z0-9-]++(?:\.[A-Za-z0-9-]++)+")


def _luhn(num: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(num)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _is_card(raw: str) -> bool:
    """一段文字（數字加分隔符）是不是卡號：13～19 位、過 Luhn；13 位只認 4 開頭（舊式 Visa）；
    YYYYMMDD-YYYYMMDD 日期區間不算（T24V-4）。"""
    num = re.sub(r"\D", "", raw)
    return (13 <= len(num) <= 19 and not _DATE_RANGE.fullmatch(raw) and _luhn(num)
            and not (len(num) == 13 and num[0] != "4"))


def _card(m: re.Match) -> str:
    """整段是卡號就整段遮。不是時（卡號前後接了 CVV、年份等，T25V-1），在分隔符切出的數字群裡找連續幾群
    組成、過卡號檢查的子段，遮掉涵蓋所有命中子段的範圍。單一數字群本身 13～19 位且過檢查就算（不限開頭，T26V-1）。
    多群組成的子段要像卡號的分群（4-4-4-4、4-6-5、4-4-4-4-3）：
    第一群 4 位且 2～6 開頭、每一群至少 3 位，避免「1 2 3 … 13」「100 200 300 …」這類數字串湊中 Luhn。
    沒有分隔符的長串不切（長編號容易湊中 Luhn）。"""
    raw = m.group(0)
    if _is_card(raw):
        return "［卡號］"
    groups = [(g.start(), g.end()) for g in re.finditer(r"\d+", raw)]
    hits = []
    for i in range(len(groups)):
        a0, b0 = groups[i]
        if 13 <= b0 - a0 <= 19 and _is_card(raw[a0:b0]):
            hits.append((a0, b0))                        # 不分群寫的整串卡號前後接 CVV 等（「4111111111111111 123」）；
            continue                                     # 不限 2～6 開頭，與 T-025 對整串的判斷相同（T26V-1）
        if b0 - a0 != 4 or raw[a0] not in "23456":       # 子段第一群 4 位、發卡機構碼 2～6 開頭
            continue
        n = 0
        for j in range(i, len(groups)):
            a, b = groups[j]
            if b - a < 3:
                break
            n += b - a
            if n > 19:
                break
            if n >= 13 and _is_card(raw[groups[i][0]:b]):
                hits.append((groups[i][0], b))
    if not hits:
        return raw
    lo, hi = min(a for a, _ in hits), max(b for _, b in hits)
    return raw[:lo] + "［卡號］" + raw[hi:]


_PII_PATTERNS = (
    (re.compile(r"(?<![A-Za-z0-9])[A-Za-z][1289]\d{8}(?!\d)"), "［身分證］"),
    (re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Da-d]\d{8}(?!\d)"), "［身分證］"),   # 舊式居留證（第二碼 A～D）
    (_EMAIL, "［Email］"),                                                # 只認 ASCII，不吞中文；沒有 @ 不跑（T26V-3）
    (_MOBILE, "［電話］"),
    (re.compile(rf"(?<!\d)(?:\(0\d{{1,2}}\)|0\d{{1,2}}){_SEP}?\d{{3,4}}{_SEP}?\d{{4}}(?!\d)"), "［電話］"),
    (_CARD, _card),                                                       # 13～19 位（AmEx 15 位等）；子段見 _card
)


def redact_pii(text: Any) -> Any:
    """把字串裡的身分證字號、電話、Email、卡號樣式換成標記（只認樣式，人名等仍可能留著）。"""
    if not isinstance(text, str):
        return text
    # 先 NFKC：全形英數與＠（Ａ１２３…、０９１２…）也認得（T-024 T22V-6）；沒有命中就原樣回傳
    norm = unicodedata.normalize("NFKC", text)
    out = norm
    for pat, tag in _PII_PATTERNS:
        if pat is _EMAIL and "@" not in out:
            continue
        out = pat.sub(tag, out)
    return text if out == norm else out


def build_server(tools: Tools, gov=None, hook=None, **server_kwargs):
    """把 Tools 包成 MCP server（mcp SDK 2.x 的 MCPServer，原 FastMCP）。
    gov（governance.Governance）有給時才註冊建置與治理工具，並在每個工具回應附上 pending_count。
    hook（T-010b，auth.ToolHook）：包住每個工具，做身分、每包權限與稽核紀錄；server_kwargs 轉給 MCPServer（HTTP 的 token 驗證）。"""
    import functools

    from mcp.server.mcpserver import MCPServer

    server = MCPServer(name="semantic-mcp", instructions=INSTRUCTIONS + (GOV_INSTRUCTIONS if gov else ""),
                       **server_kwargs)

    def compact(fn):
        """工具回應用緊湊 JSON 文字（不排版、不另附 structured content；規模測試：排版讓回應大近一倍）。"""
        from mcp.types import CallToolResult, TextContent

        @functools.wraps(fn)
        def w(*a, **kw):
            out = fn(*a, **kw)
            if isinstance(out, (dict, list)):
                return CallToolResult(content=[TextContent(type="text", text=compact_json(out))])
            return out
        w.__annotations__ = {**getattr(fn, "__annotations__", {}), "return": CallToolResult}
        return w

    def register(fn):
        if gov is None:
            server.add_tool(compact(hook(fn) if hook else fn))
            return

        @functools.wraps(fn)
        def annotated(*a, **kw):
            gov.refresh()                     # 別的行程改過語意就先重新載入（讀取工具也看到最新內容）
            out = fn(*a, **kw)
            if isinstance(out, dict):
                out = {**out, "pending_count": gov.pending_count()}
            return out
        server.add_tool(compact(hook(annotated) if hook else annotated))

    def search(text: str, package: str | None = None) -> dict:
        """依名稱、同義詞、代碼值名稱找語意物件；一個詞多個意思時回傳全部候選。"""
        return tools.search(text, package)

    def get(id: str, detail: str = "brief") -> dict:
        """取得一個語意物件的定義與套用的規則。id 可用短名（id）或全名（語意包.id）。
        detail="brief"（預設）：定義、不是什麼、SQL、彙總、例子、規則一行說明；"full"：再加出處、規則全文與條件、參照與被參照。"""
        return tools.get(id, detail)

    def context(question: str) -> dict:
        """回答一個資料問題前先呼叫：回傳相關指標定義、不是什麼、SQL 範本、規則、欄位意思與代碼、今天日期（markdown）。"""
        return tools.context(question)

    def describe_source(source: str | None = None, table: str | None = None) -> dict:
        """原生系統的表與欄位。不給 table：每張表一行（實體名、業務名、一列代表什麼、欄位數、已定義／未定義欄位數）；
        給 table（實體名、id 或名稱）：每個欄位的業務意思、代碼、語意型別，沒有語意的欄位標「未定義」。"""
        return tools.describe_source(source, table)

    def query(sql: str, limit: int = 1000, source: str | None = None) -> dict:
        """唯讀執行一段 SELECT；回傳 columns、rows、row_count、truncated，以及可能漏掉規則的 warnings。
        limit 最多 2000 列（SEMANTIC_MAX_QUERY_ROWS；超過會被夾住），回應太大時只回樣本並提示改寫成彙總；source 沒給時用唯一的 Source，有多個時回錯誤並列出可選的。"""
        return tools.query(sql, limit, source)

    def list_functions(input_type: str | None = None) -> dict:
        """函式池清單：參數與輸出欄位的語意型別；input_type 可篩選吃某種語意型別的函式。"""
        return tools.list_functions(input_type)

    def gaps() -> dict:
        """語意空格清單：草稿物件還缺哪些核可前必填的內容；analyst／steward 另附最近 20 筆沒有比對到指標的問句
        （身分證、電話、Email 樣式已遮）。"""
        return tools.gaps()

    def compute(metric: str, period: str | dict | None = None, group_by: list[str] | None = None,
                filters: dict | None = None, order: str | None = None, top: int | None = None,
                ratio_to: str | None = None, compare: str | dict | None = None, fill_zero: bool = False,
                limit: int = 1000, via: list[str] | None = None) -> dict:
        """受控計算（指標問題優先用這個，不必寫 SQL）：伺服器用核可的指標 SQL、關聯、欄位組查詢並執行，回傳結果與實際 SQL。
        metric：指標 id。period：YYYY、YYYYQn、YYYYHn、YYYYMM、YYYYMMDD、"起..迄" 或 {"from","to"}（兩端都含）；不給＝全部期間。
        group_by：維度 id 清單（欄位 id、指標輸出欄，或 month／quarter／year／day）；可用維度見 list_dimensions(metric)。
        filters：{維度: 值} 或 {維度: [值…]}（IN）或 {維度: {"op": "=|!=|in|not_in|>|>=|<|<=", "value": 值}}；代碼欄位可用代碼名稱。
        top：前 N 名（RANK，同值並列；值為 0 的不列入）；order：desc／asc（依值）。ratio_to：另一指標，同維度同期間相除。
        compare：另一期間，回 compare_value、diff、growth（小數）。fill_zero：範圍內每個組合都列出，沒資料的值為 0。
        via：維度有多條路徑時，指定要經過的鍵欄、關聯或表 id（只沿多對一關聯）。"""
        return tools.compute(metric, period, group_by, filters, order, top, ratio_to, compare, fill_zero, limit, via)

    def list_dimensions(metric: str) -> dict:
        """一個指標可用的分組／篩選維度（欄位 id、指標輸出欄、時間粒度）與每個維度怎麼接到的路徑。"""
        return tools.list_dimensions(metric)

    for fn in (search, get, context, describe_source, query, list_functions, gaps, compute, list_dimensions):
        register(fn)

    registered = {"search", "get", "context", "describe_source", "query", "list_functions", "gaps", "compute",
                  "list_dimensions", "guide"}
    if _fanout_mod is not None:
        registered.add("fanout")
    if gov is not None:
        registered |= {f.__name__ for f in _governance_tools(gov)}

    def guide(topic: str | None = None) -> dict:
        """上手引導（新手、問「怎麼用」「教我」時先呼叫）：依你的角色與權限回傳下一步——現在能做什麼、建議先問的 3 個實際問題
        （從你看得到的語意包產生、已確認算得出來）、做完會看到什麼、下一個主題。不給 topic＝接續上次的進度。
        topic：start（開始）、ask（怎麼問）、read_answer（怎麼看出處）、explore（分析師：query／profile）、
        gaps（分析師：找問不到的問題）、propose（寫語意草稿）、approve（維護者：核可）。只回說明，不回資料。"""
        from . import onboarding
        return onboarding.guide(tools, onboarding.caller_from(hook, gov, registered), topic)

    if gov is not None:   # 正式 server（serve 一定有 gov）：引導要身分（進度）與治理工具清單；純讀取 server 不加
        register(guide)
        _register_prompts(server)

    if _fanout_mod is not None:
        def fanout(fn: str, inputs: dict[str, list], target: str | None = None, max_depth: int = 5,
                   max_rows: int = 100_000) -> dict:
            """從一個函式沿語意型別自動串接展開，回傳每個函式的結果表與每一步的筆數。"""
            return tools.fanout(fn, inputs, target, max_depth, max_rows)
        register(fanout)
    if gov is not None:
        for fn in _governance_tools(gov):
            register(fn)
    return server


ONBOARDING_PROMPT = """我是第一次用這個資料助理。請先呼叫 guide() 看我的角色能做什麼，然後一次只帶我做一步：
給我一個我看得到的實際問題讓我問，等我問完、看完答案，再呼叫 guide() 帶下一步。用口語說明，不要貼整份說明文件。"""


def _register_prompts(server) -> None:
    """MCP prompts（T-073）：用戶端選單上的「帶我上手」。SDK 沒有 prompts 時略過。"""
    try:
        from mcp.server.mcpserver.prompts import Prompt
    except ImportError:   # pragma: no cover - 依 SDK 版本
        return

    def onboarding() -> str:
        return ONBOARDING_PROMPT

    server.add_prompt(Prompt.from_function(onboarding, name="onboarding", title="帶我上手",
                                           description="第一次使用：依你的角色與權限，一步步帶你學會怎麼問、怎麼看出處"))


def _governance_tools(gov) -> list:
    """建置與治理工具（邏輯在 governance.py）。"""

    def profile(table: str, source: str | None = None, columns: list[str] | None = None) -> dict:
        """欄位統計（唯讀，大表抽樣）：非空比例、相異值數、前 20 常見值與次數、最小最大、樣本 5 筆。table 可用語意表 id 或實體表名。"""
        return gov.profile(source, table, columns)

    def propose(kind: str, id: str, data: dict, package: str | None = None, source: str = "conversation") -> dict:
        """新增語意草稿（package 沒給時用這個 server 掛載的語意包）：先用元模型驗證（欄位、參照、撞名、規則覆蓋、SQL 可執行），通過才寫入；一律存成 draft，自動補出處（by、at、source）。"""
        return gov.propose(kind, id, data, package, source)

    def update(id: str, patch: dict) -> dict:
        """修改既有物件（patch 是要改的欄位，值為 null 代表清除）。改已核可的物件會另存草稿，核可前現行版本照常生效。"""
        return gov.update(id, patch)

    def deprecate(id: str, replaced_by: str) -> dict:
        """停用物件並指向替代品；已核可的物件要核可後才生效。"""
        return gov.deprecate(id, replaced_by)

    def delete(id: str) -> dict:
        """刪除沒人引用的物件；被引用時拒絕並回傳影響清單（impact）。已核可的物件要核可後才刪除。"""
        return gov.delete(id)

    def impact(id: str) -> dict:
        """影響範圍：誰直接或間接引用它、能不能刪、哪些驗收題用到它。"""
        return gov.impact(id)

    def approve(id: str, accept_change: bool = False, expected_version: int | None = None) -> dict:
        """核可待核可的變更：先跑驗收題，有題目變錯就拒絕並列出；被驗收題用到的指標 SQL 結果會變時，要 accept_change=true 明確確認。
        需要幾個不同身分由語意包的 approvals_required 決定，同一人兩次無效；草稿建在舊版本上（別人已核可新版）會被拒絕。
        expected_version：你審過的版本號（pending() 的 version）；草稿已被改成別的版本就拒絕，請重看再核可。"""
        return gov.approve(id, accept_change, expected_version)

    def pending() -> dict:
        """待核可清單：每筆的動作、版本、誰提的、已核可的身分與需要幾人。"""
        return gov.pending()

    def history(id: str) -> dict:
        """版本紀錄：每次寫入的版本號、時間、身分、動作、完整內容。"""
        return gov.history(id)

    def revert(id: str, version: int) -> dict:
        """還原到某一版：還原本身也記一筆，並回到草稿，需要重新核可。"""
        return gov.revert(id, version)

    def evaluate() -> dict:
        """用目前語意跑驗收題：gold 檢查＋語意與標準答案的一致性分數，列出不一致的題目。"""
        return gov.evaluate()

    def list_documents(package: str | None = None) -> dict:
        """列出語意包裡登記的文件：段數、是否改版（雜湊不符）、被哪些物件引用。"""
        return gov.list_documents(package)

    def read_document(id: str, section: str | None = None) -> dict:
        """讀文件：不給 section 回段落目錄；給 section（§2.1、2.1 或標題）回該段全文與引用它的物件。"""
        return gov.read_document(id, section)

    def collect(doc_id: str) -> dict:
        """從文件找語意候選（定義句、排除條件、提到的既有語意、還沒被引用的段落）；只是線索，要寫成草稿請用 propose。"""
        return gov.collect(doc_id)

    return [profile, propose, update, deprecate, delete, impact, approve, pending, history, revert, evaluate,
            list_documents, read_document, collect]


def check_roles(tools: Tools) -> list[str]:
    """啟動檢查每個已核可 Source（R-04、R-06）；回傳不能啟動的原因。
    - 正式環境（SEMANTIC_ALLOW_DEV_URL 不是 1）沒設 Source 的 url_env 環境變數 → 不能啟動
    - 資料庫帳號權限太大（superuser、能讀寫伺服器檔案）→ 不能啟動
    - 連不上只是警告（資料庫可能晚點才起來，第一次查詢時會再檢查帳號）"""
    import sys

    from .sources import dev_mode
    from .sources import compute_url_for, engine
    from .store import visible_sources
    bad = []
    for full in visible_sources(tools.store, tools.package):
        if tools._obj(full).status != "approved":
            continue
        src = tools._obj(full)
        try:
            url = url_for(src, tools.store.root.parent)
        except RuntimeError as e:
            bad.append(f"{full}：{e}")
            continue
        urls = [("", url)]
        if src.compute_url_env:     # 受控計算的角色（D-065）：寫了就要設，也要通過帳號檢查
            if not os.environ.get(src.compute_url_env) and not dev_mode():
                bad.append(f"{full}：compute_url_env 指定的環境變數 {src.compute_url_env} 沒有設定")
                continue
            curl = compute_url_for(src, tools.store.root.parent)
            if curl != url:
                urls.append(("（compute 角色）", curl))
        for what, u in urls:
            try:
                engine(u)
            except UnsafeRole as e:
                bad.append(f"{full}{what}：{e}")
            except Exception as e:  # noqa: BLE001
                print(f"警告：Source {full}{what} 現在連不上（{safe_error(e)}）；第一次查詢時再檢查帳號權限", file=sys.stderr)
    return bad


def main() -> int:
    """stdio 入口；啟動檢查、HTTP 與稽核在 deploy.py（T-010b）。"""
    from .deploy import serve
    return serve()

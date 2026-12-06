"""context 的模糊比對（T-009）：問句換了說法時，仍找出「可能相關」的語意物件。

做法（不依賴任何詞典，換行業只換語意內容）：
- 把文字切成字元 n-gram：中日韓文字取 2-gram（單一字的段落取 1 字），英文取整詞（純數字不算）。
- 每個 gram 依「在多少物件出現」給權重（IDF），常見字（多少、哪個…）自然權重低。
- 一個物件的分數取三層中最高的一層：
    完整命中（名稱或同義詞整個出現在問句）        3
    名稱／同義詞部分重疊（依該詞被覆蓋的比例）  1 + 覆蓋率（< 2）
    定義重疊（依問句被定義覆蓋的比例）          覆蓋率（< 1）
  所以完整命中 ＞ 同義詞部分命中 ＞ 定義命中；同分時指標／業務用語排在欄位前面。

T-014 補強：
- 通用片段（在 ≥ 30% 物件的名稱／同義詞裡出現的 2-gram，或固定的通用虛詞表）不單獨計分：
  一個詞至少要有一個非通用片段命中，才算部分命中；定義命中也至少要有 DEF_MIN_GRAMS 個非通用片段。
- 同一物件多個詞的部分命中，依各詞覆蓋的不同片段加總後再比門檻（借書＋次數 → 借書量＋借閱次數）。
- 比對結果只是提示：context 另附「指標與業務用語目錄」（catalog_lines），讓作答的模型依定義自己挑。

另外提供：問句是否提到期間（期間詞）、未命中問句的回饋紀錄（<語意根目錄>/.feedback/unmatched.jsonl，
超過 SEMANTIC_FEEDBACK_MAX_LINES 行輪替成 .1；問句原文可能含個資）。
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .meta import Semantic, norm_term

FEEDBACK_DIR = ".feedback"            # 在語意根目錄下；Store 載入時略過「.」開頭的資料夾
UNMATCHED_FILE = "unmatched.jsonl"
TOP_K = 6                             # 「可能相關」最多幾個
TERM_MIN = 0.5                        # 名稱／同義詞部分命中：該詞至少被問句覆蓋這個比例（依權重）
GAPPED_COV = 0.9                      # 詞的字依序出現、中間夾了幾個字（收…款）視同覆蓋 0.9
MAX_GAP = 3                           # 夾在中間的字最多幾個
MAX_GAPPED_LEN = 2000                 # 只在問句前這麼多字裡找（防超長問句變慢）
DEF_MIN = 0.3                         # 定義命中：問句至少被定義覆蓋這個比例（依權重）
DEF_MIN_GRAMS = 2                     # 定義命中至少要重疊幾個 gram
KIND_RANK = {"metric": 0, "concept": 0, "field": 2}   # 同分時的順序；其他種類為 1
SKIP_KINDS = {"source"}
TEXT_ATTRS = ("definition", "statement", "meaning", "grain", "use_when", "description")
COMMON_SHARE = 0.3                    # 在這個比例以上的物件詞彙裡出現的 2-gram 視為通用片段
COMMON_MIN_OBJECTS = 3                # 物件太少時不用比例判斷（避免小語意包把每個片段都當通用）
# 通用虛詞與問句用語（不分行業）：單獨命中不算證據
GENERIC_GRAMS = frozenset("""
我們 你們 他們 大家 多少 了多 有多 是多 少錢 的是 是什 什麼 哪些 哪個 哪一 幾個 幾家 幾次 一個 這個 那個 每個 各個
目前 現在 總共 一共 是否 有沒 沒有 可以 如何 怎麼 為什 麼樣 的人 的話 一下 請問 告訴 給我 我想 想知 知道 還有 已經
所有 全部 是誰 了嗎 有哪 列出 一些 多久 的數 個月 上個 這個 最近
""".split())
CATALOG_MAX = 150                     # 目錄超過這麼多個指標／業務用語時只列名稱（SEMANTIC_CATALOG_MAX）
CATALOG_ALIASES = 3                   # 目錄每行最多列幾個同義詞
CATALOG_DEF_CHARS = 40                # 目錄每行定義取前幾個字
FEEDBACK_MAX_LINES = 5000             # 未命中紀錄超過這麼多行就輪替成 .1（SEMANTIC_FEEDBACK_MAX_LINES）
TAIL_BLOCK = 64 * 1024                # gaps 讀檔尾的區塊大小

_CJK = re.compile(r"[぀-ヿ㐀-鿿豈-﫿가-힯]+")
_WORD = re.compile(r"[a-z0-9_]+")

# 期間詞：數字＋時間單位、季／半年／相對期間、英文期間縮寫與日期。只看時間的通用說法。
_PERIOD = re.compile(
    r"(?<!\d)\d++\s*+(年|月|日|號|季|週|周|天)"           # 數字串只從開頭試、不回溯：長數字串上是線性時間（T-034）
    r"|第[一二三四1-4]\s*季|[上下前後]半年|半年|全年|整年|今年|去年|明年|前年|年度|季度|月份|年初|年底|月初|月底|年中"
    r"|[本這上下前]個?(月|季|週|周|年)|最近|近\s*[一二三四五六七八九十兩幾半\d]+"
    r"|過去(?=\s*的?\s*[一二三四五六七八九十兩幾半\d]|\s*的?\s*個?(年|季|月|週|周|天|日|期間))"
    r"|以來|迄今|至今|截至|截止|期間"
    r"|每(月|季|年|週|周|天|日)|今天|昨天|明天|上旬|中旬|下旬"
    r"|(?<![a-z0-9])(q[1-4]|h[12]|ytd|mtd|qtd|yoy|mom)(?![a-z0-9])"
    r"|(?<!\d)(19|20)\d\d[-/.]?(0[1-9]|1[0-2])"
    r"|(?<![a-z])(jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec|january|february|march|april|june|july|august"
    r"|september|october|november|december)(?![a-z])"
    r"|(?<![a-z])may(?=\s*\d)|\d\s*may(?![a-z])"
    r"|(?<![a-z])(year|quarter|month|week|daily|monthly|weekly|period)s?(?![a-z])")


def is_ascii_word(t: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9_\-]+", t))


def spans(term: str, text: str) -> list[tuple[int, int]]:
    """term 在 text 中出現的位置；英數字詞要整詞相符，中文詞用子字串（中文不斷詞，子字串就是斷詞）。"""
    if is_ascii_word(term):
        pat = re.compile(rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])")
    else:
        pat = re.compile(re.escape(term))
    return [m.span() for m in pat.finditer(text)]


def grams(text: str) -> list[tuple[str, int, int]]:
    """字元 n-gram 與它在（正規化後）文字中的位置：[(gram, 起, 迄)]。"""
    t = norm_term(text)
    out: list[tuple[str, int, int]] = []
    for m in _CJK.finditer(t):
        s, run = m.start(), m.group()
        if len(run) == 1:
            out.append((run, s, s + 1))
        out += [(run[i:i + 2], s + i, s + i + 2) for i in range(len(run) - 1)]
    for m in _WORD.finditer(t):
        if not m.group().isdigit():
            out.append((m.group(), m.start(), m.end()))
    return out


def gram_set(text: str) -> set[str]:
    return {g for g, _, _ in grams(text)}


def mentions_period(question: str) -> bool:
    return bool(_PERIOD.search(norm_term(question)))


@dataclass
class Entry:
    full: str
    kind: str
    terms: list[str]                    # 正規化後的名稱、同義詞（代碼表另含代碼值名稱）
    term_grams: list[set[str]]
    text_grams: set[str]


@dataclass
class Hit:
    id: str
    kind: str
    score: float
    via: str                            # exact／term／definition
    fragments: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return {"id": self.id, "kind": self.kind, "score": round(self.score, 3), "via": self.via,
                "fragments": self.fragments}


def object_text(obj: Semantic) -> str:
    """定義類文字：定義、陳述、意思、一列代表、使用時機、說明。"""
    return " ".join(v for a in TEXT_ATTRS if isinstance(v := getattr(obj, a, ""), str) and v.strip())


class Index:
    """一組物件的 n-gram 索引；IDF 以這組物件計算。"""

    def __init__(self, objects: dict[str, Semantic]):
        self.entries: list[Entry] = []
        for full, obj in objects.items():
            if obj.kind in SKIP_KINDS:
                continue
            raw = [t for t in obj.terms if t.strip()]
            for v in getattr(obj, "values", None) or []:        # 代碼表：代碼值名稱也算這個物件的詞
                raw += [x for x in [getattr(v, "label", ""), *getattr(v, "aliases", [])] if x and x.strip()]
            terms = list(dict.fromkeys(norm_term(t) for t in raw))
            self.entries.append(Entry(full, obj.kind, terms, [gram_set(t) for t in terms], gram_set(object_text(obj))))
        df: dict[str, int] = {}
        for e in self.entries:
            for g in set().union(e.text_grams, *e.term_grams):
                df[g] = df.get(g, 0) + 1
        n = max(len(self.entries), 1)
        self._idf = {g: math.log(1 + n / c) for g, c in df.items()}
        self._unseen = math.log(1 + n)
        # 通用片段：固定虛詞表＋在 ≥ COMMON_SHARE 物件的名稱／同義詞裡出現的片段
        tdf: dict[str, int] = {}
        for e in self.entries:
            for g in set().union(*e.term_grams):
                tdf[g] = tdf.get(g, 0) + 1
        self.common = set(GENERIC_GRAMS)
        if len(self.entries) >= COMMON_MIN_OBJECTS:
            self.common |= {g for g, c in tdf.items() if c / n >= COMMON_SHARE}

    def idf(self, g: str) -> float:
        return self._idf.get(g, self._unseen)

    def _w(self, gs) -> float:
        return sum(self.idf(g) for g in gs)

    def rank(self, question: str, exact: dict[str, list[str]] | None = None, allow=None) -> list[Hit]:
        """依分數排序的命中（只回傳過門檻的）。exact：呼叫端已判定的完整命中 {物件: [詞]}（context 用 match_terms 的結果，
        被更長的詞蓋住的不算）；沒給時自己用名稱／同義詞子字串判定。allow：只看哪些物件（給全名回傳真假）。"""
        q = norm_term(question)
        qg = grams(question)
        qset = {g for g, _, _ in qg}
        qw = self._w(qset)
        hits: list[Hit] = []
        for e in self.entries:
            if allow is not None and not allow(e.full):
                continue
            if exact is not None:
                full_terms = list(exact.get(e.full, []))
            else:
                full_terms = [t for t in e.terms if len(t) >= 2 and spans(t, q)]
            if full_terms:
                hits.append(Hit(e.full, e.kind, 3.0, "exact", full_terms[:3]))
                continue
            cov, used = self._term_cover(e, qset)
            if cov >= TERM_MIN:
                hits.append(Hit(e.full, e.kind, 1 + 0.99 * min(cov, 1.0), "term", _fragments(q, qg, used)))
                continue
            gapped = [(t, m) for t in e.terms if (m := _gapped(t, q))]
            if gapped:
                hits.append(Hit(e.full, e.kind, 1 + 0.99 * GAPPED_COV, "term", [m for _, m in gapped[:3]]))
                continue
            common = e.text_grams & qset
            if len(common - self.common) >= DEF_MIN_GRAMS and qw > 0:
                cov = self._w(common) / qw
                if cov >= DEF_MIN:
                    hits.append(Hit(e.full, e.kind, 0.99 * cov, "definition", _fragments(q, qg, common)))
        hits.sort(key=lambda h: (-round(h.score, 6), KIND_RANK.get(h.kind, 1), h.id))
        return hits


    def _term_cover(self, e: Entry, qset: set[str]) -> tuple[float, set[str]]:
        """名稱／同義詞的部分命中：每個詞的覆蓋率（依權重）由高到低加總，同一片段只算一次（T9-V4）；
        只命中通用片段的詞不算（T9-V2）。回傳（加總覆蓋率, 用到的片段）。"""
        per = []
        for tg in e.term_grams:
            hit = tg & qset
            if hit and hit - self.common:
                per.append((self._w(hit) / self._w(tg), hit, tg))
        total, used = 0.0, set()
        for _, hit, tg in sorted(per, key=lambda x: -x[0]):
            new = hit - used
            if new and new - self.common:
                total += self._w(new) / self._w(tg)
                used |= new
        return total, used


def _gapped(term: str, q: str) -> str | None:
    """中文詞的字依序出現在問句、中間總共夾不超過 MAX_GAP 個字（「收款」↔「收了多少款」）：回傳那一段，否則 None。"""
    if len(term) < 2 or not _CJK.fullmatch(term):
        return None
    pat = re.compile("".join(re.escape(c) + (f".{{0,{MAX_GAP}}}?" if i < len(term) - 1 else "")
                             for i, c in enumerate(term)))
    for m in pat.finditer(q[:MAX_GAPPED_LEN]):
        if len(m.group()) - len(term) <= MAX_GAP and _CJK.fullmatch(m.group()):
            return m.group()
    return None


def _fragments(q: str, qg: list[tuple[str, int, int]], common: set[str]) -> list[str]:
    """命中的 gram 在問句裡連成的片段（由長到短，最多 5 段）。"""
    marks = [False] * len(q)
    for g, s, e in qg:
        if g in common:
            for i in range(s, e):
                marks[i] = True
    out, i = [], 0
    while i < len(q):
        if marks[i]:
            j = i
            while j < len(q) and marks[j]:
                j += 1
            out.append(q[i:j])
            i = j
        else:
            i += 1
    return sorted(dict.fromkeys(out), key=lambda s: (-len(s), q.find(s)))[:5]


# ------------------------------------------------------------ 指標與業務用語目錄（T-014）

def env_int(name: str, default: int, lo: int = 1) -> int:
    try:
        return max(lo, int(os.environ.get(name, default)))
    except ValueError:
        return default


def catalog_sequence(ids: list[str], first: list[str]) -> list[str]:
    """目錄順序：first（比對到的，依名次）在前，其餘照原順序；重複的只留一次。"""
    pool = set(ids)
    head = [i for i in dict.fromkeys(first) if i in pool]
    return head + [i for i in ids if i not in set(head)]


def catalog_lines(objs: list[tuple[str, Semantic]], max_items: int | None = None) -> tuple[list[str], bool]:
    """每個指標／業務用語一行：名稱（id）｜又稱 最多 3 個同義詞：定義前 40 字。
    超過 max_items（預設 SEMANTIC_CATALOG_MAX，150）個時只列名稱與 id。回傳（行, 是否只列名稱）。"""
    cap = max_items if max_items is not None else env_int("SEMANTIC_CATALOG_MAX", CATALOG_MAX)
    names_only = len(objs) > cap
    out = []
    for full, o in objs:
        if names_only:
            out.append(f"- {o.name}（{full}）")
            continue
        al = [a for a in (getattr(o, "aliases", None) or []) if a.strip()][:CATALOG_ALIASES]
        d = " ".join(str(getattr(o, "definition", "") or "").split())
        d = d[:CATALOG_DEF_CHARS] + ("…" if len(d) > CATALOG_DEF_CHARS else "")
        out.append(f"- {o.name}（{full}）" + (f"｜又稱 {'、'.join(al)}" if al else "") + (f"：{d}" if d else ""))
    return out, names_only


# ------------------------------------------------------------ 未命中回饋（H-004 學習迴圈）

def feedback_path(root: Path | str) -> Path:
    return Path(root) / FEEDBACK_DIR / UNMATCHED_FILE


_LOG_LOCK = threading.Lock()
_LINE_COUNT: dict[str, int] = {}      # 每個紀錄檔目前的行數（第一次寫入時數一次，之後累加）


def _count_lines(p: Path) -> int:
    try:
        with p.open("rb") as f:
            return sum(chunk.count(b"\n") for chunk in iter(lambda: f.read(1 << 20), b""))
    except OSError:
        return 0


def log_unmatched(root: Path | str, question: str, package: str, candidates: list[str]) -> bool:
    """把沒有完整命中的問句記下來，供之後補同義詞。任何錯誤都吞掉（不影響 context），回傳是否寫入成功。
    超過 SEMANTIC_FEEDBACK_MAX_LINES（預設 5000）行就把舊檔輪替成 unmatched.jsonl.1（只留一份舊檔）。
    問句原文照存，可能含個資：保存期限與存取權限見 docs/deploy.md。"""
    try:
        p = feedback_path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        rec = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "package": package,
               "question": question[:2000], "candidates": candidates}
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        cap = env_int("SEMANTIC_FEEDBACK_MAX_LINES", FEEDBACK_MAX_LINES)
        key = str(p.resolve())
        with _LOG_LOCK:
            n = _LINE_COUNT.get(key)
            if n is None or not p.exists():
                n = _count_lines(p)
            if n >= cap:
                os.replace(p, p.with_name(p.name + ".1"))
                n = 0
            with p.open("a", encoding="utf-8") as f:
                f.write(line)
            _LINE_COUNT[key] = n + 1
        return True
    except Exception:  # noqa: BLE001  紀錄失敗不可讓 context 失敗
        return False


def recent_unmatched(root: Path | str, n: int = 20) -> list[dict]:
    """最近 n 筆未命中問句（新的在前）；只讀檔尾（不足時往前多讀），檔案不存在或壞行都略過。"""
    try:
        p = feedback_path(root)
        with p.open("rb") as f:
            size = f.seek(0, os.SEEK_END)
            block = TAIL_BLOCK
            while True:
                start = max(0, size - block)
                f.seek(start)
                lines = f.read(size - start).split(b"\n")
                if start > 0:
                    lines = lines[1:]            # 第一行可能被切半
                out = []
                for ln in reversed(lines):
                    try:
                        rec = json.loads(ln.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        continue
                    if isinstance(rec, dict):
                        out.append(rec)
                    if len(out) >= n:
                        return out
                if start == 0:
                    return out
                block *= 4
    except Exception:  # noqa: BLE001
        return []

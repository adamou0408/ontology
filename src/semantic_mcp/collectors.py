"""收集器：從各種來源找出語意的「候選」，交給 AI 判斷後寫成 draft（architecture 3.10）。

每個來源用 @collector("<來源類型>") 註冊一次；來源類型必須是 Provenance.source 認得的值，
這樣收集器的產出可以直接寫成出處。收集器只用規則找線索，不呼叫任何 LLM、不寫入語意。
"""
from __future__ import annotations

import re
import typing
from typing import Any, Callable

from .documents import find_section, sha256
from .meta import Provenance, iter_content_hashes, iter_sections, norm_term
from .store import Store, pick_package

COLLECTORS: dict[str, Callable[..., dict[str, Any]]] = {}
SOURCES = typing.get_args(Provenance.model_fields["source"].annotation)


def collector(source: str):
    """把一個函式註冊成某種來源的收集器：fn(store, target, **kw) -> dict。"""
    if source not in SOURCES:
        raise ValueError(f"不認得的來源類型：{source}（Provenance.source 可用：{'、'.join(SOURCES)}）")

    def deco(fn):
        if source in COLLECTORS:
            raise ValueError(f"收集器重複：{source}")
        COLLECTORS[source] = fn
        return fn

    return deco


def collect(store: Store, source: str, target: str, **kw) -> dict[str, Any]:
    if source not in COLLECTORS:
        raise KeyError(f"沒有 {source} 收集器；有的：{'、'.join(sorted(COLLECTORS)) or '（無）'}")
    return COLLECTORS[source](store, target, **kw)


# ---------------------------------------------------------------- 文件收集器

# 可能是定義或排除條件的句子（只是線索，AI 再判斷）
TRIGGERS: list[tuple[str, re.Pattern]] = [
    ("definition", re.compile(r"係指|是指|指的是|定義為|稱為|視為|列為|起算|[＝=]|(?<![手])指(?![標示定出導引])")),
    ("exclusion", re.compile(r"不含|不包含|排除|不列入|不計|不算|除外|不得")),
]
_SPLIT = re.compile(r"[。；;\n]")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.、)]|[（(][一二三四五六七八九十\d]+[）)])\s*")


def _sentences(text: str) -> list[str]:
    out = []
    for piece in _SPLIT.split(text):
        s = _BULLET.sub("", piece).strip()
        if s and not s.startswith("|"):
            out.append(s)
        elif s.startswith("|"):  # 表格列：去掉框線當一句
            cells = [c.strip() for c in s.strip("|").split("|") if c.strip() and not set(c.strip()) <= set("-: ")]
            if cells:
                out.append("｜".join(cells))
    return out


def _mentions(store: Store, text: str, pkg: str, exclude: str) -> list[str]:
    """文字裡提到的已知語意物件：比對名稱與同義詞（經 Store.find），長詞優先、被長詞包含的短詞不算。"""
    t = norm_term(text)
    vis = set(store.visible(pkg))
    hits = sorted({term for (p, _, term) in store.terms if p in vis and len(term) >= 2 and term in t},
                  key=len, reverse=True)
    kept: list[str] = []
    for term in hits:
        if not any(term in k for k in kept):
            kept.append(term)
    out: list[str] = []
    for term in kept:
        for o in store.find(term, pkg):
            if o != exclude and o not in out:
                out.append(o)
    return out


def _resolve_doc(store: Store, doc_id: str, pkg: str) -> str:
    full = store.resolve(doc_id, pkg)
    if not full or store.objects[full].kind != "document":
        vis = store.visible(pkg)          # 只列看得到的語意包裡的文件（V-02）
        docs = "、".join(k for k, v in store.objects.items()
                        if v.kind == "document" and store.package_of(k) in vis) or "（無）"
        raise KeyError(f"沒有這份文件：{doc_id}；有的：{docs}")
    return full


def cited_sections(store: Store, doc: str) -> dict[str, list[str]]:
    """段落編號 → 以它為依據的物件。"""
    secs = store.sections(doc)
    out: dict[str, list[str]] = {}
    for full, obj in store.objects.items():
        for _, sec, ref in iter_sections(obj):
            if store.resolve(ref, store.package_of(full)) != doc:
                continue
            s = find_section(secs, sec)
            if s and full not in out.setdefault(s.id, []):
                out[s.id].append(full)
    return out


@collector("document")
def collect_document(store: Store, doc_id: str, pkg: str | None = None) -> dict[str, Any]:
    """把文件切段，找出可能的定義句與排除條件、提到的已知語意物件，以及哪些段落還沒有語意引用。
    回傳的是候選，給 AI 判斷要不要寫成 draft；provenance 已經指回文件與段落。"""
    pkg = pick_package(store, pkg)   # 沒給：SEMANTIC_PACKAGE 或唯一的語意包
    doc = _resolve_doc(store, doc_id, pkg)
    dpkg = store.package_of(doc)
    obj = store.objects[doc]
    _, recorded, rel = next(iter_content_hashes(obj))
    path = store.asset_path(doc, rel)
    actual = sha256(path) if path and path.is_file() else ""
    secs = store.sections(doc)
    cited = cited_sections(store, doc)
    candidates = []
    for s in secs:
        for sentence in _sentences(s.text):
            kinds = [(k, m.group(0)) for k, rx in TRIGGERS for m in [rx.search(sentence)] if m]
            if not kinds:
                continue
            candidates.append({
                "section": s.id,
                "title": s.title,
                "sentence": sentence,
                "kind": kinds[0][0] if len(kinds) == 1 else "+".join(k for k, _ in kinds),
                "triggers": [t for _, t in kinds],
                "mentions": _mentions(store, sentence, dpkg, doc),
                "cited_by": cited.get(s.id, []),
                "provenance": {"source": "document", "location": f"{rel} {s.id}", "confidence": "medium",
                               "collector": "document"},
                "basis": {"document": doc, "section": s.id, "quote": sentence},
            })
    return {
        "collector": "document",
        "document": doc,
        "name": obj.name,
        "path": rel,
        "version": getattr(obj, "version", ""),
        "sha256": actual,
        "changed": bool(recorded) and recorded != actual,
        "sections": [{"id": s.id, "title": s.title, "cited_by": cited.get(s.id, []),
                      "mentions": _mentions(store, f"{s.title}\n{s.text}", dpkg, doc)} for s in secs],
        "candidates": candidates,
        "uncited": [{"section": c["section"], "sentence": c["sentence"]} for c in candidates if not c["cited_by"]],
        "note": "以上是規則找到的線索，不是結論。請判斷：和既有語意一致→在既有物件加 basis；新的→寫成 draft 並附 provenance 與 basis；"
                "矛盾→列為空格請專家決定，不自動挑一邊。",
    }

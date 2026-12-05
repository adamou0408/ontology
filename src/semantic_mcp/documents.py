"""文件切段：把文件切成有穩定編號的段落，讓語意可以寫「依據：某文件 §2.1」。

- .md：依標題切。編號依標題層級遞增（§1、§1.1、§2…）；唯一的開頭一級標題視為文件名稱，不編號；
  第一個標題之前的文字是 §0。
- .txt：依空行切成段落 p1、p2…
- .pdf：有安裝 pypdf 才支援，每頁一段（pg1、pg2…）；沒有就清楚報錯。

編號只由文件結構決定，同一份內容每次切出來都一樣。文件改版後編號可能移動，
這由 Document.sha256 的變更提醒處理（見 store.py）。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Section:
    id: str          # §2.1、p3、pg1
    title: str
    text: str
    level: int = 0   # md 的標題層級（相對）；txt/pdf 為 0
    line: int = 0    # 起始行號（從 1 起算）；pdf 為 0

    def as_dict(self) -> dict:
        return asdict(self)


class UnsupportedDocument(ValueError):
    pass


def sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def _md(text: str) -> list[Section]:
    lines = text.splitlines()
    heads: list[tuple[int, int, str]] = []   # (行索引, 層級, 標題)
    fence = ""                                   # 目前圍欄的符號（``` 或 ~~~）；只有同一種符號才能關閉
    for i, ln in enumerate(lines):
        s = ln.lstrip()
        mark = "```" if s.startswith("```") else "~~~" if s.startswith("~~~") else ""
        if mark and (not fence or fence == mark):
            fence = "" if fence else mark
            continue
        m = None if fence else _HEADING.match(ln)
        if m:
            heads.append((i, len(m.group(1)), m.group(2).strip()))
    # 唯一的一級標題、且在最前面：文件名稱
    if heads and heads[0][1] == 1 and sum(1 for h in heads if h[1] == 1) == 1:
        title_idx = heads[0][0]
        heads = heads[1:]
    else:
        title_idx = None
    out: list[Section] = []
    first = heads[0][0] if heads else len(lines)
    pre = [ln for j, ln in enumerate(lines[:first]) if j != title_idx]
    if "\n".join(pre).strip():
        out.append(Section("§0", "前言", "\n".join(pre).strip(), 0, 1))
    if not heads:
        return out
    counters: list[int] = []
    stack: list[int] = []                        # 目前開著的標題層級；跳級（## 後接 ####）只算深一層
    for n, (i, lvl, title) in enumerate(heads):
        while stack and stack[-1] >= lvl:
            stack.pop()
        stack.append(lvl)
        depth = len(stack)
        while len(counters) < depth:
            counters.append(0)
        del counters[depth:]
        counters[depth - 1] += 1
        num = ".".join(str(c) for c in counters)
        end = heads[n + 1][0] if n + 1 < len(heads) else len(lines)
        body = "\n".join(lines[i + 1:end]).strip()
        out.append(Section(f"§{num}", title, body, depth, i + 1))
    return out


def _txt(text: str) -> list[Section]:
    out: list[Section] = []
    buf: list[str] = []
    start = 0
    for i, ln in enumerate(text.splitlines() + [""]):
        if ln.strip():
            if not buf:
                start = i + 1
            buf.append(ln)
        elif buf:
            body = "\n".join(buf).strip()
            n = len(out) + 1
            out.append(Section(f"p{n}", body.splitlines()[0][:40], body, 0, start))
            buf = []
    return out


def _pdf(path: Path) -> list[Section]:
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
    except ImportError as e:
        raise UnsupportedDocument(f"{path.name}：讀 PDF 需要安裝 pypdf（pip install pypdf），或先轉成 .md／.txt") from e
    out = []
    for n, page in enumerate(PdfReader(str(path)).pages, 1):
        body = (page.extract_text() or "").strip()
        out.append(Section(f"pg{n}", body.splitlines()[0][:40] if body else "", body))
    return out


def sections(path: Path | str) -> list[Section]:
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".pdf":
        return _pdf(p)
    if suffix in (".md", ".markdown", ".txt"):
        try:
            text = p.read_text(encoding="utf-8-sig")   # 容許 BOM
        except UnicodeDecodeError as e:
            raise UnsupportedDocument(f"{p.name}：不是 UTF-8 編碼（例如 Big5），請另存成 UTF-8") from e
        return _md(text) if suffix != ".txt" else _txt(text)
    raise UnsupportedDocument(f"{p.name}：不支援的文件格式 {suffix or '（沒有副檔名）'}；支援 .md、.txt、.pdf（需 pypdf）")


def find_section(secs: list[Section], key: str) -> Section | None:
    """依編號（§2.1、2.1、p3）或完整標題找段落。編號優先；標題重複時視為找不到（要改用編號）。"""
    k = key.strip()
    for s in secs:
        if k in (s.id, s.id.lstrip("§")):
            return s
    hits = [s for s in secs if s.title == k]
    return hits[0] if len(hits) == 1 else None

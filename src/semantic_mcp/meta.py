"""元模型的機制：修飾符、型別化參照、欄位標記。

這裡只放「怎麼描述語意」的機制；有哪些語意物件寫在 entities.py。
其他所有東西（驗證、參照檢查、空格清單、MCP 工具的 schema）都從這兩個檔案推得，
不另外維護第二份定義（H-002 R1）。
"""
from __future__ import annotations

import typing
from dataclasses import dataclass
from typing import Annotated, Any, ClassVar, Iterator, Literal

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------- 欄位標記


@dataclass(frozen=True)
class RefTo:
    """欄位值是另一個語意物件的 id；target 是 entity 的 kind，'*' 代表任何物件。"""
    target: str


@dataclass(frozen=True)
class Gap:
    """草稿可以空著，但核可前必須填好；空著時會出現在空格清單（gaps）。"""
    label: str
    min: int = 1


@dataclass(frozen=True)
class Executable:
    """欄位是 SQL，檢查時要在 source 上真的執行一次。source_field 指出用哪個欄位找 Source。"""
    source_field: str = "source"


class _RefFactory:
    """Ref["field"] 會變成 Annotated[str, RefTo("field")]：關聯是型別，不是隨意字串（H-002 R2）。"""

    def __getitem__(self, target: str):
        return Annotated[str, RefTo(target)]


Ref = _RefFactory()


def gap(label: str, *, min: int = 1, default: Any = None):
    """宣告一個「核可前必填」的欄位。"""
    if default is None:
        return Field(default_factory=list, json_schema_extra={"gap": label, "gap_min": min})
    return Field(default=default, json_schema_extra={"gap": label, "gap_min": min})


def content_hash(path_field: str = "path"):
    """宣告一個內容雜湊欄位：check 時重算 path_field 指的檔案（語意包內）的 sha256，不符就提醒重新核對。
    核可前必填。"""
    return Field(default="", json_schema_extra={"content_hash": path_field, "gap": "內容雜湊（sha256）", "gap_min": 1})


def section_of(ref_field: str = "document"):
    """宣告一個段落編號欄位：值必須是 ref_field 指到的文件裡存在的段落（例如 §2、p3）。"""
    return Field(json_schema_extra={"section_of": ref_field})


def executable(source_field: str = "source", *, required_for_approval: bool = False, **kw):
    """宣告一個 SQL 欄位：檢查時要真的執行；required_for_approval=True 時，核可前必須有 SQL。"""
    extra = {"executable": source_field}
    if required_for_approval:
        extra.update({"gap": "SQL", "gap_min": 1})
    return Field(json_schema_extra=extra, **kw)


# ---------------------------------------------------------------- 共用的內嵌型別

Status = Literal["draft", "approved", "deprecated"]
Sensitivity = Literal["public", "internal", "confidential", "pii"]


class Provenance(BaseModel):
    """出處：這個定義從哪裡來（D-011）。"""
    model_config = ConfigDict(extra="forbid")
    source: Literal["human", "pg_catalog", "profiling", "etl", "dashboard", "query_log", "document",
                    "api_spec", "code", "conversation", "pilot"]
    location: str = ""
    confidence: Literal["low", "medium", "high"] = "medium"
    collector: str = ""
    by: str = ""
    at: str = ""


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str
    correct: str
    wrong: str = ""


class BasisRef(BaseModel):
    """依據：這個定義出自哪份文件的哪一段（例如「收款管理辦法 §2」）。文件改版時靠它找出要重新核對的物件。"""
    model_config = ConfigDict(extra="forbid")
    document: Ref["document"]
    section: str = section_of("document")
    quote: str = ""


# ---------------------------------------------------------------- 基底類別與註冊表

REGISTRY: dict[str, type["Semantic"]] = {}


class Semantic(BaseModel):
    """所有語意物件的共同欄位。id 由檔名決定、package 由資料夾決定，不寫在檔案裡也行。"""
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: ClassVar[str] = ""
    folder: ClassVar[str] = ""
    accepts_rules: ClassVar[bool] = False
    layer: ClassVar[str] = "business"   # 同義詞在同一層內不可撞名：business 業務用語／schema 結構／type 語意型別

    id: str
    name: str
    aliases: list[str] = []
    description: str = ""
    status: Status = "draft"
    replaced_by: Annotated[str | None, RefTo("*")] = None
    provenance: list[Provenance] = []
    basis: list[BasisRef] = []

    @property
    def terms(self) -> list[str]:
        return [self.name, *self.aliases]


def entity(kind: str, *, folder: str | None = None, accepts_rules: bool = False, layer: str = "business"):
    """把一個類別註冊成語意物件：決定 kind、存放資料夾、是否能被共通規則套用、名稱屬於哪一層。"""

    def deco(cls: type[Semantic]) -> type[Semantic]:
        if kind in REGISTRY:
            raise ValueError(f"kind 重複：{kind}")
        cls.kind = kind
        cls.folder = folder or f"{kind}s"
        cls.accepts_rules = accepts_rules
        cls.layer = layer
        REGISTRY[kind] = cls
        return cls

    return deco


def by_folder() -> dict[str, type[Semantic]]:
    return {c.folder: c for c in REGISTRY.values()}


# ---------------------------------------------------------------- 名稱正規化

_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"), None)


def norm_term(t: str) -> str:
    """同義詞比對用：全形半形統一（NFKC）、去零寬字元、空白合併、不分大小寫。"""
    import unicodedata
    t = unicodedata.normalize("NFKC", t).translate(_ZERO_WIDTH)
    return " ".join(t.split()).casefold()


# ---------------------------------------------------------------- 由宣告推得的走訪工具


def _markers(annotation: Any, metadata: list) -> Iterator[tuple[Any, bool]]:
    """回傳 (標記, 是否為多值)；會往下看 list[...]、Optional[...]、Annotated[...]。"""
    for m in metadata:
        yield m, False
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is Annotated:
        for m in args[1:]:
            yield m, False
        yield from _markers(args[0], [])
    elif origin in (list, tuple, set):
        for a in args:
            for m, _ in _markers(a, []):
                yield m, True
    elif args:  # Union / Optional
        for a in args:
            yield from _markers(a, [])


def iter_refs(obj: BaseModel, path: str = "") -> Iterator[tuple[str, RefTo, str]]:
    """列出物件（含內嵌物件）裡所有參照：(欄位路徑, 標記, 參照到的 id)。"""
    for name, info in type(obj).model_fields.items():
        value = getattr(obj, name)
        if value is None:
            continue
        here = f"{path}{name}"
        for marker, many in _markers(info.annotation, list(info.metadata)):
            if isinstance(marker, RefTo):
                values = value if isinstance(value, list) else [value]
                for v in values:
                    if isinstance(v, str):
                        yield here, marker, v
        items = value if isinstance(value, list) else [value]
        for i, item in enumerate(items):
            if isinstance(item, BaseModel):
                sub = f"{here}[{i}]." if isinstance(value, list) else f"{here}."
                yield from iter_refs(item, sub)


def _blank(v) -> bool:
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip() == ""
    if isinstance(v, BaseModel):
        return all(_blank(getattr(v, n)) for n in type(v).model_fields)
    return False


def iter_gaps(obj: BaseModel, path: str = "") -> Iterator[tuple[str, str]]:
    """列出還沒填的「核可前必填」欄位：(欄位路徑, 說明)。"""
    for name, info in type(obj).model_fields.items():
        extra = info.json_schema_extra or {}
        value = getattr(obj, name)
        here = f"{path}{name}"
        if isinstance(extra, dict) and "gap" in extra:
            if isinstance(value, list):
                empty = len([v for v in value if not _blank(v)]) < extra.get("gap_min", 1)
            else:
                empty = _blank(value)
            if empty:
                yield here, str(extra["gap"])
        items = value if isinstance(value, list) else [value]
        for i, item in enumerate(items):
            if isinstance(item, BaseModel):
                sub = f"{here}[{i}]." if isinstance(value, list) else f"{here}."
                yield from iter_gaps(item, sub)


def iter_executables(obj: BaseModel) -> Iterator[tuple[str, str, str]]:
    """列出要實際執行檢查的 SQL：(欄位名稱, SQL, source 欄位名稱)。"""
    for name, info in type(obj).model_fields.items():
        extra = info.json_schema_extra or {}
        if isinstance(extra, dict) and "executable" in extra:
            sql = getattr(obj, name)
            if sql:
                yield name, sql, str(extra["executable"])


def _walk(obj: BaseModel, path: str = "") -> Iterator[tuple[str, BaseModel, str, dict]]:
    """走訪物件與內嵌物件的每個欄位：(欄位路徑, 所屬物件, 欄位名, json_schema_extra)。"""
    for name, info in type(obj).model_fields.items():
        extra = info.json_schema_extra if isinstance(info.json_schema_extra, dict) else {}
        here = f"{path}{name}"
        yield here, obj, name, extra
        value = getattr(obj, name)
        items = value if isinstance(value, list) else [value]
        for i, item in enumerate(items):
            if isinstance(item, BaseModel):
                sub = f"{here}[{i}]." if isinstance(value, list) else f"{here}."
                yield from _walk(item, sub)


def iter_content_hashes(obj: BaseModel) -> Iterator[tuple[str, str, str]]:
    """列出要核對的內容雜湊：(欄位路徑, 記錄的雜湊, 檔案相對路徑)。"""
    for here, owner, name, extra in _walk(obj):
        if "content_hash" in extra:
            yield here, getattr(owner, name) or "", getattr(owner, str(extra["content_hash"])) or ""


def iter_sections(obj: BaseModel) -> Iterator[tuple[str, str, str]]:
    """列出段落參照：(欄位路徑, 段落編號, 文件參照)。"""
    for here, owner, name, extra in _walk(obj):
        if "section_of" in extra:
            yield here, getattr(owner, name) or "", getattr(owner, str(extra["section_of"])) or ""

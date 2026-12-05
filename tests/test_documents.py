"""T-005：文件當語意物件（basis 引用、改版提醒）與語意來源（切段、收集器）。"""
from pathlib import Path

import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.collectors import COLLECTORS, collect, collector
from semantic_mcp.documents import UnsupportedDocument, find_section, sections, sha256

ROOT = Path(__file__).resolve().parent.parent

SOP = """# 收款辦法

前言文字。

## 第 1 條 收款天數

收款天數指從結帳日期起算的天數。

## 第 2 條 用詞

### 準時收款

準時收款係指收款日在到期日之前。

### 催收

逾期超過 90 天的應收列為催收帳款。
"""


def write(root: Path, rel: str, data):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        p.write_text(data, encoding="utf-8")
    else:
        p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return p


def setup(root: Path, *, section="§1", document="sop", record_hash=True):
    doc = write(root, "core/docs/sop.md", SOP)
    write(root, "core/documents/sop.yaml", {"name": "收款辦法", "path": "docs/sop.md", "status": "approved",
                                            "sha256": sha256(doc) if record_hash else ""})
    write(root, "core/concepts/pay_days.yaml", {
        "name": "收款天數", "definition": "結帳日起算",
        "basis": [{"document": document, "section": section, "quote": "收款天數指從結帳日期起算的天數"}]})
    return doc


def errors(store):
    return "\n".join(str(p) for p in store.errors())


def warnings(store):
    return "\n".join(str(p) for p in store.warnings())


# ------------------------------------------------------------ 切段


def test_markdown_sections_are_numbered_by_heading(tmp_path):
    secs = sections(write(tmp_path, "a.md", SOP))
    assert [s.id for s in secs] == ["§0", "§1", "§2", "§2.1", "§2.2"]
    assert secs[0].text == "前言文字。"                       # 唯一的一級標題是文件名稱，不算一段
    assert secs[3].title == "準時收款" and "係指" in secs[3].text
    assert find_section(secs, "2.2").title == "催收"
    assert find_section(secs, "第 1 條 收款天數").id == "§1"


def test_sections_are_stable(tmp_path):
    p = write(tmp_path, "a.md", SOP)
    assert sections(p) == sections(p)


def test_txt_sections_by_blank_line(tmp_path):
    p = write(tmp_path, "a.txt", "第一段\n第一段第二行\n\n\n第二段\n")
    secs = sections(p)
    assert [s.id for s in secs] == ["p1", "p2"]
    assert secs[0].text == "第一段\n第一段第二行" and secs[1].line == 5


def test_unsupported_format_is_clear(tmp_path):
    with pytest.raises(UnsupportedDocument, match="不支援"):
        sections(write(tmp_path, "a.docx", "x"))
    try:
        import pypdf  # noqa: F401
    except ImportError:
        with pytest.raises(UnsupportedDocument, match="pypdf"):
            sections(write(tmp_path, "a.pdf", "x"))


# ------------------------------------------------------------ basis 與改版


def test_basis_ok_and_impact_follows(tmp_path):
    setup(tmp_path)
    s = Store(tmp_path)
    assert s.errors() == [], errors(s)
    assert ("core.pay_days", "basis[0].document") in s.impact("core.sop")
    assert not s.can_delete("core.sop")[0]


def test_basis_to_missing_document_fails(tmp_path):
    setup(tmp_path, document="nope")
    assert "basis[0].document 指到不存在的「nope」" in errors(Store(tmp_path))


def test_basis_to_non_document_fails(tmp_path):
    setup(tmp_path)
    write(tmp_path, "core/concepts/other.yaml", {"name": "別的", "basis": [{"document": "pay_days", "section": "§1"}]})
    assert "basis[0].document 應該指到 document" in errors(Store(tmp_path))


def test_basis_to_missing_section_fails(tmp_path):
    setup(tmp_path, section="§9")
    msg = errors(Store(tmp_path))
    assert "basis[0].section「§9」不在 core.sop 裡" in msg and "§2.1" in msg


def test_document_must_live_in_docs_folder(tmp_path):
    setup(tmp_path)
    write(tmp_path, "core/documents/bad.yaml", {"name": "外面的", "path": "../../etc/passwd"})
    write(tmp_path, "core/documents/gone.yaml", {"name": "不見了", "path": "docs/gone.md"})
    msg = errors(Store(tmp_path))
    assert "必須在語意包的 docs/ 資料夾裡" in msg and "找不到檔案 docs/gone.md" in msg


def test_approved_document_needs_hash(tmp_path):
    setup(tmp_path, record_hash=False)
    assert "已核可但「內容雜湊（sha256）」" in errors(Store(tmp_path))


def test_changed_document_warns_with_citing_objects(tmp_path):
    doc = setup(tmp_path)
    assert "文件已變更" not in warnings(Store(tmp_path))
    doc.write_text(SOP.replace("90 天", "120 天"), encoding="utf-8")
    s = Store(tmp_path)
    assert s.errors() == [], errors(s)          # 改版只提醒，不擋
    w = warnings(s)
    assert "文件已變更" in w and "core.pay_days" in w and sha256(doc) in w


# ------------------------------------------------------------ 收集器


def test_collector_finds_uncited_rule(tmp_path):
    setup(tmp_path)
    r = collect(Store(tmp_path), "document", "sop")
    assert r["document"] == "core.sop" and not r["changed"]
    cited = {c["section"]: c["cited_by"] for c in r["candidates"]}
    assert cited["§1"] == ["core.pay_days"]
    new = [c for c in r["uncited"] if "催收" in c["sentence"]]
    assert new and new[0]["section"] == "§2.2"
    c = next(c for c in r["candidates"] if c["section"] == "§1")
    assert "core.pay_days" in c["mentions"]                 # 用名稱、同義詞比對到已知物件
    assert c["provenance"]["location"] == "docs/sop.md §1"


def test_collector_on_real_sop_finds_planted_rule():
    s = Store(ROOT / "semantics")
    r = collect(s, "document", "collection_sop")
    planted = [c for c in r["uncited"] if "90 天" in c["sentence"] and "催收" in c["sentence"]]
    assert planted, r["uncited"]
    assert not s.find("催收")                                # core 確實還沒有這條
    by_sec = {x["id"]: x["cited_by"] for x in r["sections"]}
    assert "core.on_time_receipts" in by_sec["§2.2"] and "core.exclude_affiliates" in by_sec["§4"]


def test_collector_registry():
    assert "document" in COLLECTORS
    with pytest.raises(ValueError):
        collector("not_a_source")
    with pytest.raises(KeyError):
        collect(Store(ROOT / "semantics"), "document", "no_such_doc")

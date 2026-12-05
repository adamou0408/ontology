"""T-005 獨立驗收：對文件語意來源的對抗性測試（驗收者寫，不改實作）。

標成 xfail(strict=True) 的是驗收時找到、尚未修正的問題。
"""
import os
from pathlib import Path

import pytest

from semantic_mcp import Store
from semantic_mcp.collectors import collect
from semantic_mcp.documents import find_section, sections, sha256
from test_documents import SOP, errors, setup, warnings, write

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------ 路徑不得跑出 docs/


@pytest.mark.parametrize("path", ["/etc/passwd", "../../etc/passwd", "sop.md", "../other/docs/x.md",
                                  "docs/../../core/documents/sop.yaml"])
def test_paths_outside_docs_rejected(tmp_path, path):
    setup(tmp_path)
    write(tmp_path, "other/docs/x.md", "## a\nb\n")
    write(tmp_path, "core/documents/bad.yaml", {"name": "外面", "path": path})
    assert f"檔案路徑「{path}」必須在語意包的 docs/ 資料夾裡" in errors(Store(tmp_path))


def test_symlink_escaping_docs_rejected(tmp_path):
    setup(tmp_path)
    os.symlink("/etc/passwd", tmp_path / "core/docs/link.md")
    write(tmp_path, "core/documents/ln.yaml", {"name": "連結", "path": "docs/link.md"})
    assert "必須在語意包的 docs/ 資料夾裡" in errors(Store(tmp_path))


def test_directory_as_path_is_error(tmp_path):
    setup(tmp_path)
    write(tmp_path, "core/documents/d.yaml", {"name": "資料夾", "path": "docs"})
    assert "找不到檔案 docs" in errors(Store(tmp_path))


# ------------------------------------------------------------ 改版提醒列出間接引用者


def test_hash_warning_lists_indirect_citers(tmp_path):
    doc = setup(tmp_path)
    write(tmp_path, "core/concepts/uses_pay_days.yaml", {"name": "間接用的", "uses": ["pay_days"]})
    s = Store(tmp_path)
    assert s.errors() == [], errors(s)
    doc.write_text(SOP + "\n補一句。\n", encoding="utf-8")
    w = warnings(Store(tmp_path))
    assert "文件已變更" in w and "core.pay_days" in w and "core.uses_pay_days" in w


def test_real_sop_hash_matches():
    s = Store(ROOT / "semantics")
    assert s.errors() == [], errors(s)
    assert "文件已變更" not in warnings(s)
    assert s.objects["core.collection_sop"].sha256 == sha256(ROOT / "semantics/core/docs/collection_sop.md")


# ------------------------------------------------------------ 切段邊界


def test_empty_and_title_only_and_no_headings(tmp_path):
    assert sections(write(tmp_path, "e.md", "")) == []
    assert sections(write(tmp_path, "t.md", "# 只有標題\n")) == []
    secs = sections(write(tmp_path, "n.md", "沒有標題\n\n第二行"))
    assert [s.id for s in secs] == ["§0"] and "第二行" in secs[0].text
    assert sections(write(tmp_path, "e.txt", "\n\n  \n")) == []


def test_crlf_same_ids(tmp_path):
    p = tmp_path / "c.md"
    p.write_bytes(SOP.replace("\n", "\r\n").encode())
    assert [(s.id, s.title, s.text) for s in sections(p)] == \
        [(s.id, s.title, s.text) for s in sections(write(tmp_path, "l.md", SOP))]


def test_large_file_is_fast(tmp_path):
    import time
    p = write(tmp_path, "L.md", "".join(f"## h{i}\n" + "x" * 200 + "\n" for i in range(20000)))
    t = time.time()
    assert len(sections(p)) == 20000
    assert time.time() - t < 5


def test_bom_title_not_in_preamble(tmp_path):
    p = tmp_path / "b.md"
    p.write_bytes(("﻿" + SOP).encode("utf-8"))
    secs = sections(p)
    assert secs[0].text == "前言文字。"


def test_duplicate_heading_title_lookup_is_ambiguous(tmp_path):
    secs = sections(write(tmp_path, "d.md", "## 定義\na\n## 定義\nb\n"))
    assert find_section(secs, "定義") is None


def test_id_lookup_beats_title(tmp_path):
    secs = sections(write(tmp_path, "q.md", "## 2\nfirst\n## x\nsecond\n"))
    assert find_section(secs, "2").id == "§2"


def test_skipped_heading_levels_have_no_zero(tmp_path):
    ids = [s.id for s in sections(write(tmp_path, "s.md", "## a\n#### b\n## c\n"))]
    assert not any(".0" in i for i in ids), ids


def test_mixed_fences(tmp_path):
    secs = sections(write(tmp_path, "f.md", "## a\n~~~\n```\n## fake\n~~~\n## b\n"))
    assert [s.title for s in secs] == ["a", "b"]


# ------------------------------------------------------------ 壞檔案不能讓載入當掉


def test_non_utf8_cited_document_is_reported_not_crash(tmp_path):
    setup(tmp_path)
    (tmp_path / "core/docs/sop.md").write_bytes("## 第 1 條\n收款".encode("big5"))
    s = Store(tmp_path)   # 目前在這裡丟例外
    assert "UTF-8" in errors(s) or "utf-8" in errors(s)


def test_unsupported_cited_document_is_reported(tmp_path):
    setup(tmp_path)
    write(tmp_path, "core/docs/x.docx", "x")
    write(tmp_path, "core/documents/dx.yaml", {"name": "格式錯", "path": "docs/x.docx"})
    write(tmp_path, "core/concepts/c2.yaml", {"name": "概念二", "basis": [{"document": "dx", "section": "§99"}]})
    assert "dx" in errors(Store(tmp_path))


# ------------------------------------------------------------ basis 對其他機制的影響


def test_basis_does_not_change_rules_for_on_real_core():
    s = Store(ROOT / "semantics")
    for m in ("core.on_time_receipts", "core.overdue_ar"):
        assert "core.collection_sop" in s.closure(m)
        assert all(s.objects[r].kind == "rule" for r in s.rules_for(m))
    users = {u for u, _ in s.impact("core.collection_sop")}
    assert users == {"core.on_time_receipts", "core.overdue_ar", "core.exclude_affiliates"}
    assert not s.can_delete("core.collection_sop")[0]


def test_basis_section_accepts_number_and_title(tmp_path):
    setup(tmp_path, section="1")
    assert Store(tmp_path).errors() == []
    setup(tmp_path, section="第 1 條 收款天數")
    assert Store(tmp_path).errors() == []


def test_collector_on_real_sop_reports_every_section_and_planted_rule_only_once():
    s = Store(ROOT / "semantics")
    r = collect(s, "document", "collection_sop")
    assert not r["changed"]
    ids = [x["id"] for x in r["sections"]]
    assert ids == ["§0", "§1", "§2", "§2.1", "§2.2", "§2.3", "§3", "§4", "§5", "§6"]
    planted = [c for c in r["candidates"] if "催收" in c["sentence"]]
    assert len(planted) == 1 and planted[0]["section"] == "§5" and planted[0]["cited_by"] == []
    assert planted[0]["basis"] == {"document": "core.collection_sop", "section": "§5", "quote": planted[0]["sentence"]}

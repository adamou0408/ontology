"""`python -m semantic_mcp check`：驗證語意內容與驗收題。

1. 依元模型驗證每個 YAML（欄位、型別、參照、同義詞撞名、核可前必填）
2. 每段可執行的 SQL 在它的 Source 上真的執行一次（只取 0 列）
3. 驗收題：gold 可執行、有結果，且和 naive 的結果不同（題目有鑑別力）
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from .meta import iter_executables
import logging

from .sources import RejectedSQL, compute_url_for, dialect_of, guard, may_execute, run, safe_error, url_for, zero_rows_sql

logging.getLogger("sqlglot").setLevel(logging.ERROR)
from .store import Problem, Store, norm_sql

COMPUTE_KINDS = ("metric", "concept")   # 核可／evaluate 跑這兩種 SQL 時用 compute 角色（D-069）


def check_sql(store: Store, only: set[str] | None = None) -> list[Problem]:
    """only：只檢查這些物件（全名）；None 代表全部。
    Source 還沒核可（而且不是開發環境）時只做語法檢查、不連線執行（T-015 I-11）。"""
    problems = []
    base = store.root.parent
    for full, obj in store.objects.items():
        if only is not None and full not in only:
            continue
        for fname, sql, src_field in iter_executables(obj):
            src_ref = getattr(obj, src_field, None)
            src_full = store.resolve(src_ref, store.package_of(full)) if src_ref else None
            if not src_full:
                problems.append(Problem(full, f"{fname} 有 SQL 但沒有指定 {src_field}"))
                continue
            src = store.objects[src_full]
            if not may_execute(src):   # 還沒核可的 Source：只檢查語法，不連線（T-015 I-11）
                try:
                    guard(sql, src.dialect or None)
                except RejectedSQL as e:
                    problems.append(Problem(full, f"{fname} 被拒絕：{e}"))
                continue
            try:
                # 指標／概念的 SQL 走 compute 連線（D-069，與 compute、驗收同一條路）；其他（函式等）用一般連線
                url = (compute_url_for if obj.kind in COMPUTE_KINDS else url_for)(src, base)
                params = {}
                for p in getattr(obj, "params", []):  # 用語意型別的例子當測試參數
                    t = store.resolve(p.type, store.package_of(full))
                    params[p.name] = list(store.objects[t].examples or [""]) if t else [""]
                guard(sql, store.objects[src_full].dialect or dialect_of(url))
                wrapped = zero_rows_sql(sql) if not params else sql   # 方言寫法在 sources.py
                run(url, wrapped, params, limit=0)
            except RejectedSQL as e:
                problems.append(Problem(full, f"{fname} 被拒絕：{e}"))
            except Exception as e:  # noqa: BLE001  任何錯誤都要回報給寫的人
                msg = safe_error(e)
                problems.append(Problem(full, f"{fname} 的 SQL 無法執行：{msg}"))
    return problems


def perf_findings(store: Store, only: set[str] | None = None, *, min_rows: int | None = None,
                  loop_min_rows: int | None = None) -> tuple[list[dict], list[str]]:
    """效能健檢（T-067）：每段可執行的 SQL 取執行計畫（不執行），回傳 (發現, 跳過的說明)。
    發現：{"object", "field", "source", "table", "rows", "scan", "suggest", "notes"}。連線、參數綁定與 check_sql 相同；
    只看已核可（或開發環境）的 Source。任何錯誤都只記成「跳過」，不影響檢查與核可結果。"""
    from .perf import analyze
    found: list[dict] = []
    skipped: list[str] = []
    base = store.root.parent
    cache: dict = {}
    for full, obj in store.objects.items():
        if only is not None and full not in only:
            continue
        for fname, sql, src_field in iter_executables(obj):
            src_ref = getattr(obj, src_field, None)
            src_full = store.resolve(src_ref, store.package_of(full)) if src_ref else None
            if not src_full or not may_execute(store.objects[src_full]):
                continue
            src = store.objects[src_full]
            try:
                url = (compute_url_for if obj.kind in COMPUTE_KINDS else url_for)(src, base)
                params = {}
                for p in getattr(obj, "params", []):
                    t = store.resolve(p.type, store.package_of(full))
                    params[p.name] = list(store.objects[t].examples or [""]) if t else [""]
                res = analyze(url, sql, params, dialect=src.dialect or dialect_of(url), cache=cache,
                              outputs=_filter_outputs(store, full, obj),
                              min_rows_=min_rows, loop_min_rows_=loop_min_rows)
            except RejectedSQL as e:
                skipped.append(f"{full}: {fname} 被 SQL 檢查拒絕，不取執行計畫（{e}）")
                continue
            except Exception as e:  # noqa: BLE001  健檢失敗不影響其他結果
                skipped.append(f"{full}: {fname} 取不到執行計畫（{safe_error(e)}）")
                continue
            if res is None:
                skipped.append(f"{full}: {fname} 的 Source {src_full} 方言不支援執行計畫健檢（只支援 PostgreSQL、SQLite）")
                continue
            found += [{"object": full, "field": fname, "source": src_full, **f} for f in res]
    return found, skipped


def _filter_outputs(store: Store, full: str, obj):
    """指標輸出欄裡 compute 會拿來篩選的（時間欄、鍵欄；與 compute.metric 的判斷相同）；不是指標回 None。"""
    if obj.kind != "metric":
        return None
    from .compute import TIME_COLUMN
    pkg = store.package_of(full)
    tf = store.resolve(obj.time_field, pkg) if obj.time_field else None
    times = {TIME_COLUMN.lower(), *([store.objects[tf].id.lower()] if tf else [])}
    typed = {o.column.lower() for o in obj.outputs if o.type}

    def ok(name: str) -> bool:
        n = name.lower()
        if n == (obj.value_column or "").lower():
            return False
        if n in times or n in typed:
            return True
        if obj.outputs:
            return False
        t = store.resolve(name, pkg)
        return bool(t) and store.objects[t].kind == "semantic_type"
    return ok


def perf_warnings(store: Store, only: set[str] | None = None) -> list[str]:
    """效能健檢的警告（一行一筆）：核可、evaluate、check 共用。只提示，不擋。"""
    from .perf import describe
    try:
        found, _ = perf_findings(store, only)
    except Exception as e:  # noqa: BLE001
        return [f"效能健檢沒跑完：{safe_error(e)}"]
    return [f"{f['object']}: {f['field']} 效能：{describe(f)}" for f in found]


def perf_report(store: Store, *, min_rows: int | None = None, loop_min_rows: int | None = None) -> str:
    """`python -m semantic_mcp perf-report`：全包的建議索引清單（Markdown，給 DBA 參考；不建任何物件）。"""
    from .perf import loop_min_rows as _loop, min_rows as _min
    found, skipped = perf_findings(store, min_rows=min_rows, loop_min_rows=loop_min_rows)
    big = _min() if min_rows is None else min_rows
    loop = _loop() if loop_min_rows is None else loop_min_rows
    pkgs = "、".join(sorted(store.packages))
    lines = [f"# 建議索引清單（{pkgs}）", "",
             f"依執行計畫（PostgreSQL 不加 ANALYZE、SQLite 查詢計畫，都不實際執行查詢）。"
             f"門檻：整張掃描 ≥ {big:,} 列；巢狀迴圈內層／關聯子查詢 ≥ {loop:,} 列。只列既有索引沒涵蓋的。", ""]
    by_index: dict[tuple, dict] = {}
    for f in found:
        for s in f["suggest"]:
            key = (f["source"], f["table"], tuple(s["columns"]))
            e = by_index.setdefault(key, {"rows": f["rows"], "objects": [], "reasons": []})
            if f["object"] not in e["objects"]:
                e["objects"].append(f["object"])
            if s["reason"] not in e["reasons"]:
                e["reasons"].append(s["reason"])
    for key in list(by_index):    # (a) 是 (a, b) 的前綴：建 (a, b) 就涵蓋，併進去
        src, table, cols = key
        wider = next((k for k in by_index if k[:2] == key[:2] and len(k[2]) > len(cols) and k[2][:len(cols)] == cols), None)
        if wider:
            e, w = by_index.pop(key), by_index[wider]
            w["objects"] += [o for o in e["objects"] if o not in w["objects"]]
            w["reasons"] += [r for r in e["reasons"] if r not in w["reasons"]]
    if by_index:
        lines += ["| Source | 表 | 欄 | 估計列數 | 理由 | 用到的物件 |", "| --- | --- | --- | --- | --- | --- |"]
        for (src, table, cols), e in sorted(by_index.items()):
            lines.append(f"| {src} | {table} | {', '.join(cols)} | {e['rows']:,} | {'；'.join(e['reasons'])} | "
                         f"{'、'.join(e['objects'])} |")
        lines += ["", "```sql"]
        lines += [f"CREATE INDEX ON {table} ({', '.join(cols)});" for (_, table, cols) in sorted(by_index)]
        lines += ["```"]
    else:
        lines.append("沒有需要建議的索引。")
    notes = sorted({f"{f['table']}：{n}" for f in found for n in f["notes"]})
    if notes:
        lines += ["", "## 附註（一般索引用不上的條件）", "", *[f"- {n}" for n in notes]]
    if skipped:
        lines += ["", "## 跳過", "", *[f"- {s}" for s in skipped]]
    return "\n".join(lines) + "\n"


def undeclared_stock_metrics(store: Store) -> list[Problem]:
    """已核可的存量指標（additivity: snapshot）沒有宣告 snapshot_mode（也沒有 snapshot_field）：check 報錯（D-112）。"""
    from .store import SNAPSHOT_MODE_MISSING, snapshot_mode_problems
    out = []
    for full, obj in store.objects.items():
        if obj.kind != "metric" or obj.status != "approved":
            continue
        for m in snapshot_mode_problems(obj, store.dialect_of(full)):
            if m.startswith(SNAPSHOT_MODE_MISSING):
                out.append(Problem(str(store.files[full].relative_to(store.root)), m))
    return out


def draft_rule_problems(store: Store, only: set[str] | None = None) -> list[Problem]:
    """草稿規則先檢查（T-017）：有 sql_any 的草稿規則，核可後會約束的物件（含草稿）SQL 裡有沒有它要求的條件。
    核可過的規則由 Store 驗證（錯誤）；草稿規則還沒生效，回報成提醒（warning），不擋。
    only：只回報規則或受約束物件在其中的（全名）；None 代表全部。"""
    drafts = [(r, o) for r, o in store.of_kind("rule").items() if o.status == "draft" and o.sql_any]
    out: list[Problem] = []
    if not drafts:
        return out
    for full, obj in store.objects.items():
        if not obj.accepts_rules or obj.status == "deprecated":
            continue
        execs = [(sql, store.dialect_of(full, sf)) for _, sql, sf in iter_executables(obj)]
        if not execs:
            continue
        reach = set(store.closure(full))
        for rfull, rule in drafts:
            if only is not None and full not in only and rfull not in only:
                continue
            targets = {store.resolve(a, store.package_of(rfull)) for a in rule.applies_to}
            if rfull not in reach and not targets & reach:
                continue
            if not store.rule_binds_sql(full, rfull):   # 只經 uses 間接連到、自己 SQL 沒碰約束的表（D-071）
                continue
            if not any(norm_sql(f, d) in norm_sql(sql, d) for sql, d in execs for f in rule.sql_any):
                out.append(Problem(full, f"草稿規則 {rfull} 核可後會約束它，但 SQL 裡沒有它要求的條件"
                                         f"（{' 或 '.join(rule.sql_any)}）", "warning"))
    return out


_YMD = r"'(?:\d{4}-\d{2}-\d{2}|\d{8})[^']*'"
_DATE_LITERAL = re.compile(
    r"(?i)\b(?:date|timestamp)\s*'\d{4}-\d{2}-\d{2}[^']*'"                  # DATE '2026-12-01'
    r"|'\d{4}-\d{2}-\d{2}[^']*'\s*::\s*(?:date|timestamp)"                  # '2026-12-01'::date
    rf"|\bcast\s*\(\s*{_YMD}\s+as\s+(?:date|timestamp)[^)]*\)"              # CAST('2026-12-01' AS DATE)（T12V-01）
    rf"|\b(?:to_date|to_timestamp|date|datetime|julianday)\s*\(\s*{_YMD}"   # to_date('20261201', …)、SQLite date('…')
    r"|'(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])'"            # ERP 的 'YYYYMMDD' 字串（只警告，可能誤報）
    r"|'(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?:[ T][^']*)?'"  # 純 ISO 字串 '2026-12-01'（T-021 V3-09）
    r"|'1[01]\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])'"                     # 民國年 'YYYMMDD'：'1151130'（民國 100～119 年）
    r"|'(?:0\d\d|1[01]\d)[/-](?:0[1-9]|1[0-2])[/-](?:0[1-9]|[12]\d|3[01])'"   # 民國年 'YYY/MM/DD'、'115-11-30'
    r"|\bmake_date\s*\(\s*(?:19|20)\d{2}\s*,")                                # make_date(2026, 12, 1)


def date_literal_warnings(store: Store) -> list[str]:
    """SQL 裡寫死的日期常數（T-012）：多半是把「今天」寫死了，過幾天答案就錯；基準日請改用 :as_of（伺服器綁定今天）。"""
    out = []
    for full, obj in store.objects.items():
        for fname, sql, _ in iter_executables(obj):
            hits = sorted({m.group(0) for m in _DATE_LITERAL.finditer(sql or "")})
            if hits:
                out.append(f"{full}: {fname} 寫死日期 {'、'.join(hits)}；若是基準日（今天），請改用 :as_of 參數")
    return out


def server_tool_names(tools, gov=None) -> set[str]:
    """這個 server 實際註冊的工具名稱（auth 檔 tools: 白名單比對用）。"""
    import anyio

    from .server import build_server
    return {t.name for t in anyio.run(build_server(tools, gov).list_tools)}


def auth_tool_warnings(table, known: set[str]) -> list[str]:
    """授權設定檔裡 tools: 寫了不存在的工具名稱（T-020）：多半是打錯字，那個人會被默默擋掉。"""
    out = []
    for u in getattr(table, "users", []):
        bad = sorted(set(u.tools or ()) - known)
        if bad:
            out.append(f"{u.name} 的 tools 有不存在的工具：{'、'.join(bad)}（可用：{'、'.join(sorted(known))}）")
    return out


def main(root: Path, eval_file: Path | None) -> int:
    t0 = time.time()
    store = Store(root)
    problems = store.errors()
    if not problems:
        problems += check_sql(store)
    # 已核可的存量指標沒宣告 snapshot_mode：check 時就是錯誤（D-112），不等驗收題執行時才失敗；
    # Store 載入仍只是 warning（D-100），草稿也只警告
    missing = undeclared_stock_metrics(store)
    problems += missing
    n_eval = 0
    if eval_file and eval_file.exists() and not problems:
        from .evaluation import check_questions
        ep, n_eval = check_questions(store, eval_file)
        problems += ep
    for p in problems:
        print("✗", p)
    from .compute import snapshot_cross_warnings   # 存量算法宣告與推斷不同（T-053）
    from .masking import shared_connection_warnings   # 多個 Source 連到同一個實體資料庫：遮罩已合併（T-051）
    shown = {str(m) for m in missing}   # 已當錯誤印出的不再印成 warning
    for w in [*[w for w in store.warnings() if str(w) not in shown], *draft_rule_problems(store),
              *date_literal_warnings(store), *snapshot_cross_warnings(store), *shared_connection_warnings(store),
              *perf_warnings(store)]:   # 執行計畫健檢（T-067）：只提示
        print("!", w)
    gaps = store.gaps()
    kinds: dict[str, int] = {}
    for o in store.objects.values():
        kinds[o.kind] = kinds.get(o.kind, 0) + 1
    summary = "、".join(f"{k} {v}" for k, v in sorted(kinds.items()))
    mark = "✓" if not problems else "✗"
    print(f"{mark} 語意包 {len(store.packages)} 個；{summary}；空格 {len(gaps)} 個；驗收題 {n_eval} 題（{time.time() - t0:.1f} 秒）")
    return 1 if problems else 0

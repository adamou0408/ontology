"""回答固定附出處（T-072）：compute／query／fanout 回應裡的 citation 與 citation_text，由 server 產生，不經模型。

citation_text 是一段固定格式的繁中短文字（4 行；衍生指標 5 行，第 2 行列出各項），用戶端照原樣貼在回答最後，使用者一眼核對：
  【出處】指標：名稱（全名）版本｜核可：誰、何時
  期間：實際起訖日期（存量寫「截至 …」）｜分組：…｜篩選：…
  規則：必須套用的規則；套用：applied 的每一條
  遮罩：遮了哪些欄、隱藏幾組｜來源：Source 名稱（全名）
不放連線字串、主機、SQL 參數值、資料列的值；篩選值只放使用者自己給的（機密維度本來就不能篩選）。
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

HISTORY = ".history"          # 與 governance.HISTORY 相同（避免循環匯入）
SQL_PREVIEW = 200
FREE_SQL_TEXT = "【出處】以下為自由查詢結果，未經核可指標口徑；SQL：{sql}"


def approval(store, full: str) -> dict:
    """最近一次生效的核可（.history 裡 action=approve、effective=true）：版本、核可人、核可時間。
    沒有紀錄（語意檔直接標 approved）時 recorded=False。"""
    pkg, _, oid = full.partition(".")
    p = Path(store.root) / HISTORY / pkg / f"{oid}.jsonl"
    last = None
    try:
        for ln in p.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if e.get("action") == "approve" and e.get("effective"):
                last = e
    except OSError:
        pass
    if last is None:
        return {"recorded": False, "version": None, "approved_by": [], "approved_at": None}
    by = last.get("approvals") or ([last["by"]] if last.get("by") else [])
    return {"recorded": True, "version": last.get("version"), "approved_by": [str(x) for x in by],
            "approved_at": last.get("at")}


def _day(d: date) -> str:
    return d.isoformat()


def period_text(start: date | None, end_incl: date | None, today: date, open_start: date, open_end_incl: date) -> str:
    if start is None:
        return ""
    lo = "最早" if start <= open_start else _day(start)
    if end_incl is None or end_incl >= open_end_incl:
        return f"{lo}～（資料截至 {_day(today)}）"
    s = f"{lo}～{_day(end_incl)}"
    if end_incl > today:
        s += f"（資料截至 {_day(today)}）"
    return s


def _metric_line(m: dict) -> str:
    v = f"v{m['version']}" if m.get("version") else ""
    if m.get("approved_by"):
        at = (m.get("approved_at") or "")[:10]
        who = f"核可：{'、'.join(m['approved_by'])}" + (f" {at}" if at else "")
    else:
        who = "核可：語意檔標記 approved（無核可流程紀錄）"
    return f"{m['name']}（{m['id']}）{v}｜{who}"


def compute_text(c: dict) -> str:
    """citation（dict）→ citation_text（4 行）。"""
    head = "【出處】指標：" + _metric_line(c["metric"])
    if c.get("ratio_to"):
        head += "；分母：" + _metric_line(c["ratio_to"])
    lines = [head]
    if c.get("derived"):      # 衍生指標（T-081-3B）：第 1 行加公式，第 2 行逐一列出項
        dv = c["derived"]
        head += f"；公式：{dv['formula']}"
        items = []
        for t in dv["terms"]:
            ps = t.get("periods") or []
            when = (ps[0]["text"] if len(ps) == 1 else
                    "、".join(f"{p['bucket']} 列 {p['text']}" for p in ps)) if ps else "（沒有可計算的桶位）"
            items.append(f"{t['name']}＝{_metric_line(t['metric'])}，{t['shift']}：{when}")
        lines = [head, "項：" + "；".join(items)]
    p = c["period"]
    line2 = f"期間：{p['text']}"
    if c.get("compare_period"):
        line2 += f"（比較期 {c['compare_period']['text']}）"
    line2 += "｜分組：" + ("、".join(c["group_by"]) if c["group_by"] else "不分組（整體）")
    line2 += "｜篩選：" + ("；".join(c["filters"]) if c["filters"] else "無")
    rules = "；".join(c["rules"]) if c["rules"] else "無"
    line3 = f"規則：{rules}" + ("｜套用：" + "；".join(c["applied"]) if c["applied"] else "")
    msk = c["masking"]
    parts = []
    if msk["masked_columns"]:
        parts.append(f"{'、'.join(msk['masked_columns'])} 是機密／個資，值以 *** 表示")
    if msk["small_groups_masked"]:
        parts.append(f"{msk['small_groups_masked']} 組明細太少（少於 {msk['min_group_rows']} 筆），值以 *** 表示")
    if msk["small_groups_omitted"]:
        parts.append(f"{msk['small_groups_omitted']} 組明細太少（少於 {msk['min_group_rows']} 筆），未列出")
    line4 = "遮罩：" + ("；".join(parts) if parts else "無") + "｜來源：" + "、".join(c["sources"])
    return "\n".join([*lines, line2, line3, line4])


def free_sql_text(sql: str, redact) -> str:
    """query 的固定提示：SQL 前 200 字（空白收成一格；個資樣式先遮掉）。"""
    s = re.sub(r"\s+", " ", str(sql or "")).strip()
    s = redact(s) if redact else s
    if len(s) > SQL_PREVIEW:
        s = s[:SQL_PREVIEW] + "…"
    return FREE_SQL_TEXT.format(sql=s)


def fanout_text(fn: str, target: str, fn_name: str, target_name: str, masked: list[str]) -> str:
    out = (f"【出處】以下為函式串接結果：{fn_name}（{fn}）→ {target_name}（{target}），"
           "逐列查核可函式的結果，不是核可指標的彙總值")
    if masked:
        out += f"\n遮罩：{'、'.join(masked)} 是機密／個資，值以 *** 表示"
    return out


def end_of(p_end_exclusive: date) -> date:
    return p_end_exclusive - timedelta(days=1)

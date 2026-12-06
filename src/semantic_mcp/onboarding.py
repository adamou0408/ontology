"""對話式上手引導（T-073）：guide(topic?) 依呼叫者的角色、看得到的語意包與可用工具，回傳「下一步」。

使用者不讀文件：AI 聊天室連上 MCP 後，使用者說「怎麼用」「教我」，AI 呼叫 guide，一次帶一步。
每一步回傳：現在能做什麼、建議先問的 3 個實際問題（從呼叫者看得到的語意包挑指標與維度產生，不寫死行業；
每題都先用 compute 在呼叫者的權限下實際算過、有值才列出）、做完會看到什麼、下一個主題。

界線：只回說明與範例問題（含 compute 參數），不回任何資料值；只用呼叫者有讀取權的語意包，
其他語意包的名稱、數量都不出現。進度（已帶過的主題）存在語意目錄外：
  <SEMANTIC_ONBOARDING_DIR，預設 語意目錄上一層/.onboarding>/<使用者>.json
只記主題名稱與日期，不記任何問句。docs/user-guide.md、docs/analyst-guide.md 是同內容的備份。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from .derived import FORMAT_EXAMPLE

ORDER = ("start", "ask", "read_answer", "explore", "gaps", "propose", "approve")
TITLES = {
    "start": "開始：你能做什麼、先問什麼",
    "ask": "怎麼問才準",
    "read_answer": "怎麼看答案的出處",
    "explore": "查明細與看資料長相（query／profile）",
    "gaps": "找出大家問不到的問題（gaps）",
    "propose": "把新問題寫成語意草稿",
    "approve": "審核與核可草稿",
}
ROLE_NAMES = {"business": "業務／一般使用者", "analyst": "資料分析師", "steward": "語意維護者"}
MAX_TRIES = 14          # 產生範例時最多試算幾次 compute（每個角色、每個 Store 版本只算一次，之後用快取）
SENSITIVE = {"confidential", "pii"}


@dataclass
class Caller:
    """呼叫者：名稱、角色與兩個權限判斷（工具白名單、語意包讀取權）。"""
    name: str | None
    role: str
    allowed: Callable[[str], bool]
    readable: Callable[[str], bool]
    can_approve: Callable[[str], bool] = lambda p: False
    can_propose: Callable[[str], bool] = lambda p: False
    demo: bool = False                     # stdio 用 SEMANTIC_GUIDE_ROLE 示範某角色（實際權限不變）


def infer_role(allowed: Callable[[str], bool]) -> str:
    if allowed("approve"):
        return "steward"
    if allowed("query"):
        return "analyst"
    return "business"


def caller_from(hook, gov, registered: set[str]) -> Caller:
    """依 server 的 hook（auth.ToolHook）取目前呼叫者。HTTP：授權設定檔那一筆；stdio：SEMANTIC_USER，
    權限＝這個 server 註冊的全部工具（stdio 不分權限）；SEMANTIC_GUIDE_ROLE 可指定示範用角色（只影響 guide 的說明）。"""
    from .auth import ROLES, User
    table = getattr(hook, "table", None) if hook is not None else None
    if table is not None:
        name = hook.identity()
        u = table.lookup(name)
        if u is None:
            return Caller(None, "business", lambda t: False, lambda p: False)
        allowed = lambda t: t in registered and u.allows(t)   # noqa: E731
        role = u.role if u.role in ROLES and u.tools is None else infer_role(allowed)
        return Caller(u.name, role, allowed, lambda p: u.can("read", p),
                      lambda p: u.can("approve", p), lambda p: u.can("propose", p))
    name = (hook.identity() if hook is not None else None) or (gov.user if gov is not None else None) \
        or os.environ.get("SEMANTIC_USER") or None
    demo_role = (os.environ.get("SEMANTIC_GUIDE_ROLE") or "").strip().lower()
    if demo_role in ROLES:
        u = User(name or "stdio", "0" * 64, role=demo_role)
        allowed = lambda t: t in registered and u.allows(t)   # noqa: E731
        return Caller(name, demo_role, allowed, lambda p: True, lambda p: allowed("approve"),
                      lambda p: allowed("propose"), demo=True)
    allowed = lambda t: t in registered   # noqa: E731
    return Caller(name, infer_role(allowed), allowed, lambda p: True,
                  lambda p: allowed("approve"), lambda p: allowed("propose"))


# ------------------------------------------------------------ 進度（只記主題）

def _progress_dir(store) -> Path:
    d = os.environ.get("SEMANTIC_ONBOARDING_DIR")
    return Path(d) if d else Path(store.root).resolve().parent / ".onboarding"


def _slug(name: str) -> str:
    s = re.sub(r"[^0-9A-Za-z_.-]", "_", name).strip(".") or "user"
    if s != name:   # 中文或特殊字元：加雜湊避免不同名稱撞成同一檔
        s = f"{s[:40]}-{hashlib.sha256(name.encode('utf-8')).hexdigest()[:10]}"
    return s[:80]


def load_progress(store, name: str | None) -> list[str]:
    if not name:
        return []
    try:
        data = json.loads((_progress_dir(store) / f"{_slug(name)}.json").read_text(encoding="utf-8"))
        return [t for t in data.get("done", []) if t in ORDER]
    except (OSError, ValueError, AttributeError):
        return []


def save_progress(store, name: str | None, done: list[str]) -> bool:
    if not name:
        return False
    d = _progress_dir(store)
    try:
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{_slug(name)}.json"
        tmp = p.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"user": name, "done": [t for t in ORDER if t in done],
                                   "updated": datetime.now().astimezone().isoformat(timespec="seconds")},
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
        return True
    except OSError:
        return False


# ------------------------------------------------------------ 可用主題

def available_topics(c: Caller, approvable: bool) -> list[str]:
    out = ["start", "ask", "read_answer"]
    if c.allowed("query") or c.allowed("profile"):
        out.append("explore")
    if c.allowed("query") and c.allowed("gaps"):
        out.append("gaps")
    if c.allowed("query") or c.allowed("propose"):
        out.append("propose")
    if c.allowed("approve") and approvable:
        out.append("approve")
    return out


# ------------------------------------------------------------ 範例問題（從看得到的語意包產生、實際算過）

def _period_candidates(today: date) -> list[tuple[str, str, str, str]]:
    """(period, 標籤, 前一期, 前一期標籤)：上個月、上一季、今年、去年。"""
    y, m = today.year, today.month
    py, pm = (y, m - 1) if m > 1 else (y - 1, 12)
    ppy, ppm = (py, pm - 1) if pm > 1 else (py - 1, 12)
    q = (m - 1) // 3          # 本季序號 0..3 → 上一季
    qy, qn = (y, q) if q > 0 else (y - 1, 4)
    pqy, pqn = (qy, qn - 1) if qn > 1 else (qy - 1, 4)
    return [(f"{py}{pm:02d}", f"{py} 年 {pm} 月", f"{ppy}{ppm:02d}", f"{ppy} 年 {ppm} 月"),
            (f"{qy}Q{qn}", f"{qy} 年第 {qn} 季", f"{pqy}Q{pqn}", f"{pqy} 年第 {pqn} 季"),
            (f"{y}", f"{y} 年（到今天）", f"{y - 1}", f"{y - 1} 年"),
            (f"{y - 1}", f"{y - 1} 年", f"{y - 2}", f"{y - 2} 年")]


def _value(res: dict, col: str = "value"):
    if not isinstance(res, dict) or res.get("error") or not res.get("rows"):
        return None
    cols = res.get("columns") or []
    if col not in cols:
        return None
    v = res["rows"][0][cols.index(col)]
    return v if isinstance(v, (int, float)) and v not in (0, 0.0) else None


def _metrics(tools, pkgs: list[str]) -> list[tuple[str, object, list[dict]]]:
    """看得到、核可、compute 能算、有月份粒度（流量型）的指標：[(全名, 物件, 維度清單)]，主包優先、依 id 排序。"""
    out = []
    order = {p: i for i, p in enumerate(pkgs)}
    for full, obj in tools.store.of_kind("metric").items():
        pkg = tools.store.package_of(full)
        if pkg not in order or obj.status != "approved":
            continue
        out.append((order[pkg], full, obj))
    res = []
    for _, full, obj in sorted(out, key=lambda x: (x[0], x[1])):
        d = tools.list_dimensions(full)
        if not isinstance(d, dict) or d.get("error"):
            continue
        dims = d.get("dimensions") or []
        if any(x.get("id") == "month" for x in dims):
            res.append((full, obj, dims))
    return res


def _good_dims(tools, dims: list[dict], pkgs: list[str]) -> list[dict]:
    """分組用的維度：有業務名稱的欄位、不是機密／個資、所在語意包看得到；有代碼表的優先。"""
    out = []
    for d in dims:
        f = d.get("field")
        if d.get("kind") != "field" or not d.get("name") or not f or f not in tools.store.objects:
            continue
        if tools.store.package_of(f) not in pkgs or getattr(tools.store.objects[f], "sensitivity", None) in SENSITIVE:
            continue
        out.append(d)
    return sorted(out, key=lambda d: 0 if d.get("codeset") else 1)


def examples(tools, pkgs: list[str]) -> list[dict]:
    """3 個範例問題（各附 compute 參數）。每題都在目前呼叫者的權限下用 compute 算過、有值（非 0、非空）才採用；
    呼叫者的細粒度限制（D-065）由 ToolHook 設定的情境生效，算不出的自然被跳過。只回問句與參數，不回值。"""
    ms = _metrics(tools, pkgs)
    if not ms:
        return []
    tries = 0
    today = date.fromisoformat(tools.today)

    def run(metric, period, **kw):
        nonlocal tries
        tries += 1
        return tools.compute(metric, period, kw.get("group_by"), None, None, None, None, kw.get("compare"))

    chosen = None                          # (指標, 期間組)
    for full, obj, dims in ms[:4]:
        for per in _period_candidates(today):
            if tries >= MAX_TRIES // 2:
                break
            if _value(run(full, per[0])) is not None:
                chosen = (full, obj, dims, per)
                break
        if chosen:
            break
    if not chosen:
        return []
    full, obj, dims, per = chosen
    out = [{"question": f"{per[1]}的{obj.name}是多少？", "package": tools.store.package_of(full),
            "compute": {"metric": full, "period": per[0]}}]
    used = {full}
    # 第二題：同一期間依某個維度分組（2～30 組、有值）
    order = [m for m in ms if m[0] != full][:3] + [m for m in ms if m[0] == full]
    for mfull, mobj, mdims in order:
        if len(out) > 1 or tries >= MAX_TRIES - 2:
            break
        for d in _good_dims(tools, mdims, pkgs)[:3]:
            if tries >= MAX_TRIES - 2:
                break
            r = run(mfull, per[0], group_by=[d["id"]])
            rows = r.get("rows") if isinstance(r, dict) and not r.get("error") else None
            if rows and 2 <= len(rows) <= 30 and any(isinstance(x[-1], (int, float)) and x[-1] for x in rows):
                out.append({"question": f"{per[1]}的{mobj.name}，依{d['name']}分別是多少？",
                            "package": tools.store.package_of(mfull),
                            "compute": {"metric": mfull, "period": per[0], "group_by": [d["id"]]}})
                used.add(mfull)
                break
    # 第三題：和前一期比較（優先用還沒出現的指標）
    for mfull, mobj, _ in [m for m in ms if m[0] not in used][:3] + [m for m in ms if m[0] == full]:
        if tries >= MAX_TRIES:
            break
        r = run(mfull, per[0], compare=per[2])
        if _value(r) is not None and _value(r, "compare_value") is not None:
            out.append({"question": f"{per[1]}的{mobj.name}跟 {per[3]}比，變多還是變少？",
                        "package": tools.store.package_of(mfull),
                        "compute": {"metric": mfull, "period": per[0], "compare": per[2]}})
            break
    return out


def _explore_examples(tools, pkgs: list[str]) -> list[dict]:
    """analyst：profile 一個有代碼表的欄位、query 一張表的明細（只用看得到、不是機密的表與欄位）。"""
    out = []
    for ffull, f in sorted(tools.store.of_kind("field").items()):
        if tools.store.package_of(ffull) not in pkgs or f.status != "approved" or not getattr(f, "codeset", None):
            continue
        if getattr(f, "sensitivity", None) in SENSITIVE or not f.table:
            continue
        t = tools.store.resolve(f.table, tools.store.package_of(ffull))
        if not t or t not in tools.store.objects or tools.store.package_of(t) not in pkgs:
            continue
        tobj = tools.store.objects[t]
        out.append({"question": f"看一下{tobj.name}的{f.name}有哪些值、各幾筆",
                    "tool": "profile", "args": {"table": t, "columns": [f.column]}})
        out.append({"question": f"用 query 列出{tobj.name}的前 20 筆明細，我想看{f.name}跟其他欄位怎麼對應",
                    "tool": "query"})
        break
    return out


# ------------------------------------------------------------ 每個主題的內容

def _can_do(c: Caller) -> list[str]:
    rows = []
    if c.allowed("compute"):
        rows.append("用核可的算法算指標：說「什麼數字、哪段時間、看哪一群」（compute）")
    if c.allowed("context") or c.allowed("search"):
        rows.append("查一個詞或指標是怎麼定義的、不包含什麼（context／search／get）")
    if c.allowed("query"):
        rows.append("指標以外的明細：AI 幫你寫唯讀 SQL（query），結果標「未經核可口徑」")
    if c.allowed("profile"):
        rows.append("看資料長怎樣：某欄有哪些值、各幾筆（profile）")
    if c.allowed("gaps") and c.allowed("query"):
        rows.append("看大家問了什麼但沒對到指標（gaps）")
    if c.allowed("propose"):
        rows.append("把新說法、新指標寫成草稿（propose），核可前不影響別人")
    if c.allowed("approve"):
        rows.append("審草稿、跑驗收題、核可（pending／impact／approve）")
    rows.append("你只能讀，不能改來源系統的資料")
    return rows


def _packages(tools, pkgs: list[str]) -> list[dict]:
    out = []
    for p in pkgs:
        pk = tools.store.packages.get(p)
        n = sum(1 for f, o in tools.store.of_kind("metric").items()
                if tools.store.package_of(f) == p and o.status == "approved")
        out.append({"package": p, "description": (pk.description if pk else "") or "", "approved_metrics": n})
    return out


def _metric_line(tools, metric: str) -> str:
    from . import citation
    a = citation.approval(tools.store, metric)
    m = {"id": metric, "name": tools.store.objects[metric].name, "version": a["version"],
         "approved_by": a["approved_by"], "approved_at": a["approved_at"]}
    return "【出處】指標：" + citation._metric_line(m)


def topic_body(topic: str, c: Caller, tools, pkgs: list[str], ex: list[dict], approvable: list[str]) -> dict:
    qs = [e["question"] for e in ex]
    if topic == "start":
        return {
            "step": "先挑下面一題原樣問我（或換成你要的期間、分組），我會用核可的算法算給你。",
            "can_do": _can_do(c),
            "packages": _packages(tools, pkgs),
            "try_asking": qs,
            "you_will_see": "一個數字或一張表，說明用的是哪個指標口徑，最後一段固定格式的【出處】。",
        }
    if topic == "ask":
        pairs = []
        for e in ex:
            cp = e["compute"]
            name = tools.store.objects[cp["metric"]].name
            if cp.get("group_by"):
                pairs.append({"vague": f"{name}的狀況？", "better": e["question"], "why": "要分組就說依什麼分"})
            elif cp.get("compare"):
                pairs.append({"vague": f"{name}有變好嗎？", "better": e["question"], "why": "要比較就直接說跟哪一期比"})
            else:
                pairs.append({"vague": f"最近{name}怎樣？", "better": e["question"], "why": "時間要具體"})
        return {
            "step": "問的時候說清楚三件事：什麼數字、哪段時間、看哪一群。試著把一個模糊的問法改成具體的再問一次。",
            "principles": ["時間要具體（某月、某季、某年），不要說「最近」",
                           "一次問一件事；要比較就說「跟哪一期比」",
                           "要明細說「列出…」，只要總數說「合計多少」",
                           "如果我選的口徑不是你要的，直接說「我要的是 X」"],
            "rewrite_examples": pairs,
            "try_asking": qs,
            "you_will_see": "我會先說明採用哪個指標口徑；一個詞有好幾種意思時，我會說我選了哪個，必要時先問你。",
        }
    if topic == "read_answer":
        body = {
            "step": "問一題（例如下面第一題），然後看答案最後的【出處】四行，逐行核對。",
            "how_to_read": [
                {"line": "【出處】指標", "check": "是不是你要的那個數字、版本、誰在什麼時候核可的"},
                {"line": "期間", "check": "實際起訖日期；存量（餘額、在保件數）寫「截至 某日」；比較時括號列比較期"},
                {"line": "規則", "check": "排除了什麼、怎麼算；「套用」是這次額外說明的處理方式"},
                {"line": "遮罩／來源", "check": "有沒有欄位因機密以 *** 表示、有沒有組因筆數太少被隱藏；資料來自哪個系統"},
            ],
            "free_query_note": "如果【出處】寫「以下為自由查詢結果，未經核可指標口徑」，那是 AI 自己寫 SQL 算的，"
                               "重要數字請資料部門確認。",
            "try_asking": qs[:1] + ["這個數字是怎麼算的？排除了什麼？"],
            "you_will_see": "【出處】是系統產生的，AI 必須逐字照貼（citation_text），不能改寫；"
                            "數字以工具回傳的值為準。",
        }
        if ex:
            body["first_line_preview"] = _metric_line(tools, ex[0]["compute"]["metric"])
        return body
    if topic == "explore":
        exs = _explore_examples(tools, pkgs)
        return {
            "step": "挑一張你熟的表，先看某一欄有哪些值（profile），再請我寫唯讀 SQL 列明細（query）。",
            "try_asking": [e["question"] for e in exs] or ["列出你能用的表（describe_source），挑一張看欄位"],
            "tips": ["給我一個你確定的正確數字，我算出來對不上就先告訴你差在哪",
                     "說清楚日期依哪一天歸期、要排除哪些測試或內部資料",
                     "query 和 compute 不一樣時以 compute（核可指標）為準；差異多半是少了一條口徑規則"],
            "you_will_see": "query 的結果會附「未經核可指標口徑」的【出處】；機密欄位顯示 ***。",
        }
    if topic == "gaps":
        return {
            "step": "請我列出最近大家問了什麼、但沒有對到任何指標的問句，並幫你分類。",
            "try_asking": ["最近大家問了什麼但沒對到指標？幫我分類", "有哪些草稿還缺內容、不能核可？"],
            "you_will_see": "問句清單（身分證、電話、Email 已遮）與草稿缺漏清單；挑一類值得補的，下一步寫成草稿。",
        }
    if topic == "propose":
        who = "你可以直接提案（propose），" if c.allowed("propose") else "你沒有提案權限：請我把草稿整理好，交給語意維護者提案；"
        return {
            "step": who + "先用 query 查出正確做法並和已知數字核對，再請我整理成語意草稿給你看。",
            "try_asking": ["業務常問的「X」目前沒有指標；請把它寫成語意草稿：定義、SQL、同義詞，"
                           "附一題驗收題（問句、正確答案、常見的錯誤算法）。先給我看，不要提案。"],
            "you_will_see": "一份草稿（定義、SQL、同義詞、驗收題）；草稿不影響任何人，核可後才生效。",
            "derived_metric_format": "要寫比率或「本期對前期」的指標（例如總資產週轉率）用衍生指標，不寫 SQL："
                                     + FORMAT_EXAMPLE + "。完整說明見 docs/semantic-guide.md「衍生指標」。",
        }
    if topic == "approve":
        return {
            "step": "先看待核可清單，挑一筆看影響範圍，確認後核可；核可前會自動跑驗收題，退步就拒絕。",
            "try_asking": ["有哪些待核可的草稿？", "這筆草稿會影響哪些指標和驗收題？", "核可這筆（我審的是第 N 版）"],
            "you_will_see": "核可要幾個不同的人由語意包設定決定，同一人兩次無效；草稿被改過版本就要重看。",
            "packages_you_approve": approvable,
        }
    return {}


def guide(tools, c: Caller, topic: str | None = None) -> dict:
    vis = tools.store.visible(tools.package)
    pkgs = [p for p in vis if c.readable(p)]
    approvable = [p for p in pkgs if c.can_approve(p)]
    topics = available_topics(c, bool(approvable))
    done = load_progress(tools.store, c.name)
    if topic is not None:
        topic = str(topic).strip().lower()
    if not topic:
        topic = next((t for t in topics if t not in done), None)
        if topic is None:
            return {"topic": None, "role": c.role, "role_name": ROLE_NAMES.get(c.role, c.role),
                    "message": "這些主題你都帶過了。直接問資料問題就好；想複習可以說「再教我看出處」。",
                    "topics": [{"topic": t, "title": TITLES[t], "done": True} for t in topics],
                    "next_topic": None}
    if topic not in ORDER:
        return {"error": f"沒有這個主題：{topic}；可用：{'、'.join(topics)}"}
    if topic not in topics:
        nxt = next((t for t in topics if t not in done), topics[0])
        return {"topic": topic, "available": False, "role": c.role,
                "message": f"「{TITLES[topic]}」需要你目前沒有的權限；需要的話請找語意維護者申請。",
                "next_topic": nxt}
    key = (c.role, tuple(pkgs), bool(_restricted()), tools.today)
    cache = tools.__dict__.setdefault("_guide_examples", {})
    if key not in cache:
        cache[key] = examples(tools, pkgs)
    ex = cache[key]
    if topic not in done:
        done = done + [topic]
    saved = save_progress(tools.store, c.name, done)
    nxt = next((t for t in topics if t not in done), None)
    out = {"topic": topic, "title": TITLES[topic], "role": c.role, "role_name": ROLE_NAMES.get(c.role, c.role),
           **topic_body(topic, c, tools, pkgs, ex, approvable),
           "examples": ex if topic == "start" else None,
           "next_topic": nxt, "next_title": TITLES.get(nxt) if nxt else None,
           "progress": {"done": [t for t in topics if t in done], "remaining": [t for t in topics if t not in done],
                        "saved": saved},
           "how_to_guide": "一次只給使用者這一步；用 try_asking 的實際問題當例子；使用者照做後再呼叫 guide() 拿下一步。"}
    if c.demo:
        out["demo_role"] = True
    return {k: v for k, v in out.items() if v is not None or k in ("next_topic", "next_title")}


def _restricted() -> bool:
    from .auth import fine_grain_restricted
    return fine_grain_restricted()

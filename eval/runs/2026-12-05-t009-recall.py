"""T-009 verification: recall of Tools.context likely on 30 new phrasings + false positives on 10 off-topic."""
import shutil, sys, tempfile, json
from pathlib import Path
sys.path.insert(0, "/home/user/ontology/src")
from semantic_mcp import Store
from semantic_mcp.server import Tools

tmp = Path(tempfile.mkdtemp()) / "semantics"
shutil.copytree("/home/user/ontology/semantics", tmp)   # context writes .feedback -> use a copy
t = Tools(Store(tmp), "core", today="2026-12-01")

Q = [
 ("上個月東西賣出去多少錢", {"revenue", "gross_shipments"}),
 ("哪個客戶欠錢欠最多", {"ar_balance"}),
 ("哪些客戶好久沒下單了", {"active_customer", "inactive_customer"}),
 ("這個月客戶付了我們多少錢", {"receipts"}),
 ("有多少帳款已經超過付款期限", {"overdue_ar"}),
 ("客人退回來的東西值多少", {"returns_amount"}),
 ("還有多少貨沒送出去，金額多少", {"unshipped_amount"}),
 ("第三季接到多少訂單", {"order_intake"}),
 ("一張訂單平均多大筆", {"avg_order_amount"}),
 ("客戶通常拖幾天才付錢", {"collection_days"}),
 ("帳款收回來的比例是多少", {"ar_collection_rate"}),
 ("有按時付款的金額有多少", {"on_time_receipts"}),
 ("今年新增了幾個客人", {"new_customer"}),
 ("目前還有生意往來的客戶有幾家", {"trading_customer", "active_customer"}),
 ("已經不做生意的客戶名單", {"inactive_customer"}),
 ("最近三個月有買東西的客戶", {"active_customer"}),
 ("哪些訂單貨還沒出齊", {"unshipped_order"}),
 ("哪些訂單已經全部交貨完成", {"fully_shipped_order"}),
 ("帳掛了多久沒收", {"ar_aging"}),
 ("去年總共銷售了多少錢", {"revenue", "gross_shipments"}),
 ("扣掉客戶退回的之後，實際銷售是多少", {"revenue"}),
 ("出貨總價值是多少", {"gross_shipments"}),
 ("客戶目前尚未付清的金額", {"ar_balance"}),
 ("這週收了多少錢進來", {"receipts"}),
 ("每個業務員拿到多少訂單", {"order_intake"}),
 ("拖欠超過期限的客戶有哪些", {"overdue_ar"}),
 ("交易額最高的客戶是誰", {"revenue", "gross_shipments"}),
 ("尚未交貨的訂單金額", {"unshipped_amount"}),
 ("有多少客戶是第一次跟我們買", {"new_customer"}),
 ("平均每位客戶付款要花幾天", {"collection_days"}),
]
OFF = ["今天台北天氣如何", "幫我寫一首關於月亮的詩", "公司停車場有幾個車位", "員工的年假怎麼算",
       "怎麼重設我的電腦密碼", "Python 的 list comprehension 怎麼寫", "明天下午開會的會議室在哪",
       "最近有什麼好看的電影", "貓咪為什麼喜歡紙箱", "晚餐要吃什麼好"]

def short(ids): return [i.split(".", 1)[1] for i in ids]
t1 = t3 = exact_only = 0
rows = []
for q, want in Q:
    c = t.context(q)
    lk = short(c["likely"])
    direct_hit = any(m["id"].split("=")[0].split(".",1)[1] in want for m in c["matched"])
    a = bool(lk) and lk[0] in want
    b = bool(set(lk[:3]) & want)
    t1 += a; t3 += b; exact_only += direct_hit
    rows.append((q, "/".join(sorted(want)), ",".join(lk), "Y" if a else "-", "Y" if b else "-", "Y" if direct_hit else "-"))
print("| 問句 | 預期 | likely | top1 | top3 | 完整命中 |\n|---|---|---|---|---|---|")
for r in rows: print("| " + " | ".join(r) + " |")
print(f"\nTOP1 {t1}/30  TOP3 {t3}/30  exact-match-only {exact_only}/30")
print("\n| 離題問句 | likely | possible 數 | 最高分 |\n|---|---|---|---|")
tot = 0; hi = 0
for q in OFF:
    c = t.context(q)
    ranked = t._index().rank(q)
    mx = max((h.score for h in ranked), default=0)
    tot += len(c["possible"]); hi = max(hi, mx)
    print(f"| {q} | {','.join(short(c['likely']))} | {len(c['possible'])} | {mx:.2f} ({ranked[0].id if ranked else '-'}) |")
print(f"\nOFF-TOPIC total possible={tot}, max score={hi:.2f}, with any likely={sum(1 for q in OFF if t.context(q)['likely'])}/10")

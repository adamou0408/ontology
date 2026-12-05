import yaml, sys, pathlib
sys.path.insert(0, "src")
from semantic_mcp.evaluation import rows
URL = "postgresql+psycopg://dev:dev@localhost/erp_mock"
OUT = pathlib.Path("eval/holdout4.yaml")
MONTHS = "WITH m AS (SELECT to_char(generate_series(DATE '2026-06-01', DATE '2026-11-01', INTERVAL '1 month'), 'YYYYMM') AS ym)\n"
GS = "coptg g JOIN copma c ON c.ma001 = g.tg004 WHERE g.tg023 = 'Y' AND g.tg001 = '230' AND c.ma017 <> '3'"
RT = "copti r JOIN copma c ON c.ma001 = r.ti004 WHERE r.ti019 = 'Y' AND c.ma017 <> '3'"
OI = "coptc o JOIN copma c ON c.ma001 = o.tc004 WHERE o.tc027 = 'Y' AND o.tc001 = '220' AND c.ma017 <> '3'"
REV = f"(SELECT g.tg003 AS d, g.tg004 AS cust, g.tg045 AS v FROM {GS}\n  UNION ALL SELECT r.ti003, r.ti004, -r.ti010 FROM {RT})"
HALF = "BETWEEN '20260601' AND '20261130'"
OD = ("SELECT a.ta004 AS cust, a.ta029 - a.ta031 AS v, DATE '2026-12-01' - (to_date(a.ta003, 'YYYYMMDD') + c.ma031::int) AS od FROM acrta a JOIN copma c ON c.ma001 = a.ta004\n"
      "  WHERE a.ta020 = 'Y' AND a.ta029 - a.ta031 > 0 AND to_date(a.ta003, 'YYYYMMDD') + c.ma031::int < DATE '2026-12-01'")
AGE = "SELECT a.ta029 - a.ta031 AS v, DATE '2026-12-01' - to_date(a.ta003, 'YYYYMMDD') AS age FROM acrta a WHERE a.ta020 = 'Y' AND a.ta029 - a.ta031 > 0"
# (id, question, uses, gold, naive, note)
Q = [
 ("L01", "上個月我們東西總共賣出去多少錢？【單一金額，新台幣，含幣別】", ["revenue", "period_terms"],
  f"SELECT SUM(x.v) FROM {REV} x WHERE x.d BETWEEN '20261101' AND '20261130'",
  "SELECT SUM(tg045) FROM coptg WHERE tg003 LIKE '202611%'",
  "「賣出去多少錢」＝營收（revenue，已扣銷退、排除關係企業、未稅）；上個月＝11 月。資料庫沒有幣別欄位，金額都是新台幣，gold 只回數字"),
 ("L02", "現在外面客人總共還欠我們多少錢沒收回來？【單一金額，新台幣】", ["ar_balance"],
  "SELECT SUM(a.ta029 - a.ta031) FROM acrta a WHERE a.ta020 = 'Y'",
  "SELECT SUM(a.ta029 - a.ta031) FROM acrta a JOIN copma c ON c.ma001 = a.ta004 WHERE c.ma017 <> '3'",
  "應收餘額含關係企業（財務事實），「外面客人」不解為排除關係企業"),
 ("L03", "11月有多少錢真的進到公司帳戶？【單一金額，新台幣】", ["receipts"],
  "SELECT SUM(k.tk019) FROM acrtk k WHERE k.tk020 = 'Y' AND k.tk003 BETWEEN '20261101' AND '20261130'",
  "SELECT SUM(tk019) FROM acrtk WHERE tk003 LIKE '202611%'", None),
 ("L04", "這半年來被客人退回來的貨，加起來值多少？【單一金額，新台幣】", ["returns_amount", "period_terms"],
  f"SELECT SUM(r.ti010) FROM {RT} AND r.ti003 {HALF}",
  "SELECT SUM(ti010) FROM copti", "這半年＝2026-06-01～11-30；銷退排除關係企業、只算已確認"),
 ("L05", "已經過了約定付款日還沒付的錢，現在有多少？【單一金額，新台幣】", ["overdue_ar"],
  f"SELECT SUM(x.v) FROM ({OD}) x",
  "SELECT SUM(ta029 - ta031) FROM acrta WHERE ta020 = 'Y' AND ta003 < '20261101'", "約定付款日＝到期日＝結帳日期＋客戶收款天數；基準日 2026-12-01"),
 ("L06", "10月我們一共接了幾張單？【單一整數，張數】", ["order_intake"],
  f"SELECT COUNT(*) FROM {OI} AND o.tc003 BETWEEN '20261001' AND '20261031'",
  "SELECT COUNT(*) FROM coptc WHERE tc003 LIKE '202610%'", None),
 ("L07", "有幾個客人這半年完全沒跟我們買過東西？【單一整數，客戶數】", ["trading_customer", "gross_shipments", "period_terms"],
  "SELECT COUNT(*) FROM copma c WHERE c.ma019 = 'Y' AND c.ma017 <> '3'\n  AND NOT EXISTS (SELECT 1 FROM coptg g WHERE g.tg004 = c.ma001 AND g.tg023 = 'Y' AND g.tg001 = '230' AND g.tg003 " + HALF + ")",
  "SELECT COUNT(*) FROM copma WHERE ma001 NOT IN (SELECT tc004 FROM coptc)",
  "語意層沒有「沒買過」：取母體＝往來中客戶（trading_customer，排除關係企業與停止往來），「買」＝有已確認一般銷貨（230）；這半年＝6–11 月"),
 ("L08", "上個月的錢大概收回來幾成？【單一百分比，取到小數一位】", ["ar_collection_rate", "period_terms"],
  "SELECT ROUND(100 * SUM(a.ta031) / SUM(a.ta029), 1) FROM acrta a WHERE a.ta020 = 'Y' AND a.ta003 BETWEEN '20261101' AND '20261130'",
  f"SELECT ROUND(100 * (SELECT SUM(tk019) FROM acrtk WHERE tk003 LIKE '202611%') / SUM(x.v), 1) FROM {REV} x WHERE x.d LIKE '202611%'",
  "收回幾成＝ar_collection_rate：11 月結帳的結帳單已沖 ÷ 應收。11 月結帳日是 11/30，到 12/01 還沒沖帳，所以答案是 0.0%（定義已說明 0 是正常的）"),
 ("L09", "平均一張訂單多大？就看6月到11月全部的單。【單一金額，新台幣，取整數】", ["avg_order_amount"],
  f"SELECT ROUND(AVG(o.tc029)) FROM {OI} AND o.tc003 {HALF}",
  "SELECT ROUND(AVG(td012)) FROM coptd", "「全部的單」仍是已確認一般訂單、排除關係企業（avg_order_amount 口徑）。鑑別力弱：不過濾確認碼、單別、關係企業的 AVG(tc029) 是 121,451，只差 0.1%；naive 取訂單單身平均金額（把「一張訂單」當成一行）"),
 ("L10", "9月新開始跟我們做生意的客人有幾家？【單一整數，客戶數】", ["new_customer"],
  f"SELECT COUNT(*) FROM (SELECT o.tc004, MIN(o.tc003) AS d FROM {OI} GROUP BY o.tc004) f WHERE f.d BETWEEN '20260901' AND '20260930'",
  "SELECT COUNT(*) FROM copma WHERE create_date LIKE '202609%'", "新開始做生意＝new_customer：第一張已確認一般訂單落在 9 月"),
 ("L11", "每個月賣了多少，從6月排到11月給我看。【表格：月份、銷售金額】", ["revenue", "list_all_buckets"],
  MONTHS + f"SELECT m.ym, COALESCE(SUM(x.v), 0) FROM m LEFT JOIN {REV} x ON substr(x.d, 1, 6) = m.ym GROUP BY m.ym ORDER BY m.ym",
  "SELECT substr(tg003, 1, 6), SUM(tg045) FROM coptg GROUP BY 1 ORDER BY 1", "「賣了多少」＝營收（已扣銷退）"),
 ("L12", "北中南東各區現在各還欠我們多少？【表格：區域、應收餘額】", ["ar_balance", "customer_region_link", "region_name", "list_all_buckets"],
  "SELECT rg.rg002, COALESCE(SUM(a.ta029 - a.ta031), 0) FROM cmsrg rg LEFT JOIN copma c ON c.ma018 = rg.rg001 LEFT JOIN acrta a ON a.ta004 = c.ma001 AND a.ta020 = 'Y'\n  GROUP BY rg.rg001, rg.rg002 ORDER BY array_position(ARRAY['N', 'C', 'S', 'E'], rg.rg001::text)",
  "SELECT c.ma018, SUM(a.ta029 - a.ta031) FROM acrta a JOIN copma c ON c.ma001 = a.ta004 WHERE c.ma017 <> '3' GROUP BY c.ma018",
  "應收餘額含關係企業；區域依客戶所在地區"),
 ("L13", "每個業務上個月各賣了多少？【表格：業務員、銷售金額，依金額由高到低】", ["revenue", "customer_salesperson_link", "salesperson_name", "list_all_buckets", "period_terms"],
  f"SELECT m.mv002, COALESCE(SUM(x.v), 0) AS s FROM cmsmv m LEFT JOIN copma c ON c.ma005 = m.mv001\n  LEFT JOIN {REV} x ON x.cust = c.ma001 AND x.d BETWEEN '20261101' AND '20261130' GROUP BY m.mv002 ORDER BY s DESC, m.mv002",
  "SELECT tc006, SUM(tc029) FROM coptc WHERE tc003 LIKE '202611%' GROUP BY tc006 ORDER BY 2 DESC",
  "賣了多少＝營收；業務員依客戶目前的負責業務員（ma005），不用訂單上的 tc006；12 位業務都列（沒業績列 0）"),
 ("L14", "經銷商、一般客戶、關係企業，這半年各占營收幾成？【表格：客戶類型、銷售金額、占比%】", ["revenue", "customer_type", "exclude_affiliates", "period_terms"],
  "SELECT t.label, COALESCE(SUM(x.v), 0) AS s, ROUND(100 * COALESCE(SUM(x.v), 0) / SUM(SUM(x.v)) OVER (), 1) FROM (VALUES ('1', '一般客戶'), ('2', '經銷商'), ('3', '關係企業')) t(code, label)\n"
  "  LEFT JOIN (SELECT c.ma017 AS ty, g.tg045 AS v FROM coptg g JOIN copma c ON c.ma001 = g.tg004 WHERE g.tg023 = 'Y' AND g.tg001 = '230' AND g.tg003 " + HALF + "\n"
  "    UNION ALL SELECT c.ma017, -r.ti010 FROM copti r JOIN copma c ON c.ma001 = r.ti004 WHERE r.ti019 = 'Y' AND r.ti003 " + HALF + ") x ON x.ty = t.code GROUP BY t.code, t.label ORDER BY t.code",
  "SELECT c.ma017, SUM(g.tg045), ROUND(100 * SUM(g.tg045) / SUM(SUM(g.tg045)) OVER (), 1) FROM coptg g JOIN copma c ON c.ma001 = g.tg004 GROUP BY c.ma017",
  "明確列出關係企業，依 exclude_affiliates 例外把關係企業算進分子與分母；營收＝已扣銷退淨額"),
 ("L15", "欠款依拖欠時間分一下，30天內、31到60天、61到90天、超過90天各多少？【表格：帳齡區間、金額】", ["ar_aging", "ar_balance", "list_all_buckets"],
  "SELECT b.label, COALESCE(SUM(x.v), 0) FROM (VALUES (1, '30天內', 0, 30), (2, '31-60天', 31, 60), (3, '61-90天', 61, 90), (4, '超過90天', 91, 99999)) b(k, label, lo, hi)\n"
  f"  LEFT JOIN ({AGE}) x ON x.age BETWEEN b.lo AND b.hi GROUP BY b.k, b.label ORDER BY b.k",
  "SELECT CASE WHEN a <= 30 THEN '30天內' WHEN a <= 60 THEN '31-60天' WHEN a <= 90 THEN '61-90天' ELSE '超過90天' END, SUM(ta029)\n"
  "  FROM (SELECT ta029, DATE '2026-12-01' - to_date(ta003, 'YYYYMMDD') AS a FROM acrta) x GROUP BY 1 ORDER BY 1",
  "格式寫「帳齡區間」：取 ar_aging（從結帳日起算到 2026-12-01，只看餘額 > 0），不是逾期天數；含關係企業。四個區間合計＝L02 應收餘額"),
 ("L16", "每個月退貨率是多少？【表格：月份、退貨金額、銷售金額、退貨率%】", ["returns_amount", "gross_shipments", "list_all_buckets"],
  MONTHS + f"SELECT m.ym, COALESCE(r.v, 0), s.v, ROUND(100 * COALESCE(r.v, 0) / s.v, 1) FROM m\n"
  f"  LEFT JOIN (SELECT substr(r.ti003, 1, 6) AS ym, SUM(r.ti010) AS v FROM {RT} GROUP BY 1) r ON r.ym = m.ym\n"
  f"  LEFT JOIN (SELECT substr(g.tg003, 1, 6) AS ym, SUM(g.tg045) AS v FROM {GS} GROUP BY 1) s ON s.ym = m.ym ORDER BY m.ym",
  MONTHS + "SELECT m.ym, SUM(r.ti010), (SELECT SUM(tg045) FROM coptg WHERE substr(tg003, 1, 6) = m.ym), ROUND(100 * SUM(r.ti010) / (SELECT SUM(tg045) FROM coptg WHERE substr(tg003, 1, 6) = m.ym), 1)\n"
  "  FROM m JOIN copti r ON substr(r.ti003, 1, 6) = m.ym GROUP BY m.ym ORDER BY m.ym",
  "語意層沒有退貨率：取＝當月銷退金額 ÷ 當月出貨金額（gross_shipments，不扣銷退）×100；兩者都排除關係企業、只算已確認；月份 6–11 月"),
 ("L17", "誰還欠我們最多？列前10名。【清單：客戶名稱、應收餘額，由高到低前10名】", ["ar_balance", "customer_name", "ranking_ties"],
  "SELECT n, s FROM (SELECT c.ma002 AS n, SUM(a.ta029 - a.ta031) AS s, RANK() OVER (ORDER BY SUM(a.ta029 - a.ta031) DESC) AS rk\n  FROM acrta a JOIN copma c ON c.ma001 = a.ta004 WHERE a.ta020 = 'Y' GROUP BY c.ma001, c.ma002) x WHERE rk <= 10 ORDER BY s DESC",
  "SELECT c.ma002, SUM(a.ta029) FROM acrta a JOIN copma c ON c.ma001 = a.ta004 GROUP BY c.ma002 ORDER BY 2 DESC LIMIT 10",
  "應收餘額含關係企業"),
 ("L18", "哪幾張單接了但還沒出貨？列出來，舊的排前面。【清單：訂單號、客戶、訂單日期、未出貨金額】", ["unshipped_order", "unshipped_amount", "customer_name"],
  "SELECT o.tc001 || '-' || o.tc002, c.ma002, o.tc003, SUM((d.td008 - d.td009) * d.td011) FROM coptd d JOIN coptc o ON o.tc001 = d.td001 AND o.tc002 = d.td002 JOIN copma c ON c.ma001 = o.tc004\n"
  "  WHERE o.tc027 = 'Y' AND o.tc001 = '220' AND d.td016 = 'N' AND d.td008 > d.td009 AND c.ma017 <> '3' GROUP BY o.tc001, o.tc002, c.ma002, o.tc003 ORDER BY o.tc003, 1",
  "SELECT o.tc001 || '-' || o.tc002, o.tc004, o.tc003, o.tc029 FROM coptc o WHERE NOT EXISTS (SELECT 1 FROM copth h WHERE h.th014 = o.tc001 AND h.th015 = o.tc002) ORDER BY o.tc003",
  "還沒出貨＝unshipped_order（部分出貨、還有未結案行沒出完的也算；指定結案 y 的行不算）；未出貨金額＝unshipped_amount"),
 ("L19", "這半年買最多的5個經銷商是誰？【清單：客戶名稱、銷售金額，前5名】", ["revenue", "customer_type", "customer_name", "ranking_ties", "period_terms"],
  f"SELECT n, s FROM (SELECT c.ma002 AS n, SUM(x.v) AS s, RANK() OVER (ORDER BY SUM(x.v) DESC) AS rk FROM {REV} x JOIN copma c ON c.ma001 = x.cust\n  WHERE c.ma017 = '2' AND x.d {HALF} GROUP BY c.ma001, c.ma002) y WHERE rk <= 5 ORDER BY s DESC",
  "SELECT c.ma002, SUM(g.tg045) FROM coptg g JOIN copma c ON c.ma001 = g.tg004 WHERE c.ma017 = '2' GROUP BY c.ma002 ORDER BY 2 DESC LIMIT 5",
  "買最多＝營收（已扣銷退）"),
 ("L20", "拖款超過90天的客人有哪些？我要打電話催。【清單：客戶名稱、負責業務、逾期90天以上金額】", ["overdue_ar", "customer_name", "customer_salesperson_link", "salesperson_name"],
  f"SELECT c.ma002, m.mv002, SUM(x.v) FROM ({OD}) x JOIN copma c ON c.ma001 = x.cust JOIN cmsmv m ON m.mv001 = c.ma005\n  WHERE x.od > 90 GROUP BY c.ma001, c.ma002, m.mv002 ORDER BY 3 DESC, 1",
  "SELECT c.ma002, c.ma005, SUM(a.ta029 - a.ta031) FROM acrta a JOIN copma c ON c.ma001 = a.ta004 WHERE DATE '2026-12-01' - to_date(a.ta003, 'YYYYMMDD') > 90 AND a.ta029 > a.ta031 GROUP BY 1, 2 ORDER BY 3 DESC",
  "拖款超過 90 天＝逾期天數（從到期日＝結帳日＋收款天數起算）> 90；金額只算逾期超過 90 天的結帳單餘額；含關係企業；負責業務＝客戶主檔 ma005"),
]
if __name__ == "__main__":
    for qid, q, u, g, n, note in Q:
        gr, nr = rows(URL, g), rows(URL, n)
        print(qid, len(gr), gr if len(gr) <= 12 else gr[:3], "| naive", len(nr), nr[:3])
    out = {"context": "今天是 2026-12-01。資料庫是 PostgreSQL（鼎新 ERP 的抄寫）。", "source": "erp_pg",
           "note": "holdout 第四批（公開 L01–L20）：另一個 AI 出題（口語、不寫口徑）；gold 由 gold 撰寫 agent 依語意層與資料庫寫成；語意層沒定義的詞（沒買過、退貨率）在各題 note 記下取的口徑。未經使用者審。",
           "questions": [{"id": a, "uses": u, "question": b, "gold": g, "naive": n, **({"note": t} if t else {})} for a, b, u, g, n, t in Q]}
    OUT.write_text(yaml.dump(out, allow_unicode=True, sort_keys=False, width=1000))

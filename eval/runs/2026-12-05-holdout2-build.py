import yaml, sys, pathlib
sys.path.insert(0, "src")
from semantic_mcp.evaluation import rows
URL = "postgresql+psycopg://dev:dev@localhost/erp_mock"
D = "/tmp/claude-0/s/092506221805/scratchpad/holdout2"
REV = """WITH rev AS (
  SELECT g.tg003 AS d, g.tg004 AS cust, g.tg045 AS v FROM coptg g JOIN copma c ON c.ma001 = g.tg004
  WHERE g.tg023 = 'Y' AND g.tg001 = '230' AND c.ma017 <> '3'
  UNION ALL
  SELECT r.ti003, r.ti004, -r.ti010 FROM copti r JOIN copma c ON c.ma001 = r.ti004
  WHERE r.ti019 = 'Y' AND c.ma017 <> '3')
"""
GS = "coptg g JOIN copma c ON c.ma001 = g.tg004 WHERE g.tg023 = 'Y' AND g.tg001 = '230' AND c.ma017 <> '3'"
RET = "copti r JOIN copma c ON c.ma001 = r.ti004 WHERE r.ti019 = 'Y' AND c.ma017 <> '3'"
Q = [
 ("G01", "10月賣得最好的是哪個區域？【回答一個地區名稱】", ["revenue", "customer_region_link", "region_name"],
  REV + "SELECT g.rg002 FROM rev JOIN copma c ON c.ma001 = rev.cust JOIN cmsrg g ON g.rg001 = c.ma018 WHERE d LIKE '202610%' GROUP BY g.rg002 ORDER BY SUM(v) DESC LIMIT 1",
  "SELECT r.rg002 FROM coptc o JOIN copma c ON c.ma001 = o.tc004 JOIN cmsrg r ON r.rg001 = c.ma018 WHERE o.tc003 LIKE '202610%' GROUP BY r.rg002 ORDER BY SUM(o.tc029) DESC LIMIT 1"),
 ("G02", "第三季每個月各出貨多少金額？【每月一列：月份(YYYYMM)、金額】", ["gross_shipments"],
  f"SELECT substr(g.tg003, 1, 6), SUM(g.tg045) FROM {GS} AND g.tg003 >= '20260701' AND g.tg003 < '20261001' GROUP BY 1",
  "SELECT substr(tg003, 1, 6), SUM(tg045) FROM coptg WHERE tg003 >= '20260701' AND tg003 < '20261001' GROUP BY 1"),
 ("G03", "11月比10月業績成長了多少%？【回答一個數字，百分比，可為負】", ["revenue"],
  REV + "SELECT (SUM(CASE WHEN d LIKE '202611%' THEN v ELSE 0 END) / SUM(CASE WHEN d LIKE '202610%' THEN v ELSE 0 END) - 1) * 100 FROM rev",
  "SELECT (SUM(CASE WHEN tc003 LIKE '202611%' THEN tc029 ELSE 0 END) / SUM(CASE WHEN tc003 LIKE '202610%' THEN tc029 ELSE 0 END) - 1) * 100 FROM coptc"),
 ("G04", "北區的大客戶（累積出貨最多的前5家）是誰？【每家一列：客戶代號、金額】", ["gross_shipments", "customer_region_link"],
  f"SELECT g.tg004, SUM(g.tg045) FROM {GS} AND c.ma018 = 'N' GROUP BY g.tg004 ORDER BY 2 DESC LIMIT 5",
  "SELECT g.tg004, SUM(g.tg045) FROM coptg g JOIN copma c ON c.ma001 = g.tg004 WHERE c.ma018 = 'N' GROUP BY g.tg004 ORDER BY 2 DESC LIMIT 5"),
 ("G05", "目前還沒收的錢，哪個業務名下最多？【回答一個業務姓名】", ["ar_balance", "customer_salesperson_link", "salesperson_name"],
  "SELECT m.mv002 FROM acrta a JOIN copma c ON c.ma001 = a.ta004 JOIN cmsmv m ON m.mv001 = c.ma005 WHERE a.ta020 = 'Y' GROUP BY m.mv002 ORDER BY SUM(a.ta029 - a.ta031) DESC LIMIT 1",
  "SELECT m.mv002 FROM acrta a JOIN copma c ON c.ma001 = a.ta004 JOIN cmsmv m ON m.mv001 = c.ma005 GROUP BY m.mv002 ORDER BY SUM(a.ta029) DESC LIMIT 1"),
 ("G06", "整個期間收款總共收了多少？【回答一個數字】", ["receipts"],
  "SELECT SUM(k.tk019) FROM acrtk k WHERE k.tk020 = 'Y'",
  "SELECT SUM(ta031) FROM acrta"),
 ("G07", "經銷商和一般客戶，誰的出貨比較多？【每種客戶類型一列：類型、金額】", ["gross_shipments", "customer_type"],
  f"SELECT CASE c.ma017 WHEN '1' THEN '一般客戶' WHEN '2' THEN '經銷商' END, SUM(g.tg045) FROM {GS} GROUP BY c.ma017",
  "SELECT CASE c.ma017 WHEN '1' THEN '一般客戶' WHEN '2' THEN '經銷商' END, SUM(g.tg045) FROM coptg g JOIN copma c ON c.ma001 = g.tg004 WHERE c.ma017 IN ('1', '2') GROUP BY c.ma017"),
 ("G08", "最近三個月每個月收了多少款？【每月一列：月份(YYYYMM)、金額】", ["receipts"],
  "SELECT substr(k.tk003, 1, 6), SUM(k.tk019) FROM acrtk k WHERE k.tk020 = 'Y' AND k.tk003 >= '20260901' AND k.tk003 < '20261201' GROUP BY 1",
  "SELECT substr(ta003, 1, 6), SUM(ta031) FROM acrta WHERE ta003 >= '20260901' GROUP BY 1"),
 ("G09", "有哪些客戶有帳款還沒收完，而且已經超過一個月了？【列出客戶代號】", ["ar_balance"],
  "SELECT DISTINCT a.ta004 FROM acrta a WHERE a.ta020 = 'Y' AND a.ta029 - a.ta031 > 0 AND to_date(a.ta003, 'YYYYMMDD') < DATE '2026-12-01' - 30",
  "SELECT DISTINCT a.ta004 FROM acrta a WHERE a.ta029 > 0 AND a.ta003 < '20261101'"),
 ("G10", "8月訂單裡，哪個客戶下單最多？【回答一個客戶名稱】", ["order_intake", "customer_name"],
  "SELECT c.ma002 FROM coptc o JOIN copma c ON c.ma001 = o.tc004 WHERE o.tc027 = 'Y' AND o.tc001 = '220' AND c.ma017 <> '3' AND o.tc003 LIKE '202608%' GROUP BY c.ma002 ORDER BY SUM(o.tc029) DESC LIMIT 1",
  "SELECT c.ma002 FROM coptc o JOIN copma c ON c.ma001 = o.tc004 WHERE o.tc003 LIKE '202608%' GROUP BY c.ma002 ORDER BY SUM(o.tc029) DESC LIMIT 1"),
 ("G11", "哪一個月退貨金額最高？【YYYYMM】", ["returns_amount"],
  f"SELECT substr(r.ti003, 1, 6) FROM {RET} GROUP BY 1 ORDER BY SUM(r.ti010) DESC LIMIT 1",
  "SELECT substr(ti003, 1, 6) FROM copti GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1"),
 ("G12", "各業務負責的客戶，10月各賣了多少？【每位業務一列：業務姓名、金額】", ["revenue", "customer_salesperson_link", "salesperson_name"],
  REV + "SELECT m.mv002, SUM(v) FROM rev JOIN copma c ON c.ma001 = rev.cust JOIN cmsmv m ON m.mv001 = c.ma005 WHERE d LIKE '202610%' GROUP BY m.mv002",
  "SELECT m.mv002, SUM(o.tc029) FROM coptc o JOIN cmsmv m ON m.mv001 = o.tc006 WHERE o.tc003 LIKE '202610%' GROUP BY m.mv002"),
 ("G13", "南區客戶11月的帳款收了幾成？【0 到 1 的小數】", ["ar_balance", "customer_region_link"],
  "SELECT SUM(a.ta031) / SUM(a.ta029) FROM acrta a JOIN copma c ON c.ma001 = a.ta004 WHERE a.ta020 = 'Y' AND c.ma018 = 'S' AND a.ta003 LIKE '202611%'",
  "SELECT SUM(k.tk019) / (SELECT SUM(a.ta029) FROM acrta a JOIN copma c ON c.ma001 = a.ta004 WHERE c.ma018 = 'S') FROM acrtk k JOIN copma c ON c.ma001 = k.tk004 WHERE c.ma018 = 'S' AND k.tk003 LIKE '202611%'"),
 ("G14", "訂了但還沒出完貨的訂單，哪個區域最多？【回答一個地區名稱】", ["unshipped_order", "customer_region_link", "region_name"],
  """SELECT g.rg002 FROM (SELECT DISTINCT o.tc004, o.tc001, o.tc002 FROM coptd d JOIN coptc o ON o.tc001 = d.td001 AND o.tc002 = d.td002 JOIN copma c ON c.ma001 = o.tc004
  WHERE o.tc027 = 'Y' AND o.tc001 = '220' AND d.td016 = 'N' AND d.td008 > d.td009 AND c.ma017 <> '3') u
JOIN copma c ON c.ma001 = u.tc004 JOIN cmsrg g ON g.rg001 = c.ma018 GROUP BY g.rg002 ORDER BY COUNT(*) DESC LIMIT 1""",
  """SELECT g.rg002 FROM coptd d JOIN coptc o ON o.tc001 = d.td001 AND o.tc002 = d.td002 JOIN copma c ON c.ma001 = o.tc004 JOIN cmsrg g ON g.rg001 = c.ma018
WHERE d.td008 > d.td009 GROUP BY g.rg002 ORDER BY SUM((d.td008 - d.td009) * d.td011) DESC LIMIT 1"""),
 ("G15", "全部客戶裡，哪個客戶欠我們最多？【回答一個客戶代號】", ["ar_balance"],
  "SELECT a.ta004 FROM acrta a WHERE a.ta020 = 'Y' GROUP BY a.ta004 ORDER BY SUM(a.ta029 - a.ta031) DESC LIMIT 1",
  "SELECT ta004 FROM acrta GROUP BY ta004 ORDER BY SUM(ta029) DESC LIMIT 1"),
 ("G16", "6 月的出貨金額，和第三季平均每個月的出貨金額比，哪個高？【回答「6月」或「第三季」】", ["gross_shipments"],
  f"SELECT CASE WHEN SUM(CASE WHEN g.tg003 LIKE '202606%' THEN g.tg045 ELSE 0 END) > SUM(CASE WHEN g.tg003 >= '20260701' AND g.tg003 < '20261001' THEN g.tg045 ELSE 0 END) / 3 THEN '6月' ELSE '第三季' END FROM {GS}",
  "SELECT '6月'"),
 ("G17", "東區這半年每個月退了多少貨？【每月一列：月份(YYYYMM)、金額】", ["returns_amount", "customer_region_link"],
  f"SELECT substr(r.ti003, 1, 6), SUM(r.ti010) FROM {RET} AND c.ma018 = 'E' GROUP BY 1",
  "SELECT substr(r.ti003, 1, 6), SUM(r.ti010) FROM copti r JOIN copma c ON c.ma001 = r.ti004 WHERE c.ma018 = 'E' GROUP BY 1"),
 ("G18", "今年有哪些客戶有開過帳單、但一次都沒收過款？【列出客戶代號】", ["receipts", "ar_balance"],
  "SELECT DISTINCT a.ta004 FROM acrta a WHERE a.ta020 = 'Y' AND NOT EXISTS (SELECT 1 FROM acrtk k WHERE k.tk004 = a.ta004 AND k.tk020 = 'Y')",
  "SELECT DISTINCT a.ta004 FROM acrta a WHERE a.ta031 = 0"),
 ("G19", "中區的經銷商9月賣了多少？【回答一個數字】", ["revenue", "customer_region_link", "customer_type"],
  REV + "SELECT SUM(v) FROM rev JOIN copma c ON c.ma001 = rev.cust WHERE c.ma018 = 'C' AND c.ma017 = '2' AND d LIKE '202609%'",
  "SELECT SUM(o.tc029) FROM coptc o JOIN copma c ON c.ma001 = o.tc004 WHERE c.ma018 = 'C' AND c.ma017 = '2' AND o.tc003 LIKE '202609%'"),
 ("G20", "12月初還在慢付款（實際收款天數比約定的久）的客戶有幾家？【回答一個整數】", ["collection_days", "customer_pay_days"],
  """WITH x AS (SELECT a.ta004 AS cust, SUM((to_date(k.tk003, 'YYYYMMDD') - to_date(a.ta003, 'YYYYMMDD')) * l.tl007) / SUM(l.tl007) AS days
  FROM acrtl l JOIN acrtk k ON k.tk001 = l.tl001 AND k.tk002 = l.tl002 JOIN acrta a ON a.ta001 = l.tl005 AND a.ta002 = l.tl006
  WHERE k.tk020 = 'Y' AND a.ta020 = 'Y' GROUP BY a.ta004)
SELECT COUNT(*) FROM x JOIN copma c ON c.ma001 = x.cust WHERE x.days > c.ma031""",
  """SELECT COUNT(DISTINCT a.ta004) FROM acrta a JOIN copma c ON c.ma001 = a.ta004 WHERE a.ta029 - a.ta031 > 0 AND to_date(a.ta003, 'YYYYMMDD') + c.ma031::int < DATE '2026-12-01'"""),
]
for qid, q, u, g, n in Q:
    gr, nr = rows(URL, g), rows(URL, n)
    print(qid, len(gr), gr[:3], "| naive", len(nr), nr[:2])
out = {"context": "今天是 2026-12-01。資料庫是 PostgreSQL（鼎新 ERP 的抄寫）。", "source": "erp_pg",
       "note": "holdout 第二批：另一個 AI 以財務、業務助理、總經理的口吻出題（口語、不寫口徑）；lead 寫 gold；G16 改寫問法。未經使用者審。",
       "questions": [{"id": a, "uses": u, "question": b, "gold": g, "naive": n} for a, b, u, g, n in Q]}
pathlib.Path(f"{D}/holdout2.yaml").write_text(yaml.dump(out, allow_unicode=True, sort_keys=False, width=1000))
pathlib.Path(f"{D}/ask/questions.md").parent.mkdir(exist_ok=True)
pathlib.Path(f"{D}/ask/questions.md").write_text("# 問數題本\n\n今天是 2026-12-01。\n\n" + "\n".join(f"- {a}：{b}" for a, b, *_ in Q) + "\n")

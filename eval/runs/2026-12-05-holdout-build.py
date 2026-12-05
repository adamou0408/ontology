import yaml, sys
sys.path.insert(0, "src")
from semantic_mcp.evaluation import rows
URL = "postgresql+psycopg://dev:dev@localhost/erp_mock"
REV = """WITH rev AS (
  SELECT g.tg003 AS d, g.tg004 AS cust, g.tg045 AS v FROM coptg g JOIN copma c ON c.ma001 = g.tg004
  WHERE g.tg023 = 'Y' AND g.tg001 = '230' AND c.ma017 <> '3'
  UNION ALL
  SELECT r.ti003, r.ti004, -r.ti010 FROM copti r JOIN copma c ON c.ma001 = r.ti004
  WHERE r.ti019 = 'Y' AND c.ma017 <> '3')
"""
TYPE = "CASE c.ma017 WHEN '1' THEN '一般客戶' WHEN '2' THEN '經銷商' WHEN '3' THEN '關係企業' END"
Q = [
 ("H01", "11 月的出貨淨額是多少？回答一個數字。",
  REV + "SELECT SUM(v) FROM rev WHERE d >= '20261101' AND d < '20261201'",
  "SELECT SUM(tg045) FROM coptg WHERE tg003 LIKE '202611%'"),
 ("H02", "6 到 11 月，每個月接到的訂單金額各是多少？每月一列：月份（YYYYMM）、金額。",
  "SELECT substr(o.tc003, 1, 6), SUM(o.tc029) FROM coptc o JOIN copma c ON c.ma001 = o.tc004 WHERE o.tc027 = 'Y' AND o.tc001 = '220' AND c.ma017 <> '3' GROUP BY 1",
  "SELECT substr(tc003, 1, 6), SUM(tc029) FROM coptc GROUP BY 1"),
 ("H03", "第三季（7～9 月）各區的出貨金額（不扣銷退）各是多少？每區一列：地區名稱、金額。",
  "SELECT r.rg002, SUM(g.tg045) FROM coptg g JOIN copma c ON c.ma001 = g.tg004 JOIN cmsrg r ON r.rg001 = c.ma018 WHERE g.tg023 = 'Y' AND g.tg001 = '230' AND c.ma017 <> '3' AND g.tg003 >= '20260701' AND g.tg003 < '20261001' GROUP BY r.rg002",
  "SELECT r.rg002, SUM(g.tg045) FROM coptg g JOIN copma c ON c.ma001 = g.tg004 JOIN cmsrg r ON r.rg001 = c.ma018 WHERE g.tg003 >= '20260701' AND g.tg003 < '20261001' GROUP BY r.rg002"),
 ("H04", "還在往來的客戶裡，從有資料以來一次貨都沒出過的有幾家？回答一個整數。",
  "SELECT COUNT(*) FROM copma c WHERE c.ma019 = 'Y' AND c.ma017 <> '3' AND NOT EXISTS (SELECT 1 FROM coptg g WHERE g.tg004 = c.ma001 AND g.tg023 = 'Y' AND g.tg001 = '230')",
  "SELECT COUNT(*) FROM copma c WHERE c.ma019 = 'Y' AND NOT EXISTS (SELECT 1 FROM coptg g WHERE g.tg004 = c.ma001)"),
 ("H05", "10 月業績最好的業務員是誰？回答業務員姓名與業績金額。",
  REV + """, s AS (SELECT m.mv002 AS rep, SUM(v) AS amt FROM rev JOIN copma c ON c.ma001 = rev.cust JOIN cmsmv m ON m.mv001 = c.ma005
  WHERE d >= '20261001' AND d < '20261101' GROUP BY m.mv002)
SELECT rep, amt FROM s WHERE amt = (SELECT MAX(amt) FROM s)""",
  "SELECT m.mv002, SUM(o.tc029) FROM coptc o JOIN cmsmv m ON m.mv001 = o.tc006 WHERE o.tc003 LIKE '202610%' GROUP BY m.mv002 ORDER BY 2 DESC LIMIT 1"),
 ("H06", "整個資料期間，關係企業的出貨金額佔全公司出貨金額的比例是多少？回答 0 到 1 的小數。",
  "SELECT SUM(CASE WHEN c.ma017 = '3' THEN g.tg045 ELSE 0 END) / SUM(g.tg045) FROM coptg g JOIN copma c ON c.ma001 = g.tg004 WHERE g.tg023 = 'Y' AND g.tg001 = '230'",
  "SELECT SUM(CASE WHEN c.ma017 = '3' THEN g.tg045 ELSE 0 END) / SUM(g.tg045) FROM coptg g JOIN copma c ON c.ma001 = g.tg004"),
 ("H07", "11 月 30 日那天，應收帳款還有多少沒收回來？回答一個數字。",
  "SELECT SUM(a.ta029 - a.ta031) FROM acrta a WHERE a.ta020 = 'Y'",
  "SELECT SUM(ta029) FROM acrta"),
 ("H08", "目前逾期金額最高的前 5 家客戶是誰？每家一列：客戶代號、客戶名稱、逾期金額。",
  """SELECT a.ta004, c.ma002, SUM(a.ta029 - a.ta031) FROM acrta a JOIN copma c ON c.ma001 = a.ta004
WHERE a.ta020 = 'Y' AND a.ta029 - a.ta031 > 0 AND to_date(a.ta003, 'YYYYMMDD') + c.ma031::int < DATE '2026-12-01'
GROUP BY a.ta004, c.ma002 ORDER BY 3 DESC LIMIT 5""",
  "SELECT a.ta004, c.ma002, SUM(a.ta029 - a.ta031) FROM acrta a JOIN copma c ON c.ma001 = a.ta004 WHERE a.ta029 - a.ta031 > 0 GROUP BY a.ta004, c.ma002 ORDER BY 3 DESC LIMIT 5"),
 ("H09", "現在還有幾張訂單沒出完貨？回答一個整數。",
  "SELECT COUNT(DISTINCT d.td001 || '-' || d.td002) FROM coptd d JOIN coptc o ON o.tc001 = d.td001 AND o.tc002 = d.td002 JOIN copma c ON c.ma001 = o.tc004 WHERE o.tc027 = 'Y' AND o.tc001 = '220' AND d.td016 = 'N' AND d.td008 > d.td009 AND c.ma017 <> '3'",
  "SELECT COUNT(DISTINCT td001 || '-' || td002) FROM coptd WHERE td008 > td009"),
 ("H10", "9 月接的訂單，到現在已經全部出完貨的佔幾成？回答 0 到 1 的小數（張數比例）。",
  """WITH o AS (SELECT o.tc001, o.tc002 FROM coptc o JOIN copma c ON c.ma001 = o.tc004
  WHERE o.tc027 = 'Y' AND o.tc001 = '220' AND c.ma017 <> '3' AND o.tc003 >= '20260901' AND o.tc003 < '20261001')
SELECT AVG(CASE WHEN NOT EXISTS (SELECT 1 FROM coptd d WHERE d.td001 = o.tc001 AND d.td002 = o.tc002 AND d.td008 > d.td009) THEN 1.0 ELSE 0.0 END) FROM o""",
  """SELECT AVG(CASE WHEN NOT EXISTS (SELECT 1 FROM coptd d WHERE d.td001 = o.tc001 AND d.td002 = o.tc002 AND d.td016 = 'N') THEN 1.0 ELSE 0.0 END)
FROM coptc o WHERE o.tc003 LIKE '202609%'"""),
 ("H11", "各客戶類型的退貨率是多少（銷退金額 ÷ 出貨金額，整個資料期間）？每種客戶類型一列：客戶類型名稱、退貨率（0 到 1 的小數）。",
  f"""WITH s AS (SELECT g.tg004 AS cust, g.tg045 AS ship, 0 AS ret FROM coptg g WHERE g.tg023 = 'Y' AND g.tg001 = '230'
  UNION ALL SELECT r.ti004, 0, r.ti010 FROM copti r WHERE r.ti019 = 'Y')
SELECT {TYPE}, SUM(ret) / SUM(ship) FROM s JOIN copma c ON c.ma001 = s.cust GROUP BY c.ma017""",
  f"""WITH s AS (SELECT g.tg004 AS cust, g.tg045 AS ship, 0 AS ret FROM coptg g
  UNION ALL SELECT r.ti004, 0, r.ti010 FROM copti r)
SELECT {TYPE}, SUM(ret) / SUM(ship) FROM s JOIN copma c ON c.ma001 = s.cust GROUP BY c.ma017"""),
 ("H12", "11 月有下單、但這些 11 月的訂單到現在一次貨都還沒出的客戶有哪些？列出客戶代號。",
  """SELECT DISTINCT o.tc004 FROM coptc o JOIN copma c ON c.ma001 = o.tc004
WHERE o.tc027 = 'Y' AND o.tc001 = '220' AND c.ma017 <> '3' AND o.tc003 >= '20261101' AND o.tc003 < '20261201'
AND NOT EXISTS (SELECT 1 FROM coptc o2 JOIN coptg g2 ON g2.tg004 = o2.tc004 JOIN copth h ON h.th001 = g2.tg001 AND h.th002 = g2.tg002
  WHERE o2.tc004 = o.tc004 AND o2.tc027 = 'Y' AND o2.tc001 = '220' AND o2.tc003 >= '20261101' AND o2.tc003 < '20261201'
    AND h.th014 = o2.tc001 AND h.th015 = o2.tc002 AND g2.tg023 = 'Y')""",
  """SELECT DISTINCT o.tc004 FROM coptc o WHERE o.tc003 LIKE '202611%'
AND NOT EXISTS (SELECT 1 FROM coptg g WHERE g.tg004 = o.tc004 AND g.tg003 LIKE '202611%')"""),
 ("H13", "6 到 11 月，哪個月的退貨率（銷退金額 ÷ 出貨金額）最高？回答月份（YYYYMM）與退貨率（0 到 1 的小數）。",
  """WITH s AS (SELECT substr(g.tg003, 1, 6) AS m, g.tg045 AS ship, 0 AS ret FROM coptg g JOIN copma c ON c.ma001 = g.tg004 WHERE g.tg023 = 'Y' AND g.tg001 = '230' AND c.ma017 <> '3'
  UNION ALL SELECT substr(r.ti003, 1, 6), 0, r.ti010 FROM copti r JOIN copma c ON c.ma001 = r.ti004 WHERE r.ti019 = 'Y' AND c.ma017 <> '3')
SELECT m, SUM(ret) / SUM(ship) FROM s GROUP BY m ORDER BY 2 DESC LIMIT 1""",
  """WITH s AS (SELECT substr(g.tg003, 1, 6) AS m, g.tg045 AS ship, 0 AS ret FROM coptg g
  UNION ALL SELECT substr(r.ti003, 1, 6), 0, r.ti010 FROM copti r)
SELECT m, SUM(ret) / SUM(ship) FROM s GROUP BY m ORDER BY 2 DESC LIMIT 1"""),
 ("H14", "11 月總共收了多少錢？其中經銷商付的有多少？一列：總額、經銷商金額。",
  "SELECT SUM(k.tk019), SUM(CASE WHEN c.ma017 = '2' THEN k.tk019 ELSE 0 END) FROM acrtk k JOIN copma c ON c.ma001 = k.tk004 WHERE k.tk020 = 'Y' AND k.tk003 >= '20261101' AND k.tk003 < '20261201'",
  "SELECT SUM(a.ta031), SUM(CASE WHEN c.ma017 = '2' THEN a.ta031 ELSE 0 END) FROM acrta a JOIN copma c ON c.ma001 = a.ta004 WHERE a.ta003 LIKE '202611%'"),
 ("H15", "還在往來的客戶裡，實際平均回款天數比約定收款天數還長的有哪些？實際回款天數＝收款日期 − 結帳日期，依沖銷金額加權平均。每家一列：客戶代號、約定收款天數、實際平均回款天數（四捨五入到整數）。",
  """WITH x AS (SELECT a.ta004 AS cust, SUM((to_date(k.tk003, 'YYYYMMDD') - to_date(a.ta003, 'YYYYMMDD')) * l.tl007) / SUM(l.tl007) AS days
  FROM acrtl l JOIN acrtk k ON k.tk001 = l.tl001 AND k.tk002 = l.tl002 JOIN acrta a ON a.ta001 = l.tl005 AND a.ta002 = l.tl006
  WHERE k.tk020 = 'Y' AND a.ta020 = 'Y' GROUP BY a.ta004)
SELECT c.ma001, c.ma031::int, ROUND(x.days) FROM x JOIN copma c ON c.ma001 = x.cust WHERE c.ma019 = 'Y' AND c.ma017 <> '3' AND x.days > c.ma031""",
  """WITH x AS (SELECT k.tk004 AS cust, AVG(to_date(k.tk003, 'YYYYMMDD') - DATE '2026-06-01') AS days FROM acrtk k GROUP BY k.tk004)
SELECT c.ma001, c.ma031::int, ROUND(x.days) FROM x JOIN copma c ON c.ma001 = x.cust WHERE c.ma019 = 'Y' AND x.days > c.ma031"""),
]
for qid, q, g, n in Q:
    gr, nr = rows(URL, g), rows(URL, n)
    print(qid, len(gr), gr[:3], "| naive", len(nr), nr[:2], "SAME!" if sorted(map(str,gr))==sorted(map(str,nr)) else "")
out = {"context": "今天是 2026-12-01。資料庫是 PostgreSQL（鼎新 ERP 的抄寫）。", "source": "erp_pg",
       "note": "holdout：另一個 AI 依業務背景出題（沒看過語意層與既有題目），lead 改成自然問法並寫 gold；未經使用者審。",
       "questions": [{"id": a, "uses": [], "question": b, "gold": c, "naive": d} for a, b, c, d in Q]}
import pathlib
pathlib.Path("/tmp/claude-0/s/092506221805/scratchpad/holdout/holdout.yaml").write_text(yaml.dump(out, allow_unicode=True, sort_keys=False, width=1000))
pathlib.Path("/tmp/claude-0/s/092506221805/scratchpad/holdout/questions_natural.md").write_text("# 問數題本（holdout）\n\n今天是 2026-12-01。\n\n" + "\n".join(f"- {a}：{b}" for a, b, c, d in Q) + "\n")

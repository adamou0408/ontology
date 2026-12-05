# semantic-mcp 效能測試（erp_big，2026-12-05）

## 環境與資料
- PostgreSQL 16.15 本機預設設定（shared_buffers 128MB、work_mem 4MB），4 核、15GB RAM；DB 521MB，全部在 OS cache（暖快取數字）。
- erp_big = erp_mock 結構（pg_dump -s）＋資料以 SQL 複製：單據 ×300（單號改為 '2026'+7 碼、所有參照 TH015/TI006/TB006/TL006 同步改），客戶 ×50（2 萬家，第 k 份單據掛第 k%50 份客戶）。參照一致性已驗證（孤兒 0）。
- 列數：coptd 1,047,300｜copth 831,300｜coptc 519,000｜coptg 408,900｜acrta/acrtb 374,400｜acrtk/acrtl 371,400｜copti 22,500｜copma 20,000。
- 環境：ERP_PG_URL=…/erp_big、SEMANTIC_ALLOW_DEV_URL=0、SEMANTIC_ROOT=perf/semantics（複本）、SEMANTIC_TODAY=2026-12-01。
- 資料是複製出來的，所以有大量「並列」（例如 Q35 第一名客戶並列 50 家），Q20 的 C00010 不存在（客戶代號被改成 7 碼）。

## 結果（3 次中位數；「PK」= 只有主鍵，「FK」= 加 12 個外鍵/日期索引，「EXPR」= 再加 3 個串接鍵運算式索引）

| 操作 | 涉及列數 | p50 | 備註 |
| --- | --- | --- | --- |
| server 啟動（mcp_call --list，含 client 啟動與 initialize） | – | 1.9 s | 純 import 0.6 s；Tools 初始化（載入語意）0.54 s；stdio initialize 約 1.0 s |
| 單次 mcp_call（啟動＋1 次工具呼叫） | – | 2.0–2.5 s | 每次都重開行程；長駐 server 內的工具呼叫才是下列數字 |
| context(question)（5 題） | – | 1.5–1.7 ms | 回應 5–12 KB；與資料量無關 |
| search("營收") | – | 0.3 ms | |
| get("revenue","full") | – | 0.04 ms | |
| describe_source()（無 table） | information_schema | 3.5 ms | 2.5 KB |
| describe_source(table="coptd") | information_schema | 2.7 ms | 1.9 KB |
| query：Q01/Q09/Q13/Q15/Q18/Q27/Q30（彙總） | 0.4–1M 列掃描 | 50–120 ms | PK 與 FK 差不多（平行 seq scan 已夠快） |
| query：Q06（未出貨，coptd⨝coptc） | 1M | 170 ms | |
| query：Q25（明細，1000 列截斷） | 1M 掃描，約 10 萬列結果 | 370 ms | 全部結果先傳到 client 才截 1000 列 |
| query：Q35（每客戶相關子查詢 ×5） | 50 家並列 × 5 張表 | **PK 6.66 s → FK 0.12 s** | 沒有客戶代號索引時，每個相關子查詢都是全表掃描 |
| `python -m semantic_mcp check`（35 題） | – | 6.0 s（PK、FK 相同） | Store 0.09 s、check_sql 0.30 s、驗收題 gold+naive 5.4 s（Q25 兩段共 1.7 s）；Q20 紅燈是資料複製造成 |
| fanout customers_by_region 全部地區，預設 max_rows=100000 | 2 萬客戶 → 第 1 批 5000 客戶即 >10 萬訂單 | 0.45 s | **在深度 1（orders_by_customer）第 1 批就停**，下游 3 個函式全部 skipped；RSS 190 MB；回傳 18 KB |
| fanout 地區 E（1,850 客戶，全鏈完成） | 37,500 訂單 → 30,300 出貨 → 28,200 應收 → 11,400 收款；8+7+6 批 | PK 4.4 s／FK 4.3 s／EXPR 2.4 s | RSS 171 MB；經 MCP 3.75 s、回傳 115 KB（每表最多 200 列） |
| fanout 全部地區，max_rows=1,000,000 | 471k 訂單 → 392k 出貨 → 374k 應收 → 180k 收款；4+95+79+75 = 253 批 | **PK 54 s／EXPR 35 s** | RSS 811 MB；每批都是 5000 個值的 IN；沒有整體逾時（每段都 <30 s） |
| query 回 10,000 列（11 欄） | 1M 列 join | 1.4 s（in-proc）／1.5 s（MCP） | JSON 0.98 MB 緊湊；**經 MCP 是 1.74 MB**（indent 排版）；limit 傳 50000 會被夾到 10000 |
| query 回 10 列（limit=10）但 SQL 本身是 `SELECT * FROM coptd` | 1M | 0.63 s，RSS +215 MB | **limit 是 client 端截斷**：整個結果集先拉進記憶體 |
| 同上，`coptd ⨝ coptc` | 1M | 1.75 s，RSS +420 MB | |
| statement_timeout：`count(*) FROM coptd a CROSS JOIN coptd b` | 10^12 | 30.1 s 取消 | 回 `QueryCanceled` 錯誤；server 存活，下一個 query 0.01 s；同一 session 並行的其他呼叫不受阻（執行緒） |
| statement_timeout：`SELECT a.td002, b.td002 FROM coptd a CROSS JOIN coptd b`（limit=10） | 10^12 | 30.1 s 取消 | **RSS 峰值 3.6 GB**（30 秒內 libpq 一直累積列）；正式機可能 OOM |
| 5 個 server 行程並行，各跑 10 題 eval SQL（PK） | – | 單行程 7.9 s → 並行每個 13.2–13.8 s | Q35 6.7 → 9.4–10 s；其他題 2–3 倍；無錯誤 |
| 建立 12 個 FK/日期索引 | – | 2.7 s | 3 個運算式索引 0.7 s |

## 瓶頸與修正（依影響排序）

1. **query 的 limit 在 client 端做（sources.run 用 fetchmany）**：任何不帶 LIMIT 的大查詢都會把整個結果集拉進 server 記憶體；配合 30 秒逾時，一個 cross join 就吃到 3.6 GB。
   修正：在 `Tools.query` 把 SQL 包成 `SELECT * FROM (<sql>) q LIMIT :n+1`（check.py 已有同樣的包法），或用 server-side cursor（`execution_options(stream_results=True, max_row_buffer=…)`／psycopg named cursor）。fanout 的 `run(..., limit=lim)` 同樣處理。另建議在 deploy.md 加 `ALTER ROLE semantic_mcp SET work_mem`、systemd `MemoryMax=` 之類的保護。
2. **Q35 型（依客戶的相關子查詢）在只有主鍵的鼎新抄寫庫上慢 50 倍**（6.7 s → 0.12 s）。鼎新表的主鍵都是單別＋單號，客戶、日期、來源單號都沒有索引。
   建議寫進 docs/deploy.md 的「抄寫庫建議索引」（建立 2.7 s，額外空間小）：
   ```sql
   CREATE INDEX ON coptc (tc004); CREATE INDEX ON coptc (tc003);
   CREATE INDEX ON coptg (tg004); CREATE INDEX ON coptg (tg003);
   CREATE INDEX ON copth (th014, th015);
   CREATE INDEX ON copti (ti004); CREATE INDEX ON copti (ti005, ti006);
   CREATE INDEX ON acrta (ta004);
   CREATE INDEX ON acrtb (tb005, tb006);
   CREATE INDEX ON acrtk (tk004);
   CREATE INDEX ON acrtl (tl005, tl006);
   CREATE INDEX ON copma (ma018);
   ```
3. **fanout 函式用串接鍵 `a || '-' || b IN :list`**：一般複合索引用不上，每批都是平行全表掃描；預設 batch=5000 讓 47 萬個訂單要 95 批。
   修正（任選）：(a) 函式 SQL 改成 `(h.th014, h.th015) IN (…)` 的列值比較，或 JOIN `unnest(:keys)`／`= ANY(:arr)` 一次送一個陣列（也省掉 SQLAlchemy 展開 5000 個參數與 psycopg 切 query 的 CPU，profile 中約佔 25%）；(b) 不改 SQL 時加運算式索引 `copth ((th014||'-'||th015))`、`acrtb ((tb005||'-'||tb006))`、`acrtl ((tl005||'-'||tl006))`（實測 PK 54 s → 35 s；E 區 4.4 → 2.4 s）。
4. **fanout 預設 max_rows=100000 在 2 萬客戶規模下第一層就停**，agent 只拿到「已停止」沒有下游結果；而 MCP 端 max_rows 沒有上限，agent 傳 1,000,000 就跑 54 s／811 MB，超過多數 MCP client 的 60 s 逾時。
   修正：server 端把 max_rows 夾在上限（例如 200,000）並加整體逾時（例如 45 s，到時回 partial）；停止時在回應裡建議縮小範圍（例如「改用單一地區或日期篩選」）；或讓函式接受日期參數。
5. **query 回應排版過大**：10,000 列經 MCP 是 1.74 MB（indent 排版），對 LLM 等於數十萬 token，實際上用不了。
   修正：MCP 回應用緊湊 JSON（省約 45%），預設 limit 1000 維持，但 MAX_QUERY_ROWS 建議降到 2,000–5,000，或超過一定大小時只回前 N 列＋總列數並提示改寫彙總。
6. **並行**：5 個 server 行程（每人一個 stdio server）同時查詢，每題延遲 2–3 倍，Q35 型重查詢 6.7 → 10 s；PostgreSQL 預設設定。每個行程有自己的 SQLAlchemy pool（預設 5+10），50 人同時用就是數百連線。建議 deploy.md 註明 `max_connections` 估算或改用 pgbouncer，並把 pool_size 調小（例如 2）。
7. **check 時間 6 s 線性成長**：主要是驗收題 gold/naive（Q25 明細 1.7 s）。可接受；正式庫若大 10 倍，建議 check 對驗收題加 `LIMIT`／只比對摘要，或 `--fast` 跳過驗收題。
8. 啟動 1.9 s、context/search/get/describe_source 都是毫秒級，與資料量無關，不是瓶頸。statement_timeout 30 s 準確生效、server 不會掛（但見第 1 點的記憶體問題）。

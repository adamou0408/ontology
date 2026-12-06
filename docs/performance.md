# 效能與容量建議

依 2026-12-05 規模測試（約 100 萬列明細的 PostgreSQL 16，完整報告 `eval/runs/2026-12-05-perf-report.md`）。

## 測得的數字（中位數）

| 動作 | 時間 | 說明 |
| --- | --- | --- |
| 啟動 server | 1.9 s | 載入語意 0.5 s |
| context／search／get／describe_source | 毫秒級 | 與資料量無關 |
| 常見彙總查詢（40 萬～100 萬列） | 50–170 ms | |
| 每客戶子查詢（Q35） | 只有主鍵 6.7 s → 加索引 0.12 s | 索引是最大的槓桿 |
| fanout 單一區域完整鏈 | 2.4–4.4 s | |
| fanout 全公司（47 萬列起） | 35–54 s | 超過一般用戶端逾時，應縮小範圍 |
| 5 個 server 同時跑驗收題 | 每支慢 2–3 倍，無錯誤 | |

### SQL 檢查（guard）與 heap 大小（T-054，2026-12-06）

guard 檢查一段 10 萬字元的 SQL 會配置 10 萬級的 token，常觸發 Python 的老年代回收；回收要掃整個行程的 heap，所以 heap 越大 guard 越慢。server 載入語意包、建好服務後呼叫一次 `gc.freeze()`（`deploy.freeze_startup_heap`，只在啟動時；guard 內不碰 GC），啟動時的長期物件就不再被掃。

| 量的時點（同一個 pytest 行程，CPU 時間中位數，mysql、sql_mode 不明） | 物件數 | SQL0（`SELECT 1 --x` ×2.5 萬） | `x-x-…` 10 萬字元 |
| --- | --- | --- | --- |
| 行程開始 | 約 7.9 萬 | 0.224 s | 0.252 s |
| 跑完 8,700 個測試，不凍結 | 約 49.5 萬 | 0.428 s（1.91 倍） | 0.479 s（1.90 倍） |
| 同上，`gc.collect(); gc.freeze()` 之後 | 約 49.5 萬（凍結） | 0.192 s（0.86 倍） | 0.215 s（0.85 倍） |

凍結後的耗時不再隨 heap 變大（還略低於開始時，因為開始時的 7.9 萬個物件也被凍結）。計時測試同樣在量之前凍結、量完解凍（`tests/test_t042.py` 的 `frozen_heap`）。

注意：`gc.freeze()` 是永久的。啟動時已存在、之後才變成循環垃圾的物件永遠收不回。目前執行期會被換掉的大物件只有語意 Store（重新載入時），已確認沒有循環；將來若加入會在執行期替換、內含循環的啟動物件（例如快取 sqlglot 語法樹），要先確認不會累積。計時測試用的 `frozen_heap` 在 `tests/conftest.py`，用到時鐘的測試自動套用：收集時的 hook 只在 `item.stash` 記旗標，由 autouse fixture `_auto_frozen_heap` 依旗標凍結、結束一定解凍（T-062；在 `pytest_collection_modifyitems` 裡 `add_marker(usefixtures(...))` 不會生效，因為 fixture 清單在建立 item 時就算好了，T57V-2）。

### SQL 檢查（guard）的解析步數上限（T-058，2026-12-06）

sqlglot 解析時會「先試一種讀法、失敗再退回」。有些很短的查詢每多一段，時間就乘 2～4：`SELECT IF - IF - …`（26 個 IF 要幾分鐘）、`SELECT x JOIN y, x JOIN y, …`、`SELECT JOIN START JOIN START …`、`SELECT STRUCT ( STRUCT ( …`、MySQL 的 `SELECT BINARY(BINARY(…1))`。guard 在 server 的工作執行緒裡同步執行，一個 150 字元的請求就能佔住一條執行緒與一顆 CPU 好幾小時。

現在整段解析時計算解析器移動 token 位置的次數（前進、退回都算），超過「token 數 × 5 ＋ 2 萬」就回「查詢太複雜，無法在時限內檢查，拒絕執行」。不認特定寫法，任何退回造成的超量都擋。

| 量測 | 結果 |
| --- | --- |
| 正常查詢用掉的步數（整個測試套件 6.7 萬次整段解析；40 種常見寫法各重複到數千 token） | 長查詢每個 token 1.0–2.0 步；短查詢最多 500 步左右 |
| 上述 5 種寫法（IF 分大小寫兩種）× n=1–60 × 32 個方言設定，共 11,520 例，每例一個子行程 | 每例 ≤ 0.31 秒 CPU。9,119 例以「查詢太複雜」拒絕（約 12 段起；修前 12–18 段要 0.06–3.6 秒才放行，19 段起逾時），其餘 2,401 例判定與訊息和修前相同 |
| 最壞情況：前面墊 10 萬字元的便宜 token 把上限撐大，後面接上述寫法吃滿 | 1.0–2.5 秒；最慢是 MySQL 的 `JOIN START` 串約 5 秒（每步成本較高）。修前是幾小時到無限 |

上限的倍數越大，長查詢裡能藏的退回越多；調小會開始誤擋正常的長查詢（目前留 2.5 倍餘裕）。若要更緊，應另加 CPU 時間上限，而不是只調倍數。

### compute 結果快取（T-066，2026-12-06）

同一個人、同一組參數、同一個基準日、語意沒變時，第二次 compute 直接回第一次的結果（行程內記憶體 LRU＋TTL，
`SEMANTIC_COMPUTE_CACHE_TTL_S` 預設 300 秒、`SEMANTIC_COMPUTE_CACHE_MAX` 預設 1000 筆；只快取 compute，不快取 query）。
不同身分（名稱、role、tools、各包權限）不共用；核可、停用、還原、重新載入就整包清掉；資料庫的資料變動只靠 TTL 到期，
所以 TTL 就是「最多看到幾秒前的數字」。命中前仍跑受限連線的權限檢查（fail closed 時不用快取）。

- 記憶體上限（T-078）：除了筆數，還有總位元組上限 `SEMANTIC_COMPUTE_CACHE_MAX_BYTES`（預設 64 MB）與單筆上限
  `SEMANTIC_COMPUTE_CACHE_MAX_ENTRY_BYTES`（預設 1 MB，超過不快取）。快取存的是序列化（pickle）後的位元組，大小就以它計，
  命中時還原成新物件。1 萬列 3 欄的結果序列化約 0.3 MB，記憶體約等於序列化大小（不再是 Python 物件的 2 MB）。
- 核可剛好生效時（T-078，T66V-1）：compute 一次取出「Store 與快取世代」這一對；取得之後才換上新 Store，
  這次就照舊定義算完回傳，但不讀也不寫快取，下一次呼叫一定用新定義。
- 資料庫權限變動（D-147，assumed）：命中前的受限連線權限檢查沿用 `SEMANTIC_PRIV_RECHECK_MIN` 重查週期，
  所以「受限角色變成讀得到機密欄」最多 min(TTL, 重查週期) 內就 fail closed、不再用快取。
  但這個檢查不會發現「權限被收回」：DBA 收回權限（例如 REVOKE 機密欄）或資料下架後，同一組參數在 TTL 內仍回舊結果
  （稽核記 `cache: hit`），最多延遲 TTL 秒才生效。**要立即生效，請重啟服務或把 `SEMANTIC_COMPUTE_CACHE_TTL_S` 設 0。**

| 量測（erp_mock PostgreSQL，SEMANTIC_TODAY=2026-12-01，load 約 11，同一指標同參數連問 10 次） | 關（TTL=0） | 開 |
| --- | --- | --- |
| revenue，period 2026，依月分組 | 1179 ms（第 1 次含建連線 900 ms） | 21 ms（第 1 次 19 ms，其後 9 次命中） |
| ar_balance，不分組 | 393 ms | 29 ms（第 1 次 26 ms） |

## 上線前要做

1. **建索引**（以鼎新為例；其他系統依同樣原則：以客戶、日期、來源單號查詢的欄位）：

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

   若函式池的 SQL 用「欄位相接」比對鍵值（`a || '-' || b IN :list`），一般索引用不上，需另建運算式索引，或把函式改寫成分欄比對。

   這份清單也可以用 `python -m semantic_mcp perf-report` 依執行計畫自動產生（見下節）。

2. **限制記憶體**：以 systemd `MemoryMax`（或容器記憶體上限）限制 server 行程，例如 2 GB。

3. **連線數**：每個 server 行程一個連線池（預設 2＋溢出 3）。人數多時估算 `max_connections`，或在前面放 pgbouncer。

4. **問題範圍**：全公司明細層級的 fanout 會碰到列數與時間上限；請 AI 先縮小到單一區域或期間，或先彙總。

## 執行計畫健檢與建議索引（T-067）

核可（approve）、`evaluate`、`check` 會對每段可執行的 SQL 取執行計畫，**只看計畫、不執行查詢、不建任何物件**：
PostgreSQL 用 `EXPLAIN (FORMAT JSON)`（不加 ANALYZE），SQLite 用 `EXPLAIN QUERY PLAN`；其他方言跳過並說明。
SQL 先經 guard（被拒絕的不會送去取計畫），在唯讀交易裡取計畫，結束一律 rollback。方言寫法只在 `sources.py`（`explain_plan`、`table_stats`）。
「不執行查詢」的例外（T67V-1）：PostgreSQL 規劃時會做常數摺疊，`WHERE x = f()` 裡的 f 若是 IMMUTABLE，EXPLAIN 時就會被呼叫。
這不比 `run()` 執行同一段 SQL 多出能力：PG 不允許非 VOLATILE 函式寫入，外層又是唯讀交易，時間受 statement_timeout 限制。
核可時健檢在「驗收期間沒被改過」比對之前跑（T-078，T67V-2），比對之後到寫檔之間只剩微秒級空窗。

警告條件（兩者都成立才警告）：

1. 計畫裡整張掃描的表，估計列數 ≥ `SEMANTIC_PERF_MIN_ROWS`（預設 100,000）；或在巢狀迴圈內層／關聯子查詢裡整張掃描，
   估計列數 ≥ `SEMANTIC_PERF_LOOP_MIN_ROWS`（預設 1,000）。列數估計：PG 用 `pg_class.reltuples`（沒 ANALYZE 過的表不判斷），
   SQLite 用 `sqlite_stat1` 或 `max(rowid)`（都不掃表）
2. 這張表有既有索引沒涵蓋的候選欄：WHERE／JOIN ON 裡和參數或別張表的欄比較的欄（等號在前、範圍在後，最多 4 欄），
   以及指標輸出、compute 會拿來篩選的時間欄與鍵欄。和常數比的欄（狀態旗標）不列。既有索引第一欄已是候選的等號欄就算涵蓋

欄位包在函式或運算裡（`to_date(x, …)`、`a || '-' || b IN :list`）一般索引用不上，另列附註。
警告只是提示：核可結果不變，回應多一個 `perf_warnings`；`check` 印成 `!` 行。

`python -m semantic_mcp perf-report [--semantics 目錄] [--min-rows N] [--loop-min-rows N]` 輸出全包的建議索引清單（Markdown），給 DBA 參考。
mock 資料量小，要看候選清單時把門檻調低（例如 `--min-rows 1000`）。

限制：只看語意層的 SQL 本身（compute 外包的篩選以「輸出欄」近似）；巢狀迴圈內層的候選欄包含該表所有 JOIN 鍵，不分是哪一側驅動。

## 驗收檢查（`check`）

約 6 秒，主要是跑驗收題；資料量變大時時間跟著長。很大的資料庫可只在核可時跑，日常用 `check --fast`。

### SQL 分析的時間上限：工作行程＋每次請求 3 秒（T-071，D-136，2026-12-06）

步數上限（T-058）擋不住「每一步成本和某個超長 token 成正比」，guard 之外的 tables_in_sql、遮罩名稱層級、sql_uses_param 也各有指數／平方時間（T58V-1～7，最短 119 字元的輸入就吃掉 13 秒 CPU）。改成結構性上限：所有用 sqlglot 或自寫掃描分析 SQL 的步驟都經 `analysis.call`，在獨立的工作行程（`SEMANTIC_ANALYZE_WORKERS`，預設 min(4, CPU 數)，每個約 100 MB）裡跑；一次工具呼叫的分析合計超過 `SEMANTIC_ANALYZE_TIMEOUT_S`（預設 3 秒）就殺掉那個工作行程（背景補一個）、回「查詢太複雜，無法在時限內檢查，拒絕執行」。query 在遮罩或規則檢查逾時時整個拒絕、不回資料。另有單一 token 上限（`SEMANTIC_MAX_TOKEN_CHARS`，預設 4,000 字元；字串常數另設 `SEMANTIC_MAX_STRING_CHARS`，預設不另限）。

工作行程是獨立的直譯器（不從多執行緒的 server fork），啟動時載入 sqlglot 與方言、`gc.collect(); gc.freeze()`；分析本身不碰 GC。跨行程只傳字串與小結果（判定、訊息、表名、遮罩欄位置）。compute／fanout／deploy 要在本行程用語法樹的指標 SQL，先在工作行程試解析一次（時限內解析得完才在本行程解析，同一段只試一次）。

| 量測（load 約 14，4 CPU，同時有其他工作） | 同行程 | 工作行程 | 多花 |
| --- | --- | --- | --- |
| `guard` 短查詢（80 字元）×300 | 中位數 0.20 ms | 0.37 ms | 約 0.17 ms |
| `guard` 3 萬字元 ×40 | 111–118 ms | 119–123 ms | 約 4–7 ms（序列化＋token 長度檢查多斷詞一次） |
| 差分產生器的正常查詢 2,000 例（中位數 756 字元，≤ 2 萬字元；每例取兩次的較小值） | 中位數 2.42 ms、p99 103 ms | 4.17 ms、p99 103 ms | 逐例差：中位數 0.36 ms、p90 5.1 ms、p99 15.8 ms（含負載抖動） |
| 工作行程啟動（4 個同時，背景） | — | 約 7 秒 wall（單個約 1.5 秒） | 啟動時一次；被殺後背景補 |

T58V-1～7 的 13 例在工作行程模式下每例 ≤ 3.5 秒 wall 回應（`tests/test_t071.py`；超長識別字由 token 上限直接拒絕）。正常大查詢不靠逾時：T58V-2 的 `ident_at` 改成前綴最大值＋二分（11,000 個命中 15.9 → 0.43 秒 CPU）、T58V-4 `_real_table` 每個 WITH 的名稱與位置只算一次、T58V-5 名稱層級每輪記憶 `body_tainted`／`item_tainted`、`cte_of` 整段記憶、CTE 範圍查表、SELECT 照前序走，污染傳遞超過 64 輪就全部遮（安全的一側）。3,000 個 CTE、1,000 層 EXISTS 都在同行程 2 秒內算完、結果和原本相同。

總 wall 上限（T-084，T71V-4）：每次 `analysis.call` 從進入起，等空閒工作行程、開／補工作行程、分析合計不超過 `SEMANTIC_ANALYZE_TOTAL_S`（預設 分析時限＋5 秒，即 8 秒）；超過就拒絕（fail closed，不分析）。`SEMANTIC_ANALYZE_INPROCESS=1` 沒有時限，server 啟動時會在 stderr 印警告。

單元測試在 pytest 主行程裡同行程跑（`tests/conftest.py` 呼叫 `analysis.set_inprocess(True)`，因為很多測試 monkeypatch guard 內部）；測試開的子行程（MCP server、計時子行程）與 `python -m semantic_mcp check` 照上線預設走工作行程。

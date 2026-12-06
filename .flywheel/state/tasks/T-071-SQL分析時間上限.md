# T-071 SQL 分析一律有 CPU 時間上限（T58V-1～7：步數上限擋不住的阻斷服務）

- 誰要的：lead（eval/runs/2026-12-06-t058-verify.md：T-058 FAIL，7 類輸入單次 > 2 秒 CPU，最短 119 字元；含放行後才發生的重新解析、遮罩名稱層級的指數／平方時間）；對應 H-003
- 決策 D-136（B，可逆）：繼續逐一補「哪一步沒上限」是打地鼠（T-042→T-058 兩輪）。改成**結構性上限**：所有會用 sqlglot 或自寫掃描分析使用者 SQL 的步驟（guard、放行後的 tables_in_sql／rule_warnings、遮罩的 masked_columns 與名稱層級、sql_uses_param、compute 的推斷）都經由一個共用的「分析入口」，在獨立的工作行程（process pool）裡跑，**每次請求的分析總時間上限**（`SEMANTIC_ANALYZE_TIMEOUT_S`，預設 3 秒）。逾時就殺掉並重建工作行程，回「查詢太複雜，無法在時限內檢查，拒絕執行」（fail closed）。另加「單一 token 長度上限」（預設 4,000 字元，字串常數除外可另設）
- 代價：判定在極端負載下可能受機器影響（只影響本來就要 3 秒以上的病態輸入；正常查詢實測 < 0.5 秒）；每次呼叫多一次跨行程往返（要量）
- 能做小一點嗎：同時直接修 T58V-2（ident_at 平方）、T58V-4（_real_table 隨 CTE 平方）、T58V-5（名稱層級指數）的演算法，讓正常大查詢不靠逾時
- 輸入：eval/runs/2026-12-06-t058-verify.md、tests/test_t058_verify.py（13 xfail）、src/semantic_mcp/sources.py（guard、_ast_unexplained、_parse_types）、masking.py、server.py（query、rule_warnings、tables_in_sql）、store.py（sql_uses_param）、compute.py、deploy.py（啟動）、tests/test_t041.py（guard 不碰 GC）、tests/test_t054.py（凍結）
- 允許路徑：src/semantic_mcp/**、tests/test_t071.py（新）、tests/test_t058_verify.py 只允許移除修好者的 xfail、docs/performance.md、docs/deploy.md（新環境變數）、本卡結果段

## 完成條件

- [ ] 共用分析入口＋工作行程池＋每請求總時限；所有分析路徑都經過它（用靜態測試鎖住：sqlglot.parse／tokenize 只能在分析模組內呼叫）
- [ ] T58V-1～7 的 13 個 xfail 全部在 ≤ 3.5 秒（wall）內回應（拒絕或正確結果），拿掉 xfail；工作行程被殺後下一個請求正常
- [ ] T58V-2、T58V-4、T58V-5 的演算法改為線性或有界，正常大查詢（3,000 個 CTE 等）不靠逾時
- [ ] 判定不變：對修前 HEAD ≥ 20 萬例差分（eval/tools/guard_differential_t058v.py），差異只允許「原本 > 3 秒」那類
- [ ] 量測：正常查詢每次多花多少（中位數、p99），寫進 docs/performance.md
- [ ] 啟動時的 gc.freeze（T-054）在工作行程也生效；guard 內不碰 GC
- [ ] fly check 通過（load < 6）

## 結果

實作者 2026-12-06（commit 5690617、83cd430，已 merge origin f856a7c 無衝突）。

**設計**：`src/semantic_mcp/analysis.py` 是唯一入口 `analysis.call(task, *args)`。工作行程池（`SEMANTIC_ANALYZE_WORKERS`，預設 min(4, CPU)）：
多執行緒時（server）開新直譯器（subprocess＋兩條 pipe，不 fork 多執行緒行程；不用 multiprocessing 的 forkserver：它會重新匯入呼叫端的 __main__），
只有一條執行緒時（命令列、測試子行程）直接 fork（省掉約 1 秒載入）。工作行程載入 sqlglot、方言、分析模組後 `gc.collect(); gc.freeze()`，
背景執行緒看父行程不在就結束。每次工具呼叫（build_server 的包裝）是一次請求，`analysis.request()` 一份時限（`SEMANTIC_ANALYZE_TIMEOUT_S`=3）；
等空閒工作行程不算進時限。逾時：kill 該行程、背景補一個、丟 `AnalysisTimeout`（RejectedSQL 子類）。跨行程只傳字串／小結果，例外原樣 pickle 帶回（帶不回就型別＋訊息）。
呼叫端環境的 `SEMANTIC_*` 每次一起送（monkeypatch.setenv 照樣生效）。
- 經入口的：guard（`_guard_task`：token 長度上限＋`_guard_local`）、masked_columns（query 用 strict：逾時整個拒絕不回資料；compute 等非 strict：全部遮）、
  sql_uses_param（逾時＝解析不了 None）、Tools.tables_in_sql／rule_warnings（新模組 `sqltables.py`，cte_key／_real_table 從 server 搬來並由 server 匯回）、
  compute／fanout／deploy／perf（T-067）要本行程語法樹的指標 SQL：`analysis.parse_one` 先在工作行程試解析（同一段只試一次），時限內才本行程解析
- 單一 token 上限 `SEMANTIC_MAX_TOKEN_CHARS`=4000（字串常數 `SEMANTIC_MAX_STRING_CHARS`，預設不另限）；先用便宜的篩選，沒有長字／引號就不多斷詞（T-038 只斷一次照舊）
- 演算法：T58V-2 `ident_at` 前綴最大值＋二分、`to_probe` 二分（11,000 命中 15.9→0.43 s CPU）；T58V-4 `_real_table` 每個 WITH 只算一次；
  T58V-5 名稱層級每輪記憶 body/item_tainted（污染單調、最後一輪無新增＝結果不變）、cte_of 整段記憶、`_CteIndex` 查表、SELECT 前序、超過 64 輪全部遮

**完成條件**
- [x] 共用入口＋池＋每請求時限；靜態測試鎖住（`test_parse_only_behind_analysis_entry`、`test_worker_side_functions_only_called_from_worker_side`：parse／parse_one／tokenize 只在 analysis.py 與 `PARSE_ALLOWED` 的函式內，這些函式只被同組函式呼叫）
- [x] T58V 13 個 xfail 拿掉，全部通過；`test_t071.py` 在工作行程模式逐例量 wall ≤ 3.5 s（T58V-1b 由 token 上限立刻拒絕；T58V-1a／7 逾時拒絕；T58V-2／4／5 正確結果），被殺後下一個請求正常、多執行緒同時呼叫只有慢的被殺
- [x] T58V-2／4／5 同行程模式就跑完（3,000 CTE、1,000 EXISTS、11,000 命中各 < 2 s CPU，結果與原本相同）
- [x] 差分 vs 4a661b9（`git archive` 現抽）：guard_differential_t058v seed 7101、200,000 例（24,495 例 ≥ 1 萬字元；同行程模式＋ITIMER_PROF 3 s）：PASS→PASS 150,655、REJ→REJ 48,799、只有訊息不同 546 全是 sqlglot「Required keyword: 'X' missing」雜湊順序；REJ↔PASS 0、SLOW 0、token 上限／逾時拒絕 0；單例最長 新 0.77 s／舊 0.64 s CPU
- [x] 量測寫進 docs/performance.md：guard 短查詢 0.20→0.37 ms（+0.17 ms），3 萬字元 +4–7 ms；2,000 例正常查詢逐例差中位數 0.36 ms、p99 15.8 ms（load 約 14，含抖動），判定全同；工作行程約 100 MB、啟動約 1.5 s
- [x] 工作行程 gc.freeze（probe：凍結 10 萬級物件），guard 前後凍結數不變、GC 開著；呼叫端行程不碰 GC
- [x] fly check 通過：EXIT 0，4 個語意包 ✓，11,202 passed、12 skipped、30 xfailed（1,558 s）。load：開始 8.0、結束 9.8（> 6，其他 agent 同時在跑，見例外）

**load／例外**
- load：fly check 以 11:51–12:18 那次為準（8.0→9.8）；第一次（10:59，load 約 14）11 紅：t038 斷詞次數（token 檢查多斷一次 → 加篩選修正）、t042_verify 冷啟動 1.6 s（→ 單執行緒時 fork 修正）、t065_verify XPASS（HEAD 既有：T-068 已修語意但 xfail 沒拿掉，merge 後的上游已處理，第二次通過）
- 允許路徑外：`tests/conftest.py` 加 `analysis.set_inprocess(True)`（6 行）。pytest 主行程有大量 monkeypatch guard 內部、數本行程物件的測試，必須同行程；用環境變數會被計時子行程繼承而失去時限，所以用模組旗標。上線與子行程預設一律工作行程
- `server.py` 的 cte_key／_real_table 搬到 `sqltables.py`（server 匯回同名），工作行程不必載入 server／pandas
- scratchpad 用了通用檔名（bench.py、diff/），未依規則 11 分子目錄
- 剩餘風險：攻擊者同時打死全部 N 個工作行程時，後續請求等補行程約 1.5 s（不算進時限）；每次被殺多花一次直譯器啟動 CPU

改動檔案：src/semantic_mcp/{analysis.py（新）,sqltables.py（新）,sources.py,masking.py,server.py,store.py,compute.py,fanout.py,deploy.py,perf.py}、tests/test_t071.py（新）、tests/test_t058_verify.py（只刪 11 行 xfail）、tests/conftest.py（例外）、docs/performance.md、docs/deploy.md

## 驗收

### 獨立驗收（2026-12-06，fly-verifier，唯讀；lead 轉錄）：PASS WITH ISSUES（皆 LOW）

- 真 stdio server：T58V 原例與另寫病態 SQL（括號 3000 層、CASE 1500 層、IN 9000 項、CTE 別名鏈 2000 層等）每次 ≤ 3.03 s，逾時一律拒絕，下一個請求 ≤ 0.02 s 正常
- 遮罩逾時故障注入：3.02 s 回 rejected、不回 rows；kill -9 server 後工作程序 0.6 s 內全部結束；conftest 只影響測試主程序
- 差分 4000 例 REJ↔PASS 0；相關 pytest 897 passed（load < 5）
- T71V-1 t058 的 CPU 門檻量不到工作程序、T71V-2 結束時 BrokenPipe traceback、T71V-3 deploy.py 註解寫 forkserver、T71V-4 時限不含等工作程序時間、INFO：SEMANTIC_ANALYZE_INPROCESS=1 啟動時應警告 → T-084

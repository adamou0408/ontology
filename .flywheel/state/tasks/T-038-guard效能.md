# T-038 guard 效能餘裕（fly check 計時測試不穩）

- 誰要的：lead（fly check 必須穩定綠；T-037 合併後 test_t036_verify::test_100k_under_one_second[sql0-mysql-] 在負載下 1.03 秒失敗）；對應 H-003
- 能做小一點嗎：不放寬測試（驗收者寫的期望不能改），只讓 guard 變快
- 輸入：src/semantic_mcp/sources.py（guard、_guard）、tests/test_t036_verify.py::test_100k_under_one_second、tests/test_t03*_verify.py 與 tests/test_t03*.py 裡所有計時測試
- 剖析（lead）：`"SELECT 1 " + "--x\n"*30000` 在 mysql、sql_mode='' 下，2.69 秒 profile 中 sqlglot tokenize 被呼叫 2 次（各約 0.5 秒）、parse 0.73 秒
- 允許路徑：src/semantic_mcp/**、tests/test_t038.py（新）、本卡結果段

## 完成條件

- [x] 同一段 SQL 在一次 guard 裡最多 tokenize 一次（快取 tokens 或把 tokens 傳給 parse）
- [x] 不需要語法樹就能判定拒絕的檢查（NUL、長度、黏字、`--x`、可執行註解、非 ASCII 系統名等）放在 parse 之前，命中就提早拒絕
- [x] 所有既有 100k 計時測試在本機單跑時 ≤ 0.5 秒（留一倍餘裕），列出前後時間
- [x] 判定結果不變：用 eval/tools/guard_differential_t037.py 的做法對 T-037 版本差分 20 萬例，REJ→PASS 與 PASS→REJ 都是 0（只有拒絕訊息可能不同）
- [x] `fly check` 連跑兩次都通過

## 結果

（實作者，2026-12-06）

**改了什麼**

| 檔案 | 改動 |
| --- | --- |
| src/semantic_mcp/sources.py | `_guard`：`:param` 換成 NULL（probe）與位置對照移到 MySQL 檢查之前；probe 只斷詞一次（`probe_tokens()` 記下 token 或例外），讀法已知的 strict 掃描（body 與 probe 相同時）、INTO OUTFILE 檢查、解析共用這一份。解析仍走 `sqlglot.parse`，但傳入每次新建的方言物件，它的 `tokenize` 對 probe 回傳記下的 token |
| 同上 | `_mysql_scan`：引號、`/`、`#`、`-` 以外的字元用正規式整段抄；字串／識別字內直接跳到下一個引號或反斜線；單獨的 `-` 不呼叫註解判斷。輸出和逐字元版本完全相同 |
| 同上 | 每種讀法的「註解、識別字換等長空白」掃描只做一次，`_dash_glued`、`_num_glue` 共用（新增選用參數 `code`）；`_split_risky` 新增選用參數 `code`、`tokens` |
| 同上 | `guard` 期間暫停循環 GC（`_gc_paused`，計數、離開時恢復原狀）；語法樹走訪只對表提示／表／表別名呼叫 `_mssql_lock_hint` |
| tests/test_t038.py（新） | 97 例：每次 guard 斷詞 ≤ 1 次（9 種方言／讀法 × 6 種 SQL，計數 `Tokenizer.tokenize`）、有 `:param` 時每段文字各一次、斷詞失敗仍是「無法解析」、`_mysql_scan` 與 T-037 逐字元參考實作比對（3,000 隨機字串 × 32 種參數）、GC 狀態恢復、18 例拒絕／9 例放行抽查。用 T-037 版本跑這個檔：51 例失敗（斷詞次數、GC），確認測得出差別 |

條件二：NUL、長度、可執行註解、`--` 接非 ASCII、`--x`（方言不明）、數字黏字、優化器提示、反斜線換讀法、strict 掃描原本就在 parse 之前，保留；INTO OUTFILE 只需 token，也在 parse 之前。「系統 schema 底下非 ASCII 名稱」要靠語法樹分辨名稱是表、欄還是別名（T-037 差分的放行例子依賴這點），留在 parse 之後，提前會改判定。

**計時**（每例取 3 次中位數，本機單跑，同一台機器先量 T-037 版本再量新版；全部 377 個 guard 輸入，0.000 的是超過長度上限直接拒絕）

| 測試 | 例數 | 舊版最慢 | 新版最慢 | 舊版合計 | 新版合計 |
| --- | --- | --- | --- | --- | --- |
| test_t030_verify::test_performance_100k（guard 部分） | 33 | 0.586 | 0.193 | 6.86 | 2.52 |
| test_t032_verify::test_100k_sql_many_columns_under_1s | 6 | 0.000 | 0.000 | 0.00 | 0.00 |
| test_t032_verify::test_known_mode_long_word_fast | 1 | 0.000 | 0.000 | 0.00 | 0.00 |
| test_t033::test_length_limit_fast | 1 | 0.000 | 0.000 | 0.00 | 0.00 |
| test_t033::test_guard_large_inputs_under_1s | 9 | 0.149 | 0.120 | 0.78 | 0.47 |
| test_t033::test_guard_20k_comment_lines_under_1s | 1 | 0.192 | 0.147 | 0.19 | 0.15 |
| test_t033_verify::test_large_adversarial_inputs_fast | 40 | 0.263 | 0.127 | 3.21 | 1.78 |
| test_t034::test_adversarial_near_limit_fast | 140 | 0.414 | 0.135 | 7.22 | 2.67 |
| test_t034_verify::test_adversarial_linear | 98 | 0.462 | 0.132 | 8.92 | 2.90 |
| test_t035_verify::test_adversarial_under_one_second | 21 | 0.477 | 0.198 | 3.16 | 1.18 |
| test_t036_verify::test_100k_under_one_second | 18 | 0.855 | 0.414 | 4.14 | 1.97 |
| test_t037::test_non_ascii_100k_under_two_seconds | 9 | 0.680 | 0.300 | 3.52 | 1.58 |
| 合計 | 377 | 0.855 | 0.414 | 37.99 | 15.22 |

最慢的仍是 `"SELECT 1 " + "--x\n"*25000`（mysql、sql_mode=''）：0.855 → 0.414 秒。剩下的幾乎都是 sqlglot 本身（斷詞 75,000 個 token 約 0.24 秒、解析約 0.2 秒），要再快只能換斷詞器或不用 sqlglot 解析（A 級，不在本卡）。

**B 決策**

- B1 guard 期間暫停循環 GC：大查詢建立幾十萬個 token／節點時反覆觸發 GC，佔兩到四成時間且忽快忽慢（同一例有 GC 0.50～0.79 秒、無 GC 0.42 秒）。輸入有長度上限，多佔的記憶體有上限；多執行緒用計數，最後一個離開的恢復原狀
- B2 解析仍呼叫 `sqlglot.parse`（傳入改過 `tokenize` 的方言物件），不直接呼叫 Parser：既有測試用 monkeypatch 換掉 `sqlglot.parse` 驗證錯誤一律拒絕，保留這個入口
- B3 有 `:param` 時，strict 掃描用原文的斷詞、解析用 probe 的斷詞，兩段不同文字各斷一次。改成把原文位置對到 probe 的 token 會改變 `:sleep(` 這類命中的判定，不做
- B4 新參數 `code`、`tokens` 一律用位置參數傳：既有測試用 `lambda *a` 換掉 `_num_glue`
- B5 斷詞失敗時記下例外，INTO 檢查與解析都丟出同一個例外：拒絕訊息和舊版相同（舊版是斷詞失敗後再由 parse 的斷詞丟出）

**差分**（`eval/tools/guard_differential_t037.py`，舊版＝HEAD 5f810b7 的 src/semantic_mcp 抽到暫存套件 semantic_mcp_old）

- 20 萬例（seed 38000）：PASS→PASS 28,905、REJ→REJ 171,095；REJ→PASS 0、PASS→REJ 0
- 另抽 5 萬例（seed 7）比對拒絕訊息全文：50,000 例完全相同
- `_mysql_scan` 新舊直接比對：20 萬隨機字串 × 32 種參數組合（640 萬次）全部相同

**檢查**：`fly check` 連跑兩次都通過（6573 passed, 6 skipped, 2 xfailed；176 秒、173 秒）

**可重複使用的資產**：tests/test_t038.py 的 `_ref_scan`（逐字元參考掃描）與斷詞計數 fixture `tokenize_calls`；計時方法：把各計時測試的 guard 輸入收集起來、新舊各量 3 次取中位數

## 交接（lead，2026-12-06 02:10）

- 做到哪裡：8975393 已合併進 claude/eloquent-faraday-o5nh8z，主 repo fly check 連兩次綠（7661 passed、180／193 秒）；D-091、LEDGER 已記。
- 下一個動作：看 eval/runs/2026-12-06-t038-verify.md 的判定；若檔案不存在（驗收 agent 隨舊 session 結束），重新派一個獨立驗收 agent，要點：自己寫產生器對 8975393^ 做 ≥20 萬例差分、_mysql_scan 分塊等價、tokenize 快取跨執行緒、GC 暫停一定恢復、負載下計時 5 次取最大。
- 還沒提交的東西：無（驗收 agent 的 tests/test_t038_verify.py 以 WIP 提交過，驗收完要再提交一次）。
- 踩過的坑：計時測試別卡著上限過關，負載下會超時（KNOWHOW）；驗收和 fly check 同時跑會互相拖慢。

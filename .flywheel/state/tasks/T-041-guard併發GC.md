# T-041 guard 併發時 GC 不恢復（T38V-1 高、T38V-2 低）

- 誰要的：lead（T-038 獨立驗收 eval/runs/2026-12-06-t038-verify.md）；對應 H-003（上線穩定）
- 能做小一點嗎：不行，高風險（server 併發時記憶體無上限成長）。但範圍只限 `_gc_paused` 與它的循環來源
- 最簡單的做法（實作者擇一並說明）：(a) 不再碰 GC，離開時清掉 `dia.tokenize`／memo 打斷循環，計時仍要過；(b) 「擁有者」語意：只有進入時 depth==0 且 GC 開著的呼叫關 GC，離開時由它恢復。優先 (a)，因為同時解掉 T38V-2
- 輸入：src/semantic_mcp/sources.py（_gc_paused、_guard、probe_tokens）、eval/runs/2026-12-06-t038-verify.md、tests/test_t038.py、tests/test_t038_verify.py、eval/tools/gc_concurrency_load.py
- 允許路徑：src/semantic_mcp/**、tests/test_t041.py（新）、tests/test_t038_verify.py 只允許移除那兩個 xfail 標記（修好後變 XPASS strict 會失敗）、tests/test_t038.py 中測「GC 會被暫停」的例子可改為新語意並在結果段說明、本卡結果段
- 注意：T-039 同時在改 sources.py 的讀法不明掃描（不同函式），不要動那塊

## 完成條件

- [ ] eval/tools/gc_concurrency_load.py（4 執行緒 20 秒）RSS 有上限：與 T-037 版同一量級（< 200MB），列數字
- [ ] T38V-1、T38V-2 兩個 xfail 例在修後通過（移除 xfail）
- [ ] 判定與訊息不變：用 eval/tools/guard_differential_t038v.py 對目前 HEAD 差分 ≥ 20 萬例，差異 0
- [ ] 計時測試（tests/test_t03*_verify.py、tests/test_t03*.py）兩個 pytest 行程同時跑仍全綠，列最慢例
- [ ] `fly check` 通過

## 結果

（實作者填）

## 驗收

（驗收者填）

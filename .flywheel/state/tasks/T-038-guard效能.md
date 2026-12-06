# T-038 guard 效能餘裕（fly check 計時測試不穩）

- 誰要的：lead（fly check 必須穩定綠；T-037 合併後 test_t036_verify::test_100k_under_one_second[sql0-mysql-] 在負載下 1.03 秒失敗）；對應 H-003
- 能做小一點嗎：不放寬測試（驗收者寫的期望不能改），只讓 guard 變快
- 輸入：src/semantic_mcp/sources.py（guard、_guard）、tests/test_t036_verify.py::test_100k_under_one_second、tests/test_t03*_verify.py 與 tests/test_t03*.py 裡所有計時測試
- 剖析（lead）：`"SELECT 1 " + "--x\n"*30000` 在 mysql、sql_mode='' 下，2.69 秒 profile 中 sqlglot tokenize 被呼叫 2 次（各約 0.5 秒）、parse 0.73 秒
- 允許路徑：src/semantic_mcp/**、tests/test_t038.py（新）、本卡結果段

## 完成條件

- [ ] 同一段 SQL 在一次 guard 裡最多 tokenize 一次（快取 tokens 或把 tokens 傳給 parse）
- [ ] 不需要語法樹就能判定拒絕的檢查（NUL、長度、黏字、`--x`、可執行註解、非 ASCII 系統名等）放在 parse 之前，命中就提早拒絕
- [ ] 所有既有 100k 計時測試在本機單跑時 ≤ 0.5 秒（留一倍餘裕），列出前後時間
- [ ] 判定結果不變：用 eval/tools/guard_differential_t037.py 的做法對 T-037 版本差分 20 萬例，REJ→PASS 與 PASS→REJ 都是 0（只有拒絕訊息可能不同）
- [ ] `fly check` 連跑兩次都通過

## 結果

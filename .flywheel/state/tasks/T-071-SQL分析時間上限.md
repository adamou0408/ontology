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

## 驗收

# T-046 query 與 compute 對同一欄位的遮罩不一致（產險第 3 組作答發現）

- 誰要的：lead（T-040 第 3 組 MCP 作答者回報，lead 已重現）；對應 H-004（治理／遮罩）
- 擁有者：新 session（舊 session 不改 src）
- 嚴重度：中（同一個值，一條路徑遮、另一條路徑不遮；任一邊錯都是缺陷：若是 PII 則 compute 外洩，若非 PII 則 query 誤遮）
- 允許路徑：src/semantic_mcp/**、tests/test_t046.py（新）、docs/semantic-guide.md、本卡結果段

## 重現（examples/insurance，SEMANTIC_TODAY=2026-12-01）
- `get agt_name` → field `業務員.姓名`，`sensitivity: internal`，沒有 pii／semantic_type。
- `query {"source":"policy","sql":"SELECT 業務員代號, 姓名 FROM 業務員 LIMIT 2"}` → `[['A001','***'],...]`，`masked: ['姓名']`（看起來是依欄名「姓名」的啟發式判 PII）。
- `compute {"metric":"written_premium","period":"2026","group_by":["agt_name"],"top":2}` → `[['周俊翰', 46561382.3, 1], ...]` 明文。

## 完成條件
- [ ] 決定單一來源：欄位遮罩判斷 query 與 compute 共用同一函式（宣告優先；欄名啟發式若保留，兩條路徑都套用）
- [ ] 若 query 會因欄名啟發式遮罩，compute 以同欄當維度也要遮（或兩邊都不遮且 query 在 warnings 說明依據）；寫明在 docs
- [ ] 測試：同一欄位經 query、compute group_by、get 樣本值三條路徑結果一致（至少 SQLite 中文欄名、PG 英文欄名各一）
- [ ] 既有 4 個語意包與產險包不破；fly check 綠

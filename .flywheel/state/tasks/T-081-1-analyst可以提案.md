# T-081-1 analyst可以提案

- 誰要的：使用者 D-167（T-081 降低導入成本第一順位）；架構師規格 d248946
- 規格：docs/specs/T-081-1-analyst-propose.md（照規格實作，規格以外不做；有疑問寫 OQ 不自己擴大）
- 允許路徑：src/semantic_mcp/auth.py、src/semantic_mcp/governance.py、tests/test_t012.py、tests/test_t012_verify.py（只改 D-038 相關期望）、tests/test_t081_1.py、docs/analyst-guide.md、本卡結果段
- 注意：test_t012 期望改動需在結果段逐條列出；開工前先讀 flyl-project-rules
- 相依：無

## 完成條件

- [ ] 規格的驗收情境逐條有測試
- [ ] fly check 綠（load < 6 判讀）

## 結果

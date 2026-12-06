# T-081-7A 驗收題 compute 欄位與 evaluate 比對 gold

- 誰要的：使用者 D-167（T-081 第 7 項）；架構師規格 d248946；財會專家指出 evaluate 不比對結果、口徑錯也通過
- 規格：docs/specs/T-081-7-evaluate-gold-compare.md 的 7A 部分（題目 `compute:` 欄位、evaluate 實際執行並與 gold 比對、0.5% 容差）；核可關卡（7B）不在本卡
- 允許路徑：src/semantic_mcp/evaluate*.py 或規格指定模組、src/semantic_mcp/governance.py（只限 evaluate 呼叫點）、tests/test_t081_7a.py、docs/semantic-guide.md（驗收題一節）、本卡結果段
- 注意：不改 eval/questions.yaml（受保護）；用 examples/*/eval/expert.yaml 做示範時只新增 compute 欄位到測試用副本；開工前先讀 flyl-project-rules
- 相依：無

## 完成條件

- [ ] 規格 7A 的驗收情境逐條有測試
- [ ] fly check 綠（load < 6 判讀）

## 結果

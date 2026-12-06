# T-081-1b analyst 在 tools 白名單下也不能核可（T811V-1）

- 誰要的：lead（T-081-1 驗收）；對應 H-004（四眼原則）
- 決策（B，D-190）：AP-R3「analyst 永遠不能核可」優先於 AP-R4「tools 優先」。User.allows：role==analyst 時不論 tools 一律排除 approve／revert／deprecate／delete；設定裡出現這種組合時發 config_warning（每版一次，與 T-081-1 同機制）。順手補 T811V-2 訊息空格
- 允許路徑：src/semantic_mcp/auth.py、tests/test_t081_1b.py、docs/specs/T-081-1-analyst-propose.md（AP-R4 加註例外）、本卡結果段
- 開工前先讀 flyl-project-rules

## 完成條件

- [ ] analyst＋白名單列 approve 等四個工具時全部 denied，且有 config_warning
- [ ] 其他角色的 tools 白名單行為不變
- [ ] fly check --fast 綠；相關測試綠

## 結果

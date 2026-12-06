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

- 狀態：待驗收（implementer）
- 改動：src/semantic_mcp/auth.py（User.allows：analyst 先排除 ANALYST_EXCLUDED；warnings() 增加 tools 白名單列了被排除工具的警告，沿用每版一次機制）、tests/test_t081_1b.py（3 個測試）、docs/specs/T-081-1-analyst-propose.md（AP-R4 加註例外）。皆在允許路徑內：是
- 測試：tests/test_t081_1*.py、test_t012*.py、test_http_auth*.py 共 85 passed；fly check --fast 通過。load 3.05。merge：已是最新（rc=0），無衝突
- 新 OQ：T811V-2「analyst不含工具」缺空格。現有 tests/test_t081_1.py 第 69、72、79 行逐字比對現行訊息，修訊息會讓它們失敗，而該檔不在允許路徑，所以未修。建議預設：另派一張卡同時改訊息與那三行斷言
- 備註：worktree 沒有 .venv，建了未追蹤的符號連結 .venv 以執行 fly（不提交）

### 獨立驗收（2026-12-06，fly-verifier，唯讀；lead 轉錄）：PASS

- 繞過腳本重跑：四個工具全擋、三個使用者都有 config_warning；大小寫、空白、重複列、role 大小寫變形都無法繞過（role 載入時嚴格比對、工具以註冊名稱呼叫）；steward／business／無角色白名單行為不變；85 passed

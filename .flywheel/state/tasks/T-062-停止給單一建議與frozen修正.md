# T-062 存量模式不再給單一建議（T59V-1～4）＋frozen_heap 自動套用修正（T57V-1／2）

- 誰要的：lead（eval/runs/2026-12-06-t057-t059-verify.md：白名單內仍有 8 種寫法確定但錯；T57V-2 conftest 自動凍結根本沒生效）；對應 H-002、H-003
- 決策 D-122（B，可逆）：從 SQL 結構推「取期末方式」已連續五輪（T-043→048→053→056→059）被找到會算錯的寫法，連白名單也一樣（view、累計視窗、未宣告的快照表、函式表讀事件表）。既然 D-104 已要求人明確宣告，系統**不再給任何單一建議**：拒絕訊息只列三種模式各自的意思與判斷問題（「這張表一列代表一個事件還是某天的狀態？」），由人回答。推斷只留作交叉警告（不在回應裡顯示推斷值），遷移工具不再自動寫入
- 輸入：eval/runs/2026-12-06-t057-t059-verify.md、tests/test_t057_t059_verify.py（33 xfail）、src/semantic_mcp/compute.py（snapshot_suggestion、_whitelist_misses、_cross_check）、governance.py、check.py、eval/tools/snapshot_mode_migrate.py、tests/conftest.py、tests/test_t057.py、src/semantic_mcp/evaluation.py（千分位）、docs/semantic-guide.md、docs/performance.md
- 允許路徑：上列 src 與 eval/tools 檔、tests/conftest.py、tests/test_t057.py、tests/test_t062.py（新）；既有測試中斷言「給確定建議／suggested_snapshot_mode 等於某值／migrate --apply 依建議寫入」的，依 D-122 改成「沒有單一建議」（數字期望一律不改，逐例列在結果段）；tests/test_t057_t059_verify.py 只允許移除修好者的 xfail；docs；本卡結果段

## 完成條件

- [ ] 未宣告的存量指標：compute／propose／update／approve 拒絕訊息不含任何單一模式建議，`suggested_snapshot_mode` 一律空、不回傳推斷值；列出三種模式的意思與判斷問題
- [ ] 交叉警告保留：宣告與推斷不同時警告（推斷不確定時不警告），警告文字不寫「建議改成 X」，只寫「請再確認」
- [ ] snapshot_mode_migrate.py：dry-run 列出需要宣告的指標；`--apply` 必須讀人寫的對照檔（指標→模式），不再依推斷寫入
- [ ] T57V-2：hook 只在 item.stash 記旗標，autouse fixture 依旗標 freeze／unfreeze；test_t057 改成檢查執行中 `gc.get_freeze_count() > 0`
- [ ] T57V-1：千分位首組 `[1-9]\d{0,2}`
- [ ] T59V-1～4 的 xfail（建議錯）改依 D-122 變成「沒有建議」而通過；fly check 通過（load < 6）

## 結果

## 驗收

# T-081-7B-核可關卡比對gold

- 誰要的：使用者 D-167；架構師規格 d248946；相依 7A（已合併）
- 規格：docs/specs/T-081-7-evaluate-gold-compare.md 的 7B：approve 的 before／after 呼叫 evaluation.compute_check，相符→不符就拒絕；結果改變要 accept_change（GC-S3～S5）。需要 3B 的那個情境先標 xfail(strict) 註明等 3B
- 允許路徑：src/semantic_mcp/governance.py（approve 與 score）、src/semantic_mcp/evaluation.py、tests/test_t081_7b.py、本卡結果段、.flywheel/state/KNOWHOW.md（只增）
- 注意：不改 eval/questions.yaml；開工前先讀 flyl-project-rules；tests/test_t071.py 靜態檢查

## 完成條件

- [ ] 規格對應驗收情境逐條有測試
- [ ] fly check 綠（load < 6 判讀）

## 結果

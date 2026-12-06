# T-076 SaaS 其餘 8 個流量指標與 2 個概念的 now() 改 :as_of（T65V-1 中）＋過時說明（T65V-3 低）

- 誰要的：lead（eval/runs/2026-12-06-t065-verify.md）；對應 H-002
- 範圍：saas 指標 churned_customers、gross_churned_mrr、grr_base_mrr、grr_retained_mrr、mrr_movement、new_customers、opening_paying_customers、reactivated_customers；概念 paused_customer、paying_customer。照 T-065 的寫法（`date_trunc('month', :as_of)` 上限＋`≤ :as_of`），經治理（update＋approve，saas 1 位核可人、作者不得核可）
- T65V-3：src/semantic_mcp/compute.py `_snapshot_mode` docstring 的 ar_balance 例子改正；tests/test_t053_verify.py MIGRATED 註解改寫（不改斷言）
- 允許路徑：examples/saas/semantics（經治理工具）、src/semantic_mcp/compute.py 只改那段 docstring、tests/test_t053_verify.py 只改註解、tests/test_t065_verify.py 只允許移除 T65V-1 的 xfail、tests/test_t076.py（新）、本卡結果段

## 完成條件

- [ ] 10 個物件沒有 now() 或其他資料庫時鐘；today=2027-01-05 period=2026-12 時有值且等於手算
- [ ] SEMANTIC_TODAY=2026-12-01 下的目前值與 2026-10、2026Q3 不變（列前後表）；saas evaluate 全綠
- [ ] T65V-1 xfail 拿掉並通過；fly check 通過（load < 6，若長時間無法達到，記錄 load 並單獨重跑計時測試）

## 結果

## 驗收

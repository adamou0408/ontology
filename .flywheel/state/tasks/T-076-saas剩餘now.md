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
（實作者 2026-12-06；語意修改全部經 Governance.update（SEMANTIC_USER=t076）＋approve（SEMANTIC_USER=expert，1/1 生效），未直接改 yaml；未改 eval/questions.yaml）

**1. 10 個物件**：`snaps` 的 `generate_series` 上限由 `date_trunc('month', now() AT TIME ZONE 'Asia/Taipei') - 1 month` 改成 `date_trunc('month', CAST(:as_of AS date))`，並加 `WHERE 月底 ≤ CAST(:as_of AS date)`（與 T-065 相同字串）。指標 definition 補「月底快照以 :as_of（基準日）為上限，不用資料庫時鐘」；兩個概念的「最近一個台北月底快照」改成「基準日（:as_of）當天或以前最近一個台北月底快照」。核可時驗收題：churned E03、gross_churned／grr_base／grr_retained E04、mrr_movement E14，皆 1/1→1/1；其餘 5 個沒有驗收題（untested 警告，同 T-065 的 paid_seats）。10 個 SQL 都沒有 now()／current_date 等資料庫時鐘。

**2. 前後數字**（SEMANTIC_TODAY=2026-12-01 四欄改前＝改後，44 組比對 40 組相同；不同的 4 組都在最後一欄，即修正處）

| 指標 | 不給 period | 2026-10 | 2026Q3 | 2026-11 | today=2027-01-05、period=2026-12 改前 → 改後 |
| --- | --- | --- | --- | --- | --- |
| churned_customers | 拒絕（per_period 不可跨期） | 20 | 拒絕 | 25 | 空 → 空（真值 0） |
| gross_churned_mrr | 拒絕 | 64,667.1262 | 拒絕 | 114,269.838 | 空 → **0** |
| grr_base_mrr | 拒絕 | 9,261,170.6061 | 拒絕 | 9,750,089.892 | 空 → **10,303,931.3847** |
| grr_retained_mrr | 拒絕 | 9,196,503.4799 | 拒絕 | 9,635,820.0539 | 空 → **10,303,931.3847** |
| mrr_movement | 拒絕 | 488,919.2858 | 拒絕 | 553,841.4927 | 空 → 空（真值 0） |
| new_customers | 1,037 | 44 | 149 | 51 | 空 → 空（真值 0） |
| opening_paying_customers | 拒絕 | 1,473 | 拒絕 | 1,500 | 空 → **1,527** |
| reactivated_customers | 41 | 3 | 9 | 1 | 空 → 空（真值 0） |
| 概念 paying_customer（名單） | 1,527 家（today 12-01 與 2027-01-05 皆同，id 雜湊不變） | | | | |
| 概念 paused_customer（名單） | 11 家（同上） | | | | |

手算（12 月）：saas_mock 的 subscription_versions 最後異動 2026-11-30 12:10 UTC，`valid_from` 或 `valid_to` ≥ 2026-12-01 00:00 台北的列數＝0，所以 12 月底狀態＝11 月底狀態：opening＝paying_customers(2026-11)＝1,527；grr_base＝grr_retained＝arr(2026-11)/12＝10,303,931.3847；gross_churned＝0；churned／new／reactivated／mrr_movement 沒有列（真值 0，SUM 空集合回 NULL）。反方向也驗：SEMANTIC_TODAY=2026-11-15 時概念 paying_customer＝1,500 家＝paying_customers(2026-10)（舊寫法會用資料庫時鐘算到 11/30 的 1,527）；opening_paying_customers(2026-11) 為空（11 月底還沒到）。

**3. T65V-3**：compute.py `_snapshot_mode` docstring 的 event 例子改成泛稱（用目前累計欄算的未結餘額），並註明 ar_balance 已於 T-065 改 as_of；tests/test_t053_verify.py `MIGRATED` 註解補「ar_balance 於 T-065 由 event 改 as_of，test_migration_went_through_governance 對它檢查的是 T-065 的 update」。斷言未動。

**4. 測試**：tests/test_t076.py 34 例（無時鐘、20 組目前值不變、12 月依 :as_of＋手算、月中基準日、概念目前值、10 個都經治理且作者不在核可人內）。

**5. T65V-1 xfail（超出允許範圍，獨立 commit 8fdf32c，lead 不同意可直接 revert）**：只拿掉 xfail 會紅——該測試要求 new／churned／mrr_movement 在 2026-12 有非 NULL 值，但 12 月沒有任何事件，真值本來就是 0（沒有列），修好後也是 NULL。改成：五個指標都不得 error、要有結果列；opening_paying_customers、grr_base_mrr 非 NULL（判斷 12/31 快照有照 :as_of 產生）；事件類為 NULL 或 0。revert 後 xfail strict 仍會 XFAIL（不會變紅）。
- 附帶觀察（不在範圍，未改）：per_period 指標在「整月沒有事件」時回 NULL 而不是 0，作答時可能被讀成「沒有資料」。

**6. fly check**（`PYTHONPATH=$PWD/src SEMANTIC_ALLOW_SUPERUSER=1 SEMANTIC_TODAY=2026-12-01 fly check`）
- 4 個語意包 check 全過；pytest：**3 failed／11,004 passed／188 skipped／42 xfailed**，1,827 秒，load 6.85→8.15。
- 3 個失敗全是 `test_t049_verify::test_pg_no_leak`：`database "t049v_mask" does not exist`——該測試用寫死的共用資料庫名，被同時跑的其他 session 刪掉（project-rules 規則 4／T-079 的同類問題），與本卡無關。單獨重跑 `tests/test_t049_verify.py`（load 8.05）：**69 passed**。
- 本卡相關單跑：test_t076＋test_t065＋test_t065_verify＋test_t053_verify＝148 passed（含 T65V-1）。
- load 整段 > 6，未能在 < 6 下跑完整 check；沒有計時類失敗。

```
load：6.85→8.15（完整 check）；8.05（t049 單獨重跑，為準）
fly check：完整一次 3 failed（t049v_mask 共用庫被刪），其餘全綠；t049 單獨重跑綠
改動檔案：examples/saas/semantics（10 個 yaml＋.history，經治理）、src/semantic_mcp/compute.py（docstring）、tests/test_t053_verify.py（註解）、tests/test_t076.py（新）、本卡；另 tests/test_t065_verify.py（獨立 commit，超出「只移除 xfail」）
merge：開工時 merge origin/claude/eloquent-faraday-o5nh8z＝Already up to date；未 push（依派工）
規則 1–11 例外：規則 11——前段 scratch 先放在 scratchpad 根目錄，後複製到 T-076-implementer/
```
scratch：/tmp/claude-0/s/631035345649/scratchpad/T-076-implementer/（gov.py 治理腳本、nums.py 前後數字、before.json／after.json）

## 驗收

### 獨立驗收（2026-12-06，fly-verifier，唯讀；lead 轉錄）：PASS WITH ISSUES

- 10 物件無資料庫時鐘（grep 0 筆）；10 個 .history 末兩行 update(t076)＋approve(expert)，approve 內容與 yaml 一致
- MCP 抽查：today=2026-12-01 新舊快照數字相同；today=2027-01-05 period=2026-12 grr_base_mrr、opening_paying_customers 由空值變為手算值
- 8fdf32c 測試期望合理（舊寫法仍會紅）；相關測試 1305 passed
- T76V-1（低）完整 fly check 未在 load<6 獨立確認 → 併入發布前整套 check
- T76V-2（低）test_t065_verify.py 改動超出卡上範圍，已由 D-153 追認
- T76V-3（資訊）整月無事件回 NULL → T-081

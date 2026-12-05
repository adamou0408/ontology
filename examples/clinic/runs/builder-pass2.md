# 診所語意包 builder 第二輪：讓指標能用 compute

身分：builder｜SEMANTIC_TODAY=2026-12-01｜全部經 MCP `update`／`propose`｜**44 筆草稿待核可**（builder 不能核可自己的提案）
口徑（定義、篩選條件）都沒改。只補 compute 需要的宣告，另外新增分子、分母指標。唯一動到 SQL 結果範圍的是 active_patient_count（見 §4-1），請專家確認。

## 1. 改了什麼

| 類別 | 筆數 | id |
| --- | --- | --- |
| update：補 `outputs`，加西元時間欄（HIS） | 21 | visit_count, first_visit_count, patient_count, registration_count, cancel_rate, appointment_show_rate, child_visit_count, chronic_rx_count, chronic_rx_rate, claimable_visit_count, clinic_session_count, branch_doctor_count, main_dx_visit_count, drug_rx_quantity, return_rate, net_receipts, copay_revenue, self_pay_revenue, registration_fee_revenue, refund_amount, drug_copay_amount |
| update：補 `outputs`（HIS，另外把 'now' 換成 `:as_of`） | 1 | no_show_rate |
| update：補 `outputs`（HIS，依病人建檔日） | 1 | new_patient_count（時間欄 reg_date，鍵 PTNO→patients） |
| update：`outputs`＋`:as_of` 視窗＋`additivity: snapshot` | 1 | active_patient_count |
| update：補 `outputs`（NHI，時間欄 CLFM） | 12 | claim_case_count, claim_total_points, claim_points, claim_amount, cut_points, approved_points, approved_amount, reduction_points, denial_points, appeal_points, chronic_case_count, appeal_success_rate |
| update：比率指標改成指引（定義補「compute 用法」，SQL 不變） | 3 | cut_rate, drug_cost_ratio, avg_fee_per_visit |
| update：concept 的 'now' 換成 `:as_of` | 2 | no_show, checked_in_not_seen |
| propose：新的分子、分母指標 | 3 | reviewed_cut_points（核刪率分子）、reviewed_claim_points（核刪率分母）、claim_drug_points（藥費占率分子） |

做法（B 級決策，可以還原）：
- **民國日期**：`roc_date` 的 base 是 date，compute 綁定的期間邊界是西元 `'2026-10-01'`，直接拿來和 `'1151001'` 比較會出錯。另外 `_date_positions` 只接受 `YYYY`，不接受 `YYY`。所以 HIS 指標的 SQL 多輸出一欄西元日期，`(CAST(SUBSTR(r.RGDT,1,3) AS INTEGER)+1911)||'-'||SUBSTR(r.RGDT,4,2)||'-'||SUBSTR(r.RGDT,6,2)`，欄名依時間欄是 visit_date、fee_date 或 reg_date，在 outputs 宣告成 `roc_date`（和 time_field 的型別相同，compute 才會認作時間欄）。原本的 RGDT、FEDT、PTRD 欄保留不動。
- **鍵欄**：HIS 只把 RGNO 宣告為 `visit_no`，經 registrations 接到院區、科別、醫師、病人，以及再走一段到 branches、departments、doctors、patients。BRCD、DPCD、DRID、PTNO 不宣告型別，否則每個維度都會多一條路徑，分組時都得加 via。例外：new_patient_count 用 PTNO（`patient_no`），drug_rx_quantity 另加 DGCD（`drug_code`），main_dx_visit_count 另加 ICCD（`icd10_code`）。NHI 只宣告 CLID（`claim_batch_id`）與 CLFM（`fee_ym`）。
- **比率**：avg_fee_per_visit 的分子、分母和既有指標完全相同（net_receipts 依 FEDT、visit_count 依 RGDT），所以不另外建指標。drug_cost_ratio 的分母就是 claim_total_points（CDTO，CLST<>'X'）。cut_rate 的分子、分母都只算 CLST='2'，和 cut_points、claim_points 的範圍不同，所以新建兩個指標。

## 2. 前後對照（compute 與用 query 手寫篩選的結果）

「前」是 MCP 實際執行 compute 的結果。「後」是在記憶體裡把草稿當成已核可（`Store(overrides)`，用的是同一份 Computer 程式），不寫任何檔案。草稿核可前，MCP 的 compute 只會用現行版本，所以只能這樣驗。「手寫」是用核可版 SQL 原文，以民國年或 CLFM 原生格式篩選期間（`query`，或用同一個 `run`）。

| 指標 | 期間 | 前（live compute） | 後（compute） | 手寫 query | 一致 |
| --- | --- | --- | --- | --- | --- |
| visit_count | 2026-10 | 錯誤：沒有時間欄 | 4,477 | 4,477 | ✓ |
| net_receipts | 2026-10 | 錯誤：沒有時間欄 | 1,375,933 | 1,375,933 | ✓ |
| drug_copay_amount | 2026-10 | 錯誤 | 57,590 | 57,590 | ✓ |
| child_visit_count | 2026-10 | 錯誤 | 300 | 300 | ✓ |
| chronic_rx_rate | 2026-10 | 錯誤 | 0.12661 | 0.12661 | ✓ |
| appointment_show_rate | 2026-10 | 錯誤 | 0.92405 | 0.92405 | ✓ |
| no_show_rate | 2026-10 | 錯誤 | 0.06806 | 0.06806 | ✓ |
| new_patient_count | 2026-10 | 錯誤 | 102 | 102 | ✓ |
| clinic_session_count | 2026-10 | 錯誤 | 1,495（01 701／02 426／03 390） | 1,495 | ✓ |
| branch_doctor_count | 2026-10 | 錯誤 | 24（01 10／02 8／03 9） | 24 | ✓ |
| return_rate | 2026-10 | 錯誤 | 0.81438 | 0.81438 | ✓ |
| claim_points | 2026-09 | 錯誤：沒有時間欄 | 1,852,964 | 1,852,964 | ✓ |
| claim_amount | 2026-09 | 錯誤 | 1,769,580.62 | 1,769,580.62 | ✓ |
| cut_points | 2026-09 | 錯誤 | 13,973 | 13,973 | ✓ |
| appeal_success_rate | 2026-09 | 錯誤 | 0.26984 | 0.26984 | ✓ |
| cut_rate（ratio_to） | 2026-09 | 錯誤：aggregate ratio 不支援 | 13,973／1,852,964＝0.0075409 | 0.0075409 | ✓ |
| cut_rate 累計（ratio_to） | 2026-06..10 | 錯誤 | 57,474／6,322,993＝0.0090897（10 月不在分母） | 0.0090897 | ✓ |
| drug_cost_ratio（ratio_to） | 2026-10 | 錯誤 | 677,235／2,480,500＝0.27302 | 0.27302 | ✓ |
| avg_fee_per_visit（ratio_to） | 2026-10 | 錯誤 | 1,375,933／4,477＝307.33 | 307.33 | ✓ |
| active_patient_count（不給 period） | 基準日 2026-12-01 | 1,961，但這只是全部期間的不重複病人數。資料剛好只有 2026-06～11，所以數字相同；資料一延伸到其他月份就會錯 | 1,961 | 1,961（專家值） | ✓ |

全部 38 個可加總或平均的指標都比對過（HIS 2026-10、NHI 2026-09），**38/38 一致**。分組也比對過：visit_count 依 registrations_brcd、avg_fee 11 月依院區、cut_rate 依 CLBR、new_patient_count 依 patients_ptbr（44／38／20，**原本「到不了」**），都和手寫 SQL 相同。另外確認可用：依 month 分組、compare（11 月比 10 月實收 +6.58%）、top（藥品、主診斷）。`evaluate` 15/15，`fly check --fast` 通過。

用法範例：`compute(metric=reviewed_cut_points, ratio_to=reviewed_claim_points, period="202606..202609", group_by=["claim_batches_clbr"])`、`compute(metric=net_receipts, ratio_to=visit_count, period="202611", group_by=["registrations_brcd"])`、`compute(metric=active_patient_count, group_by=["registrations_brcd"])`。

## 3. compute 還表達不了或不方便的地方（給 lead／tool）

1. **不支援民國日期格式**：time_bound、time_bucket 只認 `YYYY`。目前的變通方式是加一欄西元日期，但 SQL 的時間欄是轉換過的值，用不到索引，違反 D-037「欄位不套函式」的原則。另外宣告成 `roc_date` 型別、內容卻是西元，型別說明和內容對不上。建議 compute 支援民國格式（例如 format `RRRMMDD`，或在型別上設年份位移 1911）。
2. **維度走跨 Source 的表**：`Computer.dimensions` 沿鍵欄、關聯走時，不檢查表是不是在指標的 Source，所以 NHI 指標如果把 CDDR（doctor_id）、CDSN（visit_no）、CDPT（patient_no）宣告成型別，會在 nhi.db 裡 JOIN HIS 的表。我刻意沒宣告這些欄，所以 NHI 指標依醫師、科別分組只能用原始代碼欄（CDDR、CDDP），沒有名稱。
3. **院區、醫師名稱有多條路徑**：branches_brnm 等欄位從 RGNO 出發有 reg_branch、doctor_home_branch、patient_reg_branch 三條多對一路徑，要加 `via=["reg_branch"]`。院區分組建議用 `registrations_brcd`（代碼表有院區名，路徑只有一條）。NHI 的 branch_nhi_batch（1-n 到非鍵）被略過，列在 problems，屬於預期行為。
4. **比率指引仍是 `aggregate: ratio`**：compute 會拒絕，並提示改用 ratio_to。0/1 平均型的比率（cancel_rate、no_show_rate 等）可以直接用 compute 算。
5. **NHI 沒有 day 粒度**：CLFM 是 YYYY-MM。
6. **草稿無法用 compute 驗證**：compute 只用核可版，所以本輪的「後」只能在記憶體裡模擬。核可後請用 MCP compute 重跑 §2 表格中的幾列抽查。

## 4. 核可人請注意

1. **active_patient_count**：原本 SQL 沒有 6 個月的時間視窗，視窗只寫在定義裡。現在用 `:as_of` 寫進 SQL（最近 6 個完整月，不含 `:as_of` 所在月），並改成 `snapshot`：compute 不給 period 就得到目前的活躍病人數，不能依 month 分組。要算其他基準日，用 query 把 `:as_of` 換成該日。這是讓 SQL 符合既有定義，請專家確認。以目前資料（1150601～1151130）來看，結果和改之前相同。
2. 每個指標都多了一個輸出欄，SQL 明細結果會變（彙總數值不變）。核可時，被驗收題用到的指標可能要加 `accept_change=true`。
3. no_show_rate、no_show、checked_in_not_seen 改用 `:as_of`。目前資料到 2026-11-30，結果和改用 'now' 之前相同（14,558 筆預約都早於基準日）。
4. 新的 3 個 NHI 指標沒有驗收題保護（驗收題目前只支援一個 Source，見專家紀錄 §5-3）。

# 15 個存量指標 snapshot_mode 獨立複核（D-127 第 2 項）

**結論：15 個宣告全部同意（宣告與 SQL 的實際寫法一致，15/15 手算期末值與 compute 相符）；但 core 的 `ar_balance`、`overdue_ar` 兩個指標的 SQL 用「目前的已沖金額」ta031，算過去的期末會失真（10/31 實際應收 7,818 萬，compute 給 2,138 萬或 5,628 萬），建議改 SQL 用收款明細依 `:as_of` 回推，`ar_balance` 改完後宣告改成 `as_of`。**

複核者：獨立 agent（沒參與建置或核可），2026-12-06。只讀語意包、docs、schema_only、mock；沒改語意包、src、測試。

| 指標 | 宣告 | 我的判斷 | 依據一句話 | 手算 vs compute | 同意？ |
| --- | --- | --- | --- | --- | --- |
| core.ar_balance | event | event（照現行 SQL） | acrta 一列＝一張結帳單（事件），SQL 沒有 `:as_of`；值 ta029−ta031 是**目前**未收 | 目前：83,888,868 ＝ 83,888,868；`..2026-10-31`：56,276,724 ＝ 56,276,724 | 同意宣告；**建議改 SQL**（見下 1） |
| core.overdue_ar | as_of | as_of | 結帳單是事件，SQL 用 `:as_of` 算逾期天數、篩到期日 | 今天：38,746,354.50 ＝ 38,746,354.50；2026-10：20,555,913 ＝ 20,555,913（照現行 SQL） | 同意宣告；**建議改 SQL**（見下 1） |
| clinic.active_patient_count | as_of | as_of | OPRG 一列＝一次掛號（事件），SQL 依 `:as_of` 取前 6 個完整月 | 12/05：1,961 ＝ 1,961；2026-10（4～9 月）：1,705 ＝ 1,705 | 同意 |
| insurance.inforce_policies | as_of | as_of | 保單一列＝一張保單（簽單、生效、到期、退保日都是事件日），SQL 用 `:as_of` 篩出那天有效的 | 10/31：19,072 ＝ 19,072 | 同意 |
| insurance.outstanding_reserve | as_of | as_of | clm_rsv_hist 一列＝一次準備調整（事件），SQL 依 `:as_of` 取每案最後一筆 | 10/31：79,823,900 ＝ 79,823,900 | 同意 |
| insurance.unearned_premium | as_of | as_of | 保單險種／批改一列＝一筆簽單或批改（事件），SQL 依 `:as_of` 算剩餘期間比例 | 10/31：246,083,809.53 ＝ 246,083,809.53 | 同意 |
| saas.mrr | last | last | SQL 用 generate_series 產生台北月底，每列＝某月底的狀態（版本表是 SCD2 區間） | 10/31：9,750,089.89 ＝ 9,750,089.89；2026Q3 ＝ 9/30（9,261,170.61） | 同意 |
| saas.arr | last | last | 同 mrr（×12） | 11/30：123,647,176.62 ＝ 123,647,176.62 | 同意 |
| saas.mrr_local | last | last | 同 mrr（原幣） | 11/30 JPY：162,854,440.27 ＝ 162,854,440.27 | 同意 |
| saas.paid_seats | last | last | 同 mrr，取 core 的 quantity | 10/31：142,765 ＝ 142,765；2026Q3 ＝ 9/30（135,637） | 同意 |
| saas.paying_customers | last | last | 同 mrr，每月底 MRR>0 的母公司 | 10/31：1,500 ＝ 1,500 | 同意 |
| saas.nrr_base_mrr | last | last | 時間欄 month_end 由月底快照推出，每列＝某月底世代的狀態 | 2026-11：6,812,162.54 ＝ 6,812,162.54 | 同意 |
| saas.nrr_current_mrr | last | last | 同上 | 2026-11：7,119,275.21 ＝ 7,119,275.21 | 同意 |
| saas.accounts_receivable | last | last | 月底快照：每列＝某月底仍未付的發票（付款、折讓都依快照時點回推） | 11/30：9,434,860.64 ＝ 9,434,860.64 | 同意 |
| saas.deferred_revenue | last | last | 月底快照：每列＝某月底仍未攤完的發票明細 | 11/30：54,199,008.33 ＝ 54,199,008.33 | 同意 |

factory 語意包沒有存量指標（`additivity: snapshot` 為 0 個）。

**宣告換掉會怎樣（反證，只在記憶體改宣告，不寫檔）**：as_of 的 5 個改成 event，期末值全錯（inforce 10/31 19,072 → 1,675；未決 7,982 萬 → 2,609 萬；活躍病人 1,705 → 0）；last 的改成 event，季度會把 3 個月底相加（mrr 2026Q3 926 萬 → 2,696 萬；paid_seats 13.6 萬 → 39.5 萬）；mrr 改成 as_of 則 1.49 億。`ar_balance` 改成 as_of 被拒（SQL 沒有 `:as_of`）。所以現行宣告都是唯一算對（或唯一可用）的選項。

**給 lead 的建議（走治理流程）**
1. `ar_balance`／`overdue_ar` 的期末口徑：acrta.ta031 是**現在**的已沖金額（1,248 張確認的結帳單，ta031 都等於全部收款沖帳明細合計），所以過去期末會把期末之後才收的錢先扣掉。mock 有收款日（acrtk.tk003）與沖帳明細（acrtl），回推得到真的期末數：
   - 10/31 應收餘額：真值 **78,175,634.25**；compute `period=2026-10` 給 21,383,853.75（只算 10 月結帳的單）；`..2026-10-31` 給 56,276,724（10/31 前結帳、現在仍未收）。
   - 10/31 逾期應收：真值 **34,245,744.75**；compute `period=2026-10` 給 20,555,913。
   - 建議：SQL 改成 `ta029 − Σ 收款日 ≤ :as_of 的 acrtl.tl007`（只算 tk020='Y'）且 `ta003 ≤ :as_of`；`ar_balance` 改完後 `snapshot_mode: as_of`，`overdue_ar` 維持 as_of。現有驗收題（Q08、Q19、Q20 都問「目前」）數字不變。
2. 文件與實作不一致：`docs/semantic-guide.md` 存量段寫 event 模式的 period「篩的是事件日（10/31 以前結帳、現在仍未收）」，但 `period=2026-10` 實際只篩 10 月（cur_from 20261001）；要「10/31 以前」得給 `..2026-10-31`。改完第 1 點後這段可刪或改寫。
3. 小事（不影響模式判斷）：saas 的 arr、deferred_revenue、paid_seats、paying_customers、nrr_base_mrr、nrr_current_mrr 的快照上限用資料庫 `now()`，mrr、mrr_local、accounts_receivable 用 `:as_of`；SEMANTIC_TODAY 與資料庫時鐘不同時，前者可能多一個或少一個月底。建議統一用 `:as_of`。

**方法**：每個指標讀 description／definition、sql、time_field、outputs、相關 table 的 grain、各領域 docs（collection_sop、underwriting_claims_handbook、finance_handbook）。手算由 SQL 以外的寫法獨立重做（診所、保險、SaaS 用 Python 逐列算；ERP 用另寫的 SQL）。資料：診所 his.db（唯讀）、ERP erp_mock、SaaS saas_mock（唯讀）、保險由 `build_insurance.py` 重建到 scratchpad 與自建 PG 庫 `review15_claims`（policy.db 與 repo 的相同）。compute 用 `semantic_mcp.compute.Computer`，SEMANTIC_TODAY＝2026-12-01（診所 2026-12-05）。scratch（不進 repo）：/tmp/claude-0/s/631035345649/scratchpad/review15/（run.py、ins_hand.py、saas_hand.py）。

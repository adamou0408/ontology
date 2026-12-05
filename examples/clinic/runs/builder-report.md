# 診所語意包 builder 報告（clinic，從空白建置）

建置身分：builder｜今天：2026-12-05｜全部經 MCP propose/update，205 筆草稿待核可｜`gaps()` = 0

## 1. 提出的物件

| 種類 | 數量 | id |
| --- | --- | --- |
| source | 2 | his（門診 HIS）、nhi（健保申報） |
| document | 1 | clinic_sop（作業手冊第 4 版，已填 sha256） |
| semantic_type | 13 | roc_date, iso_date, fee_ym, visit_no, patient_no, doctor_id, branch_code, nhi_hosp_code, dept_code, nhi_dept_code, icd10_code, drug_code, claim_batch_id |
| codeset | 20 | branch, nhi_hosp, dept, nhi_dept, reg_status, reg_way, session, first_visit_flag, patient_kind, test_flag, sex, fee_type, dx_main_flag, rx_pay_type, doctor_status, claim_type, claim_status, case_type, review_type, review_reason |
| table | 14 | 10 張 HIS 表（BRMA DPMA DRMA PTMA ICMA DGMA OPRG OPDX OPRX OPFE）＋ 4 張 NHI 表（CLHD CLDT CLRV PVMA） |
| field | 84 | 全部 84 個實體欄位，`<table>_<column>` |
| relation | 20 | 表內 JOIN、跨系統 visit_claim（RGNO↔CDSN）、branch_nhi_batch（BRNH↔CLBR）、dept_nhi_dept（DPNH↔CDDP）、batch_point_value（CLFM↔PVYM）等 |
| metric | 30 | HIS：visit_count 門診人次、first_visit_count 初診人次、new_patient_count 新病人數、patient_count 就診病人數、registration_count 掛號數、cancel_rate 掛號取消率、no_show_rate 爽約率、return_rate 回診率、chronic_rx_count 慢箋張數、main_dx_visit_count 主診斷人次、claimable_visit_count 應申報人次、drug_rx_quantity 藥品處方量、net_receipts 實收金額、self_pay_revenue 自費收入、copay_revenue 部分負擔收入、registration_fee_revenue 掛號費收入、refund_amount 退費金額、avg_fee_per_visit 平均每人次費用。NHI：claim_case_count 健保申報件數、claim_total_points 合計點數、claim_points 申報點數、claim_amount 健保申報金額、cut_points 核刪點數、cut_rate 核刪率、approved_points 核定點數、approved_amount 核定金額、reduction_points 核減點數、denial_points 整件核刪點數、appeal_points 申復補付點數、chronic_case_count 慢性病案件數 |
| concept | 8 | test_patient 測試病歷、no_show 爽約、checked_in_not_seen 報到未看診、self_pay_patient 自費身分病人、missed_claim 漏報、withdrawn_batch 撤回批次、cross_branch_support 跨院支援看診、active_doctor 在職醫師 |
| rule | 8 | exclude_test_patients（sql_any：PTFG）、completed_visits_only（RGST='2'）、exclude_withdrawn_batches（CLST<>'X'）、apply_point_value（PVVL）、fees_by_charge_date（FEDT）、claim_scope_insured（PTKD IN ('1','2')）、branch_by_visit_site、date_formats（後兩條只有文字、沒有 sql_any） |
| function | 4 | his_claimable_visits(fee_ym) → nhi_claim_lines_by_visit(visit_no)（找漏報）；nhi_cut_cases(fee_ym) → his_visit_details(visit_no)（核刪案件連回 HIS 的醫師／診斷） |
| shortcut | 1 | branch_monthly_report 院區月報 |

我把規則都設成「已核可」，在本機模擬檢查規則覆蓋（store._check_rule_coverage），沒有違規：每個受規則約束的 SQL 都含規則要求的條件。

## 2. SOP 和資料對不上的地方

| SOP | 資料實際情況 | 處理方式 |
| --- | --- | --- |
| §2.2 取消的系統代碼是 **X** | OPRG.RGST 沒有任何 X；取消是 **C**（1,633 筆）。CLHD.CLST 才有 X（撤回批次） | codeset、cancel_rate 用 C；不是什麼（not_）寫明不要用 X |
| §1 竹北院沒有內科 | 竹北從 2026-09 起有內科（DR0124 何宗霖由信義調竹北，969 人次）；另外板橋有信義醫師支援的骨科，竹北有信義醫師支援的皮膚科與板橋醫師支援的小兒科 | DRMA.BRCD 是醫師「目前」的院區，所以院區統計規定用 OPRG.BRCD |
| §4 慢箋張數＝給藥日數 28 天的處方 | 健保案件分類 CDCT='04'（慢性病）的件數比 HIS 的 28 天處方多約 40%：04 還包含青光眼 Latanoprost、骨鬆 Alendronate 單一用藥、給藥日數 0 的案件。HIS 沒有可以穩定重現 04 的條件 | 慢箋照 SOP 算（HIS，RXDY=28 且健保給付，每人次一張）；另外建 chronic_case_count，並在兩邊的不是什麼（not_）互相說明 |
| §3.1 藥品部分負擔：藥費超過 100 點收 20%，上限 200 | 實際是藥費 **≥100** 就收，而且 20% 之後**無條件捨去到 10 元**（例：藥費 160 → 30、100 → 20） | 只寫在報告；指標直接用記錄下來的金額 |
| §2.3、§2.4、§5.4 | 和資料一致：RGFV 初診不會在同科重複；自費身分與測試病歷都沒有被申報；CDTO 與 CDAP 的算式全部成立；申報的科別、院區、日期、病人、醫師全部對得上 HIS | — |
| §5.1 撤回、批次狀態 | SOP 沒有提到批次狀態與撤回；資料有 CLST 1／2／X。Q00009（板橋 2026-08）撤回後以 Q00010 重送，917 件完全重複 | 新增 exclude_withdrawn_batches 規則 |
| §2.2 沒有「報到後未看診」 | 441 筆看診日已過仍是 RGST='1'，有掛號費、沒有診斷、沒有退費 | 建 checked_in_not_seen 概念：不算人次、不算爽約，掛號費算實收 |

## 3. 我解決不了、要請專家確認的疑點

1. **RGWY 2／3**：1＝現場是從資料推出來的（現場掛號的「預約」狀態只出現在測試病歷）。2＝網路、3＝電話是我的推測。RGSN 1／2／3＝上午／下午／夜診，PTSX 1／2＝男／女，也都是推測。
2. **爽約率的分母**：我照 SOP 字面，用全部網路與電話預約，包含後來取消的。如果應該排除取消（C），比率會變高。
3. **申復補付日期晚於今天**：57 筆 RVTP=3，日期在 2026-12-06 到 2027-01-23 之間，合計 4,954 點。我照 SOP 把它們都算進去扣掉；如果「還沒到日期就不生效」，核刪點數與核刪率要加上條件 `RVDT <= 今天`。
4. **核刪率的分母範圍**：我只用審查完成的批次（CLST='2'）；2026-10 批次還在審查中，所以 10 月沒有核刪率。
5. **新病人**：照 SOP 用建檔日 PTRD；約 90 位新病人建檔當天沒有看診完成（取消、爽約，或之後才看）。要不要改成必須有看診完成？
6. **病人身分別 PTKD** 只有主檔上的目前值，沒有每次看診的身分。如果病人改過身分，應申報人次與部分負擔分析會有誤差。
7. **審查理由代碼 RVRS** 沒有對照表；0101、0115、0302（核刪）與 0201、0203、0310、0412（核減）的意義不知道。
8. **漏報**：2026-06 到 10 共 159 件。2026-11 還沒到申報期限，所以不算漏報。補報只有一批（信義 2026-07，40 件），所以 06–10 月還有 159 件沒補。
9. **同日同科重複看診**：有 1,458 對同病人同日同科都看診完成，也各自申報。我把它們當成正常的不同人次；如果其實是重複掛號，人次會高估。
10. **「業績」一詞**：SOP §1 說「院區業績」，但沒有說是人次還是實收，所以我沒有把「業績」設成任何指標的同義詞。
11. **回診率**：「30 天內」我解釋成看診日之後第 1 到第 30 天，不含當天。11 月的觀察期不足 30 天，回診率會偏低。
12. **取消也有收費紀錄**：834 筆取消（C）的掛號有一筆金額 0 的掛號費紀錄。不影響金額，但會影響收費筆數。

## 4. 工具問題

- `evaluate()`：builder.yaml 沒有任何驗收題、package 又有兩個 Source 時，回傳 gold_ok=false，錯誤是「有多個 Source，請用 source 參數指定」。看起來驗收題的執行不支援多個 Source（或題目缺 source 欄位）。依指南，approve 在驗收題跑不了的時候一律拒絕，所以核可可能會被這個問題擋住。
- `query`：不支援跨資料庫（不能 ATTACH），所以 HIS↔NHI 要分兩次查詢。函式 fanout 只會執行已核可的函式，核可前無法端到端測試。
- `query` 的 limit 上限是 10000 列，大表要分月查。
- 命令列參數有長度上限，把很長的 IN 清單塞進 tools/mcp_call.py 的參數會失敗（Argument list too long）。這是 shell 的限制，不是 server 的問題。
- `profile` 的抽樣也是最多 10000 列：OPRG、OPFE、CLDT 的 top 值只來自前 10000 列，例如 OPRG 的日期範圍看起來只到 1150824，實際到 1151130。
- business 層名稱不能撞名，代碼值的名稱與同義詞也算在內。所以「部分負擔」「自費」「初診」「取消」「測試病歷」這些詞被 codeset 用掉後，指標與概念必須取別的名稱。這是設計如此，但建置時要先規劃好用詞。

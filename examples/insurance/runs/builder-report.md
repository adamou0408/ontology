# 建置報告：insurance 語意包（安和產險：核心保單系統＋理賠系統）

2026-12-06 從空白建置（SEMANTIC_TODAY=2026-12-01），身分 `builder`；所有語意物件都經 MCP `propose`／`update` 寫入。
只有兩個 Source 由 `steward` 核可；其餘全部是 **draft**，等專家審。
例外（MCP 做不到的檔案操作）：建 `semantics/insurance/package.yaml`（`approvals_required: 1`）、把手冊複製到 `semantics/insurance/docs/`、寫 `eval/builder.yaml`。

## 1. 各類數量

| 種類 | 數量 | 狀態 |
| --- | --- | --- |
| source | 2（`policy` SQLite、`claims` PostgreSQL） | approved（steward） |
| document | 1（`uw_claims_handbook`，sha256 自動算） | draft |
| semantic_type | 12 | draft |
| codeset | 20 | draft |
| table | 16（兩個資料庫的每一張表） | draft |
| field | 98（每一個欄位；`gaps()` = 0，describe_source 未定義欄位 0） | draft |
| relation | 18（16 個同庫 n-1，2 個跨系統 n-1） | draft |
| rule | 11（全部有 `sql_any`） | draft |
| concept | 6 | draft |
| metric | 19 | draft |
| **合計** | **203**（pending 201） | |

驗收題 `eval/builder.yaml`：B01–B16，每題有 `source`、gold、naive，16 題的 naive 結果都和 gold 不同（見第 6 節）。
正式語意包 `evaluate()` = **0/16**（指標都是 draft）。把全部物件改成 approved 的**模擬副本**（scratchpad，不是正式語意包）：`evaluate()` = **16/16**，19 個指標都用 compute 實際算過。

## 2. 建了什麼

**共通口徑**
- 測試件：保單系統排除 `業務員代號 TEST%` **與** `建檔來源 = 'UAT測試'`（557 張）；理賠系統排除 `tst_flg='Y'`（78 件，正好是測試保單的案件）。
- 重複報案（`dup_of_clm` 有值，157 件）不算任何件數與金額。
- 保費＝100% 全額 × `本公司承保比例/100`；理賠金額已是本公司部分（推論，見第 4 節）。
- 未決準備取每案在基準日以前最後一筆：`ORDER BY rsv_dt DESC, rsv_seq DESC`（`rsv_id` 不依時間）。
- 「今天」一律 `:as_of`；存量型指標（未滿期保費、未決準備、有效保單）用「事件日＋:as_of」，compute 給 period 時取期末。

**指標（19）**：每個都有 outputs、time_field、definition、not_、examples、中英文別名、basis。

| 類別 | 指標 | 系統 | additivity | 模擬值 |
| --- | --- | --- | --- | --- |
| 保費 | `written_premium` 簽單保費 | policy | additive | 2026-10：32,460,128 |
| | `earned_premium` 已賺保費（逐日攤提，月列） | policy | additive | 2025：129,138,529 |
| | `unearned_premium` 未滿期保費 | policy | snapshot | 2026-10 底：246,083,810 |
| | `retained_written_premium` 自留簽單保費 | policy | additive | 2026-11：21,849,778 |
| | `retained_earned_premium` 自留已賺保費 | policy | additive | 2025：93,072,407 |
| 件數 | `issued_policies`（新契約／續保）、`inforce_policies`（snapshot）、`cancelled_policies` | policy | | 2025 新契約 11,758；10/31 有效 19,072 |
| 理賠件數 | `reported_claims`、`claim_count`（出險，不含撤案）、`withdrawn_claims`、`closed_claims` | claims | additive | 2026 報案 2,761；撤案率 5.18% |
| 週期 | `claim_cycle_days`（avg） | claims | | 2026-11 結案 97.4 天 |
| 金額 | `paid_losses`、`claim_expenses`、`recoveries`、`outstanding_reserve`（snapshot） | claims | | 11 月已付 18,077,500；10 月底未決 79,823,900 |
| 已發生 | `incurred_losses`（事故年度）、`retained_incurred_losses` | claims | additive | AY2025：83,078,800 |

恆等式核對：截至 2026-12-01 簽單保費 694,186,428 ＝ 已賺 450,792,900 ＋ 未滿期 243,393,528。

**損失率（跨系統）**：compute 的 `ratio_to` 只能同一個 Source，所以寫成概念 `loss_ratio`，說明分兩次 compute 再相除。
例：2025 整體 83,078,800 ÷ 129,138,529 ＝ 64.3%；2025 任意車險 70,023,800 ÷ 102,044,002 ＝ 68.6%（B14、B15 各驗一半）。
撤案率在同一 Source，可直接 `compute(withdrawn_claims, ratio_to=reported_claims)`。

**規則（11）**：`exclude_test_policies`、`exclude_test_claims`、`exclude_duplicate_claims`、`premium_company_share`、`losses_exclude_expenses`、
`recoveries_received_only`、`latest_reserve_by_date_seq`、`ri_by_underwriting_year`、`claim_count_excludes_withdrawn`、`inforce_by_dates`、`voluntary_auto_excludes_compulsory`。

**概念（6）**：`voluntary_auto` 任意車險、`test_policy` 測試保單、`renewal_policy` 續保保單、`open_claim` 未結案件、`loss_ratio` 損失率、`claim_withdrawal_rate` 撤案率。

**維度**：保單指標輸出 `policy_no`（→保單→業務員通路／單位、被保險人、共保註記）與 `coverage_code`（→險種：商品別、強制險註記）；
理賠指標輸出 `clm_no`（→案件→險種、出險原因、巨災事件、理賠科、出險縣市）。

## 3. 手冊與資料不一致（語意以資料為準，各物件已寫明）

1. **再保自留比例過時**：手冊 §4 只有 2025 年度；`再保合約` 2026 年度 CA11 70→60%、CA21 70→65%、FR01 50→40%。
2. **UAT 測試件**：手冊只說 TEST 開頭業務員；另有 180 張 `建檔來源='UAT測試'`，掛真實業務員代號，保費多為 999999，判斷為測試件並排除。
3. **重複報案**：手冊沒提；157 件 `dup_of_clm` 有值（153 件 DUP 註銷結案、4 件還在處理中），全部排除。
4. **未決準備的排序**：手冊說「最後一筆」；`rsv_seq` 只是同日序號（幾乎都是 1），`rsv_id` 不依時間順序。
5. **「自始註銷」說明不可信**：非測試件有 956 筆說明寫自始註銷，其中 47 筆的批改生效日不是保單生效日，金額是按日比例。
6. **保單狀態是現況**：10/31 依日期有效 19,072 張，狀態欄「有效」20,688 張（含測試、含 10/31 後才生效的）。
7. **共保只講保費**：`簽單保費` 存 100% 全額（EQ01 每 150 萬保額的保費在共保與非共保件相同）；理賠金額在共保件約為非共保件 × 承保比例，推論已是本公司部分。
8. **EQ01 保費不固定 1,350**：每 150 萬保額 1,282–1,457 元；社區大樓保額可到 9,000 萬。
9. **追償狀態**：手冊沒寫 `rcv_sts`；只算 RCV（PND 進行中 115+11 件、CXL 取消 47 件不算）。
10. **結案後仍有付款**：694 筆付款日晚於結案日（多為理賠費用 EXP）。

## 4. 待專家確認（編號）

1. UAT測試建檔的 180 張保單是否確定排除？
2. 自留比例的年度歸屬：目前用**保單簽單年度**（保單號碼第 3–6 碼）；要改成生效年度、會計年度或事故年度嗎？（462 張 2025 簽單、2026 生效）
3. 理賠金額是否已是本公司部分（共保件不必再乘承保比例）？
4. `retained_incurred_losses` 的自留比例是抄進 SQL 的 VALUES（跨資料庫無法 JOIN），合約表改版要同步。可接受嗎？還是暫不提供自留損失率？
5. `issued_policies` 排除自始註銷（退保日＝生效日）；要算進簽發件數嗎？
6. 出險件數依**事故日**歸屬、含不賠結案（NIL）、含處理中；對嗎？
7. 理賠週期：起點用報案日、只算 PAID／NIL 結案、依結案日歸屬期間；手冊沒有定義。
8. 已發生賠款只做事故年度口徑（評估日＝今天），沒有曆年制已發生（當期付款＋準備變動）；沒有 IBNR。需要曆年制嗎？
9. 進行中追償（PND）不扣減已發生賠款；精算是否要用預估可回收金額？
10. 已賺保費以「月」為最細粒度；回溯生效的批改（4,399 筆批改生效日早於簽單日）會改寫過去月份的已賺保費。要不要依批改簽單日當期認列？
11. 未滿期保費含已簽單、尚未生效的保單（整筆未滿期）。
12. 4 件處理中但已標重複報案的案件，其準備是否也排除（目前排除）？
13. 任意車險 KPI 是否只看 CA11、CA12、CA21、CA31（EQ01、FR01 不涉及）？「車險整體」含 CA01。

## 5. 工具問題（通用缺陷，未改程式）

1. **`sql_any` 去表別名只認 ASCII 識別字**：`p.本公司承保比例` 不會變成 `本公司承保比例`，`x.premium` 會。所以跨兩個欄位的片段（`業務員代號 NOT LIKE 'TEST%' AND 建檔來源 <> 'UAT測試'`）比對失敗。只好在 `sql_any` 另寫帶 `p.` 的版本；gold 也得用同樣的別名。中文欄名的 SQLite／MSSQL 語意包都會遇到。
2. **跨 Source 比率不能用 compute**：`ratio_to` 必須同一個 Source，所以損失率（理賠系統÷保單系統）要分兩次 compute 再手算，沒有關卡保護。驗收題也只能各驗分子、分母。
3. **跨 Source 無法 JOIN**：自留已發生賠款只能把再保合約表抄進 SQL。
4. **compute 只用核可物件**：草稿指標不能試算，只能另建一份全部核可的模擬副本測 compute 與 evaluate。
5. **存量「期末」模式靠輸出欄名推斷**：頂層 SELECT 的時間欄必須直接引用與 time_field **同名的實體欄**才是「事件日＋:as_of」模式；頂層是 UNION，或欄名別名不同時，會變成「只取最後一個快照日」，而且沒有警告。只好把輸出欄命名為 `簽單日`、`生效日`。
6. **代碼名稱與業務用語共用命名空間**：不同代碼表的「退保」「撤案」等名稱會互撞，只能加前綴（批改：退保、理賠狀態：已撤案、準備：撤案歸零）。
7. **自我關聯會造成多條路徑**：`前保單號碼→保單`、`dup_of_clm→clm_hdr` 一宣告，業務員、險種等維度就有兩條路徑，必須用 `via`；所以這兩條沒宣告成 relation，只寫在欄位說明。
8. **query 回應過大時只回 50 列樣本**：用 LIMIT／OFFSET 分頁時，要看 `truncated` 才知道，否則會誤判已取完（我第一次分頁拿到 50 列就停了）。
9. **建語意包資料夾與文件檔只能直接寫檔**（package.yaml、docs/），沒有 MCP 工具。
10. **`mcp_call.py` 每次呼叫都啟動一次 server**（數秒）；改用單一 session 的批次 client（`scratchpad/ins_builder/client.py`）。

## 6. 驗收題（eval/builder.yaml）

| 題 | 指標 | gold | naive（錯在哪） |
| --- | --- | --- | --- |
| B01 | 簽單保費 2026-10 | 32,460,128 | 45,217,544（總保費：含測試、100%、無批改） |
| B02 | 已賺保費 2025 | 129,138,529 | 418,117,424（簽單保費） |
| B03 | 未滿期保費 10 月底 | 246,083,810 | 640,235,703（狀態有效的總保費） |
| B04 | 自留保費 2026-11 | 21,849,778 | 33,958,345（手冊 2025 比例、沒乘承保比例、漏 UAT） |
| B05 | 10/31 有效保單 | 19,072 | 20,688（狀態欄） |
| B06 | 2025 新契約件數 | 11,758 | 12,423（含續保、測試、自始註銷） |
| B07 | 已付賠款 2026-11 | 18,077,500 | 18,767,100（含理賠費用、測試） |
| B08 | 未決準備 10 月底 | 79,823,900 | 236,352,500（MAX(rsv_id)） |
| B09 | AY2025 已發生賠款 | 83,078,800 | 229,314,900（曆年付款＋準備歷程加總） |
| B10 | 2026 報案件數 | 2,761 | 2,911（含測試、重複） |
| B11 | 2026 撤案率 | 0.0518 | 0.0524（分母用出險件數） |
| B12 | 11 月理賠週期 | 97.4 | 90.0（含撤案、重複報案） |
| B13 | 2026 追償殘值收回 | 14,847,600 | 22,376,000（含 PND、CXL） |
| B14 | AY2025 任意車險已發生（損失率分子） | 70,023,800 | 83,780,700 |
| B15 | 2025 任意車險已賺（損失率分母） | 102,044,002 | 356,048,999 |
| B16 | 2025 車險出險件數 | 1,107 | 1,197（依報案日、含撤案） |

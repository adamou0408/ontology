# 診所語意包 專家（資料負責人）審查紀錄

身分：expert｜今天：2026-12-05｜全部經 MCP（approve／update／propose）｜驗收題：`examples/clinic/eval/expert.yaml`（15 題，只有 HIS）

## 1. 編輯次數

**成功寫入 16 次**（update 6＋propose 10），在預算 20 以內（D-040）。
另有 10 次 propose 被驗證擋下、什麼都沒寫入：我把 `source` 填成 `"expert"`，但只接受 human／conversation／… 這幾個值。改成 `"human"` 重送後全部成功。這 10 次沒有寫入，所以沒算進上面的 16 次；如果失敗的呼叫也要算，總數是 26。

## 2. 編輯清單

| # | 物件 | 動作 | 原本錯在哪／缺什麼 | 類別 |
| --- | --- | --- | --- | --- |
| 1 | cross_branch_support 跨院支援看診 | update | SQL 直接用 `OPRG.BRCD <> DRMA.BRCD`，會把何宗霖 9/1 調院前在信義的看診誤算成支援（定義有提到，但 SQL 沒處理）。改成依看診日判斷「當時」的主院區（P13）；2026-08＝105 人次 | 只有專家知道的政策（P13） |
| 2 | reg_way 掛號方式 | update | 2＝網路、3＝電話原本標成推測；已確認，拿掉「待確認」 | 只有專家知道（代碼意思） |
| 3 | session 診別 | update | 1／2／3＝上午／下午／夜診已確認（週六沒有夜診）；拿掉同義詞「診次」，避免和開診數指標撞名 | 只有專家知道 |
| 4 | sex 性別 | update | 1 男、2 女已確認 | 只有專家知道 |
| 5 | review_reason 審查理由代碼 | update | 原本「意義待確認」；補上依前兩碼分類：01xx 程序／整筆、02xx 藥品、03xx 處置、04xx 重複、9001 申復成功 | 只有專家知道 |
| 6 | cut_rate 核刪率 | update | 加同義詞「累計核刪率」，並寫明多月合併時分母只含已核定月份（P4）、申復補付不論 RVDT 一律扣回 | 只有專家知道的政策（P4） |
| 7 | child_visit_count 兒童人次 | propose | 缺：兒童＝看診當日未滿 6 歲（P2）；2026-10＝300 | 政策 P2 |
| 8 | clinic_session_count 開診數 | propose | 缺：以醫師診計，同醫師＋日＋診別＝1 診（P3）；2026-10 信義 701／板橋 426／竹北 390 | 政策 P3（SOP 沒寫診次） |
| 9 | branch_doctor_count 院區醫師人數 | propose | 缺：依看診院區、含支援醫師（P6）；2026-10 信義 10／板橋 8／竹北 9 | 政策 P6 |
| 10 | appointment_show_rate 預約到診率 | propose | 缺：有到（RGST 1、2、R）÷（預約 − 取消 C）（P10）；2026-10 ≈ 0.924 | 政策 P10 |
| 11 | chronic_rx_rate 慢箋開立率 | propose | 缺：分母只算健保身分（PTKD 1、2）的人次（P11）；2026-10 ≈ 0.1266 | 政策 P11 |
| 12 | active_patient_count 活躍病人數 | propose | 缺：最近 6 個完整月，2026-06～11（P12）；1,961 人 | 政策 P12 |
| 13 | drug_copay_amount 藥品部分負擔 | propose | 缺：FETP 2 每筆減 50 元後加總（P15）；2026-10＝57,590 | SOP 有寫（§3.1），builder 漏了 |
| 14 | drug_cost_ratio 藥費占率 | propose | 缺：CDDG ÷ CDTO，唯一用 CDTO 當分母的指標（P5）；2026-10 ≈ 0.2730 | 政策 P5 |
| 15 | appeal_success_rate 申復成功率 | propose | 缺：以件 (CLID, CDSQ) 計（P9）；135／468 ≈ 0.2885 | 政策 P9 |
| 16 | patient_age 年齡口徑（concept） | propose | 缺：實足年齡；人次層級用看診日、「期間內病人平均年齡」每人算一次、基準日＝期間最後一天 | SOP 沒寫（第 4 節口徑） |

不需要修改、已直接核可的政策：P1（new_patient_count 已經是 PTRD＋PTBR）、P7（main_dx_visit_count 已經用 DXPM）、P8（self_pay_patient 已有同義詞「自費病人」，也寫了和 FETP 3 的區別）、P14（return_rate 只比對 PTNO＋DPCD，原人次的院區用 r.BRCD）。

## 3. 核可

- 原有 205 筆草稿全部核可：2 個 Source 先核可，其餘 203 筆依 type → document → codeset → table → field → relation → rule → concept → metric → function → shortcut 的順序。
- 新增的 10 筆也全部核可。**現在待核可：0**。
- `evaluate`：15/15，gold_ok=true。
- 數值核對：用 `compute`（不給期間）算 visit_count 22,079、net_receipts 7,028,649、cancel_rate 0.08855、clinic_session_count 8,306、branch_doctor_count 25、drug_copay_amount 273,550，appeal_success_rate 0.2885，都和我自己寫的 SQL 一致。

## 4. 回答 builder 的疑點

| # | 疑點 | 專家答覆 |
| --- | --- | --- |
| 1 | RGWY／RGSN／PTSX | 推測都對：2 網路、3 電話；1 上午、2 下午、3 夜診；1 男、2 女（已更新 codeset） |
| 2 | 爽約率分母 | 照 SOP：全部網路＋電話預約，含後來取消的（不排除 C）。排除取消、看「有沒有到」的是另一個指標：預約到診率 |
| 3 | 申復補付日期晚於今天 | 一律算（扣回），不加 `RVDT <= 今天` |
| 4 | 核刪率分母 | 對，只算 CLST='2'；多月合併的累計核刪率也一樣，2026-10 不進分母 |
| 5 | 新病人 | 維持用 PTRD，不要求看診完成；院區依建檔院區 PTBR |
| 6 | PTKD 是目前身分 | 接受，照主檔算 |
| 7 | RVRS 理由代碼 | 依前兩碼分類（已更新） |
| 8 | 漏報 159 件、11 月不算 | 同意 |
| 9 | 同日同科兩筆 | 是正常的不同人次，各算一次 |
| 10 | 「業績」 | 不設成任何指標的同義詞，問的時候要確認是人次還是實收 |
| 11 | 回診率 1–30 天 | 正確，不含當天；不限院區，按原人次的院區分組 |
| 12 | 取消的 0 元收費列 | 不影響金額，人次不能用收費筆數算 |
| — | CDCT 04 和慢箋 | 慢箋照 SOP 用 HIS 的 28 天以上健保處方，以人次計。我原本以為 04 會和慢箋一致，但資料顯示 04 有 2,846 件，比慢箋多約 40%（HIS 06–10 月是 1,821 張），所以 builder 把 chronic_case_count 分開建是對的 |

## 5. 工具問題（給 lead／builder）

1. **期間篩選對全部指標都失效**：所有 builder 的指標，包括我新增的，只要給 period，`compute` 都回「sql 沒有時間欄」。原因是沒有宣告 `outputs`，而且時間欄的欄名是 RGDT／FEDT／CLFM，不是 `doc_date` 或 time_field 的 id。不給期間時 compute 是對的。修正方法是每個指標加 `outputs: [{column: RGDT, type: roc_date}, …]`，約 40 次 update，超過專家預算，請 builder 處理。民國年字串欄怎麼用 period 篩選也還要再確認。分組維度也有同樣問題：例如 new_patient_count 依 patients_ptbr 分組回「到不了」。
2. **ratio 指標 compute 不支援**（D-037）：cut_rate、avg_fee_per_visit、drug_cost_ratio 只能看定義、照 SQL 範本算，不能用 compute。
3. **驗收題只支援一個 Source**：expert.yaml 只放了 HIS 的題目，NHI 的指標（claim_points、claim_amount、cut_rate、drug_cost_ratio、appeal_success_rate）核可時沒有回歸保護。等支援後要補的 NHI 題：2026-08 申報金額 1,475,875；2026-10 藥費占率 0.2730；申復成功率 0.2885；06–09 月的累計核刪率。
4. **驗收題只檢查結構**：只看 uses 有沒有核可、規則條件有沒有出現在 gold，不比對指標 SQL 的結果。所以這次 15/15 不代表指標數值正確。數值是我用 compute（不給期間）另外核對的。
5. **propose 的 `source` 只接受固定幾個值**：我填 `"expert"` 被拒，錯誤訊息很清楚。
6. **no_show_rate、checked_in_not_seen、no_show 用 sqlite 的 `'now'`**（系統時鐘）判斷「看診日已過」，沒有用 SEMANTIC_TODAY。目前資料到 2026-11-30，結果不受影響；換環境或之後資料更新時可能不一致。建議改成參數或固定日期。
7. 核可很慢：一筆約 6–10 秒，203 筆約 25 分鐘。

## 6. Pass 2 review（builder 第二輪，2026-12-05）

身分：expert｜SEMANTIC_TODAY=2026-12-01｜依據：`runs/builder-pass2.md`、`history` 逐筆比對核可版與草稿

**驗收題（不算編輯）**：expert.yaml 新增 NHI 題，每題自己寫 `source: nhi`。E16 2026-08 申報金額 1,475,875；E17 2026-10 藥費占率 0.2730；E18 申復成功率 135／468＝0.2885；E19 06–09 月累計核刪率 0.0090897（分母只含 CLST='2'）。草稿核可後，E17 的 uses 加上 claim_drug_points、claim_total_points，E19 加上 reviewed_cut_points、reviewed_claim_points。另外補 E20 活躍病人 1,961（HIS）。E18 的 naive 原本和 gold 結果相同（每件只有一列），改成用點數算的錯誤版本。`evaluate`：**20/20，gold_ok=true**。

**審查結果**：44 筆的口徑都沒有變，全部核可，每筆的驗收前後都是 19/19。草稿只多一個西元日期輸出欄，沒有一筆需要 `accept_change=true`。

| 項目 | 結論 |
| --- | --- |
| 38 筆 outputs＋西元時間欄 | 篩選、彙總都沒動，只加 visit_date／fee_date／reg_date 一欄 ✓ |
| active_patient_count | `:as_of`＝2026-12-01 → `>= 2026-06-01 AND < 2026-12-01`，符合 P12（不含當月）；設成 snapshot 合理 ✓ |
| no_show_rate、no_show、checked_in_not_seen | 'now' 改成 `:as_of`，「日期已過」的意思沒變；query 也會自動綁定 ✓ |
| reviewed_cut_points／reviewed_claim_points | CLST='2'、RVTP 3 一律扣回、依 CLFM 歸屬，符合 P4 ✓ |
| claim_drug_points（÷ claim_total_points） | CDDG ÷ CDTO，CLST<>'X'，符合 P5 ✓ |
| cut_rate、drug_cost_ratio、avg_fee_per_visit | 只在定義加上 compute 用法，SQL 不變 ✓ |

**編輯：用了 1 次（累計 17／20）**：update active_patient_count，在 not_ 加上「compute 給 period 的結果不是活躍病人」，並把例子改成 compute 不給期間的寫法。原因是 compute 對 snapshot 指標仍然接受 period，`period=202610` 會直接回 1,382（視窗內、10 月有看診的人），沒有任何警告，容易被當成「10 月的活躍病人」。這筆是我寫的，作者不能核可自己的變更，**要等另一個身分核可**。

**抽查**（compute 與 query 手寫比對，全部一致）

| 指標 | 期間 | compute | query |
| --- | --- | --- | --- |
| visit_count 依院區 | 2026-10 | 2235／1238／1004 | 相同 |
| net_receipts | 2026-10 | 1,375,933 | 1,375,933 |
| drug_copay_amount | 2026-10 | 57,590 | 57,590 |
| child_visit_count | 2026-10 | 300 | 300 |
| clinic_session_count 依院區 | 2026-10 | 701／426／390 | 相同 |
| new_patient_count 依 patients_ptbr | 2026-10 | 44／38／20 | 相同 |
| chronic_rx_rate | 2026-10 | 0.126606 | 0.126606 |
| claim_amount | 2026-08 | 1,475,875.11 | 1,475,875 |
| 核刪率（reviewed_cut_points ratio_to reviewed_claim_points） | 2026-09 | 13,973／1,852,964＝0.0075409 | 0.0075409 |
| 累計核刪率（同上） | 2026-06..09 | 57,474／6,322,993＝0.0090897 | 0.0090897 |
| 藥費占率（claim_drug_points ratio_to claim_total_points） | 2026-10 | 677,235／2,480,500＝0.27302 | 0.27302 |
| 平均每人次費用（net_receipts ratio_to visit_count） | 2026-10 | 307.33 | 307.33（E12） |
| appeal_success_rate | 全部 | 0.28846 | 0.28846 |
| active_patient_count | 不給期間 | 1,961 | 1,961 |

**目前待核可：1 筆**，是 active_patient_count v5（expert 的 not_／例子修改，要另一個身分核可）。

**給 lead／tool**：(1) snapshot 指標給 period 時，compute 應該拒絕，或至少發出警告（目前只會照期間篩選）。(2) 作者不能核可自己的變更，這條規則這輪才生效。第一輪我自己提、自己核可了 10 筆；之後專家的修改都要有第二個人核可。(3) `roc_date` 型別裡放的是西元日期，這個名不符實的問題同意 builder §3-1，建議由工具支援民國年格式。

## 7. Learning loop round 1（2026-12-05）

依據：analyst 上次 session 的回饋（context 對不到的說法、每診病人的口徑、月份標示）。SEMANTIC_TODAY=2026-12-05。

### Builder（SEMANTIC_USER=builder，全部是草稿；先用 search 確認沒有搶走別的物件的說法）

| 物件 | 動作 | 內容 |
| --- | --- | --- |
| approved_amount | update | 同義詞 核定下來多少錢／核定下來大概多少錢／核定多少錢；例子（呈現民國 11509） |
| approved_points | update | 同義詞 核定下來多少點／核定多少點（和金額分開） |
| patient_age | update | 同義詞 幾歲、歲數 |
| claim_points | update | 同義詞 申報了多少點／申報多少點；例子 |
| claim_amount | update | 同義詞 申報了多少錢／申報多少錢 |
| clinic_session_count | update | 同義詞 幾個診／開幾診／一個診／每診；例子（每診病人那題標「待專家確認」） |
| cut_points | update | 同義詞 核刪掉／核刪點／核刪最多；SQL 加 JOIN CLDT 取 CDDR、CDDP，輸出 CDDR 型別 doctor_id（值不變，總計 57,474）；例子 |
| denial_case_count | propose（新） | 整件核刪件數：RVTP='2' 的案件數（CLID‖CDSQ 去重），有效批次、依 CLFM；同義詞 整筆被刪掉／整筆被刪／整件被刪／整筆核刪／整件核刪件數／整件核刪幾件／全刪件數（「整件核刪」被 review_type=2 佔用，驗證拒絕後拿掉） |
| refund_amount | update | 同義詞 退掛退 |
| main_dx_visit_count | update | 同義詞 高血壓、糖尿病；例子 filters ICCD='I10'（本態性高血壓）、E11.9 |
| date_formats | update | 加「呈現月份」：compute 回西元 YYYYMM；健保申報（CLFM）答案以民國年月呈現（2026-07→11507），可括號附西元 |

不需要另外處理：`退掛`（reg_status=R）仍然指掛號狀態；新同義詞都比現有詞長或不重疊。

### Expert（SEMANTIC_USER=expert，依 truth.md）

| 草稿 | 結論 | 依據 |
| --- | --- | --- |
| 上表 10 筆（clinic_session_count 以外） | 核可，驗收前後都沒退步，沒有 accept_change | truth §4：申報點數＝CDAP、核定金額＝（申請−淨核刪）×點值、核刪＝核減＋核刪−申復、整筆核刪件數＝RVTP='2' 件數、P7 疾病別用主診斷、退費＝負數列絕對值 |
| cut_points 依醫師 | 核可；compute group_by CDDR、06–09 前三名 DR0124 6,259／DR0109 5,253／DR0212 4,679，與手寫 SQL 相同 | CLRV→CLDT 一對一（沒有對不到的審查列） |
| denial_case_count | 核可；06–09 月 19／15／15／16 件，與 query 相同 | 每件只有一筆 RVTP='2' |
| clinic_session_count | **專家修改**，不直接核可 builder 版 | 見下 |

**每診病人的口徑（政策）**：truth §4「診次」：每位醫師平均每診人次＝人次 ÷ 該醫師 distinct (BRCD, RGDT, RGSN)。所以 analyst 上次的「人次 ÷ 診數」是對的，「病人」指人次，不是不重複病人。但原本的 session_key＝DRID‖RGDT‖RGSN 少了院區：資料裡有 113 個醫師時段同時在兩個院區有看診完成（例 DR0107 1150603 上午 01、03），原定義「依醫師分組時兩種單位相同」不成立。2026-10 全部醫師診數 1,495→1,517；DR0107 每診人次 239/69＝3.46→239/80＝2.99。

**編輯：用了 1 次（累計 18／20）**：update clinic_session_count（在 builder 草稿上改）：session_key 改成 DRID‖BRCD‖RGDT‖RGSN；定義寫明「一個診看幾個病人＝人次 ÷ 該醫師診數，不是不重複病人」、compute 寫法（visit_count ratio_to clinic_session_count，group_by DRID）、月份呈現民國年月；not_ 加「每診不重複病人數」「DRID‖RGDT‖RGSN 當醫師的診」；例子換掉「待專家確認」。
**steward 核可**（accept_change=true）：全期間 count_distinct 8,306→8,419（跨院同時段改算 2 診）；E15 依院區 701／426／390 不變。

**驗收題（不算編輯）**：新增 E21 2026-09 整件核刪 16 件、E22 06–09 核刪點數前三名醫師、E23 2026-10 DR0107 每診人次 2.9875。`evaluate`：**23/23，gold_ok=true**。待核可：0。

### context 前後（matched＝完整命中）

| 說法 | 目標 | 前 | 後 |
| --- | --- | --- | --- |
| 最後核定下來大概多少錢 | approved_amount | 無命中 | approved_amount ✓ |
| 平均幾歲 | patient_age | 只在 likely | patient_age ✓ |
| 健保申報了多少點 | claim_points | 只命中 nhi（來源） | claim_points ✓ |
| 開了幾個診 | clinic_session_count | 只命中 branch | clinic_session_count ✓ |
| 一個診看幾個病人 | clinic_session_count | 只在 likely | clinic_session_count ✓（定義寫明人次 ÷ 診數） |
| 核刪掉多少點 | cut_points | review_type=2（代碼） | cut_points ✓ |
| 核刪最多點的醫師 | cut_points（依 CDDR） | review_type=2 | cut_points ✓，compute 可依 CDDR 分組 |
| 整筆被刪掉 | denial_case_count | 無（likely cut_rate） | denial_case_count ✓ |
| 退掛退 | refund_amount | reg_status=R | refund_amount ✓ |
| 高血壓 | main_dx_visit_count | visit_count | main_dx_visit_count ✓（＋visit_count） |

沒被搶走（抽查）：「整件核刪點數」→denial_points、「退掛幾筆」→reg_status=R、「核定點數」→approved_points、「核刪率」→cut_rate。

### 給 lead／tool

1. NHI 沒有醫師主檔，cut_points 依醫師只能回醫師代號 CDDR；要醫師姓名得另用 HIS DRMA 對（compute 不跨 Source）。
2. truth.md 沒寫月份標示；民國年月呈現是照 analyst 回饋寫的呈現規則，數值不受影響。
3. query 的 warnings 對 `CLST<>"X"`（雙引號）誤報漏了 exclude_withdrawn_batches 規則。
4. approved_amount、approved_points、claim_points、patient_age 仍然沒有驗收題保護（核可時都是 untested）。

## 8. 學習循環後重答 b2（中模型 sonnet；b2 已用於學習，不再算未見題）

| | 學習前（強模型） | 學習後（中模型） |
| --- | --- | --- |
| 嚴格 | 8/10 | 7/10 |
| 院區名稱寬鬆比對 | 8/10 | **9/10** |
| 數值 | 9/10（C25 真錯） | **10/10** |

- C25「一個診看幾個病人」改對：照定義用 visit_count ratio_to clinic_session_count 依醫師分組。
- C22 仍是月份標籤格式（gold 民國 11507，作答西元 2026-07）；數值全對。date_formats 目前只要求健保費用月顯示民國，HIS 月份沒規定 → 下一輪學習項目。
- C28 院區名稱用簡稱（寬鬆比對通過）。

## 9. 學習循環第二輪（lead 代 builder 提、expert 核可；不計專家修改次數）

- 來源：b2 C22 HIS 月份以西元呈現（gold 民國 11507）。
- 修改：`date_formats` 呈現規則改為「答案裡的月份一律民國年月 YYYMM（HIS 與健保都是），可括號附西元」。核可時重跑 21 題受影響驗收題，21/21 不退步。
- b2 已用於學習，這次修改不再拿 b2 計分；留待下一批新題驗證。

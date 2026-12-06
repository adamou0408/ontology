# 財會語意包專家審核紀錄（T-074）

> 類型：驗收紀錄｜讀者：lead、analyst、第二核可人｜結論：analyst 的草稿口徑大多正確（運費、CLS、REV、平均餘額、速動資產、17% 都對）；找到 4 處要修。第一輪授權不足、修改 0 次；D-161 授權後第二輪**修改 17 次**（update 12、propose 5），F4、業績、CAC 三處已改，第 3 節列出。analyst 草稿 355 筆已核可，專家修過的 17 筆等 expert2 核可。專家驗收題 32 題，expect 全部由 MCP 跑出。

## 0. 回報摘要

```
角色：domain-expert｜語意包：finance｜身分：expert（第二核可人：expert2，D-161 加入；本人不用 expert2 身分）
修改：17 / 20（update 12、propose 5）；第一輪 1 次 update 因授權不足被拒，不計
核可：355 筆（expert 355、expert2 0）；pending 18（專家改過 17 筆＋analyst 的 quota_attainment，等 expert2）
evaluate：builder 無題目檔（examples/finance/eval/questions.yaml 不存在）、expert 24/32（8 題只因用到待核可草稿）
訪談單答覆：對 12、不對 2、truth 沒寫 8（另發現訪談單外的錯 2 處）
審核紀錄：examples/finance/runs/expert-log.md
```

依據說明：只讀 `/root/finance_secret/truth.md` 的規則段（§1–§5）。truth.md 第 3 節表格有「題目」欄、第 7 節是題目一覽，開檔時有看到；寫答覆與驗收題時沒有使用這兩處的題號對照，驗收題全部依規則段自出。沒讀 questions.yaml、gold_answers、questions_text、score 程式與任何作答紀錄。

## 1. 訪談單 22 題答覆

| # | 題目 | 答覆 | 依據（truth） |
| --- | --- | --- | --- |
| 1 | 運費改列營業成本 | **對**。照財報項目 5000（511001＋512001＋513001＋561001）；手冊 v2.1 第 3 節已過時 | §4 過時一處、§5 營業成本 |
| 2 | 2024 要不要重編 | **對**。不重編，各年照當年帳；跨年比較時說明 2024 運費在推銷費用 | §3 科目重分類（運費）：2024 未重編 |
| 3 | P11 稅率 | **對**。固定 17%，不用公司稅率 20% | §4.5 |
| 4 | 資本支出範圍 | **對**。只算 B010＋B030；軟體 B040、基金 B050、定存 B060、預付設備款 B080 都不算 | §3 資本支出口徑、§4.4 |
| 5 | 現金股利（T5、C2） | truth 沒寫 T5／C2 的取數。照建置者：實際發放（C070），股票股利不算（與 §3「殖利率只算現金」與 §4.4 現金流量口徑一致）。未確認 | — |
| 6 | F4 非流動金融負債 | **不對**。存入保證金 2645 要算：2530＋2540＋2580＋2630＋2635＋2645；不含 2570、2640。長期資金（F7、F9、F10）不含 2645，建置者做法對 | §4.5 |
| 7 | B1／B2 折舊性資產 | **對**。161001＋162001，不含土地、使用權資產、軟體 | §5 不動產廠房設備列 |
| 8 | C2 其他非流動資產 | **對**。1920（存出保證金）＋1990 | §5 其他非流動資產 |
| 9 | T10 EBITDA | **對**。稅前損益＋財務成本＋全部折舊攤銷（含工廠折舊、使用權資產、軟體攤銷） | §3 折舊攤銷全額、§4.5、§5 |
| 10 | EPS 股數 | **對**。股票股利追溯（2024 也用 5,250 萬股），現增按天數加權，庫藏股自買回日扣除 | §4.3 |
| 11 | 測試客戶 | **對**。只認統一編號 00000000，空值（外銷客戶）保留，要用 coalesce；沒有其他認法 | §3 測試客戶 |
| 12 | 關係企業客戶 | truth 沒寫要排除。照建置者（照算）。未確認 | — |
| 13 | 重複商機 | **對**。贏單率、管線、轉換率都排除 merged_into 不為空的商機 | §4.1 |
| 14 | 商機客戶找不到（248 筆） | truth 沒寫。照建置者（保留）。未確認 | — |
| 15 | 業績歸屬 | **部分不對**。歸訂單上的業務員：對。年度折讓（沒有發票號碼）**不扣業績**，不是歸給客戶目前負責業務 | §3 業績歸屬、§4.2 |
| 16 | 新客戶起點 | 新客戶＝該年度第一次開立發票（不看建檔日）：對。2024 起點的老客戶問題 truth 沒寫。未確認 | §3 新客戶 vs 建檔 |
| 17 | 留存率「有交易」 | 用交易（發票）判斷：對；全額退回的情形 truth 沒寫。未確認 | — |
| 18 | 年度折讓幣別 | 目前年度折讓都是台幣客戶，照建置者；未來美元年度折讓的匯率 truth 沒寫。未確認 | §3 折讓退回 |
| 19 | 過去日期的加權管線 | truth 沒寫要重建當時階段。照建置者（目前階段）。未確認 | — |
| 20 | 2026 年比率 | truth 沒寫要不要年化或季底。已確認的只有：2026 未結帳，月底權益要加本期損益（total_equity 已做到）。年度比率指標沒有 2026 值，問 2026-11 時要用構成指標兩步算。未確認 | §3 未結帳期間的權益 |
| 21 | 速動比率的應收帳款 | **對**。含 1180 關係人；速動資產列舉 1100、1110、1150、1170、1180、1200、1476 | §4.5 |
| 22 | 美元換算 | 銷貨用當月 `fx_rate.avg_rate` 逐張換算：對。兩步算可以接受（工具限制，見 T-081）；管線匯率 truth 規則段沒明寫，照建置者（月底匯率）| §5 銷售系統銷貨淨額 |

統計：對 12（1、2、3、4、7、8、9、10、11、13、21、22）、不對 2（6、15）、truth 沒寫 8（5、12、14、16、17、18、19、20）。

### 訪談單以外發現的錯

| # | 物件 | 問題 | 依據 |
| --- | --- | --- | --- |
| A | `customer_acquisition_cost`、`selling_expense_ex_ads` | 手冊「當年度推銷費用－廣告費」的「推銷費用－廣告費」是**科目名稱**（612001），建置者讀成「推銷費用扣掉廣告費」，口徑相反。CAC 分子＝總帳廣告費 612001（含品牌廣告），分母＝首次開票的新客戶 | §3 新客戶 vs 建檔、gl_acct 612001 名稱「推銷費用－廣告費」 |
| B | `lapsed_opportunity`、`weighted_pipeline_original` | 失效判斷寫成 `expected_close < :as_of − 90 天`；以 2026-12-01 為基準會把 2026-09-01 當失效，truth 的界線是「早於 2026-09-01」（資料截止 11-30 起算 90 天）。目前資料在 09-01 沒有商機，結果不受影響，只記錄 | §3 商機失效 |

## 2. 交叉核對（不列數值）

用 MCP `query` 執行建置者的指標 SQL，與我依 truth 手寫的 gold 比較（2025 年度／2025 年底）：

| 結果 | 指標 |
| --- | --- |
| 一致（相對差 < 0.1%） | revenue、operating_cost、depreciation_amortization、capital_expenditure、total_equity（2026-11）、interest_bearing_debt、jcic_p1、jcic_p15、jcic_e5、jcic_e2、jcic_l2、jcic_f3、jcic_t9、jcic_p11、jcic_p7、jcic_b2、jcic_c1、eps（2024、2025）、sales_net_original（台幣、美元原幣）、weighted_pipeline_original、new_customers、retained／retention_base、sales_quota |
| 差 0.37%（在 0.5% 容差內，但口徑錯） | jcic_f4（漏 2645） |
| 差約 1%（超出容差） | sales_net_by_salesperson（S17 2025 台幣，多扣年度折讓） |
| 差 1 倍以上 | selling_expense_ex_ads 當 CAC 分子（口徑相反） |

58 項比率共用同一段 CTE（58 個指標雜湊相同）。原本擔心的運費重分類不用改：CTE 的營業成本是依財報項目 5000 取，已含 513001。F4 的錯只在 `fin_liab_noncur` 一欄，這一欄只有 jcic_f4 用到，改一個指標就夠。共用 SQL 複製 58 份的維護風險仍在（T-081 第 3 項），這次剛好沒觸發。

## 3. 修改清單：17 / 20（已執行，D-161 授權後）

第一輪（授權前）：`update jcic_f4` 回「expert 沒有在語意包 finance 提案（update）的權限」（授權檔 expert 是 `propose: []`），沒有寫入，不計次數。D-161 授權後重啟 server，逐項執行如下。「驗證」欄是 expert.yaml 中可以驗證這項修改的題目；新／改的指標都先用 MCP `query` 執行草稿 SQL，與該題 gold 比對一致。

| 次 | 動作 | 物件 | 改了什麼 | truth | 驗證題 |
| --- | --- | --- | --- | --- | --- |
| 1 | update | jcic_f4 | CTE `fin_liab_noncur` 加 2645 存入保證金；definition、not_ 寫明 2530＋2540＋2580＋2630＋2635＋2645，不含 2570、2640 | §4.5 | E09 |
| 2 | update | sales_net_by_salesperson | 折讓分支只取有發票號碼的（JOIN 發票），歸訂單上的業務員；拿掉「年度折讓歸目前負責業務」；definition、not_ 寫明不扣年度折讓 | §3 業績歸屬、§4.2 | E29 |
| 3 | propose | advertising_expense（新） | 總帳 612001「推銷費用－廣告費」（含品牌廣告），已過帳、排除 CLS；CAC 分子 | §3 新客戶 vs 建檔（CAC 費用用總帳廣告費）、gl_acct | E21 |
| 4 | update | customer_acquisition_cost | uses 改為 advertising_expense＋new_customers；definition、not_、examples 改為「廣告費 ÷ 首次開票新客戶」 | 同上 | E21（分子）、E27（分母） |
| 5 | update | selling_expense_ex_ads | 拿掉同義詞「CAC 分子」；definition 註明不是 CAC 分子；not_ 加「當 CAC 分子」 | 同上 | E21（naive 就是這個讀法） |
| 6 | update | exclude_test_customers | applies_to 拿掉 s_customer、cust_tax_id，只掛交易表（發票、折讓單、訂單）；statement 說明概念「測試客戶」是例外 | §3 測試客戶 | E22、E23、E29、E31、E32 |
| 7 | update | test_customer | uses 拿掉 exclude_test_customers（概念本身要列出測試客戶，不該受該規則約束） | §3 測試客戶 | （無數值題；解第 6 項的核可衝突） |
| 8 | update | operating_cost | definition 改為確認版：5000＝511001＋512001＋513001＋561001，2025-07 起運費改列、上半年以 JV2507-00007 轉入，手冊 v2.1 過時，2024 不重編 | §4 過時一處、§5 營業成本 | E02 |
| 9 | update | jcic_p1 | definition 刪「待確認」，改為 2025 起含運費、2024 不重編 | 同上 | E03 |
| 10 | update | jcic_e1 | 同上（營業成本口徑） | 同上 | （無直接題；與 E02 同口徑） |
| 11 | update | jcic_p15 | definition 改為：含 REV 迴轉；2024 含運費、2025 起改列營業成本，不重編 | §3 期末調整＋迴轉、§4 | E04 |
| 12 | update | exclude_merged_opportunities | statement 刪「推定；待專家確認」，加「漏斗轉換率也不算；以『重複建立』輸單的不算輸單」 | §3 商機重複、§4.1 | E24、E25 |
| 13 | update | eps | definition 刪「推定、待確認」，寫明以前年度比較數也追溯 | §4.3 | E14、E15 |
| 14 | update | jcic_p11 | definition 改為「固定 17%，不用公司稅率 20%」 | §4.5 | E16 |
| 15 | propose | shares_outstanding（新，snapshot as_of） | shr_evt 累計到基準日的 iss_chg − tsy_chg（扣庫藏股）；市值、股價淨值比用 | §3 股數變動 | E30 |
| 16 | propose | product_line_net_sales_original（新） | 發票明細金額扣退回（金額、數量），折讓不分攤，排除測試客戶，原幣（美元換算兩步） | §4.6 | E31 |
| 17 | propose | product_line_std_cost（新） | 出貨淨數量（扣退回）× 當年標準成本（台幣），排除測試客戶；產品線毛利＝上一項換台幣後減本項 | §4.6 | E32 |

計數：update 12、propose 5，合計 17，在 20 次上限內。第 1–7 項會改變答案或核可結果，第 8–14 項是措辭（把「待確認」改成專家確認的口徑），第 15–17 項補缺。

原計畫但沒做：jcic_e3、jcic_e5、jcic_l4 的 definition 本來就沒有「待確認」字樣，不用改；weighted_avg_shares 和現行 eps 的股數算法重複，省下這次。

核可注意（給 expert2）：
- 先核可 test_customer（第 7 項），再核可 exclude_test_customers（第 6 項）。第 7 項的 update 回應已沒有衝突警告，但只有實際核可時才能確認。
- quota_attainment 是 analyst 的物件，沒改內容。它的分子 sales_net_by_salesperson 已修好，可以一起核可。
- 第 1、2 項會改變 E09、E29 用到的指標結果，核可時要 `accept_change=true`。

## 4. 核可清單

- 核可人：expert（第一輪）；D-161 後 package.yaml `approvers: [expert, expert2]`、`approvals_required: 1`。
- 已核可：355 筆（依類型：field 164、metric 93、table 30、relation 22、codeset 19、semantic_type 18、rule 4、concept 3、document 2；其中 274 筆回 untested（沒有驗收題用到，多為欄位與結構物件））。
- 刻意不核可（5 筆，pending）：`jcic_f4`、`sales_net_by_salesperson`、`selling_expense_ex_ads`、`customer_acquisition_cost`（第 3 節第 1–5 項的錯）、`quota_attainment`（分子是 sales_net_by_salesperson，等它修好）。
- 核可失敗 1 筆：`exclude_test_customers`（規則）。核可後驗證會要求概念 `test_customer` 的 SQL 也排除測試客戶，但這個概念本來就是要列出測試客戶（建置報告第 6 節第 9 條，規則沒有「例外物件」）。要修只能改規則的 applies_to 或概念，被權限擋；規則仍是 draft，用到它的 E22、E23、E29 因此判紅。
- 第二輪修改後 pending 18：第 3 節 17 個物件（作者是 expert，不能自己核可）＋ quota_attainment。全部交 expert2，我沒有用 expert2 身分。

## 5. 專家驗收題 `examples/finance/eval/expert.yaml`

- 32 題：總帳 22 題（E01–E21、E30）、銷售系統 10 題（E22–E29、E31、E32）。E30–E32 是第二輪為新指標補的題目。gold 依 truth 規則手寫，沒有複製指標 SQL；expect 全部由 MCP `query` 執行 gold 取得；naive 是常見錯誤讀法，32 題 gold 與 naive 差距都超過 0.5%。
- 涵蓋的指標類別：營收、營業成本、毛利（P1）、營業費用率（P15，含 REV）、折舊攤銷（P12）、週轉率（E2、E5）、速動（L2）、財務結構（F3、F4）、現金流量（T9、C1、資本支出）、EPS（2024 追溯、2025 加權）、報酬率（P7、P11）、有息負債、B2、權益（2026-11 含本期損益）、CAC 分子、銷貨淨額（台幣、美元原幣）、贏單率、加權管線、留存率、新客戶、配額、業績、流通在外股數、產品線銷貨淨額與標準成本。
- 跨系統（美元換台幣）不能寫成單一 SQL，沒出題；台幣、美元原幣分開出。
- E09（F4）、E21（CAC 分子）、E29（業績）保護第 3 節修正後的口徑。evaluate 只檢查 gold 與規則，不比對指標結果；指標結果與 gold 的比對見第 2 節與第 3 節「驗證題」欄（修改後的草稿 SQL 用 query 對過，6 題一致）。

evaluate 結果（SEMANTIC_EVAL＝expert.yaml）：

| 時點 | gold_ok | 分數 | 未過原因 |
| --- | --- | --- | --- |
| 核可前 | true | 0/29 | 全部是「用到的物件是 draft」 |
| 第一輪核可後 | true | 24/29 | E09 jcic_f4、E21 customer_acquisition_cost、E29 sales_net_by_salesperson 是刻意不核可的 draft；E22、E23、E29 用到還是 draft 的 exclude_test_customers |
| 第二輪修改後 | true | 24/32 | 8 題（E09、E21、E22、E23、E29、E30、E31、E32）都只因用到待核可草稿；expert2 核可後應為 32/32 |

核可後用 MCP `compute` 交叉核對 7 題（E01、E02、E03、E10、E13、E14、E27），結果都與 expect 一致。

builder.yaml：不存在（analyst 沒有出驗收題的工具，見建置報告第 6 節第 5 條），未跑。

## 6. 沒修完的問題

| # | 問題 | 影響 | 誰處理 |
| --- | --- | --- | --- |
| 1 | 第 3 節 17 筆＋quota_attainment 待核可 | 核可前 compute 仍用舊版（F4、業績、CAC 仍錯） | expert2 |
| 2 | exclude_test_customers 的衝突解法（第 6、7 項）還沒經過實際核可驗證 | 若仍被擋，銷售題 5 題維持紅 | expert2 核可時確認；仍擋就回報 lead（規則需要「例外物件」，T-081 類通用缺口） |
| 3 | evaluate 不比對指標結果與 gold | 驗收題擋不住「指標口徑錯但 gold 對」 | 通用缺口，建議開卡 |
| 4 | 比率只出完整年度，沒有 2026 年至今的值 | 2026-11 的比率要兩步算 | lead 決定要不要補 |
| 5 | 失效商機 90 天界線差一天（第 1 節訪談單外 B） | 目前資料不受影響 | 未修（剩 3 次額度，優先度低） |
| 6 | 訪談單 8 題 truth 沒寫 | 維持建置者做法、標未確認 | lead 決定要不要補 truth |

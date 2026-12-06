# 財會語意包專家審核紀錄（T-074）

> 類型：驗收紀錄｜讀者：lead、analyst、第二核可人｜結論：analyst 的草稿口徑大多正確（運費、CLS、REV、平均餘額、速動資產、17% 都對）；找到 4 處要修，但 expert 的授權檔 `propose: []`，**修改 0 次**，修正內容寫在第 3 節，等授權後照做；其餘 355 筆已核可，專家驗收題 29 題寫好並全部跑出 expect。

## 0. 回報摘要

```
角色：domain-expert｜語意包：finance｜身分：expert（第二核可人：無，package.yaml approvers 只有 expert）
修改：0 / 20（update 0、propose 0）；嘗試 1 次 update 被拒（授權檔 expert propose: []）
核可：355 筆（expert 355、第二核可人 0）；pending 6（刻意不核可 5、核可失敗 1，見第 4 節）
evaluate：builder 無題目檔（examples/finance/eval/questions.yaml 不存在）、expert expert 24/29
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

## 3. 修改清單：0 / 20（全部被權限擋，待授權後照做）

第 1 次嘗試：`update jcic_f4` → 回應「expert 沒有在語意包 finance 提案（update）的權限」。授權檔 `t074/auth.yaml` 的 expert 是 `propose: []`；我沒有自己改授權檔（修改自己的權限要由 lead 決定）。這次嘗試沒有寫入，不計次數。

修正內容已準備好，依優先順序：

| 序 | 動作 | 物件 | 改什麼 | 依據 |
| --- | --- | --- | --- | --- |
| 1 | update | jcic_f4 | CTE `fin_liab_noncur` 加 '2645'；definition 改為「2530＋2540＋2580＋2630＋2635＋2645，不含 2570、2640」 | §4.5 |
| 2 | update | sales_net_by_salesperson | 折讓分支改成只取有發票號碼的（`JOIN 發票` 取代 `LEFT JOIN`，拿掉 `coalesce(o.業務員編號, c.負責業務)`）；definition 寫明不扣年度折讓 | §4.2 |
| 3 | propose | advertising_expense（新） | 總帳 612001 推銷費用－廣告費，已過帳、排除 CLS | §3、gl_acct |
| 4 | update | customer_acquisition_cost | uses 改為 advertising_expense＋new_customers；definition、not_ 改為「廣告費 ÷ 新客戶」；not_ 加「推銷費用扣廣告費」 | 同上 |
| 5 | update | selling_expense_ex_ads | definition 刪掉「客戶取得成本的分子」，not_ 加「當 CAC 分子」（或 deprecate 指向 advertising_expense） | 同上 |
| 6 | update | exclude_merged_opportunities | statement 刪「推定；待專家確認」，加「漏斗轉換率也排除」 | §4.1 |
| 7–13 | update | operating_cost、jcic_p1、jcic_e1、jcic_e3、jcic_e5、jcic_p15、jcic_l4 | definition 刪「待確認」，改為「2025-07 起運費列營業成本，2024 不重編」 | §4 |
| 14 | propose | shares_outstanding（新，snapshot） | shr_evt 累計 iss_chg − tsy_chg（市值、股價淨值比用） | §3 股數變動 |
| 15 | propose | weighted_avg_shares（新，per_period） | EPS 分母單獨成指標（含 2026 年至今） | §4.3 |
| 16 | propose | product_line_gross_profit（新） | 發票明細扣退回（數量、金額）×當年標準成本，折讓不分攤 | §4.6 |

合計 16 次（update 11、propose 5），在上限內。第 1–5 項會改變答案，第 6–13 項是措辭，第 14–16 項補缺。

## 4. 核可清單

- 核可人：expert（唯一核可人，package.yaml `approvers: [expert]`、`approvals_required: 1`）。
- 已核可：355 筆（依類型：field 164、metric 93、table 30、relation 22、codeset 19、semantic_type 18、rule 4、concept 3、document 2；其中 274 筆回 untested（沒有驗收題用到，多為欄位與結構物件））。
- 刻意不核可（5 筆，pending）：`jcic_f4`、`sales_net_by_salesperson`、`selling_expense_ex_ads`、`customer_acquisition_cost`（第 3 節第 1–5 項的錯）、`quota_attainment`（分子是 sales_net_by_salesperson，等它修好）。
- 核可失敗 1 筆：`exclude_test_customers`（規則）。核可後驗證會要求概念 `test_customer` 的 SQL 也排除測試客戶，但這個概念本來就是要列出測試客戶（建置報告第 6 節第 9 條，規則沒有「例外物件」）。要修只能改規則的 applies_to 或概念，被權限擋；規則仍是 draft，用到它的 E22、E23、E29 因此判紅。
- 修好之後的物件作者是 expert，依「作者不可核可自己的提案」需要第二位 steward；目前 package.yaml 只列 expert 一位核可人，要 lead 加第二位（例 expert2）到 approvers 與授權檔。

## 5. 專家驗收題 `examples/finance/eval/expert.yaml`

- 29 題：總帳 21 題（E01–E21）、銷售系統 8 題（E22–E29）。gold 依 truth 規則手寫，沒有複製指標 SQL；expect 全部由 MCP `query` 執行 gold 取得；naive 是常見錯誤讀法，29 題 gold 與 naive 差距都超過 0.5%。
- 涵蓋的指標類別：營收、營業成本、毛利（P1）、營業費用率（P15，含 REV）、折舊攤銷（P12）、週轉率（E2、E5）、速動（L2）、財務結構（F3、F4）、現金流量（T9、C1、資本支出）、EPS（2024 追溯、2025 加權）、報酬率（P7、P11）、有息負債、B2、權益（2026-11 含本期損益）、CAC 分子、銷貨淨額（台幣、美元原幣）、贏單率、加權管線、留存率、新客戶、配額、業績。
- 跨系統（美元換台幣）不能寫成單一 SQL，沒出題；台幣、美元原幣分開出。
- E09（F4）、E21（CAC 分子）、E29（業績）保護的是第 3 節要修的口徑：目前 evaluate 只檢查 gold 與規則，不比對指標結果，所以這三題現在也會「通過」。指標結果與 gold 的比對見第 2 節。

evaluate 結果（SEMANTIC_EVAL＝expert.yaml）：

| 時點 | gold_ok | 分數 | 未過原因 |
| --- | --- | --- | --- |
| 核可前 | true | 0/29 | 全部是「用到的物件是 draft」 |
| 核可後 | true | expert 24/29 | E09 jcic_f4、E21 customer_acquisition_cost、E29 sales_net_by_salesperson 是刻意不核可的 draft；E22、E23、E29 用到還是 draft 的 exclude_test_customers |

核可後用 MCP `compute` 交叉核對 7 題（E01、E02、E03、E10、E13、E14、E27），結果都與 expect 一致。

builder.yaml：不存在（analyst 沒有出驗收題的工具，見建置報告第 6 節第 5 條），未跑。

## 6. 沒修完的問題

| # | 問題 | 影響 | 誰處理 |
| --- | --- | --- | --- |
| 1 | expert 授權 `propose: []`，第 3 節 16 次修正一次都沒做 | F4、業績、CAC 三處答案錯 | lead：授權檔給 expert `propose: [finance]` 後重派 |
| 2 | 只有一位核可人 | 專家修的物件沒人能核可 | lead：加第二位 steward 到 package.yaml approvers 與授權檔 |
| 3 | evaluate 不比對指標結果與 gold | 驗收題擋不住「指標口徑錯但 gold 對」 | 通用缺口，建議開卡 |
| 4 | 比率只出完整年度，沒有 2026 年至今的值 | 2026-11 的比率要兩步算 | 第 3 節第 15 項只補 EPS；其他待 lead 決定 |
| 5 | `exclude_test_customers` 核可不了（概念 test_customer 是規則的例外） | 銷售題 3 題判紅；規則沒生效時，compute 不會自動排除測試客戶（指標 SQL 本身已寫 coalesce 條件） | 修正：規則 applies_to 拿掉 s_customer，或概念改成不受約束；需要 propose 權限 |
| 6 | 訪談單 8 題 truth 沒寫 | 維持建置者做法、標未確認 | lead 決定要不要補 truth |

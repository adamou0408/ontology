# 專家審核紀錄：insurance 語意包（T-040 第五領域端到端驗收）

2026-12-06，身分 `expert`（精算／理賠資料負責人）；第二核可人 `expert2`。SEMANTIC_TODAY=2026-12-01。
所有讀寫都經 MCP（批次 client，單一 session）；沒有直接改語意 YAML、沒有改 `src/`。依據是公司正式口徑（以下以「口徑 N」指正式口徑第 N 條、「T#」指陷阱清單）。

## 0. 結果總覽

| 項目 | 結果 |
| --- | --- |
| 修改次數（update＋propose） | **10 / 20**（update 7、propose 3） |
| 核可 | **205 筆**：expert 195（建置者的物件）、expert2 10（expert 改過或新增的物件） |
| `pending()` | **0** |
| `evaluate()`（builder.yaml） | **16/16**，gold_ok |
| `evaluate()`（expert.yaml，SEMANTIC_EVAL 指向該檔） | **13/13**，gold_ok |
| 專家驗收題 | `eval/expert.yaml` E01–E13（policy 7 題、claims 6 題），expect 全部以 MCP query 跑 gold 取得，並以 compute 交叉核對 |

## 1. 建置報告第 4 節 13 題答覆

| # | 問題 | 答覆 | 依據 |
| --- | --- | --- | --- |
| 1 | UAT測試 180 張是否排除 | **同意**，排除。測試件＝TEST 業務員 **或** 建檔來源 UAT測試 | 口徑 1、T4 |
| 2 | 自留比例年度歸屬 | **修改**：依保單「生效日」所屬年度，不是簽單年度、不是批改日、不是事故年度。2025 簽單／2026 生效的 458 張（非測試）要用 2026 年度比例 | 口徑 7、T6 → 修改 #1–#4 |
| 3 | 理賠金額是否已是本公司份額 | **同意**：理賠端（準備、給付、追償）已是本公司份額，不再乘承保比例；保單端金額是共保 100% 要乘 | 口徑 3、T5 |
| 4 | 自留已發生的比例抄進 VALUES | **可接受，要提供自留損失率**，但年度改依生效年度：理賠系統沒有生效日，所以 SQL 另列 458 張跨年度保單（cross_year）改用 2026 年度；合約表改版或出現新的跨年度保單（如 2026/12 簽、2027 生效）要同步 | 口徑 7、19 → 修改 #3 |
| 5 | issued_policies 是否排除自始註銷 | **修改**：新契約＝`前保單號碼 IS NULL`，公司口徑沒有排除自始註銷；退保另由 cancelled_policies 看。2025 新契約由 11,758 變 **11,910** | 口徑 9、T15 → 修改 #6 |
| 6 | 出險件數依事故日、含 NIL、含處理中 | **同意**；且排除撤案、測試、重複 | 口徑 11、T10、T11 |
| 7 | 理賠週期定義 | **同意暫定口徑**（報案日→結案日、只算 PAID／NIL、依結案日歸期）；正式口徑沒有定義，不改 | （無對應條文） |
| 8 | 需要曆年制已發生嗎 | **需要**：新增 `calendar_incurred_losses`（期間淨已付＋期末未決−期初未決）；同時新增 `net_paid_losses`（口徑 16）。IBNR 資料沒有，不做 | 口徑 16、18 → 修改 #7、#8 |
| 9 | PND 是否扣減已發生 | **同意不扣**：只有 RCV 實收才算，以 rcv_dt 歸期；PND、CXL 都不算 | 口徑 15、17、T8 |
| 10 | 回溯批改改寫過去月份已賺 | **同意現作法**：批改的已賺自「批改生效日」攤到保單到期日，回溯批改本來就會改寫過去月份；不要改成批改簽單日當期認列（簽單保費才依批改簽單日） | 口徑 4、6 |
| 11 | 未滿期含已簽未生效 | **同意**（整筆未滿期；簽單＝已賺＋未滿期 恆等式成立） | 口徑 6、8 |
| 12 | 處理中但標重複報案的準備 | **同意排除**：重複報案曾掛過的準備一律排除（視為誤掛，報表已追溯調整） | 口徑 2、T11 |
| 13 | 任意車險只看 CA11／12／21／31 | **同意**；「車險整體」才含 CA01 | 口徑 10、T12 |

13 題之外，審核時另外發現並修正：

- **退保歸期錯誤**（T3）：`cancelled_policies` 依 `保單.退保日`（退保生效日，可能倒溯）歸期；應依退保批改的 `批改簽單日`。2026-11 由 93 件變 **123 件**（修改 #5）。
- **平均每件淨賠款**（口徑 20）沒有物件：新增概念 `avg_net_claim`（修改 #9）。
- `loss_ratio` 概念補上自留年度依生效年度、事故年度分母用該曆年已賺、曆年制改用 `calendar_incurred_losses`（修改 #10）。

## 2. 修改清單（共 10 次，上限 20）

| # | 動作 | 物件 | 理由 | 數字影響 |
| --- | --- | --- | --- | --- |
| 1 | update | `retained_written_premium` | uw_year 由 `p.簽單日` 改 `p.生效日`（兩個 UNION 分支；批改跟原保單生效年度）；定義、not_ 改寫 | 2026-11：21,849,778 → **21,849,827** |
| 2 | update | `retained_earned_premium` | 同上 | 2025 不變 93,072,407；2026 受 458 張跨年保單影響 |
| 3 | update | `retained_incurred_losses` | 合約年度改依生效年度：SQL 加 `cross_year` VALUES（458 張 2025 簽單／2026 生效保單）年度 +1；定義註明同步義務 | AY2026：150,864,680 → **150,508,735** |
| 4 | update | `ri_by_underwriting_year`（規則） | 名稱、statement、condition_sql 改為「依保單生效年度」，EQ01 自留 0 寫明 | （規則文字） |
| 5 | update | `cancelled_policies` | 改依退保批改的 `MIN(批改簽單日)` 歸期；time_field 改 `end_sign_date`，輸出欄 `doc_date` | 2026-11：93 → **123** |
| 6 | update | `issued_policies` | 拿掉「排除自始註銷」條件，新契約只看前保單號碼 | 2025 新契約：11,758 → **11,910** |
| 7 | propose | `net_paid_losses`（新指標） | 口徑 16：期間 LOS − 期間 RCV 實收 | 2026 1–11 月 172,014,200 |
| 8 | propose | `calendar_incurred_losses`（新指標） | 口徑 18：準備變動以每筆歷程與前一筆的差額（依 rsv_dt、rsv_seq）歸期，加總＝期末快照−期初快照 | 2026 1–11 月 220,667,900（＝172,014,200＋90,843,300−42,189,600，已驗算） |
| 9 | propose | `avg_net_claim`（新概念） | 口徑 20：Σ(LOS−RCV) ÷ 結案件數（CL、非重複、含 NIL） | 2026 結案 81,931.00 |
| 10 | update | `loss_ratio`（概念） | 補自留年度、事故年度分母、曆年制分子的說明；uses 加 calendar_incurred_losses | （文字） |

## 3. 核可

- `expert`：195 筆（建置者建立、expert 沒改過的全部物件：document 1、semantic_type 12、codeset 20、table 16、field 98、relation 18、rule 10、metric 14、concept 6；loss_ratio 之後又被 #10 修改，改版由 expert2 核可），全部帶 `expected_version`。
- `expert2`：10 筆（上表 #1–#10 的物件；expert 改過或新增，不由同一人核可）。
- 最後 `pending()` count = 0。

## 4. evaluate 結果

- `builder.yaml`：**16/16**、gold_ok。
- `expert.yaml`：**13/13**、gold_ok（第一次 12/13 是 gold_problems「E10 gold 與 naive 結果相同」，見工具問題 2；改成 FR01／2025 簽單子集後通過）。

**builder.yaml 的 gold 應更新（未改檔，留給 lead）**：evaluate 雖然全綠，但下列兩題的 gold SQL 仍是建置者舊口徑，跟依正式口徑改過的語意不一致：

| 題 | 現在 gold | 應為 | 原因 |
| --- | --- | --- | --- |
| B04 自留保費 2026-11 | 21,849,778（uw_year 用簽單日） | **21,849,827**（uw_year 用生效日） | 口徑 7 |
| B06 2025 新契約 | 11,758（排除自始註銷） | **11,910** | 口徑 9 |

evaluate 抓不到這種不一致，原因見工具問題 1。

## 5. 專家驗收題（eval/expert.yaml）

| 題 | source | 陷阱 | gold（expect） | naive |
| --- | --- | --- | --- | --- |
| E01 2026 1–11 月任意車險簽單保費 | policy | T2 T4 T5 T12 | 329,552,181 | 533,532,426 |
| E02 2026-11 退保件數 | policy | T3 | 123 | 94 |
| E03 2026 1–11 月自留已賺保費 | policy | T1 T6 | 218,688,000 | 230,087,183（手冊 2025 比例） |
| E04 2026-06-30 有效保單 | policy | T14 | 15,923 | 20,688 |
| E05 2026 新契約件數 | policy | T4 T15 | 12,456 | 12,543（漏 UAT） |
| E06 2026-06-30 未決準備 | claims | T7 T11 | 79,977,600 | 176,991,600（MAX(rsv_id)） |
| E07 2026 1–11 月淨已付賠款 | claims | T8 T9 | 172,014,200 | 170,513,600 |
| E08 2026 1–11 月曆年制已發生 | claims | 口徑 18 | 220,667,900 | 277,705,100（沒減期初未決） |
| E09 2026 出險件數 | claims | T10 T11 | 2,555 | 2,855（依報案日、含撤案與重複） |
| E10 2025 簽單 FR01 保單 AY2026 自留已發生 | claims | T6 | 4,501,540 | 4,592,100（依簽單年度） |
| E11 2026-10-31 未結案件數 | claims | T7 | 927 | 992（clm_sts 現況） |
| E12 2026 結案平均每件淨賠款 | claims | 口徑 20 | 81,931.00 | 93,129.52 |
| E13 2025 住宅火險（FR01＋EQ01）已賺 | policy | T1 T13 | 14,649,663 | 62,068,425 |

E01、E02、E04、E05、E06、E08、E09、E13 另用 `compute` 算過，與 gold 一致。

## 6. 發現的工具問題（通用缺陷）

1. **evaluate／approve 不比對指標結果與 gold、也不看 `expect`**（最嚴重）。`governance.score()` 只檢查：gold 跑得出結果、套用規則的 `sql_any` 出現在 gold、gold≠naive。指標 SQL 改了口徑（B04、B06 數字已變）仍顯示 16/16；`approve(issued_policies)` 的 evaluation 甚至顯示 before 0/1 → after 1/1，沒要求 `accept_change`。
   重現：把 `expert.yaml` E01 的 `expect` 改成 `'1'`（存到 scratchpad `ins_expert/expert_bad.yaml`），以 SEMANTIC_EVAL 指向它跑 `evaluate()` → 仍 13/13。建議：有 `expect` 時比對 gold 結果；`uses` 只有一個指標且題目可對應 compute 時，比對 compute 結果。
2. **鑑別力檢查的訊息誤導**：E10 原題（AY2026 全部自留已發生）gold 150,508,735、naive 150,864,680，差 0.24%，evaluate 回「E10: gold 與 naive 結果相同」。實際是落在容差內，訊息應寫「差距小於 0.5% 容差」並列出兩個值。
3. **跨 Source 無法 JOIN，迫使把維度資料抄進 SQL**：自留已發生賠款要知道出險保單的「生效年度」，理賠系統沒有這欄，只能把 458 個保單號碼寫進 VALUES（SQL 近 1 萬字）。新的跨年度保單出現時會悄悄算錯，沒有任何檢查。建議：支援跨 Source 的查表維度（例如把小表同步成另一個 Source 的參照），或至少讓指標宣告「抄自 X 表」並在 X 表變動時警告。
4. **跨 Source 比率（損失率）不能 compute**（同建置報告 §5-2，確認）：損失率、自留損失率只能分兩次 compute 再手算，驗收題也只能各驗分子分母（expert.yaml 未出損失率題）。
5. **`sql_any` 去別名只認 ASCII 識別字**（同建置報告 §5-1）：中文欄名要另寫帶 `p.` 的版本；本次 gold 都照抄指標 SQL 的別名才通過，沒有再獨立重現。
6. **核可時規則改寫不會觸發依賴指標的回歸**：#4 改 `ri_by_underwriting_year` 的 condition_sql，approve 只重跑 B04；規則的 `sql_any` 仍是 `uw_year`（只比對欄名），即使 uw_year 用錯日期也會被判「有套用規則」。規則的 sql_any 對「用哪個日期算年度」這類語意沒有保護力。

## 7. 暫存檔

`/tmp/claude-0/s/092506221805/scratchpad/ins_expert/`：`gen_upd.py`（修改 #1–#6）、`c_prop.json`（#7–#9）、`c_upd2.json`（#10）、`gen_expert.py`／`write_yaml.py`（產生 expert.yaml）、`client2.py`（可用 EVALF 指定驗收題檔的批次 client）。

## 第二輪覆核（expert2）

依 truth 口徑覆核作答者回報的 5 項語意問題。修改用 `SEMANTIC_USER=expert2` 經 MCP `update`，核可用 `expert3`（不由同一人核可）。update 呼叫共 7 次（其中 1 次因別名撞名被拒，重送後成功），propose 0 次，未超過 10 次上限。暫存檔在 `/tmp/claude-0/s/092506221805/scratchpad/ins_expert2/`。

### 1. 判斷

| 項 | 回報 | 判斷 | 處理 |
| --- | --- | --- | --- |
| 1 | 「淨已發生賠款」掛在 `retained_incurred_losses` | **成立**。口徑 17、19：損失率分子「淨已發生賠款」＝LOS＋未決−實收追償殘值（扣追償、未扣再保），就是 `incurred_losses`。英文 net incurred 一併照公司口徑移過去 | R2-1、R2-2；不需新指標（`incurred_losses` 已是這個口徑，曆年制有 `calendar_incurred_losses`） |
| 2 | 合約年度說明寫「依簽單年度」 | **成立**，在欄位 `ri_year`（再保合約.合約年度）的 meaning；`ri_treaties` 表描述本身沒寫錯 | R2-3 |
| 3 | B04、B06 gold 舊口徑 | **成立**，直接改 builder.yaml | 見 §3 |
| 4 | 別名全面掃描 | 有問題者：`claim_count` 的「理賠件數」（報案 vs 出險歧義）；`issued_policies` 的「新單件數」（新單＝新契約，指標含續保）、「保單件數」「policy count」（易被當成有效件數）。其餘（已發生損失、未決賠款、保費收入、淨簽單／淨已賺保費＝再保後自留、退保件數等）無誤導，不改 | R2-4、R2-5 |
| 5 | 撤案件數依報案日 | **成立**（指標依 rpt_dt）。2026-11 依撤案日（cls_dt）11 件，依報案日 2 件 | R2-6 |

### 2. 修改清單

| # | 動作 | 物件 | 內容 | 核可 |
| --- | --- | --- | --- | --- |
| R2-1 | update | `retained_incurred_losses` | 別名移除「淨已發生賠款」「net incurred losses」，改為 自留已發生／自留已發生損失／retained incurred losses／incurred losses net of reinsurance；definition 加「淨」的兩種意思；not_ 加「淨已發生賠款（公司口徑：扣追償殘值、未扣再保，請用 incurred_losses）」 | expert3（v5） |
| R2-2 | update | `incurred_losses` | 別名加 淨已發生賠款／事故年度淨已發生賠款／net incurred losses；definition 註明本指標即公司口徑淨已發生賠款，並寫兩種「淨」；not_ 加「自留已發生賠款（retained_incurred_losses）」。第一次送出因 R2-1 尚未核可、別名撞名（H-002 R6）被拒，R2-1 核可後重送 | expert3（v4） |
| R2-3 | update | `ri_year`（再保合約.合約年度） | meaning 改為依保單「生效日」所屬年度（不是簽單年度、批改日、事故日），2025 簽單 2026 生效用 2026 年度 | expert3（v4） |
| R2-4 | update | `claim_count` | 移除別名「理賠件數」；definition 加歧義說明（受理量→reported_claims，出險頻率→本指標） | expert3（v4） |
| R2-5 | update | `issued_policies` | 移除別名「新單件數」「保單件數」「policy count」；definition 加「新單／新契約件數＝business_type='新契約'」「某日在保用 inforce_policies」；not_ 加有效保單張數 | expert3（v5） |
| R2-6 | update | `withdrawn_claims` | definition 加「某月撤了幾件」依撤案日 cls_dt 另算與 SQL 提示（`clm_sts='WD' AND tst_flg='N' AND dup_of_clm IS NULL AND cls_dt` 落在該月）；not_ 加同義說明 | expert3（v4） |

核可後 `search("淨已發生賠款")`、`search("net incurred losses")` 都只精確對到 `incurred_losses`。`pending()` count = 0。

### 3. builder.yaml gold 修正（直接編輯檔案，naive 不變）

| 題 | 改動 | 舊值 | 新值（query 實算） | compute 對照 |
| --- | --- | --- | --- | --- |
| B04 2026-11 自留保費 | uw_year 由 `substr(p.簽單日,1,4)` 改 `substr(p.生效日,1,4)`（兩個分支） | 21,849,778 | **21,849,827** | retained_written_premium 202611＝21,849,826.835 |
| B06 2025 新契約 | 刪除 `AND NOT (p.退保日 IS NOT NULL AND p.退保日 = p.生效日)` | 11,758 | **11,910** | issued_policies 2025、business_type=新契約＝11,910 |

### 4. evaluate

- `builder.yaml`：**16/16**、gold_ok、gold_problems 無。
- `expert.yaml`：**13/13**、gold_ok、gold_problems 無。
- 核可時的回歸：claim_count→B16 1/1、issued_policies→B06 1/1、withdrawn_claims→B11 1/1、incurred_losses→B09 B14 2/2；retained_incurred_losses、ri_year 無驗收題涵蓋（工具警告 untested）。

### 5. 觀察

- 別名撞名檢查（H-002 R6）比對的是**已核可版**，所以「把別名從 A 移到 B」必須先核可 A 的移除、再送 B 的新增，中間有一段時間該別名查不到任何物件。建議工具支援同一批次內的別名搬移。

# spec: 驗收題比對指標結果與 gold（T-081 第 7 項）

> 類型：規格｜讀者：implementer、verifier、lead｜結論：驗收題可以多寫一個 `compute`（用哪個指標、哪一期、怎麼分組），evaluate 與核可關卡會真的跑這次 compute，和 gold 的結果比對（容差 0.5%）；指標口徑錯而 gold 對的情況從「通過」變成「紅」。

## 背景與術語

- 現況：evaluate 對每題只檢查「uses 的物件都已核可、套用的規則 gold 有寫、gold 跑得出結果、gold 與 expect 相符」（`governance.score`）。**沒有執行指標本身**。T-074 專家：「evaluate 只檢查 gold 與規則，不比對指標結果；指標結果與 gold 的比對只能自己用 query 對」（expert-log 第 5、6 節）。jcic_f4 漏 2645、業績多扣年度折讓、CAC 分子口徑相反這三處，若沒有專家手動核對，evaluate 都會綠。
- **作答呼叫**：題目的 `compute` 欄位，等於作答者應該做的那一次 compute。
- **比對**：compute 結果轉成列（group_by 的維度依序，最後是 value），與 gold 的結果列比較；規則與 `evaluation.match`／`expect_problem` 相同（數字相對 0.5%、列序不計、列內配對不拆）。

## 需求擁有者

使用者（數據部門）。排程：lead（D-167）。

## 追溯來源

- H-002 R4、目標 1／2（驗收題 ≥ 19/20 的前提是驗收題擋得住錯口徑）
- `.flywheel/state/tasks/T-081-...md` 追加第 7 項（D-159）
- `examples/finance/runs/expert-log.md` 第 2 節（3 處口徑錯）、第 5 節、第 6 節第 3 項
- T-044（expect）、T-057（多列配對）、T-020（只重跑受影響的題）

## 邊界

- 模組：`evaluation.py`（題目欄位驗證、結果轉列與比對）、`governance.py`（`score`、`approve` 的回歸與 `_result_change`）、`compute.py`（以系統身分、指定 Store 執行，不經快取）。
- 依賴：compute（含衍生指標，第 3 項）、語意包題（第 4 項，`question` 也有 `compute` 欄位）。
- 不動：題目檔格式的既有欄位；沒寫 `compute` 的題目行為完全不變。

```mermaid
flowchart LR
    Q[題目：gold＋compute] --> G[跑 gold：計算連線]
    Q --> C[跑 compute：用受評的 Store<br/>不經快取、不受細粒度限制]
    G --> M{比對 0.5%}
    C --> M
    M -->|相符| OK[該題這一關過]
    M -->|不符| RED[該題紅：compute 值 vs gold 值]
    C -->|compute 錯誤| RED2[該題紅：compute 錯誤訊息]
```

## 模型與不變式

| # | 規則 | 不變式 |
| --- | --- | --- |
| GC-R1 | 題目可以宣告作答呼叫；有宣告時，指標結果必須與 gold 相符 | GC-I1：有 `compute` 的題目，evaluate 的 ok＝（現有檢查都過）且（compute 結果與 gold 比對相符） |
| GC-R2 | 作答呼叫的指標必須在題目 uses 裡 | GC-I2：`compute.metric`（與 `ratio_to`）不在 uses → 題目檔驗證錯誤（`check_questions` 的 Problem）；保證核可時的重跑範圍（T-020）涵蓋它 |
| GC-R3 | 核可不能讓有作答呼叫的題目從相符變不符 | GC-I3：approve 時對受影響題目，以核可前、後的 Store 各跑一次 compute；前相符後不符 → 列為退步並拒絕（現有第 4 關） |
| GC-R4 | 指標結果改變要明確確認 | GC-I4：受影響題目的 compute 結果前後不同（容差外）→ 要 `accept_change=true`（現有第 5 關擴充）；衍生指標沒有 SQL，靠這條偵測口徑變化 |
| GC-R5 | 比對不受呼叫者身分影響 | GC-I5：評分用的 compute 以 `restricted=False`、不讀寫快取、`SEMANTIC_TODAY` 為基準日執行；結果與誰按 evaluate 無關 |
| GC-R6 | 遮罩的值不能比對 | GC-I6：compute 結果含 `***` → 該題紅，原因「compute 結果被遮罩，無法比對」，不當成相符 |

## 介面契約

### 題目欄位（題目檔與 `question` 物件相同）

```yaml
- id: E09
  uses: [jcic_f4]
  question: 2025 年底長期負債對權益比率？
  gold: |
    SELECT ... -- 依 truth：2530＋2540＋2580＋2630＋2635＋2645
  naive: SELECT ... -- 漏 2645
  expect: '...'
  compute: {metric: jcic_f4, period: 2025}
```

E7（衍生指標，第 3 項）：

```yaml
- id: E7_2025
  uses: [jcic_e7d]
  gold: SELECT 2025 AS fy, rev / ((ta25 + ta24) / 2.0) FROM ...
  compute: {metric: jcic_e7d, period: 2025, group_by: [year]}
```

| `compute` 的鍵 | 說明 |
| --- | --- |
| `metric` | 必填 |
| `period`、`group_by`、`filters`、`via`、`ratio_to`、`order`、`top`、`fill_zero` | 同 compute 工具 |
| `limit` | 不可寫；固定用 compute 上限 10000，結果被截斷 → 該題紅「結果超過上限，請縮小題目」 |
| `drafts` | 不可寫（草稿評分是 T-081-7C 的 evaluate 參數） |

**結果轉列**：每列＝`group_by` 各維度值（依 group_by 順序）＋`value`；`ratio_to` 時仍只取 `value`。gold 的欄數必須等於 `len(group_by) + 1`，不等 → 題目驗證錯誤「gold 有 N 欄，compute 結果有 M 欄」。維度值以字串比（`2025` 與 `'2025'` 相同），value 以數字比（0.5%）。

### evaluate 回應

在每個 failing 項的 reasons 加上比對結果；整體多兩個欄位：

```json
{"score": "31/32",
 "compute_checked": "28/32",
 "failing": [{"id": "E09", "reasons": ["指標結果與 gold 不符：compute 0.4127、gold 0.4170（差 1.03%，容差 0.5%）"]}]}
```

- `compute_checked`：有寫 `compute` 的題數／總題數，讓人知道多少題真的保護到指標。
- 不符的訊息格式：「指標結果與 gold 不符：compute <值>、gold <值>」；多列時列出前 3 個不符的列。

### approve 回應

`evaluation.before`／`after` 的分數已含 compute 比對；`change`（要 accept_change 時）多一種 `measure: "compute"`，列題號與前後值。

## 錯誤情況

| 情況 | 結果 |
| --- | --- |
| `compute.metric` 不在 uses | 題目驗證錯誤（gold_ok=false，同 `check_questions`） |
| compute 回 error（指標未核可、參數錯） | 該題紅，原因是 compute 的錯誤訊息；uses 已有草稿時只列一次原因 |
| compute 逾時 | 該題紅「compute 逾時」，不中斷整批 |
| gold 欄數與 compute 列寬不同 | 題目驗證錯誤 |
| compute 結果有遮罩值 | 該題紅（GC-I6） |
| compute 截斷 | 該題紅 |

## 權限與其他機制的互動

| 機制 | 互動 |
| --- | --- |
| 權限 | evaluate 仍只給 analyst／steward（business 不能用，現有）。評分 compute 不受呼叫者的細粒度限制（GC-R5），回報的值是彙總值（D-034 允許） |
| 快取 | 評分 compute 不讀寫快取（Store 是候選版或目前版，不能混用快取世代） |
| snapshot_mode、per_period、衍生指標 | 完全由 compute 決定；這正是要驗的東西 |
| 規則 | 現有「gold 要含套用規則的條件」不變；compute 那邊由指標自己的 `sql_any` 檢查負責 |
| 語意包題（第 4 項） | `question.compute` 同樣適用；草稿題的 compute 比對在 T-081-7C 之前不跑 |

## 驗收情境

| # | 前提 | 動作 | 期望 |
| --- | --- | --- | --- |
| GC-S1 | 測試語意：指標 SQL 少一個科目（模擬 jcic_f4 漏 2645，差 > 0.5%），題目 gold 正確、有 `compute` | evaluate | 該題紅，原因含 compute 與 gold 兩個值 |
| GC-S2 | 同上，題目沒寫 `compute` | evaluate | 該題綠（現行行為，證明相容） |
| GC-S3 | GC-S1 的指標修正後以 update 送核可 | approve | 該題 before 紅 → after 綠；不需 accept_change 以外的操作 |
| GC-S4 | 指標相符，update 把它改錯 | approve | 拒絕：題號從相符變不符（GC-I3） |
| GC-S5 | 衍生指標的項指標口徑改變，題目用衍生指標 | approve 項指標 | 要 `accept_change=true`，change 的 measure＝compute（GC-I4） |
| GC-S6 | `compute.metric` 不在 uses | evaluate | gold_ok=false，指出題號 |
| GC-S7 | 題目的指標讀到機密欄位、group_by 是細粒度維度；分別在 restricted=True、False 的請求脈絡下呼叫 Governance.evaluate | evaluate | 兩次結果相同，都沒有被細粒度限制或最小分組擋（GC-I5） |
| GC-S8 | 多列題（依 year 分組 2 列），列序與 gold 不同 | evaluate | 相符 |
| GC-S9 | 現有 core、clinic、factory、saas 的題目檔（都沒有 compute） | `fly check` | 分數與修改前相同 |

## 非功能需求

- 每題多一次 compute；evaluate 的額外時間 ≤ 各題 compute 時間總和（不重複跑 gold，沿用 gold_cache）。
- approve 只對受影響題目跑 compute，前後各一次；不受影響的題不跑（T-020）。
- 比對容差沿用 `TOLERANCE`（0.5%），不另設。

## 假設中的 OQ

無。

## 不做的事

- 不自動從 uses 猜作答呼叫（期間、分組猜不出來）。
- 不比對 naive 與 compute。
- 不改受保護的 `eval/questions.yaml`；替現有題目補 `compute` 是 lead 的事（另開卡）。
- 不比對 query 自由 SQL 作答。

## 實作卡

| 卡 | 內容 | 獨立驗收 | 相依 |
| --- | --- | --- | --- |
| T-081-7A 題目 `compute` 欄位與 evaluate 比對 | 題目驗證（GC-R2、欄數）；結果轉列；`score` 跑 compute 比對（GC-R1、R5、R6）；evaluate 回 `compute_checked` | GC-S1、S2、S6～S9 | 無（衍生指標的題可在 3B 後補測） |
| T-081-7B 核可關卡用 compute 比對 | approve 前後各跑受影響題的 compute；退步拒絕（GC-R3）；`_result_change` 加 compute 量測（GC-R4） | GC-S3～S5 | 7A；S5 需 3B |
| T-081-7C 草稿評分 | `evaluate(drafts=true)`：用草稿檢視（第 4 項 DQ-R13）評分，含草稿題；只給有 propose／approve 權者；不影響任何核可；結果標「草稿評分」 | 草稿指標＋草稿題在核可前看到「會過／不會過」 | 7A、4A、4B |
| （lead 另開）補 compute | finance expert.yaml 等題目檔逐題補 `compute`；受保護檔由 lead 決定 | `compute_checked` 提高 | 7A |

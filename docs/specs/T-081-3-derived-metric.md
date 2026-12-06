# spec: 衍生指標（T-081 第 3 項）

> 類型：規格｜讀者：implementer、verifier、lead｜結論：新增「衍生指標」——指標不寫 SQL，改寫「用哪幾個已核可指標、各取哪一期、怎麼加減乘除」；伺服器依期間逐桶位組出一段 SQL 計算。總資產週轉率寫成 `rev / ((ta + ta_prev) / 2)`，資產口徑改一處，58 個比率一起跟著變。

## 背景與術語

- 現況：`ratio_to` 只能「分子指標 ÷ 分母指標，同一期間」。聯徵比率多半是「本期流量 ÷ (本期存量＋前期存量)/2」，表達不了。T-074 的 analyst 只好把約 90 行共用 CTE 複製進 58 個指標（58 個指標雜湊相同，expert-log 第 2 節），口徑改一處要改 58 處。
- **衍生指標**：`kind: metric`，帶 `derived` 區塊、不寫 `sql`。
- **項（term）**：衍生指標用到的一個指標＋期間位移，有一個短名，例如 `ta_prev`。
- **桶位（bucket）**：衍生指標的 `period_grain`（月、季、年）切出的一段期間，例如 `2025`。衍生指標一律逐桶位計算（per_period）。
- **位移（shift）**：項取哪一期。`{years: -1}`＝上一年同桶位（「前期」對年度比率、「同期」對月度比率）；`{months: -1}`＝上個月。
- **公式（formula）**：只用項名、數字、`+ - * /`、括號的算式。

## 需求擁有者

使用者（數據部門）。排程：lead（D-167）。

## 追溯來源

- H-002 R1（定義一次）、R3（共通規則寫一次自動套用）、R5
- `eval/runs/2026-12-06-finance-analyst-build.md` 第 3 節、第 6 節第 3 條
- `examples/finance/runs/expert-log.md` 第 2 節（58 個比率共用同一段 CTE）
- D-037（衍生比率＝分子 ÷ 分母，`ratio_to`）、D-064（存量與逐期流量）、D-104（snapshot_mode 必填）

## 邊界

- 模組：`entities.py`（Metric 加 `derived`）、`store.py`／`check.py`（驗證）、`compute.py`（組 SQL）、`citation.py`（出處）、`governance.py`（核可時檢查項都已核可）。
- 依賴：現有單一指標的 compute 路徑（期間、維度、篩選、存量算法、遮罩）——**每個項的值就是對那個指標單獨 compute 的值**。
- 依賴它的：第 7 項（驗收題以 compute 比對 gold）、第 4 項（草稿試算）。

```mermaid
flowchart TB
    Q[compute metric=jcic_e7d period=2024..2025 group_by=year] --> V[驗證：項都已核可、同一 Source、粒度相容、維度共通]
    V --> B[依 period_grain 切桶位：2024、2025]
    B --> T1[rev：每桶位取 revenue 同桶位全年加總]
    B --> T2[ta：每桶位取 total_assets 桶位期末]
    B --> T3[ta_prev：每桶位取 total_assets 前一年期末]
    T1 & T2 & T3 --> J[依 桶位＋分組維度 對齊]
    J --> F[套公式：rev × 1.0 ÷ NULLIF((ta + ta_prev) ÷ 2, 0)]
    F --> R[rows＋各項值＋incomplete＋applied＋citation]
```

## 模型與不變式

| # | 規則 | 不變式 |
| --- | --- | --- |
| DM-R1 | 衍生指標由已核可指標組成，伺服器組 SQL，AI 不寫 SQL | DM-I1：`derived` 存在時 `sql` 必須空白；`derived` 不存在時沿用現有規則（`sql` 核可前必填） |
| DM-R2 | 每個項的值＝對該指標單獨 compute（同樣的位移後期間、分組、篩選）的值 | DM-I2：對任一桶位 b、項 t：衍生結果的 t 欄＝`compute(t.metric, period=shift(b), group_by=非時間維度, filters)` 的值（容差 1e-9） |
| DM-R3 | 公式只能是項名、數字、`+ - * /`、括號 | DM-I3：公式解析失敗、出現未宣告的名稱、有宣告但沒用到的項，都在 propose／update 擋下 |
| DM-R4 | 除法一律是小數除法，分母為 0 或空值時結果是空值 | DM-I4：`a / b` 編譯成 `a × 1.0 ÷ NULLIF(b, 0)`（與 `ratio_to` 的 `_div` 相同）；整數項不會整數除法截斷 |
| DM-R5 | 任一項在某桶位沒有值 → 該桶位結果是空值，並說明哪一項、哪一期缺 | DM-I5：結果空值的每一列在 `incomplete` 都有至少一筆原因；不以 0 代替 |
| DM-R6 | 項的期間依項的指標種類解讀，和單獨 compute 一致 | DM-I6：可加（additive）項取位移後桶位整段加總；存量（snapshot）項取位移後桶位期末（依它的 snapshot_mode）；逐期（per_period）項的 period_grain 必須等於衍生指標的 period_grain |
| DM-R7 | 第一版所有項必須在同一個 Source（一段 SQL 算完） | DM-I7：項的指標 Source 不同 → propose／update 擋下，訊息指向兩步算法（第 2 項建議） |
| DM-R8 | 衍生不能再衍生（第一版深度 1），不能引用自己 | DM-I8：項指到衍生指標或 `aggregate: ratio` 指標 → 擋下 |
| DM-R9 | 分組、篩選維度必須每個項都到得了，套用到每個項 | DM-I9：某維度有任一項到不了 → compute 拒絕並列出到不了的項；不會只篩一邊 |
| DM-R10 | 衍生指標核可前，所有項的指標都要已核可 | DM-I10：approve 衍生指標時任一項指到非 approved 指標 → 拒絕並列出 |
| DM-R11 | 共通規則由項各自負責 | DM-I11：衍生指標沒有 SQL，`sql_any` 不要求它（D-071 原則）；規則經參照閉包仍出現在它的簡報與 citation |
| DM-R12 | 項的指標口徑改了，用到它的衍生指標自動跟著變，並受驗收題保護 | DM-I12：項指標的核可會重跑「uses 閉包含該指標」的驗收題，衍生指標的題目在內（項以 `Ref["metric"]` 記錄，進參照閉包） |

### 期間與位移

- 衍生指標 `period_grain` 只能是 `month`、`quarter`、`year`；`additivity` 必須寫 `per_period`（寫別的值擋下，訊息說明衍生指標一律逐桶位）。
- `shift` 只有一個鍵：`years`、`quarters` 或 `months`，值是 -1 到 -60 的整數；單位不能比 `period_grain` 細（年度比率不能 `{months: -1}`）。不寫＝本期。
- 位移後的桶位 b′ 用來決定項的期間；結果列仍標原桶位 b。

### 桶位與今天

- 桶位整段在今天之後 → 該桶位不算，`incomplete` 寫「還沒開始」。
- 桶位還沒結束（含今天）→ **依 A 級問題 A-2 的預設：值給空值**，`incomplete` 寫「2026 年還沒結束（到 2026-12-01）；年度比率只算完整期間」。若 lead 決定改成「給部分期間的值」，改成標 `partial: true`，不影響其他規則。

## 介面契約

### yaml（語意檔）

```yaml
id: jcic_e7d
name: 總資產週轉率（E7）
source: fin_gl
definition: 聯徵 58 項 E7：營業收入／【(本期資產總額＋前期資產總額)/2】。年度比率，本期＝當年 12 月底，前期＝上年 12 月底。
not_: [平均數直接用期末數代替, 用月中（非季底）資產負債表算]
additivity: per_period
period_grain: year
derived:
  terms:
    - {name: rev, metric: revenue}
    - {name: ta, metric: total_assets}
    - {name: ta_prev, metric: total_assets, shift: {years: -1}}
  formula: rev / ((ta + ta_prev) / 2)
examples:
  - question: 2025 年的總資產週轉率？
    correct: compute(metric=jcic_e7d, period=2025)
    wrong: 用 2025 年底資產總額直接當分母
```

P6 權益報酬率（稅前）：

```yaml
derived:
  terms:
    - {name: pti, metric: pretax_income}
    - {name: eq, metric: total_equity}
    - {name: eq_prev, metric: total_equity, shift: {years: -1}}
  formula: pti / ((eq + eq_prev) / 2)
```

P11（含常數）：`formula: (pti_after_tax + fin_cost * (1 - 0.17)) / ((ta + ta_prev) / 2)`。

| 欄位 | 型別 | 必填 | 說明 |
| --- | --- | --- | --- |
| `derived.terms` | list，1～8 項 | 是 | |
| `derived.terms[].name` | `^[a-z][a-z0-9_]{0,30}$` | 是 | 同一指標內不重複；不可用結果欄名（value、rank、numerator、denominator、compare_value、diff、growth）與時間粒度名（day、month、quarter、year） |
| `derived.terms[].metric` | `Ref["metric"]` | 是 | 進參照閉包（impact、delete 擋、驗收題重跑範圍都靠它） |
| `derived.terms[].shift` | `{years|quarters|months: int}` | 否 | -60～-1 |
| `derived.formula` | str，≤ 300 字 | 是 | 文法：`expr := term (('+'|'-') term)*`；`term := factor (('*'|'/') factor)*`；`factor := 數字 | 項名 | '(' expr ')' | '-' factor`；數字只允許十進位（`0.17`），不允許科學記號；巢狀括號 ≤ 10 層 |
| `source` | Ref | 是 | 必須等於每個項指標的 Source |
| `sql`、`time_field`、`outputs`、`value_column`、`aggregate`、`snapshot_mode`、`snapshot_field` | — | 必須不寫（預設值） | 寫了就擋下，訊息列出哪個欄位 |

### compute 工具

參數不變：`compute(metric="jcic_e7d", period="2024..2025", group_by=["year"])`。

| 參數 | 衍生指標的行為 |
| --- | --- |
| `period` | 必填；切成桶位。跨多個桶位時 `group_by` 要含同粒度時間維度（沿用 per_period 規則 `_check_per_period`） |
| `group_by` | 時間維度只能等於 period_grain；非時間維度必須每個項都到得了（DM-R9） |
| `filters`、`via` | 套到每個項 |
| `order`、`top`、`limit` | 依 `value` |
| `fill_zero` | 允許；非加總型，沒資料的組留空（現有行為） |
| `ratio_to`、`compare` | 第一版拒絕：「衍生指標請用 period 範圍＋依 year 分組比較各期」 |

回應（在現有欄位上增加，不移除任何欄位）：

```json
{
  "path": "compute",
  "metric": "finance.jcic_e7d", "name": "總資產週轉率（E7）", "aggregate": "derived",
  "derived": {
    "formula": "rev / ((ta + ta_prev) / 2)",
    "terms": [
      {"name": "rev", "metric": "finance.revenue", "kind": "additive"},
      {"name": "ta", "metric": "finance.total_assets", "kind": "snapshot", "snapshot_mode": "last"},
      {"name": "ta_prev", "metric": "finance.total_assets", "kind": "snapshot", "snapshot_mode": "last", "shift": {"years": -1}}
    ]
  },
  "columns": ["year", "rev", "ta", "ta_prev", "value"],
  "rows": [["2024", 1150.0, 2400.0, null, null], ["2025", 1200.0, 2000.0, 2400.0, 0.5455]],
  "incomplete": [{"bucket": "2024", "term": "ta_prev", "period": "2023", "reason": "前期（2023）沒有資料"}],
  "applied": ["衍生指標：逐年計算", "ta_prev：資產總額，存量，以 2024-12-31 計（2025 列）", "..."],
  "sql": "...", "params": {}, "citation": {}, "citation_text": "..."
}
```

（數字是示意，不是 finance mock 的真值。）

- 每個項各一欄，欄名＝項名；排在維度之後、`value` 之前（同 `ratio_to` 回 numerator／denominator 的做法）。
- `citation`：多一個 `terms` 清單，每項有指標全名、名稱、版本與核可人、實際期間（存量寫「截至 YYYY-MM-DD」）。`citation_text` 第 1 行寫衍生指標與公式，項逐一列在第 2 行。

### 例子（finance）

| 呼叫 | 結果 | 說明 |
| --- | --- | --- |
| `compute(jcic_e7d, period=2025)` | 一列 2025：rev＝2025 全年營收、ta＝2025-12 底、ta_prev＝2024-12 底 | 應與現有 `jcic_e7` 的 2025 值相同（DM-S1） |
| `compute(jcic_e7d, period=2024)` | value 空值；`incomplete`：ta_prev 2023 沒有資料 | `total_assets` 只讀 `tb_month`，沒有 2023 期初；現有 `jcic_e7` 另讀 `gl_open_bal`。要 2024 有值，就讓 `total_assets` 也輸出 2023-12 期初餘額（改一處，58 個比率一起生效） |
| `compute(jcic_p6d, period=2025)` | pti＝2025 全年稅前損益；eq、eq_prev＝2025、2024 年底權益 | `total_equity` 是 snapshot last |
| `compute(jcic_e7d, period=2026)` | value 空值；`incomplete`：2026 還沒結束 | A-2 預設 |
| `compute(jcic_e7d, period=2025, filters={customer_id: "C001"})` | 拒絕：維度 customer_id 只有 rev 到得了，ta、ta_prev 到不了 | DM-R9，避免「篩了分子沒篩分母」 |
| propose 衍生指標，項 `fx` 指到 sales_db 的指標 | 擋下：項的 Source 不同 | DM-R7 |
| propose `formula: rev / avg_ta`，沒有 avg_ta 項 | 擋下：公式用了未宣告的名稱 avg_ta | DM-R3 |

## 錯誤情況

| 情況 | 何時擋 | 訊息要點 |
| --- | --- | --- |
| 公式文法錯、未宣告名稱、項沒用到、超過長度／層數 | propose／update | 指出位置與名稱 |
| 項指到不存在／衍生／ratio 指標、Source 不同 | propose／update | 列出項名與原因 |
| per_period 項粒度不同 | propose／update | 「項 x 的指標是逐月，衍生指標是逐年」 |
| shift 單位比粒度細、超出範圍、多個鍵 | propose／update | |
| 寫了 sql／time_field 等不該寫的欄位 | propose／update | 列出欄位 |
| 項的指標未核可 | approve 衍生指標時；compute 時 | 列出項與狀態 |
| 項的指標停用（deprecated） | compute | 「項 rev 的指標 revenue 已停用，改用 X；請 update 衍生指標」 |
| 項的存量指標沒宣告 snapshot_mode | compute（沿用 D-104 拒絕） | 訊息加上項名 |
| 維度到不了某些項 | compute | 列出項 |
| 桶位 × 項 > 120 | compute | 「請縮短 period 或改用較粗粒度」 |
| ratio_to、compare | compute | 見上 |

## 與現有機制的互動

| 機制 | 互動 |
| --- | --- |
| `snapshot_mode`（as_of／event／last） | 每個存量項依自己的宣告算，`:as_of` 綁位移後桶位的期末（不超過今天）。同一段 SQL 會有多個期末，參數各自命名（例 `as_of_ta_prev_2025`）。`event` 模式的項照它原本的意思（依期間篩事件日），`applied` 照實寫 |
| per_period（D-064） | 衍生指標本身是 per_period；跨桶位要依同粒度分組 |
| 治理 | 項以 Ref 進參照閉包：`impact(total_assets)` 列出所有衍生指標；被引用的指標不能刪（H-002 R8）；項指標核可時重跑衍生指標的驗收題（DM-R12）。項指標核可改了口徑、衍生指標的題目結果因此改變時，由第 7 項的比對擋下或要求 `accept_change` |
| 規則 | DM-R11；`context` 簡報列出項帶進來的規則 |
| 快取（T-066） | 照現有：key 含指標 id 與參數；任何核可（含項指標）都會換世代、整包清掉，不需要另外處理 |
| 遮罩（D-034、D-065、D-070） | 每個項各自做現有檢查：機密維度不能篩、受限身分的細粒度限制、最小分組。任一項的組被最小分組遮掉 → 該列 `value` 與該項欄都回 `***`，警告寫哪一項 |
| citation（T-072） | 見介面契約 |
| `aggregate: ratio`、`ratio_to` | 不變；衍生指標是較通用的形狀，`ratio_to` 保留（不破壞既有呼叫） |

## 驗收情境

| # | 前提 | 動作 | 期望 |
| --- | --- | --- | --- |
| DM-S1 | finance：`revenue`、`total_assets` 已核可；衍生 `jcic_e7d` 已核可 | `compute(jcic_e7d, period=2025)` | 與現有 `jcic_e7` 的 2025 值相對差 < 1e-9 |
| DM-S2 | 同上，P6 衍生版 | `compute(jcic_p6d, period=2025)` | 與現有 `jcic_p6` 相同 |
| DM-S3 | DM-S1 | `compute(jcic_e7d, period="2024..2025", group_by=["year"])` | 兩列；2024 value 空值且 `incomplete` 指出 ta_prev 2023 |
| DM-S4 | DM-S1 | 對 2025 分別 compute revenue（2025）、total_assets（2025）、total_assets（2024） | 與 DM-S1 回應的 rev、ta、ta_prev 欄相同（DM-I2） |
| DM-S5 | 一個 count 指標 ÷ count 指標的衍生指標（測試用 mock） | compute | 小數結果，不是整數截斷（DM-I4） |
| DM-S6 | 分母項為 0 | compute | value 空值，`incomplete` 寫「分母為 0」 |
| DM-S7 | 表格 DM-R3、R7、R8 各一個錯誤 yaml | propose | 都擋下，沒有寫檔 |
| DM-S8 | 項 revenue 是草稿 | approve 衍生指標 | 拒絕，列出 rev |
| DM-S9 | business 身分、項讀到機密欄位 | 依細粒度維度 compute | 與單獨 compute 該項相同的拒絕（D-065） |
| DM-S10 | update `total_assets` SQL 並核可 | 再 compute `jcic_e7d` | 用新口徑；快取沒有回舊值 |
| DM-S11 | 月度衍生指標，`shift: {years: -1}`（同期） | `compute(period=202511)` | 項取 2024-11 |
| DM-S12 | `period=2026`（今天 2026-12-01） | compute | value 空值，`incomplete` 寫還沒結束（A-2 預設） |

## 非功能需求

- 規模上限：項 ≤ 8；桶位 × 項 ≤ 120；公式 ≤ 300 字。
- 一次 compute 只送一段 SQL 到 Source（伺服器組，sqlglot AST，不拼字串；所有值參數綁定）。
- 效能：finance mock 上 `jcic_e7d` 2 個年度桶位的時間 ≤ 3 個項單獨 compute 時間總和的 1.5 倍（load < 6 時量，D-105）。
- 稽核：與 compute 相同（tool＝compute），args 原樣記錄。

## 假設中的 OQ

- A-2（未結束的桶位給空值還是部分值），預設空值。見任務單「架構師規格」。

## 不做的事

- 不支援跨 Source 的項（第 2 項，建議第二版）。
- 不支援衍生的衍生、函式（abs、round、取最大）、條件式。
- 不支援滾動期間（近 12 個月、TTM）與年化；需要時另寫指標（第 10 項）。
- 不支援 `compare`、`ratio_to` 搭配衍生指標。
- 不自動把 finance 的 58 個指標改寫成衍生指標（示範改寫 E7、P6 兩個是實作卡 T-081-3C 的驗收手段）。

## 實作卡

| 卡 | 內容 | 獨立驗收 | 相依 |
| --- | --- | --- | --- |
| T-081-3A 衍生指標的形狀與驗證 | `entities.py` 加 `Derived`／`Term`；公式解析器（只認文法，不 eval）；DM-R1、R3、R6（粒度）、R7、R8 的驗證接到 store 驗證、propose／update、`fly check`；approve 的 DM-R10；`get`／`context` 顯示公式與項 | DM-S7、DM-S8；`impact(total_assets)` 列出衍生指標 | 無 |
| T-081-3B 衍生指標的 compute | 逐桶位、位移、三種項、對齊、公式編譯（DM-I4）、`incomplete`、未結束桶位、共通維度與篩選、遮罩檢查、回應與 citation | DM-S1～S6、S9～S12（S1、S2 用測試專用 mock 或 finance 臨時語意根，不改 examples/finance） | 3A |
| T-081-3C 文件與示範 | semantic-guide 指標一節加衍生指標；analyst-guide 加一段；finance 以 E7、P6 示範衍生版並與現有值對照（寫在 runs 紀錄，不改受保護檔） | 文件審閱；DM-S1、S2 在真 finance 上跑一次 | 3B |

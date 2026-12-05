# T-011：受控計算 `compute`（固定 SQL 答題，降低模型寫錯 SQL）

- 狀態：待驗收
- 執行角色：implementer（獨立 agent）；驗收：另一個 agent＋holdout 第三批、clinic 第二批
- 擁有者：lead
- 追溯：D-033；使用者 2026-12-05「我希望是固定 sql function 讓語言模型出錯的機會下降」

## 目標

一般問題（某指標、某期間、按某維度分組、篩選、排名、兩指標相除、期間比較）AI 不必寫 SQL：呼叫 `compute`，伺服器只用核可過的指標 SQL、關聯、欄位組出查詢、套用規則、回傳結果與實際執行的 SQL。

## 規格

| 項目 | 規格 |
| --- | --- |
| 輸入 | `metric`（id）、`period`（from/to 或 YYYYMM／季／年；依 metric 的 time_field 過濾）、`group_by`（維度 id 清單：欄位或經 relation 可到達的欄位，例如客戶→地區名稱；`month`／`quarter`／`year` 時間粒度）、`filters`（維度＝值或 in；值用參數綁定，不拼字串）、`order`、`top`（含並列，RANK）、`ratio_to`（另一指標，同維度相除）、`compare`（另一期間，回差額與成長率）、`fill_zero`（全部桶位列出） |
| 組 SQL | `WITH m AS (<metric sql>)` 外層彙總；維度用 relation 的 join 鍵與 field 的 column；不允許 AI 傳任何 SQL 片段 |
| 驗證 | 未知 id、維度從該指標到不了、期間格式錯 → 可讀錯誤並列出可用的維度（從指標輸出欄位經 relation 推得） |
| 輸出 | 結果列、執行的 SQL、套用的規則與定義一行摘要、`path: compute` |
| 列出能力 | `list_dimensions(metric)` 或併入 `get(metric)`：可用的維度與時間粒度 |
| query 備援 | 自由 SQL 的回應加 `path: free_sql` 與提醒「若是指標問題請改用 compute」；兩條路都寫稽核／回饋紀錄 |
| 方言 | PostgreSQL 與 SQLite（日期粒度函式集中在 sources.py） |
| 通用 | 不得有行業詞；指標的 `sql` 輸出欄位慣例（時間欄、鍵欄、value_column）寫進 docs/semantic-guide.md |
| 串接 | `fanout` 維持；文件說明 compute 與 fanout 的分工（compute＝單指標彙總，fanout＝沿關聯取明細） |
| 測試 | `tests/test_compute.py`：中性小語意（SQLite）＋實際 core 指標各數題，對照手寫 gold；core 用 holdout2 的 G01、G02、G03、G07、G12 等能用 compute 表達的題，結果須與 gold 相同 |

## 完成條件

- [ ] 上表；`fly check` 綠燈
- [ ] 結果一節：holdout2 20 題裡有幾題可以只用 compute 答（列出），其餘題型缺什麼

## 結果

執行者：implementer agent（2026-12-05）。依卡片規格＋D-037（架構審查，覆寫卡片衝突處）實作。

**做了什麼**

| 項目 | 實作 |
| --- | --- |
| 模組 | `src/semantic_mcp/compute.py`（`Computer`）；server.py 只加 `compute`、`list_dimensions` 兩個工具（經 `register`，會被 auth／audit hook 包住）與 query 回應的 `path: free_sql`＋`hint` |
| 組 SQL | sqlglot AST：`WITH m1 AS (<指標 sql>)` → 分組彙總 CTE → （ratio_to／compare 依維度值聯集對齊，NULL 相等）→ （fill_zero 網格）→ RANK；AI 不傳任何 SQL 片段 |
| 維度 | 鍵欄的語意型別 → 主鍵是該型別的表 → 只沿多對一關聯（n-1、1-n 反向、1-1），最多 3 段；n-n 與往多的一邊不走；多條路徑時回錯誤並列路徑，要 `via` |
| 期間 | YYYY／YYYYQn／YYYYHn／YYYYMM／YYYYMMDD／起..迄／{from,to}；條件轉時間欄原生格式、參數綁定、欄位不套函式 |
| 其他 | filters（=、!=、in、not_in、>、>=、<、<=；代碼欄位可用代碼名稱或同義詞）、top（RANK 並列，0 不列入）、order、ratio_to（各自彙總再相除）、compare（value／compare_value／diff／growth）、fill_zero、`:as_of` 綁今天、`additivity: snapshot` 拒絕依時間分組與 compare、`aggregate: ratio` 拒絕並指向 ratio_to |
| 元模型 | `Metric.outputs`（沿用 Function 的 Output）、`Metric.additivity`；沒宣告 outputs 時退回慣例（回應附 `conventions` 註記） |
| 方言 | `sources.py`：`time_bucket`（字串格式用 substr、日期型別用 TimeToStr）、`time_bound`、`null_safe_eq`；PostgreSQL 與 SQLite 都測過 |
| 稽核 | 兩條路都經 T-010b 的稽核 hook（`tool` 欄＝compute／query）；query 回應另標 `path: free_sql` |
| 測試 | `tests/test_compute.py` 30 項：圖書館 SQLite 中性語意 14 項（含機密維度遮罩）（對照手寫 gold）＋core holdout2 14 題對照 gold＋core 錯誤 2 項；合併 claude/eloquent-faraday-o5nh8z 39afced 後全套 542 passed、14 xfailed |

**D-037 退回慣例的 core 指標**：12 個全部（都沒有 `outputs`），時間欄靠 `doc_date`、鍵欄靠欄名 `customer_id`。compute 不能用或受限的：
- `ar_collection_rate`：`aggregate: ratio` → 拒絕；需拆成「已沖金額」「應收金額」兩個指標再用 ratio_to（T-012）
- `overdue_ar`：sql 沒有時間欄 → 不能給 period／時間分組（不給 period 可用，例如 `overdue_days > 60`）；基準日寫死 `DATE '2026-12-01'`，應改 `:as_of`
- `ar_balance`：語意上是存量，未標 `additivity: snapshot`（目前仍可依時間分組，建議 T-012 補標）

**holdout2 20 題**

| 類別 | 題號 | 說明 |
| --- | --- | --- |
| 只用 compute、結果直接等於 gold（14，70%） | G01 G02 G03 G04 G05 G06 G07 G08 G10 G11 G12 G15 G17 G19 | 測試逐題對照 gold |
| compute＋讀結果做一步簡單判斷（3） | G09（ar_balance 至 10/31 依客戶，取值 > 0）、G16（6 月 vs 第三季 compare，第三季 ÷3）、G20（collection_days 依客戶＋收款天數分組，數值 > 天數的列數＝191） | 已手動驗證等於 gold；缺「依彙總值篩選（HAVING）」與「彙總後再算」 |
| compute 表達不了（3） | G13 收款率（缺分子／分母兩個指標，ratio 型被 D-037 拒絕）、G14 未出完訂單數（缺「相異鍵計數」或對應指標）、G18 開過帳單但沒收過款（兩集合相減） | 需補語意（T-012）或另加 measure／集合運算 |

補上 G13 的兩個指標即達 15/20（75%，架構審查目標）；再加「依彙總值篩選」可到 18/20。

**留下的資產**：compute.py、sources 的時間粒度 AST 函式、test_compute 的中性語意 fixture、docs/semantic-guide.md「metric 的 SQL 輸出欄慣例」「compute 與 fanout 的分工」。

**未做／建議**：server 的 INSTRUCTIONS 步驟 2 還寫「寫 SQL 用 query」，應改成「指標問題先用 compute」（為避免與 T-009 衝突沒動）；「宣告預設路徑」目前沒有欄位可寫，只支援 via。

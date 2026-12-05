# T-011：受控計算 `compute`（固定 SQL 答題，降低模型寫錯 SQL）

- 狀態：進行中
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

（執行者填）

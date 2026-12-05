# T-031 T-030 驗收問題（T30V-1～5）＋ MySQL 連線層防護

- 誰要的：lead（/goal 可上線）；對應 H-003
- 能做小一點嗎：T30V-2 與連線層防護（MySQL 目前只靠 guard 一層）是主要價值；其他是小修
- 輸入：eval/runs/2026-12-05-t030-verify.md、tests/test_t030_verify.py、src/semantic_mcp/sources.py（guard、_DENY_FUNCS、禁表清單、連線建立／執行）、src/semantic_mcp/store.py（_physical_name、_scan）、src/semantic_mcp/server.py（Tools.tables_in_sql）
- 允許路徑：src/semantic_mcp/**、tests/test_t031.py（新）、tests/test_t030_verify.py（只移除 T30V-1～5 的 xfail）、docs/deploy.md、本卡結果段

## 完成條件

- [ ] T30V-1 同名 CTE 不再把帶 schema 前綴的真表排除
- [ ] T30V-2 guard 的函式／INTO 檢查：兩種字串讀法（標準／反斜線）邊界不同時直接拒絕
- [ ] T30V-3 _physical_name 正確處理引號內含點的表名
- [ ] T30V-4 MASTER_GTID_WAIT 等 MariaDB 等待函式加入禁用
- [ ] T30V-5 `'into' outfile` 這類字串＋別名不誤擋
- [ ] MySQL 連線層：每個查詢在唯讀交易裡跑（START TRANSACTION READ ONLY／SET SESSION TRANSACTION READ ONLY）並設語句時限（max_execution_time 或 MariaDB max_statement_time，沿用現有逾時設定）；guard 拒絕 `FOR UPDATE`／`LOCK IN SHARE MODE`／`FOR SHARE`；MySQL 系統表（mysql.*、performance_schema.*、sys.*、information_schema.processlist）加入禁表
- [ ] guard 遇到 TokenError／RecursionError 一律拒絕（不丟未處理例外）
- [ ] 沒有 MySQL 可實跑：連線層用假連線物件測送出的 SQL
- [ ] `fly check` 通過

## 結果

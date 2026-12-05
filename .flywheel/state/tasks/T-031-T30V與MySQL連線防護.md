# T-031 T-030 驗收問題（T30V-1～5）＋ MySQL 連線層防護

- 誰要的：lead（/goal 可上線）；對應 H-003
- 能做小一點嗎：T30V-2 與連線層防護（MySQL 目前只靠 guard 一層）是主要價值；其他是小修
- 輸入：eval/runs/2026-12-05-t030-verify.md、tests/test_t030_verify.py、src/semantic_mcp/sources.py（guard、_DENY_FUNCS、禁表清單、連線建立／執行）、src/semantic_mcp/store.py（_physical_name、_scan）、src/semantic_mcp/server.py（Tools.tables_in_sql）
- 允許路徑：src/semantic_mcp/**、tests/test_t031.py（新）、tests/test_t030_verify.py（只移除 T30V-1～5 的 xfail）、docs/deploy.md、本卡結果段

## 完成條件

- [x] T30V-1 同名 CTE 不再把帶 schema 前綴的真表排除
- [x] T30V-2 guard 的函式／INTO 檢查：兩種字串讀法（標準／反斜線）邊界不同時直接拒絕（改成「邊界不同且另一種讀法下字串外有危險字才拒絕」，見 B1）
- [x] T30V-3 _physical_name 正確處理引號內含點的表名
- [x] T30V-4 MASTER_GTID_WAIT 等 MariaDB 等待函式加入禁用
- [x] T30V-5 `'into' outfile` 這類字串＋別名不誤擋
- [x] MySQL 連線層：每個查詢在唯讀交易裡跑（START TRANSACTION READ ONLY／SET SESSION TRANSACTION READ ONLY）並設語句時限（max_execution_time 或 MariaDB max_statement_time，沿用現有逾時設定）；guard 拒絕 `FOR UPDATE`／`LOCK IN SHARE MODE`／`FOR SHARE`；MySQL 系統表（mysql.*、performance_schema.*、sys.*、information_schema.processlist）加入禁表
- [x] guard 遇到 TokenError／RecursionError 一律拒絕（不丟未處理例外）
- [x] 沒有 MySQL 可實跑：連線層用假連線物件測送出的 SQL
- [x] `fly check` 通過

## 結果

實作者：T-031 implementer（2026-12-05）。沒有 MySQL 可實跑，連線層用假 DB-API 模組（記錄送出的 SQL）經過真正的 SQLAlchemy MySQL 方言與 `sources.run` 測。沒有碰 PG。

| 項目 | 改動 |
| --- | --- |
| T30V-1 | `server._real_table`：帶 schema／資料庫前綴的表一律算真表；沒前綴又與 CTE 同名時依位置判斷（非遞迴 WITH 的 CTE 內文只看得到排在前面的 CTE；WITH RECURSIVE 與 SQL Server 看得到自己） |
| T30V-2 | guard（mysql／方言不明）：反斜線讓兩種字串讀法邊界不同時，兩種讀法下「字串外」都不可出現 `_DENY_FUNCS`、OUTFILE／DUMPFILE、列鎖、`mysql.`／`sys.`／performance_schema／processlist、分號，否則拒絕；`--`、`#` 不當註解（保守） |
| T30V-3 | `store.physical_table_name`：依 `""`／`[..]`／反引號切段，取最後一段；`_physical_name` 改用它 |
| T30V-4 | `_DENY_FUNCS` 加 `master_gtid_wait` |
| T30V-5 | INTO 檢查只認 `TokenType.INTO` 關鍵字 |
| MySQL 連線層 | `engine()` 對 mysql／mariadb 網址：pool_pre_ping、連線池大小、`connect_timeout`（pymysql／mysqldb／mariadbconnector）；`connect` 事件跑 `mysql_session_setup`：查 `VERSION()`，送 `SET SESSION TRANSACTION READ ONLY` 與 `SET SESSION max_execution_time = <ms>`（MariaDB：`max_statement_time = <秒>`），失敗就讓連線失敗；`run()` 每段查詢先 `START TRANSACTION READ ONLY`，結束 rollback |
| 列鎖、系統表 | guard 拒絕 `exp.Lock`（FOR UPDATE／FOR SHARE／LOCK IN SHARE MODE）；`mysql.*`、`performance_schema.*`、`sys.*`（mysql／方言不明）與 `information_schema.processlist`（所有方言）拒絕 |
| 例外 | guard 外包一層：RecursionError 與其他任何非 RejectedSQL 例外（TokenError、ParseError…）都轉成 RejectedSQL |
| 文件 | docs/deploy.md 的 MySQL 段與 `SEMANTIC_STATEMENT_TIMEOUT_MS` 說明 |

B 決策（請 lead 記入 DECISIONS.md）：
- B1 T30V-2 不採「邊界不同就直接拒絕」：既有測試 `test_t030.py::test_guard_legit_sql_passes` 的 `'O\'Brien%'` 必須放行（不改其他測試期望）。改成兩種讀法下字串外都沒有危險字才放行；危險字為 `_DENY_FUNCS`＋OUTFILE／DUMPFILE＋列鎖＋MySQL 系統表＋分號，比對時不去 `--`／`#` 註解（寧可多擋）。
- B2 列鎖只在 PostgreSQL 以外的方言由 guard 拒絕：PG 的唯讀交易本來就拒絕（`test_t010c_verify` 期待錯誤訊息帶 read-only）。
- B3 `mysql.`／`sys.`／`performance_schema.` 只在 mysql／方言不明時拒絕（SQL Server 的 `sys.tables`、PG 自建的同名 schema 不誤擋）；`information_schema.processlist` 所有方言都拒絕。
- B4 MySQL 唯讀雙層：連線時 `SET SESSION TRANSACTION READ ONLY`（連線池重用也有效）＋每段查詢 `START TRANSACTION READ ONLY`；以 `SELECT VERSION()` 含 `mariadb` 分辨 MariaDB；設定失敗不降級，連線直接失敗。
- B5 不在連線上改 `sql_mode`（會改變使用者資料庫的語意，例如 ONLY_FULL_GROUP_BY），T30V-2 只在語法層處理。

測試：tests/test_t031.py 新增 191 例（含合法 SQL 不誤擋 18 例、反斜線合法寫法 12 例、同名 CTE 不誤警告 6 例）；tests/test_t030_verify.py 移除 T30V-1～5 的 5 個 xfail 標記，這 11 例全過。`fly check`（PYTHONPATH=src、SEMANTIC_ALLOW_SUPERUSER=1、SEMANTIC_TODAY=2026-12-01）：通過，pytest 2495 passed、5 skipped、2 xfailed。

剩下：不帶 schema 的系統表（預設資料庫就是 `mysql`）仍靠資料庫權限擋（已寫進 deploy.md）；doris 等非標準 MySQL 方言名不在範圍。
可重複使用的資產：tests/test_t031.py 的 `_fake_dbapi`（假 MySQL DB-API，可測任何 MySQL 連線層行為）。

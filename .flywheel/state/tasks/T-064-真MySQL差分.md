# T-064 用真的 MySQL 8 與 MariaDB 跑 guard 差分（上線條件）

- 誰要的：使用者授權（D-127）；驗收報告的正式上線條件「用真 MySQL 跑一次 guard 差分」；對應 H-003
- 能做小一點嗎：不行，這是唯一還沒在真伺服器驗證的安全假設：guard 對 MySQL／MariaDB 的「讀法」（反斜線、ANSI_QUOTES、`--x`、可執行註解、數字黏字、系統 schema）是否和伺服器實際行為一致
- 環境：apt 有 mariadb-server 10.11 與 mysql-server 8.0（兩者衝突不能同時裝）。建議：apt 裝 mariadb-server；MySQL 用 `apt-get download mysql-server-core-8.0 mysql-client-core-8.0` 再 `dpkg -x` 到 /opt/mysql8，用 `mysqld --initialize-insecure --datadir=... --port=3307 --socket=...` 獨立啟動。兩者都只聽 127.0.0.1
- 方法（概要）：對 guard 判定「放行」的 SQL，在真伺服器上確認不會執行危險動作（讀系統表、sleep、檔案、鎖、改 session 變數等）；對 guard 判定「拒絕」的抽樣，確認伺服器確實會把它讀成危險內容或語法錯誤（看 guard 是否過度保守，記錄即可）。重點是放行集合：每個放行例在伺服器上以監測手段（例如 general_log、performance_schema、`SHOW WARNINGS`、計時、在測試庫放「誘餌」系統表權限）判定有沒有越界
- 語料：eval/tools/guard_differential_t037.py、t039v、t042v、t047v、t058 的產生器＋各 tests/test_t03*_verify.py、test_t04*_verify.py 裡的 MySQL 攻擊例
- 每個 sql_mode：''、ANSI_QUOTES、NO_BACKSLASH_ESCAPES、兩者、ANSI、ORACLE（MariaDB）、MSSQL（MariaDB）、PIPES_AS_CONCAT、HIGH_NOT_PRECEDENCE、預設
- 允許路徑：eval/tools/mysql_real_diff.py（新）、eval/runs/2026-12-06-mysql-real-diff.md（新）、tests/test_t064_mysql_real.py（新；沒有 MySQL 時 skip）、本卡結果段。**不改 src**：發現問題就寫成「T64-n」列在結果段，lead 另開卡修
- 規則：MySQL／MariaDB 的資料目錄放 /tmp/claude-0/s/631035345649/scratchpad/t064/；做完停掉服務（資料留著無妨）；共用 PG 的 erp_mock、saas_mock 只讀；不讀 /root/*_secret、/root/sealed；不改 eval/questions.yaml

## 完成條件

- [ ] MySQL 8 與 MariaDB 10.11 都起得來，記錄版本與啟動指令
- [ ] guard 放行的 SQL ≥ 5 萬例 × 兩種伺服器 × 主要 sql_mode 在真伺服器上執行（唯讀帳號、語句時限），越界 0 例；有越界就列 T64-n 附重現
- [ ] guard 的「讀法」與伺服器一致性：對反斜線／引號／註解／數字黏字的邊界例，比對伺服器實際斷詞（例如用 `SELECT` 回傳值判斷字串邊界）與 guard 的推定，列不一致清單
- [ ] guard 拒絕例抽樣 ≥ 5 千：伺服器實際行為分類（危險／語法錯誤／其實無害）＝過度保守率
- [ ] 啟動連線層防護（T-031／T-032：READ ONLY 交易、max_execution_time／max_statement_time、讀 sql_mode）在真伺服器上生效的測試

## 結果

## 驗收

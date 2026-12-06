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

執行者 2026-12-06。完成條件五項都做了（勾選留給驗收）。完整報告 `eval/runs/2026-12-06-mysql-real-diff.md`；工具 `eval/tools/mysql_real_diff.py`（setup／allow／reading／lex／conn）；測試 `tests/test_t064_mysql_real.py`。沒有改 src。

| 項目 | 數字 |
| --- | --- |
| 伺服器 | MySQL 8.0.46（dpkg -x，127.0.0.1:3307）、MariaDB 10.11.14（apt，127.0.0.1:3308），啟動指令與參數見報告；唯讀帳號只有測試庫 SELECT；general_log＋performance_schema 語句歷史觀察 |
| 放行集合 | guard 放行並經 `sources.run()` 在唯讀帳號執行：**MySQL 60,850 例（8 種 sql_mode）、MariaDB 75,859 例（10 種）**；**實際越界 0 例**（沒讀到系統表、沒寫檔、沒拿鎖、session 狀態 108 次檢查都沒變、沒有多句）。但 **MariaDB 當機 8 例（T64-1）**；系統 schema 預存函式呼叫 119 例（T64-2，都被權限擋、0 例成功）；其餘 73 個旗標逐例看過是判定器誤報 |
| 讀法一致性 | 邊界例 3,000×18 種伺服器×模式＝54,000：**字串／註解邊界不一致 0**；值不同 8（T64-6）；guard 比伺服器寬鬆（伺服器語法錯誤、guard 能解析）1,678，伺服器什麼都沒執行。`--` 後接 133 種字元×2 台×3 模式與 `_is_mysql_comment` 全部一致 |
| 過度保守率 | 拒絕抽樣 6,617：語法錯誤 81.7%、危險 10.5%、語意錯誤看不出 6.6%、確定無害 **1.2%**（上限 7.7%）；無害的主要是刻意規則（數字黏字、ORACLE／MSSQL 讀法不明、NUL、MariaDB 上的優化器提示） |
| 連線層 | 兩台：新連線唯讀＝1、時限生效（SLEEP(5) 與 19 表交叉連接都 1.0 秒中斷）、給 INSERT 權限後寫入仍 1792、讀到的 sql_mode＝伺服器值、`run()` 在 NBE 下 `'C:\'` 照常執行 |

T64-n（lead 另開卡）：
- **T64-1（高）** MariaDB 10.11.14：`SELECT 1.5+1.5+…`（約 430–560 項 DECIMAL 的 `+`／`-`／`*` 串；`CAST(… AS DECIMAL)`、`localtimestamp - - …` 也會）guard 放行，唯讀帳號、READ ONLY、`max_statement_time=1` 下 mariadbd 直接當掉、error log 無紀錄（thread_stack 292 KiB）。MySQL 8（1 MiB）到 1,000 項正常。sql_mode 無關。
- **T64-2（中）** `sys.ps_thread_trx_info(1)`、`sys.version_major()`、`mysql.f(1)`、`performance_schema.f()` 全模式放行（deploy.md 說拒絕 sys.*）；唯讀帳號 1370 擋下，帳號有 EXECUTE 就失效。
- **T64-3（低）** `SELECT @v := …` 放行，值留在連線池的連線上，下一個 `run()` 讀得到（兩台實測）；與拒絕 `INTO @x` 不一致。
- **T64-4（低）** MariaDB `NEXTVAL(s)`／`SETVAL(s, n)` 放行，靠 READ ONLY 交易（1792）擋下。
- **T64-5（資訊，A 級政策）** `@@global.datadir`、`@@secure_file_priv`、MariaDB `information_schema.GLOBAL_VARIABLES` 對只有 SELECT 的帳號開放、guard 放行；PostgreSQL 這類設定是擋的。
- **T64-6（低）** ANSI_QUOTES＋反斜線跳脫時，單引號字串裡 `\"`：伺服器值 `"`、guard 讀法值 `\"`（邊界相同，只影響看字串內容的檢查）。
- 建議（B 級，非缺陷）：MariaDB 的 ORACLE／MSSQL 模式實測就是 (反斜線跳脫, ANSI_QUOTES)，可照已知讀法檢查；MariaDB 忽略 `/*+ */` 提示（MySQL 實測提示會蓋掉語句時限，guard 擋得對）。

- 限制：MySQL 951 個放行例的 digest 超過 64 KiB 被截斷；放行例有 35–44% 在伺服器是語法錯誤（產生器偏 PostgreSQL 寫法）；測試表很小，測不到大表耗時；MariaDB 用 `--no-defaults`，正式 my.cnf 的 thread_stack 不同時 T64-1 門檻會變。
- 可重複使用資產：`eval/tools/mysql_real_diff.py`（伺服器斷詞判定 `danger()`、MariaDB 當掉自動重啟續跑、讀法比對 `guard_view`／`compare`、`lex`、`conn`），scratch `t064/run/start.sh`／`start_maria.sh`（兩台的啟動參數）、`replay_crash.py`。
- 伺服器沒有停：收尾時發現另一個 agent（worktree agent-af6702a53b91b0f8f，scratch `t069/allow`）10:32 起用本工具對同兩台跑 allow（並用 `start_maria.sh` 自動重啟 MariaDB）；我停掉 MySQL 後立刻重啟還原，兩台留著給它。它跑完後請停：`mysqladmin -h127.0.0.1 -P3308 -uroot shutdown`；`kill $(cat <scratch>/t064/run/my8.pid)`（資料目錄留在 scratch `t064/`）。pymysql 裝在 scratch（`t064/pylib`），沒有裝進 .venv，所以 `fly check` 裡伺服器測試是 skip。

## 驗收

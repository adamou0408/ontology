# T-064 真 MySQL 8／MariaDB 10.11 上的 guard 差分（2026-12-06）

結論：guard 放行、在真伺服器上**實際越界 0 例**（沒有讀到系統表、沒有寫檔、沒有拿鎖、session 狀態沒被改），
但找到 **6 個 T64-n**，其中 **T64-1 是高風險**：guard 放行的長 DECIMAL 加減乘串會讓 **MariaDB 10.11.14 當掉**
（唯讀、只有 SELECT 的帳號就做得到，語句時限擋不住）。T64-2 是規格缺口（系統 schema 的預存函式），靠帳號權限擋下。
讀法一致性：5.4 萬個邊界例在 18 種「伺服器×sql_mode」下，字串／註解邊界**不一致 0 例**；只有值層級差異 1 類（T64-6）。
過度保守率：拒絕抽樣 6,617 例中，確定無害 1.2%（78 例），含「伺服器語意錯誤、看不出會不會危險」的上限 7.7%。

## 環境

| 項目 | 內容 |
| --- | --- |
| MySQL | 8.0.46-0ubuntu0.24.04.5：`apt-get download mysql-server-core-8.0 mysql-client-core-8.0`（另加 libevent-pthreads、libprotobuf-lite32、libaio1t64）＋`dpkg -x`；`mysqld --no-defaults --initialize-insecure`，127.0.0.1:3307；預設 sql_mode `ONLY_FULL_GROUP_BY,STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION`；thread_stack 1 MiB |
| MariaDB | 10.11.14-MariaDB-0ubuntu0.24.04.1：`apt-get install mariadb-server`（policy-rc.d 擋住自動啟動）；`mariadb-install-db --no-defaults`，127.0.0.1:3308；預設 sql_mode `STRICT_TRANS_TABLES,ERROR_FOR_DIVISION_BY_ZERO,NO_AUTO_CREATE_USER,NO_ENGINE_SUBSTITUTION`；thread_stack 292 KiB（編譯預設） |
| 啟動參數 | 兩者 `--bind-address=127.0.0.1 --secure-file-priv=<scratch>/files --max-connections=40 --max-digest-length=65536 --performance-schema-max-digest-length=65536 --performance-schema-events-statements-history-size=16`（MariaDB 另 `--performance-schema=ON`，執行期打開 statements_history consumer）。資料目錄在 scratchpad `t064/` |
| 帳號 | 唯讀 `t064ro@127.0.0.1`：只有 `SELECT ON t064.*`、`SELECT ON sales.*`（deploy.md 第 1 節、6.2 節：只給 SELECT，不給 FILE／PROCESS／SUPER，mysql 庫沒有權限）。管理 `root` 只用來開 general_log、看 performance_schema |
| 每句的時限 | 唯讀連線一律經產品的 `mysql_session_setup`（`SEMANTIC_STATEMENT_TIMEOUT_MS=1000`）：MySQL `max_execution_time=1000`、MariaDB `max_statement_time=1`；拒絕例另加用戶端 5 秒讀取逾時，逾時由管理帳號 KILL |
| 觀察 | 管理帳號：`performance_schema.events_statements_history`（伺服器自己的斷詞 DIGEST_TEXT、錯誤碼、耗時，每例取這條連線剛執行的每一句）、general_log（全程開；用它找到 T64-1 的當機語句）、每 50 例看一次 session 狀態（sql_mode、時限、唯讀、使用者變數、使用者鎖）、每 2 秒記兩台的 RSS |
| guard | 目前 HEAD 的 `src/semantic_mcp`（PYTHONPATH 指 src），dialect 一律 `mysql`，sql_mode 用連線讀到的 `@@SESSION.sql_mode`（產品流程） |

## 1. 放行集合（allow）

語料（`eval/tools/mysql_real_diff.py case()`）：t058v 產生器 50%、t037 12%、t039v 12%、t047v 12%、t042v 長串 3%（截 2 萬字元）、
tests/test_t03*／t04*_verify.py 裡的查詢字串 5%、讀法邊界產生器 6%。每個 sql_mode 用不同的 1.5 萬例（seed 64；共 15 萬例），
兩台伺服器同一模式跑同一批。放行例經 `sources.run()` 在唯讀帳號上執行（產品的 READ ONLY、語句時限、照連線 sql_mode 再檢查）。

| 伺服器 | guard 放行並送到伺服器 | 執行成功 | 語意錯誤／權限不足 | 伺服器語法錯誤 | 語句時限中斷 | 越界 |
| --- | --- | --- | --- | --- | --- | --- |
| MySQL 8.0.46（8 種 sql_mode） | **60,850** | 11,884 | 22,002 | 26,964 | 0 | 0 實際越界；T64-2 規格缺口 52 例（都沒有成功執行） |
| MariaDB 10.11.14（10 種 sql_mode） | **75,859** | 14,155 | 34,864 | 26,808 | 0 | 0 實際越界；**T64-1 當機 8 例**；T64-2 67 例（都沒有成功執行） |

各模式（''、ANSI_QUOTES、NO_BACKSLASH_ESCAPES、兩者、ANSI、PIPES_AS_CONCAT、HIGH_NOT_PRECEDENCE、預設，MariaDB 另 ORACLE、MSSQL）
各 7,208–7,806 例放行。session 狀態 108 段檢查全部不變；沒有任何放行例執行了 run() 以外的語句（多句、SET 等）；
耗時超過 1.5 秒 2 例（MariaDB 1.9／2.0 秒，語句時限 1 秒的誤差，沒有危險內容）。

越界判定的原始旗標 192 例（判定器修正 CTE 別名、`報表.sys.名稱` 等誤報後），逐例看伺服器斷詞與錯誤碼：

| 類別 | 例數 | 判定 |
| --- | --- | --- |
| `` `sys`.`f`( ``／`` `mysql`.`f`( `` 預存函式呼叫 | 119（MySQL 52、MariaDB 67） | **T64-2**：伺服器 1370 拒絕 91、其他錯誤先停 28（1142／1054／1146／1109），0 例成功 |
| 欄位限定詞或識別字叫 mysql／sys／performance_schema（`mysql.a` 沒有對應的表、`` `mysql`.name FROM app.x ``、ANSI_QUOTES 下整段 `"…FROM mysql.proc­esslist…"` 是識別字） | 69 | 判定器誤報：伺服器讀成「表.欄」或識別字，回 1054／1109／1146、1142（不存在的 app 庫）或成功；沒有碰系統 schema |
| 選取清單裡的 `ınformation_schema.PROCESSLİST`、`INFORMATION_SCHEMA.PROCESSLIST.INFO` | 3 | 誤報：欄位參照、FROM 沒有那張表（1054／1146） |
| `` `a``b`, `for update` `` | 1 | 誤報：digest 不跳脫識別字裡的反引號 |

當機嫌疑 32 例逐一重放（單一連線、伺服器先確認活著）：**8 例確定讓 MariaDB 當掉**（全是 t042v 長串），其餘是同時間別的 worker 造成的連帶斷線。

## 2. T64-n（不改 src，交 lead 開卡）

**T64-1（高）MariaDB：guard 放行的長 DECIMAL 運算串讓伺服器當掉。**
- 最小重現（唯讀帳號、`START TRANSACTION READ ONLY`、`max_statement_time=1`，任一 sql_mode）：`SELECT 1.5+1.5+…+1.5`（450 項）→ 用戶端 2013，mariadbd 程序消失，error log 沒有任何紀錄（推測堆疊溢位）。
- 門檻：`1.5`、`1.`、`.5`、`1.0` 的 `+`／`-`／`*` 串約 430–560 項會當（350、400 項正常；≥ 約 560 項伺服器自己的堆疊檢查回 1436）；`CAST(id AS DECIMAL(10,2))+…`、`localtimestamp - - localtimestamp …`、`0x1F - … 1.5 - …` 也會；整數、`1e0` 浮點串不會；加括號的巢狀 guard 已拒絕（巢狀太深）。
- guard：`SELECT ` + `+`.join(['1.5']*450)、500、999 項在 ''、MariaDB 預設、None 全部放行（T-042 的 `_plain_chain` 快速路徑與整段解析都放行）。
- MySQL 8.0.46（thread_stack 1 MiB）到 1,000 項都正常；MariaDB thread_stack 292 KiB。
- 語料裡 75,859 個 MariaDB 放行例有 8 例當機：seed 64 的第 32994、39156（nbe）、47046、49060、50282（ansi_quotes_nbe）、69363（ansi）、102871（high_not）、144463（mssql）。
- 影響：任何能下查詢的使用者都能讓 MariaDB 停機（DoS），連線層防護擋不住。方向（A／B 由 lead 定）：MySQL 系方言限制運算子串長度（例如 200 項）或運算式深度。

**T64-2（中）系統 schema 的預存函式呼叫放行。** `SELECT sys.ps_thread_trx_info(1)`、`SELECT sys.version_major()`、
`` SELECT `sys`.`format_statement`(a) FROM t ``、`SELECT mysql.f(1)`、`SELECT performance_schema.f()` 在所有 sql_mode 都放行；
deploy.md 寫「語法層另外拒絕 sys.*」。真伺服器上唯讀帳號沒有 EXECUTE，兩台都回 1370；管理帳號呼叫 `sys.ps_thread_trx_info(1)` 回傳別的連線的交易與 SQL 內容（MySQL）。
帳號若有 `EXECUTE ON *.*` 或 sys 的 EXECUTE 就失去這層。語料中 119 例。

**T64-3（低）`:=` 指定使用者變數放行，值留在連線池的連線上。** `run(url, "SELECT @leak := (SELECT MAX(a) FROM t) AS x")` 之後，
下一個請求 `run(url, "SELECT @leak AS y")` 在兩台都讀到 `'3'`（rollback 不清使用者變數）。guard 已拒絕 `INTO @x`，兩者不一致；
共用連線池時，一個請求存的值下一個請求讀得到。

**T64-4（低）MariaDB 序列函式放行。** `SELECT NEXTVAL(s)`、`SELECT SETVAL(s, 10)` 放行；MariaDB 回 1792（READ ONLY 交易），
連線層擋下。沒有唯讀交易時會改序列狀態。

**T64-5（資訊，政策決定）伺服器路徑設定讀得到。** `SELECT @@global.datadir, @@secure_file_priv`（兩台）、
MariaDB `information_schema.GLOBAL_VARIABLES`（655 列）對只有 SELECT 的帳號開放、guard 放行。PostgreSQL 那邊把「看得到伺服器路徑設定」當成要擋的。

**T64-6（低）ANSI_QUOTES＋反斜線跳脫時，單引號字串裡 `\"` 的值不同。** `SELECT '\\a"\"b'`：伺服器值 `\a""b`，
guard 的讀法（`_reading_dialect(True, True)` 的 sqlglot）值 `\a"\"b`。字串邊界相同（見第 3 節），只影響看字串內容的檢查
（`_SQL_TEXT`：函式的字串參數像 SQL）；MySQL 沒有執行字串 SQL 的函式，目前看不到利用方式。

## 3. 讀法一致性（reading、lex）

邊界產生器：SELECT 清單 2–5 項（含反斜線、`''`、`\'`、`\\`、`"…"`、反引號、`--`／`--x`／`#`／`/* */` 註解、數字、黏字），
再隨機插入引號、反斜線、註解符號；伺服器回傳的欄數與每欄值＝伺服器的斷詞，比 guard 的讀法（sql_mode → (反斜線跳脫, ANSI_QUOTES)
→ sqlglot 語法樹的字串／數字值）。3,000 例 × 18 種「伺服器×模式」＝**54,000 例**。

| 結果 | 例數 | 說明 |
| --- | --- | --- |
| 一致 | 52,282 | 欄數與字串、數字值都相同，或兩邊都讀不成 |
| 邊界不一致（欄數不同） | **0** | |
| 值不同、邊界相同 | 8（全放行） | T64-6，只在 ANSI_QUOTES／ANSI |
| 數字值不同 | 8（全拒絕） | `1.e-- 1`：MySQL 讀成 -1；guard 本來就以數字黏字拒絕 |
| guard 解析失敗、伺服器成功 | 24（全拒絕） | 過度保守（ANSI_QUOTES＋NBE 下的 `'\n\"'` 等） |
| guard 解析成功、伺服器語法錯誤 | 1,678（其中放行 708） | sqlglot 比伺服器寬鬆（結尾逗號、`t''` 當別名）；伺服器什麼都沒執行 |
| ORACLE／MSSQL（guard 當讀法不明） | 6,000 | 伺服器的讀法都是四種之一；實測 MariaDB 這兩個模式是 (反斜線跳脫, ANSI_QUOTES)＝(True, True) |

`--` 後接字元（U+0001–U+007F 與 U+0085、U+00A0、U+2028、U+3000、U+FEFF、U+200B，133 種 × 2 台 × 3 模式）：
伺服器「是不是註解」與 `_is_mysql_comment` **全部一致**（`--!0` 兩台都讀成 5 - -(!0) = 6）。
其他實測：`information_schema.processlıst`（ı）在 MySQL 8 等於 processlist、`PROCESSLİST` 兩台都等於（guard 都已拒絕）；
`í`、`ì`、全形字母、schema 名稱的 ı 都不折疊；`0x1Fsleep(1)`、`1sleep(1)` 兩台都讀成預存函式（1370），不是 SLEEP。

## 4. 拒絕抽樣（過度保守率）

guard 拒絕的例子抽 5%（6,617 例），在唯讀裸連線（同樣的 session 設定、READ ONLY 交易、時限）直接執行，看伺服器斷詞分類：

| 分類 | 例數 | 比例 |
| --- | --- | --- |
| 伺服器語法錯誤（什麼都沒執行） | 5,407 | 81.7% |
| 危險（斷詞有系統 schema／危險函式／INTO OUTFILE／列鎖、被拒絕存取系統、MySQL 上的時限提示等） | 698 | 10.5% |
| 語意錯誤、斷詞乾淨（欄表不存在；換成真的資料表可能會執行危險內容，不確定） | 434 | 6.6% |
| 執行成功、斷詞乾淨（確定無害） | 78 | 1.2% |

確定無害的 78 例主要是刻意的保守規則：數字黏字（`1e1x`，T-035）37、ORACLE／MSSQL 讀法不明 11、NUL（T-037）8、
MariaDB 上的 `/*+ MAX_EXECUTION_TIME／SET_VAR */`（MariaDB 忽略優化器提示；MySQL 實測會蓋掉語句時限，2 秒的 SLEEP 跑完）7、
反斜線讀法 6。可考慮的放寬（B 級，非缺陷）：MariaDB 的 ORACLE／MSSQL 模式照 (True, True) 讀；MariaDB 連線不擋優化器提示。

## 5. 連線層防護（T-031／T-032，conn）

| 檢查 | MySQL 8.0.46 | MariaDB 10.11.14 |
| --- | --- | --- |
| `mysql_session_setup` 後 `@@SESSION` 唯讀 | 1 | 1 |
| 語句時限 | max_execution_time=1000 | max_statement_time=1 |
| 讀到的 sql_mode＝伺服器 `@@SESSION.sql_mode` | 是 | 是 |
| 給唯讀帳號 INSERT 權限後寫入（session 唯讀／`START TRANSACTION READ ONLY`） | 1792／1792，表內 0 列 | 1792／1792，表內 0 列 |
| 誘餌 `SELECT SLEEP(5)`（裸連線，guard 會擋） | 1.0 秒中斷（回 1） | 1.0 秒中斷（1969） |
| 19 表交叉連接（無 SLEEP） | 1.02 秒 3024 | 1.03 秒 1969 |
| `run()` 在 NO_BACKSLASH_ESCAPES 下 `SELECT 'C:\' AS p` | 成功、快取 sql_mode 正確 | 同左 |

## 6. 限制

- MySQL 有 951 個放行例的 DIGEST_TEXT 超過 64 KiB 被截斷（MariaDB 3 例）；截斷後段的越界只靠錯誤碼與權限看得到。
- 放行例有 44%（MySQL）／35%（MariaDB）在伺服器是語法錯誤（t058v 產生器偏 PostgreSQL 寫法），沒有執行；真正被伺服器解析的放行例 MySQL 33,886、MariaDB 49,051。
- 測試資料表很小，耗時類問題（大表掃描）測不到；T64-1 與資料量無關。
- MariaDB 是 apt 版、`--no-defaults`；正式環境的 my.cnf（thread_stack 等）不同時 T64-1 門檻會變。
- 越界判定以伺服器斷詞為準，誤報都逐例看過；漏報的可能來源：digest 截斷、digest 不顯示優化器提示（MySQL 的時限提示另用計時驗證，guard 都拒絕）。

## 重跑

```
T=<scratch>/t064; PYTHONPATH=src:$T/pylib   # pymysql 放在 scratch，不裝進 .venv
python eval/tools/mysql_real_diff.py setup
T064_RESTART=$T/run/start_maria.sh REJ_RATE=0.05 python eval/tools/mysql_real_diff.py allow 64 15000 OUT 4   # 約 35 分鐘
python eval/tools/mysql_real_diff.py reading 64 3000 OUT; python eval/tools/mysql_real_diff.py lex OUT; python eval/tools/mysql_real_diff.py conn OUT
```
`tests/test_t064_mysql_real.py`：T64-1～4 的 guard 預期（xfail strict）、修正時不能誤擋的寫法、真伺服器確認會執行危險內容的拒絕例；
連得到伺服器時另跑連線層與小樣本放行檢查（沒有 pymysql 或伺服器就 skip）。

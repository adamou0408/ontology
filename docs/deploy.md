# 部署與掛載

> 類型：操作說明｜讀者：數據部門維護者｜結論：一台公司伺服器跑 MCP server（streamable-HTTP），使用者以個人 token 連線；DB 密碼只放在伺服器環境變數，身分與每包權限來自 token，每個工具呼叫都留稽核紀錄。

## 1. 正式資料庫帳號（一定要做）

T-003 驗收發現：唯讀交易擋得住寫入，但擋不住「讀」。超級使用者可以經 SELECT 讀伺服器檔案（`pg_read_file`）。MCP 已在語法層封鎖這類函式，但帳號本身仍要最小權限：

```sql
CREATE ROLE semantic_mcp LOGIN PASSWORD '***' NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE semantic_mcp SET default_transaction_read_only = on;
ALTER ROLE semantic_mcp SET statement_timeout = '30s';
GRANT CONNECT ON DATABASE erp TO semantic_mcp;
GRANT USAGE ON SCHEMA public TO semantic_mcp;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO semantic_mcp;
-- 不要用 ALTER DEFAULT PRIVILEGES … GRANT SELECT：ETL 重建的表會自動把機密欄位開回來（上線審查二 N-4）；
-- 新表由 DBA 依 1.1 節逐欄授權
-- 不要授予 pg_read_server_files、pg_execute_server_program、pg_read_all_data、pg_monitor 等內建角色
```

server 第一次連線（啟動時與每個 Source 第一次查詢前）會檢查帳號：是 superuser，或屬於
`pg_read_server_files`／`pg_write_server_files`／`pg_execute_server_program`，就拒絕連線、拒絕啟動（T-010c R-06）。
T-015 起也拒絕 `pg_read_all_data`／`pg_write_all_data`（會繞過 1.1 節的欄位 REVOKE）以及
`pg_monitor`／`pg_read_all_settings`／`pg_read_all_stats`（看得到伺服器路徑設定與別人的 SQL）。
監控請用另一個帳號，不要授予 server 用的角色。
只有開發環境（mock 帳號是 superuser）可以設 `SEMANTIC_ALLOW_SUPERUSER=1` 放行。

MySQL／MariaDB（T-030）：MCP 在語法層拒絕可執行註解 `/*! … */`、`/*M! … */`（含優化器提示的寫法）、
`INTO OUTFILE`／`DUMPFILE`／`INTO @變數`，以及 `SLEEP`、`BENCHMARK`、`LOAD_FILE`、`GET_LOCK` 等函式。
帳號仍要最小權限：只給 `SELECT`，不要給 `FILE`、`PROCESS`、`SUPER`，並設 `max_execution_time`。
T-031 起連線層也有防護：每條新連線送 `SET SESSION TRANSACTION READ ONLY` 與語句時限
（MySQL `max_execution_time`、MariaDB `max_statement_time`，沿用 `SEMANTIC_STATEMENT_TIMEOUT_MS`；設定失敗就不用這條連線），
每段查詢以 `START TRANSACTION READ ONLY` 開始、結束後 rollback。語法層另外拒絕 `FOR UPDATE`／`FOR SHARE`／`LOCK IN SHARE MODE`、
`mysql.*`／`performance_schema.*`／`sys.*`／`information_schema.processlist`，以及字串裡的反斜線讓字串邊界隨 `sql_mode`
（`NO_BACKSLASH_ESCAPES`／`ANSI_QUOTES`）改變、而另一種讀法下字串外有危險函式或寫法的查詢（單引號請用 `''` 跳脫）。
T-032 起每條新連線會讀 `@@SESSION.sql_mode`，查詢照伺服器實際的字串讀法檢查（反斜線跳脫的字串不再誤擋）；
讀不到、或 `sql_mode` 含 `ORACLE`／`MSSQL` 等不認得的相容模式時，每一種讀法都檢查（較保守）。
另外拒絕會蓋掉語句時限的優化器提示 `/*+ MAX_EXECUTION_TIME(…) */`、`/*+ SET_VAR(…) */`。
T-035 起 MySQL／MariaDB（與方言不明）時，字串、識別字、註解外「帶小數點或指數的數字後面直接黏著文字」（`1.FROM`、`1e1FROM`）一律拒絕：
MySQL 和檢查器在這裡斷詞不同，後面的 FROM 子句檢查器看不到。數字和後面的字之間加一個空白即可。
T-036 起 MySQL／MariaDB（與方言不明）時另外拒絕 `information_schema` 裡看得到別人的 SQL、連線、鎖或帳號權限的表：
`INNODB_TRX`、`INNODB_LOCKS`、`INNODB_LOCK_WAITS`、`METADATA_LOCK_INFO`、`USER_PRIVILEGES`、`SCHEMA_PRIVILEGES`、
`TABLE_PRIVILEGES`、`COLUMN_PRIVILEGES`、`USER_ATTRIBUTES`、`USER_STATISTICS`、`CLIENT_STATISTICS`、`QUERY_CACHE_INFO`
（`COLUMNS`、`TABLES` 等一般檢視照常可查；PostgreSQL／SQL Server 不受影響）。方言不明時（Source 沒寫 `dialect`、
網址也看不出來，例如離線 check），字串、識別字、註解外的 `--` 後面不是空白就拒絕（MySQL 會把 `--x` 讀成兩個減號）；
註解請寫成「`-- 說明`」。
T-037 起所有方言都拒絕含 NUL 字元（`\x00`）的 SQL；拒絕清單另加 `CONNECTION_CONTROL_FAILED_LOGIN_ATTEMPTS`；
MySQL／MariaDB（與方言不明）時，`mysql`、`sys`、`performance_schema`、`information_schema` 底下的表名或欄名含非 ASCII 字元
（例如 `processlıst`）一律拒絕，比對系統表前也先把 `ı`、`İ`、`ſ`、`K`（U+212A）換成 ASCII。一般資料庫的中文表名、欄名不受影響。
SQL Server 的表提示 `UPDLOCK`、`XLOCK`、`TABLOCK`、`TABLOCKX`、`HOLDLOCK`、`SERIALIZABLE`、`REPEATABLEREAD` 會拿鎖或把鎖留到交易結束，
一律拒絕；`NOLOCK`、`READPAST`、`ROWLOCK`、`INDEX(…)` 等放行。
T-069 起（T-064 在真 MySQL 8／MariaDB 10.11 上找到的問題）MySQL／MariaDB（與方言不明）時另外拒絕：
- 運算式過長：運算子、函式、CAST 巢狀超過 200 層（`1.5+1.5+…` 長串約 430 項就會讓 MariaDB 10.11 堆疊溢位、整個伺服器當掉，
  只有 SELECT 權限、有語句時限也擋不住）。只有 `+ - *`、負號與 18 位數以內整數常數的長串不受限（兩台實測不會當）；
  欄位也計入上限（T-082：DECIMAL 欄位的 `price+price+…` 約 450 項同樣會當，guard 看不出欄位型別），
  超過 18 位的整數也計入（T-087：超出 BIGINT 的整數 MySQL 當 DECIMAL 算）；
  長運算式請用括號分段或拆開。
- 系統 schema 的函式：`sys.*()`、`mysql.*()`、`performance_schema.*()`、`information_schema.*()`（帳號有 `EXECUTE` 時
  `sys.ps_thread_trx_info()` 等看得到別人的交易與 SQL）。仍不要授予 `EXECUTE ON *.*` 或 `sys` 的 `EXECUTE`。
- 使用者變數指定 `@v := …`（與 `INTO @v` 一致：值會留在連線池的連線上給下一個請求）。
- MariaDB 序列：`NEXTVAL()`、`SETVAL()`、`LASTVAL()`、`NEXT VALUE FOR`、`PREVIOUS VALUE FOR`、`s.nextval`（會改序列狀態）。
- 伺服器設定（D-133，與 PostgreSQL 一致）：`@@` 系統變數（`@@datadir`、`@@global.secure_file_priv`、`@@version` 等）與
  `information_schema.GLOBAL_VARIABLES`／`SESSION_VARIABLES`／`GLOBAL_STATUS`／`SESSION_STATUS`。要知道伺服器版本請問管理者。
- `sql_mode` 有 `ANSI_QUOTES` 時，單引號字串裡 `"\` 或 `"'` 的讀法和舊版檢查器不同的查詢（伺服器不把 `"` 當跳脫字元）。
不帶 schema 的表名（例如連線字串的預設資料庫就是 `mysql`）語法層看不出來，仍要靠權限擋：不要授予 `mysql` 資料庫的任何權限。
Source 的 `dialect` 可寫 `postgres`、`tsql`、`mysql+pymysql` 這類別名，會正規化成 `postgresql`、`mssql`、`mysql`。

### 1.1 機密與個資欄位：在資料庫擋（R-03、R-19）

**應用層遮罩只遮「輸出值」（D-198）。** 機密／個資欄位出現在查詢結果的欄位裡會變成 `***`；但它放在條件、關聯、
分組、排序、彙總裡比對時，結果的筆數、彙總、順序仍會透露它的值。實測過會透露的寫法（T-090，以業務員姓名為例）：

| 寫法 | 透露什麼 |
| --- | --- |
| `WHERE 姓名 = '某人'`、`LIKE '張%'`、`IN`、`EXISTS`、子查詢 | 這個人在不在、姓氏分布 |
| `WHERE 姓名 <= '某值'`（範圍比較） | 可逐字二分猜出全名 |
| `JOIN … ON … AND 姓名 = '某人'` 再 `COUNT`／`SUM`；CTE 內比對 | 這個人的業績、筆數 |
| `SUM(CASE WHEN 姓名 = '某人' THEN 1 END)`（彙總裡比對） | 同上（不在 WHERE 也會漏） |
| `GROUP BY 編號, 姓名 HAVING 姓名 = …` | 名字對應到哪個編號 |
| `ORDER BY 姓名`、`GROUP BY 姓名` 只輸出別的欄 | 名字的排序、各組的值與組數 |
| `WHERE 姓名 IS NULL` | 有沒有填 |

單價、成本這類 `confidential` 欄位同樣可以用範圍條件逐步逼近。**擋這些靠資料庫欄位級權限**，前提缺一不可：

1. 受限角色（`url_env`）對含機密欄位的表**不可有整表 SELECT**：先 `REVOKE SELECT ON 表` 收回整表權限，再
   `GRANT SELECT (非機密欄…) ON 表`。只對單一欄 `REVOKE SELECT (欄)` 抵銷不了整表 GRANT（見下方範例）。
2. 受限角色**不可讀任何含機密欄位的 view**：view 以擁有者的權限讀底表，會繞過欄位權限；含機密欄位的
   materialized view、複本表、匯出表也一樣。應用層也擋不住：query 不限只查語意宣告過的表，view 把機密欄改名
   帶出時（例：`SELECT amt AS money`）名稱對不上，不會被遮（T-091 實測）。
3. 不可給 `pg_read_all_data` 等內建角色（6.2 節的「不可給」欄）。

前提成立時，上表的寫法在 PostgreSQL 都會變成「權限不足」：驗收者實測 WHERE、JOIN、子查詢、HAVING、CTE、CASE、
ORDER BY、GROUP BY、COUNT(DISTINCT)、USING、整列參照、錯誤訊息、`pg_stats` 全部被資料庫擋下（T-090 驗收）。
SQLite 沒有欄位權限，所以正式模式不接受 SQLite Source 宣告機密欄位（見下方「啟動時檢查」，D-199）。

語意層會把 `sensitivity: confidential`／`pii` 欄位在 query、fanout、profile 的結果裡遮罩成 `***`（D-034），
但那是應用層的縱深防禦，擋不住所有繞法（例如 WHERE 條件逐步試值、以唯一鍵 GROUP BY 再 SUM）。
真正的防線是資料庫權限：**每個部門一個角色、一個 server 行程**，對該部門不該看的欄位不授權。

應用層遮罩預設是名稱層級（D-099：同一個庫裡同名欄只要一個宣告機密就都遮，安全側）。依表精確遮罩是選用功能
（`SEMANTIC_MASK_PRECISE=1`，D-120）。兩個部署注意（T-060）：
- （只在開啟精確遮罩時）PostgreSQL 的依表精確遮罩只在登入角色（compute 另外加上受控計算角色）的 search_path 解析結果只有 `public` 時，才把沒寫 schema 的表名當成 public 的表。
  若依 PG 文件建議為每個角色建同名 schema、或 `ALTER ROLE … SET search_path` 指到別的 schema，未限定表名一律多遮
  （名稱層級）；伺服器每 30 秒重查一次 `current_schemas(false)`，所以剛建好的同名 schema 最多 30 秒後才生效。
- 同一個實體資料庫不要註冊成多個 Source；若有，遮罩會合併（任一個 Source 宣告機密，其他 Source 也遮），`fly check` 會警告。
  判斷同庫看實際連到的庫（T-061）：PostgreSQL 連不上時當成可能和每個 PostgreSQL Source 同庫（多遮），`fly check` 也會警告。
  PostgreSQL 的唯讀副本（read replica）不會被認成同一個庫（伺服器啟動時間不同）：主庫與副本各註冊一個 Source 時，
  副本的 Source 要另外寫上同樣的機密／個資宣告（T-063）。
  名稱層級（預設）判同庫寧可多遮（T-083，D-157）：連線字串看不出庫名（PG 的 `service`、MySQL 的 `?database=`、
  SQL Server 的 DSN 或 `odbc_connect`）的草稿 Source 或 dev_url，當成可能是同後端任何一個庫；MySQL／MariaDB
  同一台伺服器（`@@hostname`＋`@@port`）上不同庫的 Source 也合併，因為帳號通常能用 `庫.表` 跨庫讀。
  查伺服器身分時有讀取逾時（等於 `SEMANTIC_CONNECT_TIMEOUT_S`，預設 5 秒），而且整段最多等 2×逾時＋1 秒：
  某台資料庫收了連線卻不回應時，其他 Source 的查詢最多被拖這麼久，該 Source 當成「身分未知」（30 秒內不重查）。
  這個上限是**每個**不回應的 Source 各算一次：身分是逐個查的，有 k 個 Source 同時不回應時，查詢最多被拖
  k×（2×逾時＋1）秒（例：預設 5 秒、2 個不回應 → 最多約 22 秒）。之後 30 秒內不重查，不會每次都拖（T-087 T83V-2）。
- 名稱層級判同庫的邊界（T-087 T83V-1）：一方沒有實際查身分時（草稿、停用的 Source 一律不連線查身分；或已核可但連不上），
  只能比對連線字串，主機名照字面比，**不解析別名**。同一台 MySQL／MariaDB 在一個 Source 寫 `vm`、另一個寫
  `127.0.0.1`（或實際 IP、DNS 名稱），看起來就是兩台伺服器，寬規則不合併，另一方宣告的機密欄在這邊仍可能明文。
  本機的各種寫法（`localhost`、`127.0.0.1`、`::1`）視為相同，會合併（T-087 驗收 T87V-2）。
  建議：指向同一台伺服器的 Source 一律用同一個主機名寫法；或草稿和正式 Source 用**相同的 `url_env` 名稱**，
  以環境變數名稱合併（T-087 驗收 T87V-1：草稿不會實際連線查身分，不能靠查身分合併）。

```sql
-- 每個部門一個登入角色（以業務部為例），繼承共用的唯讀設定
CREATE ROLE semantic_sales LOGIN PASSWORD '***' NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE semantic_sales SET default_transaction_read_only = on;
ALTER ROLE semantic_sales SET statement_timeout = '30s';
GRANT CONNECT ON DATABASE erp TO semantic_sales;
GRANT USAGE ON SCHEMA public TO semantic_sales;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO semantic_sales;
-- 機密欄位（例：訂單單身 coptd.td011 單價）：表層級 SELECT 要先收回，再只授權可看的欄位
REVOKE SELECT ON coptd FROM semantic_sales;
GRANT SELECT (td001, td002, td003, td004, td008, td009) ON coptd TO semantic_sales;   -- 不含 td011
-- 之後新增的表要記得檢查；用 information_schema.column_privileges 核對
```

- 各部門 server 的 Source `url_env` 指向各自角色的連線字串（`SEMANTIC_PACKAGE` 不同、port 不同）。
- 不要所有人共用同一個角色：共用角色看得到彼此正在跑的 SQL（`pg_stat_activity`）。語意層已拒絕查
  `pg_stat_activity`、`pg_shadow`、`pg_authid` 等系統檢視，但資料庫層的分開角色才是根本。
- 每次查詢的 `application_name` 是 `semantic_mcp:<使用者>`（HTTP 來自 token），DBA 在 `pg_stat_activity` 看得到誰在查。
- 上線前把所有成本、價格、個資欄位在語意裡標上 `sensitivity`（目前只標了少數）。
- **啟動時檢查（T-019）**：正式模式（`SEMANTIC_ALLOW_DEV_URL` 不是 1）啟動時，對每個已核可 Source，用
  `has_column_privilege` 檢查連線角色對語意裡標成 `confidential`／`pii` 的欄位有沒有 SELECT 權（表層級 GRANT 也算）。
  檢查對象是已核可與已停用（deprecated）的欄位；停用只代表語意不再用它，資料庫欄位仍機密。只有草稿不檢查（T-025）。
  讀得到就**拒絕啟動**（結束碼 2）並列出 `表.欄（欄位全名）`。表名不分大小寫、可帶 schema（`public.coptd`）；
  資料庫裡找不到語意寫的表或欄（大小寫、schema 對不上）時**無法確認**，同樣拒絕啟動（T-021）。確定要放行（例如過渡期）設 `SEMANTIC_ALLOW_SENSITIVE_READ=1`，
  會在 stderr 警告。SQLite 沒有欄位權限：正式模式下 SQLite Source 有已核可或停用的 `confidential`／`pii` 欄位就
  **拒絕啟動**（D-199），列出 Source 與欄位；確定要放行同樣設 `SEMANTIC_ALLOW_SENSITIVE_READ=1`（stderr 警告；
  放行後條件推論沒有任何防線，見本節開頭）。沒有機密欄位的 SQLite Source 照常啟動。資料庫暫時連不上只警告。
- **啟動後持續檢查（T-022）**：同一個檢查在每條受限連線**重建時**（資料庫重啟、斷線後重連）的第一次查詢前，以及每
  `SEMANTIC_PRIV_RECHECK_MIN` 分鐘（預設 10；0＝只在重建時）重跑；欄位清單每次重算，啟動後才核可的 `sensitivity` 也算。
  讀得到就 **fail closed**：query／fanout／profile 回錯誤「讀得到機密／個資欄位」，直到 REVOKE 修好（之後每次查詢前都重查，修好就自動恢復）。
  ETL 每天重建表時尤其要注意：重建後的表若又帶上表層級 GRANT，server 會自己停用受限連線，而不是默默開放。
- 開發模式（`SEMANTIC_ALLOW_DEV_URL=1`）略過這些檢查，啟動時在 stderr 寫明「略過機密／個資欄位的資料庫權限檢查」。

### 1.2 指標要用到機密欄位：compute 另用一個角色（D-065）

例：`unshipped_amount` 要算 `(td008 − td009) × td011`，但 td011 在 1.1 節已 REVOKE。做法是**分兩個資料庫角色**：

| 角色 | 給誰用 | 權限 | Source 欄位 |
| --- | --- | --- | --- |
| 受限角色（`semantic_sales`） | query、fanout、profile | 機密欄位 REVOKE | `url_env` |
| 計算角色（`semantic_sales_compute`） | compute（只跑**已核可**指標的 SQL，SQL 由伺服器組，使用者不能寫）；approve／evaluate 跑指標、概念與驗收題 SQL（D-069） | 讀得到指標要用的機密欄位 | `compute_url_env` |

```sql
CREATE ROLE semantic_sales_compute LOGIN PASSWORD '***' NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE semantic_sales_compute SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE erp TO semantic_sales_compute;
GRANT USAGE ON SCHEMA public TO semantic_sales_compute;
GRANT SELECT ON coptd, coptc TO semantic_sales_compute;      -- 只授權指標用到的表
```

```yaml
# 語意包的 Source（只寫環境變數名稱，連線字串放在伺服器）
url_env: ERP_PG_URL                    # 受限角色
compute_url_env: ERP_PG_COMPUTE_URL    # 計算角色；沒寫或環境變數沒設就沿用 url_env
```

- 啟動檢查兩個角色**分開驗**：受限角色讀不到機密欄位（1.1 節）；計算角色讀得到**已核可指標用到的**機密欄位，讀不到就拒絕啟動。
  停用（deprecated）欄位在資料庫裡已找不到（已刪除）時，兩個角色的檢查都只警告、不擋（T25V-2、T-027）。
  沒寫 `compute_url_env` 而指標用到受限角色讀不到的機密欄位時只警告（那些指標的 compute 會失敗）。
  寫了 `compute_url_env` 但正式環境沒設那個環境變數 → 拒絕啟動。計算角色同樣不可是 superuser。
- 指標值本身不遮（D-048），所以 business 角色（以及任何不能用 query 的身分，例如只開 compute 的 `tools` 白名單）
  對**讀到機密欄位的指標**不能依**細粒度維度**分組或篩選：表的主鍵欄、指標輸出的鍵欄（接到某表主鍵）、
  欄位宣告 `grain: row`，或同一張表的複合主鍵欄全部出現。否則「依訂單號分組」就等於看單價。analyst／steward 不受這條限制。
- 最小分組人數（D-070）：同樣的身分算讀到機密欄位的指標時，分組（含篩選後的整體）明細列數在 1 到 `min_group_rows`−1 之間的組，
  指標值（含 numerator／denominator／compare_value／diff／growth）回 `***`，回應 `warnings` 說明、`small_groups_masked` 是組數。
  `min_group_rows` 寫在 Source，預設 3。用 `top` 時小組不參與排名也不列出，`warnings` 寫「另有 N 組…未列出」、
  `small_groups_omitted` 是組數（D-075）；沒有 `top` 時小組照舊以 `***` 列出，`order` 時排在最後、彼此只依維度排序（T-024、T-025）。
- 維度是否機密看**實體欄**：同一個資料庫欄位只要有任一 Field 標 `confidential`／`pii`，其他指到它的 Field（例如沒標 sensitivity 的別名）也一律當機密，與 query 遮罩一致（T-025）。
- **最小分組的保護範圍（D-074）**：門檻數的是**明細列數**，不是實體數。它只保證「單一行（例如一行金額）」不被直接看到；
  一個客戶（或一張單）有 ≥ 門檻行時，依客戶名稱分組照樣回傳該客戶的合計。客戶名稱這類與鍵一對一的屬性不另做推斷。
  客戶層級的金額若也算機密，做法是：不把讀機密欄位的指標開給業務角色（`packages`／`tools` 白名單），
  或在資料庫端只給業務用的彙總 view，不靠最小分組。
- 同樣的身分不能以**機密／個資欄位**當分組維度（T-024）：值雖然遮成 `***`，分組結果的順序、各組的值仍會洩漏機密值的大小，
  compute 直接拒絕（回應有 `sensitive_dimensions`）。analyst／steward 照舊可分組，維度值遮罩。
- 指標 SQL 讀到機密欄位的判斷除了寫出欄名，也認 `別名.*`、`to_jsonb(別名)`／`row_to_json(別名)` 這類整列參照與 `SELECT *`；
  指不出是哪張表（子查詢別名）時保守當成有讀（T-024）。
- **殘餘風險：差分推算（D-072）**。受控計算不是差分隱私系統。最小分組擋得住「單列一組」，擋不住相減：
  例如 period `11-01..11-15` 與 `11-01..11-14` 各組都 ≥ 3 列，兩次結果相減就是 11/15 那一行；
  filters 的 `!=`／`not_in`、`compare` 的 `diff` 欄也一樣。這是接受的殘餘風險，做法是：
  1. 真正要保密的值，靠資料庫：受限角色 REVOKE（1.1 節），而且**不要把讀機密欄位的指標開給業務角色**
     （授權設定檔的 `packages`／`tools` 白名單，3.1 節；讀機密欄位的指標放在業務角色看不到的語意包）。
  2. 細粒度限制與最小分組只用來降低「隨手查就看到明細」的機會，不當成保密的保證。
  3. 稽核紀錄（4 節）定期看同一身分是否對同一指標反覆換期間、換篩選查詢（差分推算的典型樣子）。
- 驗收題（gold／naive）、approve 與 evaluate 跑指標與概念 SQL 時用 compute 連線（D-069，沒寫 `compute_url_env` 就是 `url_env`）：
  正式環境裡用到機密欄位的指標也能核可，退步照樣擋。其他 SQL（函式、query）仍用受限角色。
  給作答 agent 的東西一律用受限角色：CLI `export` 的 `connection.txt`／`schema.sql`、`score` 執行作答 SQL（T-024）；
  驗收與 `score` 的錯誤訊息經 `safe_error` 去掉資料值。受限身分呼叫 `history` 時，核可紀錄的 `result_change` 不含前後數值。
  `export --with-semantics` 只複製語意定義，不含 `.history`、`.drafts`、`.feedback` 等隱藏檔與鎖檔（T-025）。

## 2. 環境變數

| 變數 | 用途 | 正式環境 |
| --- | --- | --- |
| 各 Source 的 `url_env` | 連線字串；變數名稱寫在語意包的 Source 裡（本 repo 的範例是 `ERP_PG_URL`，Source `erp_pg`） | 必填，用上面的唯讀帳號 |
| `SEMANTIC_ALLOW_DEV_URL` | `1` 時才使用語意檔裡的 dev_url；**預設 0**（T-010c R-04）。正式環境已核可 Source 的 `url_env` 沒設就拒絕啟動 | 不設（語意檔人人可提案修改，連線不能由它決定）；開發與測試設 1 |
| 各 Source 的 `compute_url_env` | 受控計算（compute）與驗收（approve／evaluate）用的連線字串（1.2 節，D-065、D-069）；沒寫或沒設就用 `url_env` | 指標要用機密欄位時才設 |
| `SEMANTIC_ALLOW_SENSITIVE_READ` | `1` 時資料庫帳號讀得到機密／個資欄位也照樣啟動（stderr 警告；1.1 節，T-019）；正式模式的 SQLite Source 宣告了機密／個資欄位也照樣啟動（D-199） | **不設**；REVOKE 做完之前的過渡期才用；設了要記錄原因 |
| `SEMANTIC_PRIV_RECHECK_MIN` | 啟動後每幾分鐘重查受限角色的機密欄位權限（連線重建時一定重查；1.1 節，T-022） | 預設 10；`0`＝只在連線重建時 |
| `SEMANTIC_RATE_LIMIT_PER_MIN` | HTTP 模式每個 token 每分鐘最多幾次工具呼叫；超過回 `denied`、`rate_limited: true`（T-022） | 預設 120；`0`＝不限制 |
| `SEMANTIC_ALLOW_SUPERUSER` | `1` 時允許 superuser／能讀寫伺服器檔案的資料庫帳號（只記警告） | **不設**；只給開發環境的 mock |
| `SEMANTIC_CONNECT_TIMEOUT_S` | 連線逾時（秒） | 預設 5 |
| `SEMANTIC_POOL_SIZE` | 每個 server 行程的連線池大小（另可再多開 3 條） | 預設 2；估算 PostgreSQL `max_connections` ≥ 行程數 × 5，人多時改用 pgbouncer |
| `SEMANTIC_MAX_SQL_CHARS` | 一段 SQL 最多幾個字元；超過就拒絕並說明，不做任何解析與檢查（避免超長 SQL 佔住 CPU；T-033） | 預設 100000 |
| `SEMANTIC_ANALYZE_TIMEOUT_S` | 每次工具呼叫的 SQL 分析總時限（秒）：guard、query 放行後的規則檢查與遮罩、指標 SQL 的解析都在分析工作行程裡跑，合計超過就殺掉那個工作行程（背景補一個）並回「查詢太複雜，無法在時限內檢查，拒絕執行」（T-071，D-136） | 預設 3 |
| `SEMANTIC_ANALYZE_WORKERS` | 分析工作行程數（每個是獨立的 Python 行程，約 100 MB；server 啟動時在背景開好） | 預設 min(4, CPU 數) |
| `SEMANTIC_MAX_TOKEN_CHARS` | SQL 裡單一個詞（識別字、數字、關鍵字）最多幾個字元，超過就拒絕（T-071） | 預設 4000 |
| `SEMANTIC_MAX_STRING_CHARS` | SQL 裡單一個字串常數最多幾個字元（T-071） | 預設不另限（只受 `SEMANTIC_MAX_SQL_CHARS`） |
| `SEMANTIC_ANALYZE_INPROCESS` | `1` 時 SQL 分析在 server 行程裡直接跑、**沒有時限**（只給除錯；單元測試由 tests/conftest.py 切換） | **不設**（上線一定用工作行程） |
| `SEMANTIC_MAX_QUERY_ROWS` | query 的 limit 上限 | 預設 2000 |
| `SEMANTIC_MAX_RESPONSE_BYTES` | query 結果超過這個大小只回前 50 列＋總列數，提示改寫成彙總 | 預設 200000 |
| `SEMANTIC_FANOUT_MAX_ROWS` | fanout 每個函式最多幾列（max_rows 參數會被夾在這以內） | 預設 200000 |
| `SEMANTIC_FANOUT_DEADLINE_S` | fanout 整次展開的時限（含前處理）；超過回部分結果並提示縮小範圍 | 預設 45 |
| `SEMANTIC_FANOUT_MAX_INPUTS` | fanout 起點輸入值的總個數上限；超過直接回錯誤（T-015） | 預設 200000 |
| `SEMANTIC_MAX_RESULT_BYTES` | 一次查詢最多從資料庫取回的位元組（伺服器端游標分次取）；超過就停止並回錯誤，提示改寫成彙總（T-015）。SQLite 也用它限制單一字串／blob 的大小（T-019） | 預設 20971520（20 MB） |
| `SEMANTIC_ROOT` | 語意檔根目錄 | repo 裡的 `semantics` |
| `SEMANTIC_PACKAGE` | 這個 server 以哪個語意包為主 | 只有一個語意包時可不設；有多個時必填，沒設會啟動失敗並列出可選的（各部門可各開一個） |
| `SEMANTIC_TODAY` | 固定「今天」（只給驗收與 mock 用）；也是 SQL 裡 `:as_of` 綁定的基準日（T-012） | 不設，用系統日期（每次呼叫取當天，長駐 server 過午夜也會跟著換）；跑 mock 驗收設 `2026-12-01` |
| `SEMANTIC_STATEMENT_TIMEOUT_MS` | 每段查詢逾時（PostgreSQL 用 statement_timeout；MySQL 用 max_execution_time、MariaDB 用 max_statement_time，T-031；SQLite 用 progress_handler 中斷，T-015） | 預設 30000 |
| `SEMANTIC_AUTH_FILE` | HTTP 模式的使用者、token 雜湊與每包權限（第 3 節） | **HTTP 必填**；沒設拒絕啟動 |
| `SEMANTIC_AUDIT_LOG` | 稽核紀錄檔（JSON lines，第 4 節） | 預設 `<語意目錄上一層>/.audit/audit.jsonl`；放到有備份的位置 |
| `SEMANTIC_USER` | stdio 模式寫入語意時的身分 | HTTP 模式**不使用**（身分來自 token） |
| `SEMANTIC_GIT_COMMIT` | `1` 時每次生效的核可（與直接生效的刪除、還原）自動 git commit 語意包與 `.history`（R-18 備份） | **建議設 1**；預設關 |
| `SEMANTIC_MAX_PAYLOAD_BYTES` | propose／update 的 data／patch 大小上限（R-22） | 預設 65536 |
| `SEMANTIC_EVAL` | 驗收題檔路徑（approve、evaluate 用） | 預設 `<語意目錄上一層>/eval/questions.yaml` |
| `SEMANTIC_EVAL_MAX_ROWS` | 驗收題比對時一段 SQL 最多取幾列 | 預設 100000 |
| `SEMANTIC_CATALOG_MAX` | context 的「指標與業務用語目錄」超過這麼多個時只列名稱（T-014） | 預設 150 |
| `SEMANTIC_COMPUTE_CACHE_TTL_S` | compute 結果快取的存活秒數（T-066；只在記憶體，不寫硬碟；只快取 compute，不快取 query）。key 含呼叫者的整筆授權設定（名稱、role、tools、各包權限、到期日）、細粒度限制、基準日、參數與語意版本，不同身分不共用；核可、停用、刪除、還原、語意重新載入時整包清掉；資料庫資料變動只靠 TTL 到期。DBA 收回權限或資料下架後，TTL 內同一組參數仍可能回舊結果（D-147；命中前的權限檢查沿用 `SEMANTIC_PRIV_RECHECK_MIN` 週期，只擋「讀得到不該讀的」）；要立即生效請重啟或把 TTL 設 0 | 預設 300；`0`＝關閉 |
| `SEMANTIC_COMPUTE_CACHE_MAX` | compute 結果快取最多幾筆（LRU，超過擠掉最久沒用的） | 預設 1000 |
| `SEMANTIC_COMPUTE_CACHE_MAX_BYTES` | compute 結果快取的總位元組上限（以序列化後的大小計；超過從最久沒用的開始丟；T-078） | 預設 67108864（64 MB） |
| `SEMANTIC_COMPUTE_CACHE_MAX_ENTRY_BYTES` | 單筆結果超過這個大小（序列化後）就不快取（T-078） | 預設 1048576（1 MB） |
| `SEMANTIC_FEEDBACK_MAX_LINES` | 未命中問句紀錄 `<語意目錄>/.feedback/unmatched.jsonl` 超過這麼多行就輪替成 `unmatched.jsonl.1`（只留一份舊檔） | 預設 5000 |

未命中問句紀錄（T-009／T-014）存的是使用者問句**原文**，可能含人名、客戶名等個資：`.feedback/` 權限只給 server 帳號與資料部門；
保存期限依公司個資規範（建議不超過 90 天），由排程刪除 `unmatched.jsonl.1`；`gaps()` 只讀檔尾最近 20 筆。不進 git（D-035）。
`gaps()` 的 `unmatched_questions` 只回給 `analyst`／`steward`（HTTP；business 與 `tools` 白名單看不到），只列使用者讀得到的語意包，
並先把身分證字號、手機與市話、Email、卡號樣式換成標記（T-022）；人名等沒有固定樣式的個資仍可能留著。
每個部門最好各自一個 `SEMANTIC_ROOT`（或至少各自的 `.feedback/`）。

程式碼不綁行業、不綁系統（T-007）：換一套資料庫與語意包，只改語意內容與上面這些環境變數。
沒指定 Source 時，語意包看得到的 Source 只有一個就用它；有多個時工具回錯誤並列出可選的。
驗收題檔最上層可寫 `package`、`source`；沒寫就用 `SEMANTIC_PACKAGE`（或唯一的語意包）與唯一的 Source。
從空白開始：建一個只有 `package.yaml` 的語意包資料夾即可啟動，再用 `propose` 建第一個 Source、**核可它**（草稿 Source 不能連線查詢，R-04），再用 `profile`、`gaps` 引導補齊。

## 3. 正式部署：streamable-HTTP + token（D-029）

一台伺服器、每個部門語意包一個 server 行程（`SEMANTIC_PACKAGE` 不同、port 不同）。DB 連線字串只在伺服器上。

```bash
ERP_PG_URL=postgresql+psycopg://semantic_mcp:***@erp-db/erp SEMANTIC_ALLOW_DEV_URL=0 \
SEMANTIC_ROOT=/srv/ontology/semantics SEMANTIC_PACKAGE=core \
SEMANTIC_AUTH_FILE=/srv/ontology/auth.yaml SEMANTIC_AUDIT_LOG=/var/log/semantic-mcp/core.jsonl \
/srv/ontology/.venv/bin/python -m semantic_mcp serve --http --host 127.0.0.1 --port 8000
```

- **只綁 127.0.0.1**，前面放 TLS 反向代理（下面的 nginx 範例），用戶端連 `https://…`。這個 server 本身只講 HTTP：
  直接對外會讓 token 明文傳輸，而且綁非本機位址時 SDK 不再檢查 Host 標頭（DNS rebinding 防護）。
  `--host 0.0.0.0` 等非本機位址會在啟動時於 stderr 警告；防火牆也要擋住 8000 等 port，只讓 nginx 進。
- 健康檢查：`GET /healthz` 不需 token，只回 `{"status": "ok"}`（行程活著；不連資料庫、不含設定），給 systemd／監控用。
- 每個請求都要帶 `Authorization: Bearer <token>`；沒帶或不認得一律 401。同一個 MCP session 只能用開啟它的 token 繼續。
- `--host` 預設 `127.0.0.1`（只接受本機；SDK 會擋非本機的 Host 標頭，回 421）；給反向代理用時見下面的 nginx 範例。

同機 nginx 反向代理（TLS 在 nginx 終止；一個部門一個 location，路徑改寫成 server 的 `/mcp`）：

```nginx
server {
    listen 443 ssl;
    server_name mcp.example.internal;
    # ssl_certificate …; ssl_certificate_key …;

    location /core/ {                       # https://mcp.example.internal/core/mcp → http://127.0.0.1:8000/mcp
        proxy_pass http://127.0.0.1:8000/;  # 結尾的 / 讓 /core/ 前綴被拿掉
        proxy_set_header Host 127.0.0.1:8000;   # 不要用 $host：server 綁 127.0.0.1 時會回 421（DNS rebinding 防護）
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_http_version 1.1;
        proxy_buffering off;                # streamable-HTTP 會用 SSE 串流回應
        proxy_read_timeout 120s;
    }
    location /sales/ { proxy_pass http://127.0.0.1:8001/; proxy_set_header Host 127.0.0.1:8001;
                       proxy_http_version 1.1; proxy_buffering off; }
}
```

稽核紀錄裡 401 的來源 IP 在代理後面會是 127.0.0.1；要看真正的用戶端，對照 nginx 的 access log。

### 3.1 發 token 與授權設定檔

```bash
python -m semantic_mcp token alice      # 印出 token（只顯示一次，交給本人）與要貼進設定檔的段落
```

印出的段落預設 `role: business`（T-022）；分析師、語意維護者再改成 `analyst`／`steward`。
啟動時設定檔裡有人沒寫 `role` 也沒寫 `tools`（＝全部工具）會在 stderr 提醒。

`SEMANTIC_AUTH_FILE`（YAML；只存 sha256，不存 token 明文）。檔案改了會自動重新載入（看修改時間，不用重啟）；
新檔案格式有錯時沿用上一版，在 stderr 警告並寫一筆稽核（`status: config_error`），改好存檔就生效。
檔案被刪除、改名或讀不到（權限）時 **fail closed**：所有 token 都無效（401），檔案放回來就恢復。
改成 `users: []`（想一次撤銷所有人）也是全部停用，並寫稽核 `config_error`（T-021）。
撤銷某人後，確認 stderr／稽核沒有「沿用上一版」，否則撤銷沒有生效：

```yaml
users:
  - name: alice                 # 資料部門：維護語意
    token_sha256: 2c56c18f…（64 個十六進位字）
    role: steward
    read: [core]                # 能用讀取工具的語意包；server 的主語意包要在這裡，否則任何工具都拒絕
    propose: [core]             # propose／update／deprecate／delete
    approve: [core]             # approve／revert
  - name: bob                   # 分析師：可寫自由 SQL
    token_sha256: …
    role: analyst
    read: ["*"]                 # "*" = 全部語意包
  - name: sales_amy             # 業務：只用語意、compute 與有 target 的 fanout
    token_sha256: …
    role: business
    read: [core]
    expires: 2027-06-30         # 過了這天 token 失效（401）；可寫到時間 2027-06-30T18:00:00+08:00
                                # 只寫日期或時間沒帶時區時，依 server 的本地時區（容器多半是 UTC）解讀；要準確請帶 +08:00
  - name: report_bot            # 自動報表：只開它要的工具
    token_sha256: …
    tools: [context, compute]   # 有寫 tools 就只能用這些（優先於 role）
    read: [core]
```

角色（D-038）：工具白名單與每包權限**兩者都要通過**。

| 角色 | 可用工具 | 建議給誰 |
| --- | --- | --- |
| `business` | 讀語意（search、get、context、describe_source、list_functions…）、compute、有 `target` 的 fanout；**不含** query（自由 SQL）、profile、evaluate（跑全部 gold SQL）、治理寫入工具 | 業務、主管等一般使用者（預設就給這個） |
| `analyst` | 全部讀取工具，含 query、profile、evaluate、collect；不含寫入 | 資料分析師；能寫自由 SQL，所以機密欄位要在資料庫擋（第 1.1 節） |
| `steward` | 全部工具；寫入仍看 `propose`／`approve` 的語意包清單 | 資料部門的語意維護者 |
| （沒寫 role 也沒寫 tools） | 全部工具（相容 T-010b 的舊設定檔） | 不建議；請補上 role |

- 為什麼業務不開 query：自由 SQL 存在時，應用層遮罩可以被繞過，模型也比較容易寫錯口徑；compute 表達不了的問題記到 gaps，由資料部門補指標。
- 名稱不分大小寫、去頭尾空白與零寬等看不見的格式字元；正規化後重複（例如 `alice` 與 `Alice `）會拒絕載入。

- 身分（歷史紀錄的 by、核可人）來自 token 的 name，不是 `SEMANTIC_USER`。core 要兩人核可 → 需要兩個不同 token 的人各核可一次；同一 token 兩次無效。
- **作者不可核可自己的提案**（不論 `approvals_required`）：上次生效以來寫過這份變更（propose／update／deprecate／delete／revert）的人都不能核可它。
- 核可時帶上審過的版本：`approve(id, expected_version=<pending() 的 version>)`。審完之後草稿又被 update（版本變了）就拒絕（`stale`），
  避免核可到沒看過的內容（T-022）。
- 語意包的 `package.yaml` 可以列 `approvers: [alice, bob]`（只有名單上的人能核可）與 `require_eval: true`（沒有驗收題用到的指標不得核可）。
- propose 檢查 `package` 參數的語意包；update／deprecate／delete／approve／revert 檢查物件所在的語意包（在語意包的鎖內、重新載入後再檢查一次）；讀取工具指向物件的參數（`id`、`doc_id`，compute／list_dimensions 的 `metric`、`ratio_to`，fanout 的 `fn`、`target`，list_functions 的 `input_type`，describe_source／profile 的 `table`、`source`）指到別的語意包時，也要有那個語意包的讀取權限（`table` 的前綴不是語意包時當成實體表名，例如 `public.coptd`）。describe_source 列表時不列出讀不到的語意包定義的表。
  **主語意包的讀取權限不代表可讀它 imports 的語意包**（例如 server 掛 sales、sales imports core）：要直接用 core 的指標或函式，`read` 要列 core。
  sales 自己的指標內部用到 core 的表、欄位、分組維度不受此限；search／context 的簡報仍會列出 imports 裡相關物件的摘要（回答 sales 問題需要）。
- 換 token：產生新的、替換那一行的 `token_sha256`、存檔；舊 token 立即失效（不用重啟）。離職就刪掉那一筆，或寫 `expires`。
- 之後換公司 SSO（OQ-037）：只要把 token 驗證換掉，權限表與稽核不變。

### 3.2 用戶端設定

Claude Code：

```bash
claude mcp add --transport http semantic https://mcp.example.internal/core/mcp \
  --header "Authorization: Bearer <你的 token>"
```

Claude Desktop 或其他支援 streamable-HTTP 的 MCP 用戶端：填 URL 與同樣的 Authorization 標頭。用戶端不需要也不應該有 DB 連線字串。

### 3.3 stdio（只給單人開發）

```bash
claude mcp add semantic -e ERP_PG_URL=… -e SEMANTIC_ROOT=… -e SEMANTIC_USER=alice \
  -- /srv/ontology/.venv/bin/python -m semantic_mcp serve
```

stdio 不檢查權限、身分照 `SEMANTIC_USER`（可自填），所以不可給多人共用；稽核紀錄照寫。

沒有掛 MCP 的 agent 或手動測試：`python tools/mcp_call.py --list`、`python tools/mcp_call.py context '{"question": "11 月營收"}'`。

### 3.4 啟動檢查

兩種模式啟動前都會檢查，不通過就印出原因並以結束碼 2 結束（systemd 等會看到啟動失敗）：

- `SEMANTIC_PACKAGE` 不存在，或有多個語意包卻沒指定；
- 語意有錯誤（同 `python -m semantic_mcp check`）；
- 稽核紀錄寫不進去；
- 正式環境（`SEMANTIC_ALLOW_DEV_URL` 不是 1）已核可 Source 的 `url_env` 沒設；
- 資料庫帳號是 superuser 或能讀寫伺服器檔案（`SEMANTIC_ALLOW_SUPERUSER=1` 才放行；資料庫暫時連不上只警告，第一次查詢時再檢查）；
- 正式環境資料庫帳號讀得到 `confidential`／`pii` 欄位（1.1 節；`SEMANTIC_ALLOW_SENSITIVE_READ=1` 才放行）；
- 正式環境的 SQLite Source 宣告了 `confidential`／`pii` 欄位（SQLite 沒有欄位權限，D-199；`SEMANTIC_ALLOW_SENSITIVE_READ=1` 才放行）；
- Source 寫了 `compute_url_env`：環境變數沒設，或計算角色讀不到已核可指標用到的機密欄位（1.2 節）；
- HTTP 模式沒有 `SEMANTIC_AUTH_FILE`，或設定檔格式不對（缺 name、雜湊不是 64 字、名稱或 token 重複）。

### 3.5 安裝與版本

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.lock && .venv/bin/pip install --no-deps -e .
```

`requirements.lock` 是測過的版本；`pyproject.toml` 限定 `mcp>=2.3,<3`（程式用到 SDK 2.x 的 `MCPServer`）。

## 4. 稽核紀錄

每個工具呼叫（含被拒絕的）寫一行 JSON 到 `SEMANTIC_AUDIT_LOG`：

```json
{"ts": "2026-12-05T10:31:02.114+08:00", "user": "alice", "tool": "query", "args": {"sql": "SELECT …", "limit": 1000, "source": null},
 "status": "ok", "rows": 12, "ms": 84.3}
```

- `status`：`ok`、`error`（工具回錯誤或 `ok: false`，`error` 欄有前 500 字）、`denied`（沒權限或沒身分）、`exception`（程式例外）、
  `unauthenticated`（HTTP 401：沒帶、帶錯、已撤銷或過期的 token；`tool` 是 `(http)`，`args` 記來源 IP、方法、路徑，不記 token）、
  `config_error`（授權設定檔有錯而沿用上一版，或檔案不見／讀不到而全部停權；`tool` 是 `(auth)`）。
- `args` 裡的字串（SQL、提案內容）超過 2000 字截斷。
- `cache`：compute 命中結果快取時為 `"hit"`（T-066；沒命中不寫這欄）。命中照樣記一行、照樣檢查身分與權限。
- 只增不改；用 logrotate（`copytruncate`）輪替並納入備份。寫入失敗不擋查詢，但會把該筆印到 stderr。

**保存與個資（T-022）**：稽核紀錄的 `args` 有完整 SQL、context 的問句、propose 的內容，可能含人名、客戶名、身分證字號等個資，
要比照個資檔案處理：

- 檔案權限只給 server 帳號與稽核／資安人員（`chmod 640`，群組是稽核群組）；不要放在語意目錄或 git 裡。
- 保存期限依公司個資與內控規範訂定（建議 1 年；到期由排程刪除輪替出來的舊檔），並寫進個資盤點清單。
- 備份同樣加密、同樣期限；調閱紀錄（誰為什麼看）留存。
- 監控 stderr 的「稽核紀錄寫入失敗」：寫入失敗不擋查詢（fail open），一出現就要告警處理（磁碟滿、權限）。
- 使用者離職或要求刪除時，稽核紀錄屬內控必要紀錄，依規範保留到期限再刪，不逐筆修改（只增不改）。

## 5. 上線前檢查

- [ ] `python3 .flywheel/bin/flywheel.py check` 綠燈
- [ ] 用正式帳號跑 `query("SELECT pg_read_file('/etc/hostname')")` 應被拒絕；直接用 psql 以該帳號執行也應因權限失敗
- [ ] 各部門角色對機密欄位 `SELECT` 應因權限失敗（第 1.1 節）；`query("SELECT <機密欄位> …")` 回 `***`
- [ ] 受限角色對含機密欄位的表沒有整表 SELECT（`information_schema.table_privileges` 查不到該表的 SELECT），也讀不到任何含機密欄位的 view、materialized view、複本表（第 1.1 節前提 1、2）
- [ ] 正式模式沒有 SQLite Source 宣告機密／個資欄位；若有，已明確設 `SEMANTIC_ALLOW_SENSITIVE_READ=1` 並記錄原因（第 1.1 節，D-199）
- [ ] 沒設 `SEMANTIC_ALLOW_DEV_URL`、`SEMANTIC_ALLOW_SUPERUSER`
- [ ] 驗收題在正式結構上重跑（第 3 週前提供結構匯出，OQ-032）
- [ ] 以 `--http` 啟動；不帶 token 呼叫應得 401；唯讀 token 呼叫 propose 應被拒（`denied`）
- [ ] 稽核紀錄檔有內容、在備份範圍內
- [ ] `SEMANTIC_GIT_COMMIT=1`（核可自動提交，語意與 `.history` 有版本備份）
- [ ] 授權設定檔每個人都有 `role`；業務 token 用 `business`（呼叫 query 應得 `denied`）
- [ ] 每個語意包的 `package.yaml` 設好 `approvers`（必要時 `require_eval: true`）
- [ ] 對外只經 TLS 反向代理；server 綁 127.0.0.1，port 有防火牆
- [ ] 指標要用機密欄位的 Source 設好 `compute_url_env`（1.2 節）；`GET /healthz` 回 200
- [ ] 稽核紀錄的保存期限與存取權限寫進個資盤點（第 4 節）

## 6. 最低權限總表

依「只給剛好夠用的」整理三層權限。資料庫權限給太大時，server 啟動檢查會拒絕啟動（第 1、1.1 節）。

### 6.1 server 程式本身（作業系統層）

| 項目 | 最低權限 |
| --- | --- |
| 執行身分 | 專用帳號（例：`semantic-mcp`），不是 root、不給 sudo、不給登入 shell |
| 只讀 | 程式目錄（`.venv`、`src`）、授權設定檔（`SEMANTIC_AUTH_FILE`）、放連線字串的環境設定檔（600） |
| 可寫 | 語意包目錄（`SEMANTIC_ROOT`；只在開放 propose／approve 時需要，寫 yaml 與 `.history`；純查詢可唯讀）、`.feedback/`（未命中問句，可能含個資）、稽核紀錄檔（`SEMANTIC_AUDIT_LOG`，只增，640，群組＝稽核人員）、`SEMANTIC_GIT_COMMIT=1` 時語意包所在的 git repo |
| 網路（進） | 只聽 `127.0.0.1:<port>`，由 TLS 反向代理轉入（第 3 節）；防火牆擋直連 |
| 網路（出） | 只到各 Source 的資料庫主機與 port；不需要網際網路，不呼叫任何 AI API |
| 建議加強 | systemd `MemoryMax=2G`、`NoNewPrivileges=yes`、`ProtectSystem=strict`、`ReadWritePaths=` 只列上面的可寫路徑 |

### 6.2 外部連結：資料庫帳號

| 資料庫 | 最低權限 | 不可給 |
| --- | --- | --- |
| PostgreSQL 受限角色（每部門一個，`url_env`） | `LOGIN`、`default_transaction_read_only = on`、`statement_timeout`；`CONNECT` 資料庫、`USAGE` schema、`SELECT` 到欄位層級（含機密欄位的表先收回整表 SELECT 再授權非機密欄，第 1.1 節） | 含機密欄位的表的整表 `SELECT`；含機密欄位的 view、materialized view、複本表；`SUPERUSER`、`CREATEDB`、`CREATEROLE`；`pg_read_all_data`、`pg_write_all_data`、`pg_monitor`、`pg_read_all_settings`、`pg_read_all_stats`、`pg_read_server_files`、`pg_write_server_files`、`pg_execute_server_program`（給了就拒絕啟動）；`ALTER DEFAULT PRIVILEGES … GRANT SELECT` |
| PostgreSQL 計算角色（選配，`compute_url_env`，第 1.2 節） | 同上，另可讀「已核可指標用到的」機密欄位；只授權那些表 | 同上 |
| MySQL／MariaDB | 只給 `SELECT`；設 `max_execution_time`（MariaDB `max_statement_time`） | `FILE`、`PROCESS`、`SUPER`；`mysql` 系統庫的任何權限 |
| SQL Server | 只給讀取（SELECT） | 寫入、DDL、伺服器層級角色。細節尚未在正式環境驗證 |
| SQLite | 只建議開發用；沒有欄位權限，正式模式宣告了機密／個資欄位就拒絕啟動（`SEMANTIC_ALLOW_SENSITIVE_READ=1` 才放行，D-199） | 機密／個資欄位 |

- 每個部門用自己的角色，不共用：共用角色看得到彼此正在跑的 SQL。
- 啟動後每 `SEMANTIC_PRIV_RECHECK_MIN` 分鐘（預設 10）與每次連線重建時重查；受限角色讀得到機密欄位就停用 query／fanout／profile（fail closed）。

### 6.3 使用者連進來（MCP 層，第 3.1 節）

| 角色 | 能做什麼 | 給誰 |
| --- | --- | --- |
| `business` | 讀語意、compute、有 `target` 的 fanout；不含 query（自由 SQL）、profile、evaluate 與寫入 | 業務、主管（預設） |
| `analyst` | 全部讀取工具，含 query、profile、evaluate、collect；不含寫入。query 結果的機密欄位遮罩，真正防線在資料庫權限；遮罩只遮輸出值，把機密欄位放在條件、分組、排序裡推論值，同樣靠資料庫欄位級權限擋（1.1 節） | 資料分析師 |
| `steward` | 全部工具；寫入仍受語意包的 `propose`／`approve` 名單限制，提案人不能核可自己的版本 | 資料部門的語意維護者 |

每人一個 token；可再用 `packages`、`tools` 限定只看哪些語意包、只用哪些工具。

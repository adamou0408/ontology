# T-036 T35V-1（方言不明 `--x`）＋ information_schema 敏感表

- 誰要的：lead（/goal 可上線）；對應 H-003
- 能做小一點嗎：兩項都小；只影響離線 check.py 與拒絕清單完整度
- 輸入：eval/runs/2026-12-06-t035-verify.md、tests/test_t035_verify.py、src/semantic_mcp/sources.py（guard 方言不明分支、_is_mysql_comment、系統表清單）
- 允許路徑：src/semantic_mcp/**、tests/test_t036.py（新）、tests/test_t035_verify.py（只移除 T35V-1 的 xfail）、docs/deploy.md、本卡結果段

## 完成條件

- [x] T35V-1 方言不明時，字串／識別字／註解外的 `--` 後面不是 ASCII 空白或控制字元就拒絕（與 mysql 規則一致）
- [x] information_schema 會洩漏別人 SQL 或連線的表（PROCESSLIST、INNODB_TRX、INNODB_LOCKS／LOCK_WAITS、USER_PRIVILEGES 等）在 mysql／mariadb／方言不明時拒絕；PG／MSSQL 的 information_schema.columns、tables 等不誤擋
- [x] 用 eval/tools/guard_differential.py 的做法和 T-035 版本差分：新增拒絕只能是這兩類
- [x] `fly check` 通過

## 結果

### 改了什麼

| 檔案 | 內容 |
| --- | --- |
| src/semantic_mcp/sources.py | 新增 `_dash_glued()`：照每種 MySQL 讀法把字串／識別字／註解換成等長空白後找 `--`，後面（看原文）不是 ASCII 空白或控制字元、也不在結尾就回位置；`_guard` 在 `canon is None` 時拒絕。新增 `_DENY_MYSQL_INFO_TABLES`（12 個表），mysqlish 時 `information_schema.<表>`（含三段名稱 catalog）拒絕；同時加進 `_RISKY_PHRASES`（只比對 `information_schema . <表>` 帶限定名的寫法），讀法不明＋反斜線換讀法時藏在「字串」後面的也擋 |
| tests/test_t036.py（新） | 265 例：方言不明 `--` 黏字 11 種拒絕、15 種合法註解／字串／識別字放行；PG／SQLite／MSSQL 的 `--x` 不變；13 表 × 6 種寫法 × 8 種 mysqlish 讀法 × 3 種位置拒絕；CTE／UNION、反斜線換讀法藏表；一般 information_schema 檢視 9 種 × 11 種方言放行；PG／MSSQL 同名 `*_privileges` 放行；同名一般表／欄位放行 |
| tests/test_t035_verify.py | 只移除 T35V-1 的 xfail，現在通過 |
| docs/deploy.md | T-036 段落：新拒絕的表、方言不明的 `--` 規則 |

### B 決策

- B1 拒絕清單：PROCESSLIST（原有，全方言）＋ INNODB_TRX、INNODB_LOCKS、INNODB_LOCK_WAITS、METADATA_LOCK_INFO（別人的 SQL／連線／鎖）、USER／SCHEMA／TABLE／COLUMN_PRIVILEGES、USER_ATTRIBUTES（帳號表的檢視）、USER_STATISTICS、CLIENT_STATISTICS（MariaDB 各帳號／來源連線）、QUERY_CACHE_INFO（MariaDB 查詢快取裡的 SQL）。GLOBAL_VARIABLES／STATUS、APPLICABLE_ROLES 等只含自己或伺服器設定的不列入（不在本卡範圍）
- B2 只在 MySQL 系與方言不明時擋；PostgreSQL／SQL Server 的同名 `table_privileges` 等只列目前帳號看得到的物件，不擋
- B3 `--` 規則只加在方言不明；dialect=mysql 時 sqlglot mysql 方言本來就照 MySQL 規則斷詞（`--x` 不當註解），不重複加
- B4 `---` 換行（MySQL 讀成「減號＋註解」）放行：兩邊都把下一行當程式碼，沒有東西被藏起來，伺服器端是語法錯誤；`---x` 擋
- B5 `#` 註解內的 `--x` 不另外看：方言不明時通用方言本來就解析失敗拒絕

### 差分（eval/tools/guard_differential.py 的做法，舊版＝bba74e7 的整個 src/semantic_mcp 抽到暫存套件）

語料加入 `--x`／`5--1`／`---`／`'--x'`／`` `--x` `` 與 7 種 information_schema 寫法（含一般 `columns`）。20 萬例：PASS→PASS 31,961、REJ→REJ 164,532、**REJ→PASS 0**、PASS→REJ 3,507＝information_schema 敏感表 2,155＋方言不明 `--` 1,352，**沒有其他類**；postgresql 讀法 0 例變動。另跑 12 萬例（seed 36）：REJ→PASS 0、PASS→REJ 1,991；其中 2 例當時被分到「其他（反斜線換讀法）」，逐例看過都是大寫 `INFORMATION_SCHEMA.<敏感表>` 在讀法迴圈先被擋（分類器大小寫問題，已修後重跑上面的 20 萬例）。

### 檢查

`fly check` 通過：5914 passed、5 skipped、2 xfailed（199 秒）。tests/test_t036.py＋test_t035_verify.py 603 passed。

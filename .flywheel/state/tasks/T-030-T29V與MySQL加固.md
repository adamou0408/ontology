# T-030 T-029 驗收問題（T29V-1、T29V-2）＋ MySQL guard 加固

- 誰要的：lead（/goal 可上線）；對應 H-003
- 能做小一點嗎：T29V-1 是中度、正常 SQL 就會遇到，必修；T29V-2 與 guard 加固採 fail closed 的最小做法
- 輸入：eval/runs/2026-12-05-t029-verify.md、tests/test_t029_verify.py、src/semantic_mcp/server.py（Tools.tables_in_sql）、src/semantic_mcp/store.py（_physical_name、sql_comments_ambiguous、_skeleton、_sql_tables）、src/semantic_mcp/sources.py（guard、禁用清單）
- 允許路徑：src/semantic_mcp/**、tests/test_t030.py（新）、tests/test_t029_verify.py（只移除 T29V-1、T29V-2 的 xfail）、docs/deploy.md、本卡結果段

## 完成條件

- [x] T29V-1 自由查詢比對表名用正規化後的 physical（schema 前綴、引號、`[..]`、大小寫），與物件路徑一致
- [x] T29V-2 掃描器把反引號與 `[..]` 當識別字；或識別字裡出現 `--`、`/*`、`'`、`=` 時算歧義（fail closed）
- [x] guard：MySQL 可執行註解 `/*! … */`、`/*M! … */` 的內容照樣檢查（或一律拒絕）；MySQL 危險函式（SLEEP、BENCHMARK、LOAD_FILE、INTO OUTFILE／DUMPFILE 等）加入禁用；方言別名 `postgres` 正規化
- [x] 合法 SQL（PG／SQLite／MSSQL／MySQL）不新增誤擋
- [x] `fly check` 通過

## 結果

### 改了什麼

| 項目 | 檔案 | 做法 |
| --- | --- | --- |
| T29V-1 | server.py `tables_in_sql` | sqlglot 找到的表名改比 `_physical_name`（去 schema、`"`、`[..]`、反引號、小寫），與物件路徑、fallback 同一套 |
| T29V-2 | store.py `_scan` | 反引號兩種 mode 都當識別字；`[..]`（`]]` 跳脫）只在 std 當識別字（PG 的 `[` 是下標）。識別字裡的 `--`、`/*`、引號不算註解或字串；norm_sql 時改成 `\x02` 標記（簡單名稱）或雜湊名稱，內容不會被當條件 |
| T29V-2 歧義 | store.py `sql_comments_ambiguous` | std／pg 兩種讀法改用原樣識別字比（避免 `[ch_dan]` 因標記不同被算歧義）；方言不明時 `[..]` 裡有 `'` `"` `` ` `` `--` `/*` `*/` `$` 算歧義 |
| guard 可執行註解 | sources.py `guard`、store.py `mysql_exec_comment` | 方言是 mysql／mariadb／不明時，字串、識別字、一般註解（照 MySQL 讀法：`#` 是註解、`--x` 不是）之外出現 `/*!`、`/*M!` 一律拒絕；反斜線兩種解讀任一種找到就拒 |
| guard 危險函式 | sources.py `_DENY_FUNCS` | SLEEP、BENCHMARK、LOAD_FILE、GET_LOCK／RELEASE_LOCK／RELEASE_ALL_LOCKS／IS_FREE_LOCK／IS_USED_LOCK、MASTER_POS_WAIT／SOURCE_POS_WAIT、WAIT_FOR_EXECUTED_GTID_SET 等、sys_exec／sys_eval（UDF）；名稱完全相同才擋 |
| guard INTO 檔案 | sources.py `guard` | 斷詞後 `INTO OUTFILE`／`INTO DUMPFILE` 明確拒絕（sqlglot 原本只是解析失敗）；`INTO @v` 原本就被 exp.Into 擋 |
| 方言別名 | store.py `canonical_dialect` | `postgres`→postgresql、`tsql`→mssql、去掉 `+驅動` 後綴（`mysql+pymysql`→mysql） |
| mysql 歧義判斷 | store.py | 明寫 mysql 時 `/*!` 改用掃描器判斷（字串裡的 `'/*!%'` 不再算歧義；只會放寬，不會更嚴） |
| 文件 | docs/deploy.md | 1 節加 MySQL 加固與方言別名說明 |

### B 決策（建議記入 DECISIONS.md）

- B1 可執行註解一律拒絕、不展開檢查內容：最小做法，連 `/*!40001 SQL_NO_CACHE */` 這類提示也擋；方言不明（check.py 沒寫 dialect）也擋。
- B2 危險函式用完整名稱集合、不用前綴，所有方言都擋（`sleep_hours` 這類欄位名或 UDF 不受影響）。
- B3 `[..]` 只在非 PG mode 當識別字；方言不明時 `[..]` 內含引號／註解符號／`$` 算歧義（fail closed）。代價：方言不明的 PG `j['k']` jsonb 下標會被當成歧義（規則表一律警告）；寫明 dialect 就沒事。
- B4 反引號在 PG mode 也當識別字（PG 沒有反引號，含反引號的 SQL 在 PG 執行不了，怎麼讀都安全）。
- B5 方言別名只加 postgres、tsql 與 `+驅動` 後綴；doris 等 MySQL 相容方言不自動當 mysql（範圍外）。
- B6 SQL 寫 `` `ch_lx` = 'N' ``、`[ch_lx] = 'N'` 現在算有寫 `ch_lx = 'N'`（識別字正規化的結果，原本會誤警告）。

### 測試

- 新增 tests/test_t030.py：148 例（T29V-1 ×9、T29V-2 ×24、合法 SQL 四方言＋方言不明 ×10 段 SQL 跑自由查詢與物件路徑、guard 合法 ×9、可執行註解 ×20＋掃描器、危險函式 ×42、INTO 檔案 ×15、方言別名 ×8）
- tests/test_t029_verify.py：移除 T29V-1、T29V-2 三個 xfail 標記，12 例全部通過；其他測試期望未改
- `fly check`：通過，2147 passed、5 skipped、2 xfailed（其他卡既有的 xfail）

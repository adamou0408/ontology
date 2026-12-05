# T-030 T-029 驗收問題（T29V-1、T29V-2）＋ MySQL guard 加固

- 誰要的：lead（/goal 可上線）；對應 H-003
- 能做小一點嗎：T29V-1 是中度、正常 SQL 就會遇到，必修；T29V-2 與 guard 加固採 fail closed 的最小做法
- 輸入：eval/runs/2026-12-05-t029-verify.md、tests/test_t029_verify.py、src/semantic_mcp/server.py（Tools.tables_in_sql）、src/semantic_mcp/store.py（_physical_name、sql_comments_ambiguous、_skeleton、_sql_tables）、src/semantic_mcp/sources.py（guard、禁用清單）
- 允許路徑：src/semantic_mcp/**、tests/test_t030.py（新）、tests/test_t029_verify.py（只移除 T29V-1、T29V-2 的 xfail）、docs/deploy.md、本卡結果段

## 完成條件

- [ ] T29V-1 自由查詢比對表名用正規化後的 physical（schema 前綴、引號、`[..]`、大小寫），與物件路徑一致
- [ ] T29V-2 掃描器把反引號與 `[..]` 當識別字；或識別字裡出現 `--`、`/*`、`'`、`=` 時算歧義（fail closed）
- [ ] guard：MySQL 可執行註解 `/*! … */`、`/*M! … */` 的內容照樣檢查（或一律拒絕）；MySQL 危險函式（SLEEP、BENCHMARK、LOAD_FILE、INTO OUTFILE／DUMPFILE 等）加入禁用；方言別名 `postgres` 正規化
- [ ] 合法 SQL（PG／SQLite／MSSQL／MySQL）不新增誤擋
- [ ] `fly check` 通過

## 結果

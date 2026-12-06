# T-070 正式環境遮罩判斷不得連線 dev_url／草稿 Source（T63V-1 中，T-063 回歸）＋MySQL／MSSQL 同庫識別（O-1）

- 誰要的：lead（eval/runs/2026-12-06-t063-verify.md）；對應 H-003、H-004
- 問題：T-063 的寬規則在正式環境對 dev_url（含草稿 Source）做 PG 實際連線（_pg_live_id），違反 R-04、I-11；能改語意檔的人可讓正式伺服器連任意主機埠；連不上時每 30 秒一次查詢卡 5 秒
- 能做小一點嗎：T63V-1 必修；O-1（MySQL／SQL Server 同伺服器不同主機名不合併，T-051 起就有的漏遮邊界）修法類似 pg_identity，一起做
- 輸入：eval/runs/2026-12-06-t063-verify.md、tests/test_t063_verify.py（2 xfail）、src/semantic_mcp/masking.py（connection_peers、_conn_ids、_pg_live_id、_backends）、sources.py（pg_identity）、docs/semantic-guide.md
- 允許路徑：src/semantic_mcp/masking.py、sources.py（只加身分查詢函式，不動 guard）、tests/test_t070.py（新）、tests/test_t063_verify.py 只允許移除修好者的 xfail、docs、本卡結果段

## 完成條件

- [ ] T63V-1：只對「正式連線字串（環境變數）且 Source 已核可」做實際連線查身分；dev_url（任何環境）與草稿 Source 一律離線比對（SQLite 看檔案、其他用 normalize_url 比字串）；正式環境下 listener 收到 0 次連線、查詢不被拖慢
- [ ] T63V-2 隨之縮小：「連不上就當成可能任何一個庫」只適用於正式連線失敗，不適用於 dev_url
- [ ] O-1：MySQL／MariaDB 以伺服器身分（例如 `@@server_uuid` 或 `@@hostname`＋`@@port`＋`DATABASE()`）、SQL Server 以 `@@SERVERNAME`＋`DB_NAME()` 判同庫（只對已核可正式連線）；查不到就照字串比對並在 check 警告
- [ ] 上線設定下歷史遮罩驗收全綠；fly check 通過（load < 6）

## 結果

## 驗收

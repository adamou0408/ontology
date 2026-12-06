# T-070 正式環境遮罩判斷不得連線 dev_url／草稿 Source（T63V-1 中，T-063 回歸）＋MySQL／MSSQL 同庫識別（O-1）

- 誰要的：lead（eval/runs/2026-12-06-t063-verify.md）；對應 H-003、H-004
- 問題：T-063 的寬規則在正式環境對 dev_url（含草稿 Source）做 PG 實際連線（_pg_live_id），違反 R-04、I-11；能改語意檔的人可讓正式伺服器連任意主機埠；連不上時每 30 秒一次查詢卡 5 秒
- 能做小一點嗎：T63V-1 必修；O-1（MySQL／SQL Server 同伺服器不同主機名不合併，T-051 起就有的漏遮邊界）修法類似 pg_identity，一起做
- 輸入：eval/runs/2026-12-06-t063-verify.md、tests/test_t063_verify.py（2 xfail）、src/semantic_mcp/masking.py（connection_peers、_conn_ids、_pg_live_id、_backends）、sources.py（pg_identity）、docs/semantic-guide.md
- 允許路徑：src/semantic_mcp/masking.py、sources.py（只加身分查詢函式，不動 guard）、tests/test_t070.py（新）、tests/test_t063_verify.py 只允許移除修好者的 xfail、docs、本卡結果段

## 完成條件

- [x] T63V-1：只對「正式連線字串（環境變數）且 Source 已核可」做實際連線查身分；dev_url（任何環境）與草稿 Source 一律離線比對（SQLite 看檔案、其他用 normalize_url 比字串）；正式環境下 listener 收到 0 次連線、查詢不被拖慢
- [x] T63V-2 隨之縮小：「連不上就當成可能任何一個庫」只適用於正式連線失敗，不適用於 dev_url
- [x] O-1：MySQL／MariaDB 以伺服器身分（例如 `@@server_uuid` 或 `@@hostname`＋`@@port`＋`DATABASE()`）、SQL Server 以 `@@SERVERNAME`＋`DB_NAME()` 判同庫（只對已核可正式連線）；查不到就照字串比對並在 check 警告
- [~] 上線設定下歷史遮罩驗收全綠；fly check 通過（load < 6）

## 結果

（實作者 2026-12-06）
- masking.py：`_conn_ids` 只對「伺服器本來就會連的連線」實際查身分＝**已核可** Source 的環境變數，以及開發環境
  （SEMANTIC_ALLOW_DEV_URL=1，url_for 本來就用它）已核可 Source 的 dev_url；草稿／停用 Source（含其環境變數）、
  正式環境的 dev_url 一律離線（SQLite inode、其他 normalize_url）。`_pg_live_id` → `_live_id`（sources.db_identity）。
- T63V-2：`?postgresql` 萬用只在「可查身分的正式連線」連不上時產生；離線 dev_url 不再萬用。為了不改既有期望
  （test_t063_verify `test_default_pg_prod_peer_env_unset[unreachable-*]`：正式環境宣告端只有連不上的 dev_url、庫名相同仍要合併），
  寬規則另加離線鍵「後端-db:庫名」，查到身分的正式連線在寬規則下也附上離線字串與庫名鍵 → 同庫名就合併（不同伺服器同名庫也多遮，可接受）。
- O-1：sources.py 新增 `db_identity`（只新增函式，沒動 guard）：PG→pg_identity；MySQL／MariaDB `myid:@@hostname|@@port|DATABASE()`；
  SQL Server `msid:@@SERVERNAME|DB_NAME()`（小寫）。查不到 → 照正規化字串比對（不萬用）＋ `!mysql`／`!mssql` 標記，
  `shared_connection_warnings` 警告「查不到資料庫伺服器身分」。`_backends` 認得 myid／msid／-db 鍵。
- 偏離（B 級，請 lead 記 DECISIONS）：卡上寫「dev_url（任何環境）離線」；開發環境已核可 Source 的 dev_url 仍實際查身分，
  因為那就是 url_for 的正式連線，且 test_t061／t061_verify 的開發環境 PG 變體（service、hostparam、連不上萬用、service 不同庫不合併）
  依賴它。正式環境 0 連線不受影響；開發環境草稿 Source 的 dev_url 也不連。
- 測試：tests/test_t070.py 17 例（正式環境 5 種語意檔連線設定 listener 0 次、<3 秒；db_identity 只對已核可環境變數呼叫；
  開發環境草稿不連；萬用只限正式連線；離線同庫名合併；MySQL／MariaDB／MSSQL 不同主機名同身分合併；查不到退字串＋警告；
  同伺服器不同庫不合併；真 MySQL 8（3307）、MariaDB 10.11（3308）`127.0.0.1` vs `vm` 同身分、`sales` 不同 → 合併／不合併）。
  test_t063_verify 移除 T63V-1 的 xfail（2 例通過）。
- 歷史遮罩驗收改上線設定（t063v/deftests 複本）：554 passed、43 failed、2 errors，失敗集合與 T-063 驗收基準逐一相同（期望精確放行、實際多遮），無明文。
- fly check（開始 load 13.3、結束 9.06；其他 agent 佔滿，等 1 小時降不到 6）：1 failed、11090 passed、12 skipped、37 xfailed。
  唯一失敗 `test_t065_verify::test_ar_rule_and_aging_follow_as_of` 是 **XPASS(strict)**：HEAD fac1d2d 的 semantics 已不含 ta031（T-068 已修），
  該 xfail 沒拿掉；與本卡無關、不在允許路徑，單跑同樣 XPASS。需 lead／T-068 移除 xfail。
- MySQL／MariaDB 伺服器是既有的（不是本卡啟動，可能有別的 agent 在用），沒有停；PG 沒建新庫（test_t063_verify 自己建、自己清）。
- 可重用資產：`db_identity`（三後端伺服器身分）、test_t070 的不回應 listener fixture。

## 驗收

### 獨立驗收（2026-12-06，verifier）：PASS WITH ISSUES（報告 eval/runs/2026-12-06-t070-verify.md、commit 45bdd06）

- 正式環境 77 例 0 次連線；同庫合併、MySQL／MariaDB 判同庫正確；fly check 在 load 5.65 一次通過（11475 passed）
- T70V-1（中，漏遮）、T70V-4（中，身分查詢無讀取逾時會卡住所有查詢）、T70V-2（低）、T70V-3（低，舊邊界）→ T-083（D-157）

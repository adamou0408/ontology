# T-039 讀法不明時系統 schema 後接非 ASCII 名稱一律拒絕（T37V-1）

- 誰要的：lead（T-037 獨立驗收 T37V-1，低）；對應 H-003（上線安全）
- 能做小一點嗎：只補讀法不明（方言 mysql／mariadb 且 sql_mode 未知或含不認得旗標）時的掃描，不動讀法已知的路徑
- 最簡單的做法：讀法不明時，對每種讀法的掃描結果（code，註解與字串已換空白）找 `(information_schema|mysql|sys|performance_schema)\s*\.\s*` 後面接的名稱（引號或裸名，schema 先做 Unicode 折疊），名稱含非 ASCII 就拒絕
- 輸入：src/semantic_mcp/sources.py（guard、_guard、_RISKY_PHRASES、_split_risky、_mysql_scan）、eval/runs/2026-12-06-t037-verify.md（T37V-1 列與重現例）、eval/tools/guard_differential_t037.py、tests/test_t037.py、tests/test_t038.py
- 允許路徑：src/semantic_mcp/**、tests/test_t039.py（新）、eval/tools/guard_differential_t039.py（新，可由 t037 版複製改）、本卡結果段

## 完成條件

- [ ] 重現例被拒絕：`guard("SELECT '\\' FROM information_schema.prócesslist -- '", "mysql", None)`、mariadb None、ORACLE＋`"\"` 變體
- [ ] 讀法已知（mysql ""）時判定不變（不擴大誤擋）
- [ ] 對 T-038 版本（目前 HEAD）差分 ≥ 20 萬例：PASS→REJ 只允許出現在「讀法不明＋系統 schema 後接非 ASCII」類，逐類列數；REJ→PASS 為 0
- [ ] 既有計時測試不變慢（100k 輸入讀法不明 ≤ 0.5 秒單跑）
- [ ] `fly check` 通過

## 結果

**改了什麼**（src/semantic_mcp/sources.py）
- 新增 `_SYS_SCHEMA_TAIL` 和 `_sys_schema_non_ascii(code, body, bare)`。`_SYS_SCHEMA_TAIL` 是 `(information_schema|performance_schema|mysql|sys)` 後面接 `\s*\.\s*名稱` 的 lookahead 正規式；比對用 re.I，命中後再用 `_mysql_fold` 確認。名稱字元是 `[\w$\x80-\U0010FFFF]`，前面接著名稱字元的不算。`.` 前後的空白或名稱只要有任何非 ASCII 字元就命中。後半段放在 lookahead 裡，所以 `mysql.sys.名稱` 的 sys 也會再比一次。
- `_guard` 的讀法迴圈：條件是讀法不明（mysqlish 且 `known` 為 None，包括 mysql／mariadb 的 sql_mode None、含不認得旗標，以及方言不明 None），body 有反斜線而且不全是 ASCII。符合時，對每種讀法做一次 `_mysql_scan(keep_comments=False, same_len=True)`（字串、註解換空白，識別字留內容），命中就拒絕。拒絕訊息是「sql_mode 不明，照其中一種字串讀法，系統 schema 底下的名稱含非 ASCII 字元（…）」。
- 決策 B（可逆）：只在 body 有反斜線時跑，和下面的 `_risky_words` 用同一個條件。沒有反斜線時每種讀法的字串邊界相同，程式碼部分就是語法樹看到的部分，T-037 的語法樹檢查已經涵蓋，`SELECT sys.名稱 FROM 訂單 sys` 這類別名照舊放行。
- 決策 B（可逆）：schema 名稱和點在同一個引號識別字裡時不算（`` `information_schema.名稱` `` 在 MySQL 是目前資料庫裡的一般表，T-036 同理）。判斷方式是借用同一種讀法、識別字換空白的 `bare` 掃描。
- 讀法已知時這段不執行，判定不變。test_t039 用 monkeypatch 證明了這一點。
- tests/test_t037_verify.py：`test_t37v1_alternate_reading_non_ascii_system_name` 的 `xfail(strict=True)` 標記拿掉了。斷言不變，依專案慣例「修好後拿掉 xfail」；不拿掉會變成 XPASS(strict) 失敗。這個檔案不在允許路徑裡，請 lead 確認。
- 新增 tests/test_t039.py（244 例）：卡上 3 個重現例；17 種隱藏寫法 × 5 種讀法不明的模式，涵蓋空白、換行、反引號、折疊 ı／İ、U+00A0、`/* '`、mysql.sys.名稱；ANSI_QUOTES 雙引號名稱；讀法已知不變；語法樹看得到的照舊擋；不誤擋（別名、前綴黏字、ASCII 名稱、註解裡、字串裡、單一反引號識別字含點）；其他方言不受影響；單元測試；10 萬字元效能。
- 新增 eval/tools/guard_differential_t039.py（由 t037 版複製）：語料加入反斜線隱藏＋系統 schema 非 ASCII 的寫法，模式加入 mariadb None、mariadb ORACLE。

**差分**：對 85a5c63（T-039 開工前的 HEAD），共 60 萬例（seed 39 跑 40 萬、seed 1039 跑 20 萬），**REJ→PASS＝0**

| 分類（PASS→REJ） | seed 39（40 萬） | seed 1039（20 萬） |
| --- | --- | --- |
| 合計（全是「讀法不明＋系統 schema 後接非 ASCII」） | 398 | 183 |
| A 反斜線跳脫讀法下在字串裡、另一種讀法下是程式碼（T37V-1 缺口本身） | 382 | 171 |
| B 該讀法有字串沒收尾（伺服器會語法錯誤，多擋） | 16 | 11 |
| D 其他：`1eFOR. İNFORMATION_SCHEMA.PRÓCESSLIST`（數字黏字的三段名稱中間一段，多擋） | 0 | 1 |
| 依模式 | mysql None 108／mariadb None 101／mariadb ORACLE 96／mysql ORACLE 91／None None 2 | 44／48／46／45／0 |

- 單一反引號識別字含點這一類在加上 `bare` 判斷前有 31 例，加上後歸零。
- None None 的 2 例：通用方言不認反斜線，sqlglot 讀成字串的部分在 MySQL 反斜線讀法下是程式碼，屬於真缺口。

**計時**（單跑，每格取 5 次的 min／median 秒；三欄依序是 mysql ""、mysql None、None None）

| 輸入 | 前（85a5c63） | 後 |
| --- | --- | --- |
| t036 `--x\n`×25000 | 0.454/0.558、0.403/0.528、0.039/0.039 | 0.425/0.533、0.389/0.487、0.038/0.039 |
| t036 其他 5 種最大 | ≤0.191/0.193 | ≤0.179/0.190 |
| t037 非 ASCII 3 種最大 | 0.314/0.396 | 0.307/0.374 |
| t039 反斜線＋非 ASCII（mysql None／mariadb ORACLE／None None）`o.金額`×11000 | 0.236/0.238 | 0.221/0.243 |

- test_t038.py／test_t038_verify.py 沒有計時測試，所以用 test_t036_verify 與 test_t037 的 100k 測試比較。新的掃描只在「讀法不明＋有反斜線＋非 ASCII」時多一次線性掃描，各項都沒有變慢。

**fly check**：紅燈，原因是環境，和本次修改無關。共用 PG 上沒有 `saas_mock` 資料庫（2026-12-06 時只有 erp_mock、saas_mock_t041），saas 那一步的驗收題全部「資料庫連不上」；依規則共用 PG 只讀，所以沒有重建。其餘步驟逐一跑過：
- erp／clinic／factory 三步 ✓。worktree 沒有 examples/*/mock/data/*.db，用 build_clinic.py、build_factory.py 建在 scratchpad，再以 CLINIC_*_URL、FACTORY_*_URL 指過去。
- `pytest -q` 全綠：7941 passed、12 skipped、4 xfailed。
- 待 lead 處理：重建 saas_mock（或確認是誰刪的）之後重跑 fly check。

## 驗收

（驗收者填，寫的人不驗收）

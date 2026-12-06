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

（實作者填）

## 驗收

（驗收者填，寫的人不驗收）

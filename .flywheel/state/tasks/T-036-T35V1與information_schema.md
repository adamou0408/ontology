# T-036 T35V-1（方言不明 `--x`）＋ information_schema 敏感表

- 誰要的：lead（/goal 可上線）；對應 H-003
- 能做小一點嗎：兩項都小；只影響離線 check.py 與拒絕清單完整度
- 輸入：eval/runs/2026-12-06-t035-verify.md、tests/test_t035_verify.py、src/semantic_mcp/sources.py（guard 方言不明分支、_is_mysql_comment、系統表清單）
- 允許路徑：src/semantic_mcp/**、tests/test_t036.py（新）、tests/test_t035_verify.py（只移除 T35V-1 的 xfail）、docs/deploy.md、本卡結果段

## 完成條件

- [ ] T35V-1 方言不明時，字串／識別字／註解外的 `--` 後面不是 ASCII 空白或控制字元就拒絕（與 mysql 規則一致）
- [ ] information_schema 會洩漏別人 SQL 或連線的表（PROCESSLIST、INNODB_TRX、INNODB_LOCKS／LOCK_WAITS、USER_PRIVILEGES 等）在 mysql／mariadb／方言不明時拒絕；PG／MSSQL 的 information_schema.columns、tables 等不誤擋
- [ ] 用 eval/tools/guard_differential.py 的做法和 T-035 版本差分：新增拒絕只能是這兩類
- [ ] `fly check` 通過

## 結果

# T-042 guard 計時餘裕（T-041 撤掉 GC 暫停後 100k 例 0.98–1.03 秒）

- 誰要的：lead（fly check 在 T-039＋T-041 合併後紅：test_t036_verify::test_100k_under_one_second[sql0-mysql-None]）；對應 H-003
- 能做小一點嗎：不能放寬驗收者寫的門檻（1.0 秒），也不能再暫停全域 GC（T38V-2）
- 輸入：src/semantic_mcp/sources.py（_guard、讀法不明時的多讀法掃描、probe_tokens、解析）、tests/test_t036_verify.py、tests/test_t038.py、tests/test_t041.py、.flywheel/state/tasks/T-041-guard併發GC.md 結果段（GC 觸發分析）
- 想法（實作者自行剖析決定）：讀法不明＋可判定拒絕的檢查再提前；`--x\n`×25000 這類輸入在 parse 前就能確定結果時不建語法樹；減少 parse 產生的物件；讀法不明時多讀法共用一份 token；用 `gc.freeze()` 之外不改全域 GC 的做法
- 允許路徑：src/semantic_mcp/**、tests/test_t042.py（新）、本卡結果段

## 完成條件

- [ ] 所有 100k 計時測試單跑最慢 ≤ 0.5 秒（中位數），兩個 pytest 行程同時跑最慢 ≤ 0.8 秒
- [ ] 不碰全域 GC 狀態（tests/test_t041.py 全綠）
- [ ] 判定與訊息不變：eval/tools/guard_differential_t038v.py 與 guard_differential_t039.py 對修前 HEAD 各 ≥ 20 萬例，差異 0
- [ ] `fly check` 連兩次通過

## 結果

## 驗收

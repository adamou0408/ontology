# STATE

> 只留現況。歷史看 git log、`DECISIONS.md`、各任務單。40 行以內。

- 專案：通用語意層 MCP server（D-005）；最後更新 2026-12-05 深夜（T-027 PASS、fly check 綠，交接完成）（lead，/goal 自主推進，D-026）
- 本輪目標（/goal）：可上線＋完整驗收；用不同種類 mock 從頭到尾驗收，證明不綁應用類型
- 對應假設：H-002、H-003、H-004
- 結論：**有條件上線**（試營運可；正式上線 5 個條件）→ `eval/runs/2026-12-05-acceptance-report.md`

## 分數（細節：eval/runs/ablation/README.md、examples/*/runs/）

| 領域 | 沒有語意 | 經 MCP（專家審核後） |
| --- | --- | --- |
| ERP（PG）L 保留題／封存題 | 7–8／8 | 18–19／18（數值 19；小模型數值 19） |
| 診所（SQLite×2）b1／b3／b2 未見 | 16／8／— | 19（寬鬆 20）／20／嚴格 8、數值 9（學習後數值 10） |
| 工廠（SQLite×2）b1／b2 未見 | 7／— | 20／10（嚴格 8） |
| SaaS（PG）b1／b2 未見 | 0/20／— | 20/20／6（數值 10/10） |

## 進行中

| 任務 | 狀態 | 下一步 |
| --- | --- | --- |
| T-024 | 已合併、驗收 PASS WITH ISSUES（T24V-1～6） | 由 T-025 修 |
| T-025 | 已合併、fly check 綠（1489）；驗收 PASS WITH ISSUES（T25V-1～4） | T-026 修 T25V-1／2 |
| T-026 | 已合併、fly check 綠（1567）；驗收 PASS WITH ISSUES（T26V-1～3 低） | T-027 修 |
| T-027 | 已合併、fly check 綠；獨立驗收 **PASS** | — |
| T-028～T-037 | 已合併；**fly check 紅**：計時測試 test_100k_under_one_second 在負載下 1.03 秒（上限 1 秒） | T-038 加速 guard（不放寬測試）；T-037 獨立驗收進行中 |
| 學習循環 | ERP 兩輪、診所一輪完成 | 下一輪：診所 HIS 月份民國格式（C22） |

## 等使用者（早上確認）

- assumed：D-029、D-038、D-044→D-056、OQ-034、OQ-036、OQ-037（token 表）、OQ-032 真實結構
- 新 open：OQ-038（ERP 補 5 題驗收題）、OQ-039（真實機密欄位清單）

## 注意

- 跑測試要 `PYTHONPATH=$PWD/src`；mock 驗收設 `SEMANTIC_TODAY=2026-12-01`（診所 2026-12-05）、`SEMANTIC_ALLOW_SUPERUSER=1`
- fly check 已含 examples 三個語意包；改 SQL 解析／規則比對要看全部包（KNOWHOW）
- 長跑作答用快照 worktree（scratchpad/eval_code*）；封存題組已用過一次，不能再當保留題
- 生命週期指南網頁：https://claude.ai/artifact/MReZ7BREuVi378WA1mTCru（產生：docs/site/）
- flywheel kit 0.5.3（D-036）

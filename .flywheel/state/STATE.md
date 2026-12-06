# STATE

> 只留現況。歷史看 git log、`DECISIONS.md`、各任務單。40 行以內。

- 專案：通用語意層 MCP server（D-005）；最後更新 2026-12-06 03:00（T-039、T-041 合併；T-042 派工；saas_mock 重建 D-094）（lead，/goal 自主推進，D-026）
- 本輪目標（/goal）：可上線＋完整驗收；用不同種類 mock 從頭到尾驗收，證明不綁應用類型
- 對應假設：H-002、H-003、H-004
- 結論：**有條件上線**（試營運可；正式上線 4 個條件，含用真 MySQL 跑一次 guard 差分）→ `eval/runs/2026-12-05-acceptance-report.md`

## 分數（細節：eval/runs/ablation/README.md、examples/*/runs/）

| 領域 | 沒有語意 | 經 MCP（專家審核後） |
| --- | --- | --- |
| ERP（PG）L 保留題／封存題 | 7–8／8 | 18–19／18（數值 19；小模型數值 19） |
| 診所（SQLite×2）b1／b3／b2 未見 | 16／8／— | 19（寬鬆 20）／20／嚴格 8、數值 9（學習後數值 10） |
| 工廠（SQLite×2）b1／b2 未見 | 7／— | 20／10（嚴格 8） |
| SaaS（PG）b1／b2 未見 | 0/20／— | 20/20／6（數值 10/10） |

## 進行中（2026-12-06 02:10 交接；下一個 session 先 resume）

| 任務 | 狀態 | 下一個動作 |
| --- | --- | --- |
| T-024～T-037 | 全部已合併；每張都有獨立驗收（eval/runs/*-t0NN-verify.md） | — |
| T-038 guard 效能 | 驗收 PASS WITH ISSUES（T38V-1 高：併發時 GC 不恢復） | → T-041 |
| T-039（T37V-1 低）、T-041（T38V-1/2 GC） | 已合併（D-092、D-093）；獨立驗收 agent 進行中 | 讀 eval/runs/2026-12-06-t039-t041-verify.md |
| T-042 計時餘裕 | 實作 agent 進行中；**fly check 目前紅**（t036_verify sql0-mysql-None 1.0x 秒） | 合併 → fly check 連兩次 → 驗收 |
| T-040 第五領域產險 | 舊 session 負責 | — |
| 學習循環 | ERP 兩輪、診所一輪完成 | 下一輪：診所 HIS 月份民國格式（C22） |

做法循環（T-024 起每張都一樣）：開卡 → worktree 實作 agent → lead 合併、記 D-0NN 與 LEDGER → fly check → 新 agent 獨立驗收 → 新問題開下一張卡。guard 改動一律用 eval/tools/guard_differential_t037.py 對前一版差分。

## 等使用者（早上確認）

- assumed：D-029、D-038、D-044→D-056、OQ-034、OQ-036、OQ-037（token 表）、OQ-032 真實結構
- 環境 setup script 加跑 build_saas／build_clinic／build_factory／build_insurance（D-095，需使用者核准環境變更）
- 新 open：OQ-038（ERP 補 5 題驗收題）、OQ-039（真實機密欄位清單）

## 注意

- 跑測試要 `PYTHONPATH=$PWD/src`；mock 驗收設 `SEMANTIC_TODAY=2026-12-01`（診所 2026-12-05）、`SEMANTIC_ALLOW_SUPERUSER=1`
- fly check 已含 examples 三個語意包；改 SQL 解析／規則比對要看全部包（KNOWHOW）
- 長跑作答用快照 worktree（scratchpad/eval_code*）；封存題組已用過一次，不能再當保留題
- 生命週期指南網頁：https://claude.ai/artifact/MReZ7BREuVi378WA1mTCru（產生：docs/site/）
- flywheel kit 0.5.3（D-036）

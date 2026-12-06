# STATE

> 只留現況。歷史看 git log、`DECISIONS.md`、各任務單。40 行以內。

- 專案：通用語意層 MCP server（D-005）；最後更新 2026-12-06 03:55（T-042/043 合併；產險端到端完成；T-044/046/047/048 派工）（lead，/goal 自主推進，D-026）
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
| 產險（SQLite 中文＋PG）b1／b2／b3 未見 | 19/20／8/10／15/15（強模型直查） | 20/20／9/10／14/15（數值 15） |

## 進行中（2026-12-06 03:55；新 session 負責 src，舊 session 負責產險回歸驗收）

| 任務 | 狀態 | 下一個動作 |
| --- | --- | --- |
| T-038～T-043 | 已合併；T-038、T-039/041、T-043 已獨立驗收（PASS WITH ISSUES → T-041、T-047、T-048） | T-042 待獨立驗收 |
| T-040 第五領域產險 | **完成**（eval/runs/2026-12-06-insurance-e2e.md） | — |
| T-044 evaluate 讀 expect、T-046 遮罩一致（上線條件）、T-047 guard、T-048 存量推斷 | 4 個實作 agent 進行中 | 依序合併 → fly check → 獨立驗收 → 通知舊 session 跑產險回歸 |
| T-045 產險作答功能缺口 | 未派 | 先做第 1 項（compute as_of） |
| 學習循環 | ERP 兩輪、診所一輪 | 下一輪：診所 HIS 民國月份（C22） |

做法循環（T-024 起每張都一樣）：開卡 → worktree 實作 agent → lead 合併、記 D-0NN 與 LEDGER → fly check → 新 agent 獨立驗收 → 新問題開下一張卡。guard 改動一律用 eval/tools/guard_differential_t037.py 對前一版差分。

## 等使用者（早上確認）

- assumed：D-029、D-038、D-044→D-056、OQ-034、OQ-036、OQ-037（token 表）、OQ-032 真實結構
- 環境 setup script 加跑 build_saas／build_clinic／build_factory／build_insurance（D-095，需使用者核准環境變更）
- 新 open：OQ-038（ERP 補 5 題驗收題）、OQ-039（真實機密欄位清單）

## 注意

- worker 重啟後本機 PG 會停：`service postgresql start`
- 跑測試要 `PYTHONPATH=$PWD/src`；mock 驗收設 `SEMANTIC_TODAY=2026-12-01`（診所 2026-12-05）、`SEMANTIC_ALLOW_SUPERUSER=1`
- fly check 已含 examples 三個語意包；改 SQL 解析／規則比對要看全部包（KNOWHOW）
- 長跑作答用快照 worktree（scratchpad/eval_code*）；封存題組已用過一次，不能再當保留題
- 生命週期指南網頁：https://claude.ai/artifact/MReZ7BREuVi378WA1mTCru（產生：docs/site/）
- flywheel kit 0.5.4（D-101）；權限已開放（D-101）

# STATE

> 只留現況。歷史看 git log、`DECISIONS.md`、各任務單。40 行以內。

- 專案：通用語意層 MCP server（D-005）；最後更新 2026-12-06 05:10（T-044/046/048 合併，fly check 綠；舊 session 關閉）（lead，/goal 自主推進，D-026）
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

## 進行中（2026-12-06 05:10；舊 session 已關閉，全部由本 session 負責）

| 任務 | 狀態 | 下一個動作 |
| --- | --- | --- |
| T-042、T-044、T-046、T-048 | 已合併；fly check 綠（8519 passed）；產險回歸 0 非預期差異（25a56db） | 等獨立驗收 A（t042、t044-t046、t048-verify） |
| T-047 guard（T39V、T41V-2） | 實作中 | 合併 → 差分 → 驗收 |
| T-049 依表精確遮罩、T-045 功能缺口 | 未派 | T-049 先（產險 I20、I41 因姓名遮罩答不出） |
| 產險 | 端到端完成；機密題 I01–I45 隨舊容器消失 | 再驗需重新出題；升級前跑 examples/insurance/tools/semantic_regress.py |

做法循環（T-024 起每張都一樣）：開卡 → worktree 實作 agent → lead 合併、記 D-0NN 與 LEDGER → fly check → 新 agent 獨立驗收 → 新問題開下一張卡。guard 改動一律用 eval/tools/guard_differential_t037.py 對前一版差分。

## 等使用者（早上確認）

- 15 個存量指標的 snapshot_mode 宣告由 agent 以 expert／expert2 身分核可，上線前需真人複核（D-112）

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

# STATE

> 只留現況。歷史看 git log、`DECISIONS.md`、各任務單。40 行以內。

- 專案：通用語意層 MCP server（D-005）；最後更新 2026-12-05 深夜（lead，/goal 自主推進，D-026）
- 本輪目標（/goal）：可上線＋完整驗收；用不同種類 mock 從頭到尾驗收，證明不綁應用類型
- 對應假設：H-002、H-003、H-004

## 分數（細節：eval/runs/ablation/README.md、examples/*/runs/）

| 領域 | 沒有語意 | 經 MCP（專家審核後） |
| --- | --- | --- |
| ERP（PG）L 題組 | 8／7（小模型 6） | 18–19（小模型 18） |
| 診所（SQLite×2）b1／b3／b2 未見 | 16／8／— | 20／20／8（1 題真錯） |
| 工廠（SQLite×2）b1／b2 未見 | 7／— | 20／10（嚴格 8） |
| SaaS（PG）b1／b2 未見 | 0/20／— | 20/20／6（數值 10/10） |

## 進行中

| 任務 | 狀態 | 下一步 |
| --- | --- | --- |
| T-017／T-018／T-019 | 已合併、fly check 綠 | 獨立驗收中（含 SaaS 誤遮罩、snapshot :as_of） |
| T-020 建置工具回饋 | 已合併、綠 | 待驗收 |
| 診所學習循環一輪（ERP 已完成） | 進行中 | 寫結果檔 |
| ERP 學習循環後重答 L 題、T-020 驗收、上線審查第二輪 | 進行中 | 收結果 |
| 封存題組 S01–S20 | 未開 | 全部合併後只跑一次 |
| 驗收報告、生命週期指南 | 草稿完成、網頁已發佈 | T-022 與封存題組後定稿 |

## 等使用者（早上確認）

- assumed：D-029、D-038、D-044→D-056、OQ-034、OQ-036、OQ-037（token 表）、OQ-032 真實結構

## 注意

- worktree 跑測試要 `PYTHONPATH=$PWD/src`；mock 驗收設 `SEMANTIC_TODAY=2026-12-01`、`SEMANTIC_ALLOW_SUPERUSER=1`
- 長跑作答用快照 worktree（scratchpad/eval_code*），避免中途合併改變行為
- flywheel kit 0.5.3（D-036）

# local skill 索引

> 類型：參考｜讀者：lead 與被派工的角色｜結論：本專案 6 個 local skill 的使用時機；README.md 是 kit 檔，改了 doctor 會警告、升級會卡住，所以索引放這裡。

kit 的 `AGENTS.md` 區塊由 `kit/agents-block.md` 產生，不支援加入 local skill，所以本專案的索引寫在這裡（不改 README.md，它是 kit 檔）。在 Claude Code 中名稱為 `flyl-<名稱>`。

| 時機 | skill | 角色看得到什麼（細節見各 SKILL.md） |
| --- | --- | --- |
| 被派為 implementer／verifier 或任何角色，開工前 | project-rules | — （本專案硬規則：不自驗、guard 差分、load < 6、PG 隔離、提交流程） |
| 開新的模擬領域：mock、手冊、機密題 | domain-designer | 全部（src 只讀） |
| 量「沒有語意層」的基準分數 | baseline-answerer | 只有資料庫（唯讀）＋問句 |
| 模擬分析師只用 MCP 從空白建語意包 | analyst-builder | MCP（analyst＋propose）＋領域手冊＋analyst-guide |
| 審核草稿、回答訪談單、核可、寫專家驗收題 | domain-expert | truth.md 規則＋MCP（steward） |
| 量「只透過 MCP」的作答分數 | mcp-answerer | 只有 MCP＋問句 |

端到端驗收的順序：domain-designer → baseline-answerer → （steward 第 0 步）→ analyst-builder → domain-expert → mcp-answerer → lead 計分。角色之間只透過檔案交接，派工訊息只列該角色「能看」的輸入。

# 決策紀錄

> 只增不改。推翻舊決策時新增一筆，在「取代」欄註明。等級定義見 `AGENTS.md` 第 6 節。

| ID | 日期 | 等級 | 決定 | 理由 | 誰決定 | 可逆 | 取代 | 關聯 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| D-000 | <日期> | A | （範例）採用 fly，profile core，階段 mid | 需要跨 session 交接與 OQ 管理 | 使用者 | 是 | — | — |
| D-001 | 2026-12-05 | A | 採用 fly 0.5.1，profile core，target claude，階段 early | 使用者要求安裝並引導完成專案；repo 只有一份探索文件，沒有既有規則或檢查需要停用 | 使用者 | 是（fly uninstall） | — | INBOX 2026-12-05 |
| D-002 | 2026-12-05 | B | 試點用虛構的零售電商公司 mock 資料（SQLite，含訂單、客戶、商品、門市） | 使用者手邊沒有資料；零售的業務詞彙人人懂，容易判斷 AI 答對沒有；之後可換成真實資料 | lead | 是 | — | OQ-005 |
| D-003 | 2026-12-05 | B | 驗收以「執行 AI 的 SQL，結果和標準答案比對」計分，不比 SQL 文字；每題另附 naive 寫法，fly check 確認兩者結果不同 | 同一答案可有多種寫法；naive 對照保證題目有鑑別力 | lead | 是 | — | H-001 |
| D-004 | 2026-12-05 | B | 作答由獨立 agent 進行，只能讀匯出的題本目錄 | 寫的人不自己驗收；避免看到標準答案 | lead | 是 | — | eval/runs/README.md |
| D-005 | 2026-12-05 | A | 定位：產品是可重複使用的語意層 MCP server；Python；元模型用修飾符定義一次（SSOT）；語意由 AI 經 MCP 分析資料填空 CRUD；涵蓋資料庫、API 與資料解讀 | 使用者指定；試點證明語意能讓 AI 答對，下一步是讓任何 agent 都拿得到、且建置不靠人手寫 | 使用者 | 是（尚未寫程式） | — | INBOX、H-002、docs/architecture.md |
| D-006 | 2026-12-05 | B | 技術：官方 mcp Python SDK（FastMCP）、pydantic v2、語意存 YAML＋git、SQLAlchemy、pyproject＋uv | 見 docs/architecture.md 第 8 節 | lead | 是 | — | D-005 |
| D-007 | 2026-12-05 | A | AI 寫的語意需專家核可才生效；正式資料庫為 PostgreSQL；MCP 提供唯讀查詢並自動套用共通規則 | 使用者回答 OQ-009、010、011 | 使用者 | 是 | — | H-002 R4 |
| D-008 | 2026-12-05 | B | 新增元模型物件 SemanticType、Function、Action；串接只看語意型別；函式參數一律為一組值；函式存在語意內容，不在客戶資料庫建立函式；動作依副作用決定由誰執行 | 見 architecture 3.6、3.7；讓串接與關聯都從型別自動推得（SSOT）；只需唯讀權限 | lead | 是 | — | H-003 |

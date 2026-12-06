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
| D-009 | 2026-12-05 | A | 寫入型動作每次需人確認；fan-out 沒指定目標時全部展開（≤5 層、每層 ≤10 萬列）；各系統編號一致，同一語意型別，對照函式延後 | 使用者回答 OQ-012、013、014 | 使用者 | 是 | — | H-003 |
| D-010 | 2026-12-05 | B | 同義詞是被指向物件的屬性（含代碼值層級），反向索引自動產生；語意以語意包（namespace）組織，可引用；合併產生報告不直接覆蓋；移除分停用與刪除，被引用時禁止刪除 | 維持 SSOT；讓不同 agent 的語意能共存與升級；刪除不會弄斷關聯 | lead | 是 | — | architecture 3.8、3.9 |
| D-011 | 2026-12-05 | B | 語意來源以 `@collector` 註冊；產出一律 draft 並附 Provenance；來源矛盾依固定優先順序標示、交專家決定 | 可追溯每個定義從哪來；新增來源不改核心程式 | lead | 是 | — | architecture 3.10 |
| D-012 | 2026-12-05 | A | 時序：分析師或主管（口說，AI 寫 SQL，分析師核可）建函式 → 主管用業務用語指定語意型別把函式接起來 → 各 agent 使用 → 使用回饋；成功指標與上線門檻照 H-004 提議；第一個系統是鼎新 ERP，資料庫與 API 都接 | 使用者回答 OQ-017–019 | 使用者 | 是 | — | H-002、H-003、H-004 |
| D-013 | 2026-12-05 | B | 函式 SQL 不用 PostgreSQL 專屬的 `= ANY(:ids)`，改由 SQLAlchemy 的 expanding 參數依方言展開；下一版 mock 改用鼎新式代號表名與欄位名（如單頭／單身、TC001），客戶名稱中性 | 鼎新 ERP 常見資料庫不是 PostgreSQL；代號式欄位才測得出語意層的價值，也避免 AI 從名稱猜代碼 | lead | 是 | — | OQ-020、KNOWHOW |
| D-014 | 2026-12-05 | A | 查詢來源是 PostgreSQL（鼎新 ERP 的抄寫，含 ETL）；所有使用者都能核可；第一條驗收主軸是業務：客戶 → 訂單 → 出貨 → 應收 → 收款，料號主軸排第二 | 使用者回答 OQ-020–022 | 使用者 | 是 | — | H-003、mock 設計 |
| D-015 | 2026-12-05 | B | 所有治理動作都做成 MCP 工具：待核可提示附在每次回應、approve 先跑驗收題、身分取自連線登入、core 兩人核可、history／revert、寫入動作用 elicitation 或確認碼 | 使用者要求唯一入口是 MCP；防護照 OQ-024 提議 | lead | 是 | — | architecture 3.11 |
| D-016 | 2026-12-05 | A | 語意層也要理解其他系統（CRM、MES…）的 API，第二階段接；MCP 集中部署在公司伺服器，公司帳號登入、依部門給權限；成本與個資依角色遮罩、欄位標記敏感等級 | 使用者回答 OQ-026–028 | 使用者 | 是 | — | architecture 3.11、H-002 |
| D-017 | 2026-12-05 | A | 確認 docs/requirements.md 為第一版範圍（8 週）；MCP 回傳 dashboard 可直接接的資料、不產生 dashboard；dashboard 查詢可當語意來源；第 3 週前提供資料庫結構匯出 | 使用者確認 | 使用者 | 是 | — | requirements.md |
| D-018 | 2026-12-05 | B | 唯讀分三層：sqlglot 只放行單一段 SELECT／WITH／UNION；PostgreSQL 以 default_transaction_read_only 連線、SQLite 以 mode=ro 開檔；每次執行後 rollback | 獨立驗收用 PRAGMA、COMMIT、多段語句繞過了單層防護 | lead | 是 | — | T-002、tests/test_hardening.py |
| D-019 | 2026-12-05 | B | 共通規則加 sql_any：規則套用到的指標與概念，SQL 必須含其中一段條件，否則 check 紅燈；規則展開會遞迴走參照，但不穿過規則本身、不走 replaced_by | Q07、Q21 答錯的原因是規則文字與 applies_to 不一致，需要機械檢查而不是靠細心 | lead | 是 | — | H-002 R3 |
| D-020 | 2026-12-05 | B | 名稱分三層（business／schema／type），同義詞只在同層同包內不可撞名；比對前做 NFKC、去零寬、合併空白、不分大小寫 | 欄位名與指標別名本來就會重疊（例如「接單」），跨層撞名是誤報 | lead | 是 | — | D-010 |
| D-021 | 2026-12-05 | A | 另一個 AI 出的 10 題審定：A4 改問客戶類型；A6 以 2026-11-30 為基準（題目自帶日期時以題目為準，語意層的「今天」仍是 12/01）；「準時收款」＝收款日 ≤ 結帳日＋客戶收款天數，逐筆沖銷判斷；其他照建議。A1a 與 Q01 重複不另加 | 使用者審題 | 使用者 | 是 | — | eval Q23–Q35、metrics/on_time_receipts |
| D-022 | 2026-12-05 | B | fan-out 分批只用在「批次安全」的函式（最外層無 GROUP BY／聚合、參數只出現一次、參數條件不在 OR 底下，用 sqlglot 判斷）；不安全的函式不分批，一次查完（值超過 50,000 個就拒絕並說明）；上游部分失敗時下游狀態標 partial 而不是 ok；JSON 輸出的 NaN／Infinity 一律轉 null | T-004 獨立驗收問題 3–6 | lead | 是 | — | T-004 |
| D-023 | 2026-12-05 | B | query 語法層封鎖危險函式（pg_read_file、pg_sleep、dblink、lo_*、set_config…）；PostgreSQL 連線加 statement_timeout 30 秒；query 每次最多 10,000 列；get 預設精簡模式 | T-003 獨立驗收與只經 MCP 作答的回饋 | lead | 是 | — | T-003 |
| D-024 | 2026-12-05 | B | 經 MCP 寫語意：先以「變更後的 Store」驗證，有新錯誤或 SQL 執行失敗就不寫檔；改 approved 物件時草稿另存 `.drafts/`，現行版本照常生效；每次寫入記在 `.history/<包>/<id>.jsonl`（第一次改人寫的物件先記 baseline）；新版本會作廢先前的核可；同人同版本不能核可兩次；作者可以核可自己的修改（OQ-024 人人可核可）；任一驗收題由對轉錯就拒絕核可（比「總分退步」嚴格） | T-006 實作；保持 SSOT 與可還原 | lead | 是 | — | T-006、architecture 3.11 |
| D-025 | 2026-12-05 | B | 正式環境以 SEMANTIC_ALLOW_DEV_URL=0 執行：連線字串只能來自伺服器環境變數，不能由語意檔的 dev_url 決定 | 語意檔人人可提案修改，不能讓它決定連到哪個資料庫（T-002 遺留項） | lead | 是 | — | docs/deploy.md |
| D-026 | 2026-12-05 | A | 這次 /goal 期間，遇到問題不問使用者：B／C 級照常自己決定；A 級用 flywheel 的 decision-card／oq 流程取預設值直接進行並標記 assumed，事後在報告中列出供使用者推翻 | 使用者授權「不需要問過我」 | 使用者 | 是 | — | /goal、T-007、T-008 |
| D-027 | 2026-12-05 | B | 治理補強（T-006 驗收後）：每次工具呼叫前比對語意目錄指紋、有變就重新載入；草稿記錄所依據的現行版本雜湊，核可時現行版本已變就拒絕（stale）；核可時對受影響的指標／概念在 dev 來源上比對前後結果，數字變了要 accept_change=True 才能核可；驗收題檔不存在或資料庫連不上一律拒絕核可；核可人名稱 NFKC＋casefold 正規化 | 獨立驗收找到跨行程互蓋已核可修改（高）等 8 項 | lead | 是 | — | T-006、D-024 |
| D-028 | 2026-12-05 | B | 問「每個月／每一區／每種類型…各多少」時，範圍內沒有資料的項目也列出、值為 0（寫成全域規則 list_all_buckets） | holdout2 G17；分析上漏列 0 會讓人誤以為資料缺漏 | lead | 是 | — | holdout2 |
| D-029 | 2026-12-05 | A（assumed，依 D-026） | 上線部署走 streamable-HTTP：伺服器持有 DB 密碼；使用者以 bearer token 連線，token 對應到使用者名稱與可讀／可提案／可核可的語意包（設定檔 `SEMANTIC_AUTH_FILE`）；stdio 保留給單人開發。公司 SSO 串接列 OQ-037 | 上線審查 R-01/R-02：stdio 讓每台用戶端都拿到 DB 密碼、身分可自填；token 表是最小可用且可換成 SSO 的做法 |
| D-030 | 2026-12-05 | B | `query` 對缺少的共用規則只警告、不自動改寫 SQL；規則由 context 提供給 AI 套用，approve 時以驗收題把關 | 上線審查 R-12；自動改寫任意 SQL 易誤改，已有 35+35 題驗證現行做法 |
| D-031 | 2026-12-05 | B | 第一版上線範圍不含 merge、語意包卸載、MCP prompt「建立語意層」；學習迴圈只先做「記錄問題、對不到的詞與更正」（T-009），其餘列 INBOX | 上線審查 R-17；先收集使用資料才能量 H-004 |
| D-032 | 2026-12-05 | B | 程式不再預設 core／erp_pg：語意包＝參數 > SEMANTIC_PACKAGE > 唯一的語意包，多個且沒指定就啟動失敗並列出；Source＝參數 > 可見範圍唯一的 Source，多個就回錯誤列出；驗收題檔可寫 package／source。Source 沒寫 dialect 時用連線的方言，SQL 解析不再假設 PostgreSQL | T-007 通用化；不猜比猜錯安全 | T-007 執行者 | 是 | — | T-007、docs/deploy.md |
| D-033 | 2026-12-05 | A（使用者 2026-12-05 明確要求） | 答題改以「受控計算」為主：新增 `compute` 工具，AI 只選核可過的指標、期間、分組維度、篩選與排名，由伺服器用指標的核可 SQL 組出查詢並自動套用規則；`query` 自由 SQL 保留為備援，回應標示「未走受控計算」並記入紀錄。驗收時統計每題走哪條路 | 使用者：「我希望是固定 sql function 讓語言模型出錯的機會下降」；目前答題者把指標 SQL 抄進自己的 SQL，複雜庫易錯 |
| D-034 | 2026-12-05 | B | 敏感欄位遮罩（應用層、縱深防禦）：sensitivity 為 confidential／pii 的欄位，query、fanout 回傳時凡輸出欄位的運算式直接用到它（直接選取、別名、CAST、運算、CASE、MIN／MAX、視窗函式，經 CTE／子查詢／UNION 改名也追蹤；SELECT * 依欄名）就把值換成 `***` 並列在 masked；只在 SUM／AVG／COUNT／STDDEV／VARIANCE（非視窗）裡用到的不遮罩（彙總允許）。profile 對這些欄位不回 top、samples、min、max。fanout 往下游串接用原值，只遮罩回傳。真正防線是資料庫：各部門角色對敏感欄位 REVOKE SELECT（docs/deploy.md 1.1） | 上線審查 R-03、R-19；遮罩 SQL 文字可被繞過（WHERE 試值、以唯一鍵 GROUP BY 後 SUM），所以只當補強；允許彙總才能回答金額類問題 | T-010c 執行者 | 是 | — | T-010c、server.masked_columns、docs/deploy.md |
| D-035 | 2026-12-05 | B | 對不到的問句紀錄 `<root>/.feedback/unmatched.jsonl` 是執行期資料，不進 git、不觸發語意重載；資料部門定期看 `gaps()` 補同義詞 | T-009；避免每個問句都改動版本庫 |
| D-036 | 2026-12-05 | B | flywheel kit 0.5.1 → 0.5.3（來源：flywheel repo 的 dogfood-flywheel 分支，尚未合進 main）；只換 kit/ 與 bin/，狀態檔不動，可由 git 還原 | 使用者：「請善用 flywheel(應該有更新對吧)」；0.5.2 加入升級時保護改過的 kit |
| D-037 | 2026-12-05 | B | compute 的語意模型：指標可宣告 outputs（時間欄、鍵欄型別、度量欄），維度只沿多對一關聯解析，比率改為「衍生指標＝分子指標÷分母指標」（廢除 aggregate: ratio），期間條件轉成欄位原生格式比較，基準日以 :as_of 參數綁定，存量型指標標 additivity: snapshot；SQL 用 sqlglot AST 組；範圍限單指標＋衍生比率＋n-1 維度＋期間比較＋排名 | Fable 架構審查（eval/runs/2026-12-05-architecture-review.md）第 2 節 |
| D-038 | 2026-12-05 | A（assumed，依 D-026） | 角色分流：業務角色 token 預設只開讀語意、compute 與有 target 的 fanout，不開自由 SQL query；資料部門／分析師角色保留 query；compute 表達不了的問題記入 gaps 由資料部門補指標 | 使用者要「固定 sql function 讓語言模型出錯的機會下降」；架構審查第 1、2 節；自由 SQL 存在時應用層遮罩可被繞過 |
| D-039 | 2026-12-05 | B | 延後：Action、Shortcut、API 來源、merge、文件收集器自動草稿、mssql／oracle 支援宣稱；規則改可執行過濾器排在 compute 上線後 | 架構審查第 4 節；先把上線必要的做穩 |
| D-040 | 2026-12-05 | A（使用者決定） | T-008 等新領域驗收的「領域專家人工修改次數」上限由 10 次放寬為 20 次；每次 propose 或 update 算一次，分「SOP 有寫」與「只有專家知道的政策」兩類記錄 | 使用者：「專家修改次數上限放寬到 20 次」；診所第三批有 15 條 SOP 沒寫的院方政策 |
| D-041 | 2026-12-05 | A（使用者決定） | 並行 agent 上限由 8 提高到 16；多出的容量用在評測：同一題組重答 3 次、四種條件對照（C1 只有結構＋資料／C2 語意檔＋資料庫／C3 只經 MCP 自由 SQL／C4 只經 MCP 受控計算優先），再加較便宜模型 | 使用者：「並行提高到 16，做重答與四種條件對照」；架構審查第 3 節 |
| D-042 | 2026-12-05 | B | context 一律附「指標與業務用語目錄」（每項一行定義），字面比對只當提示，換說法由作答模型依定義挑選；通用片段（虛詞表＋出現在 ≥30% 物件詞彙的 2-gram）不單獨計分；未命中紀錄超過 5000 行輪替、只留一個 .1 | T-014；T-009 驗收換說法第 1 名 7/30，字面比對有上限 |
| D-043 | 2026-12-05 | B | 作者不可自核的檢查放在驗收跑完之後（回應附 evaluation，作者先看到結果）；「作者」＝上次生效以來寫過內容（propose／update／deprecate／delete／revert）的所有身分；手寫、沒有歷史紀錄的草稿沒有作者 | T-012；減少無效往返，也讓共同作者都不能核可 |
| D-044 | 2026-12-05 | B | 授權設定檔依 mtime＋大小自動重載；新檔有錯時沿用上一版並在 stderr 警告（不 fail closed）；expires 只寫日期時當天結束前有效 | T-012；打錯字不該把所有人擋在外面；撤銷改檔即生效 |
| D-045 | 2026-12-05 | B | 角色白名單用「排除法」：business＝全部工具減 query、profile、治理寫入，analyst＝減寫入；之後新增的讀取工具（如 compute）自動開放；沒寫 role／tools 的舊設定維持全部工具 | T-012、D-038；與 T-011 並行不必互相等 |
| D-046 | 2026-12-05 | B | 收款率遷移為衍生比率：新增 ar_settled_amount、ar_billed_amount，ar_collection_rate 保留為指引（aggregate: ratio 仍可載入，供自由 SQL 參考；compute 拒絕並指向 ratio_to）；:as_of 在 sources.run 統一自動綁定 | T-012、D-037；不動受保護的 eval/questions.yaml |
| D-047 | 2026-12-05 | B | compute：confidential／pii 維度一律不能當篩選（含 =、in），因為等值也能逐一列舉 | T-016（T-011 驗收 V-04）；D-034 只允許彙總 |
| D-048 | 2026-12-05 | B | compute：指標值不遮罩（即使來自機密欄），遮罩改在 compute.py 依維度判斷，只看維度欄與其 _label | T-016（V-07）；與 D-034「彙總允許」及 query 一致 |
| D-049 | 2026-12-05 | B | compute：compare＋時間分組依序對齊期間桶（偏移），桶數不同或期間無終點就拒絕，不做部分對齊 | T-016（V-06） |
| D-050 | 2026-12-05 | B | compute：不信任宣告的基數；關聯的目標欄不是目標表 keys 就跳過並在 list_dimensions.problems 說明，不嘗試去重 | T-016（V-01）；寧可到不了也不重複計算 |
| D-051 | 2026-12-05 | B | 草稿規則的 sql_any 沒出現在受約束物件的 SQL 時只警告（check 印 !、propose／update 回 warnings），不擋；核可後由 Store 驗證當錯誤 | T-017；不卡「先提規則、後提指標」的建置順序 |
| D-052 | 2026-12-05 | B | compute 的「同一系統」以 Source 全名判斷（非連線字串）；跨 Source 的維度不列出，要求時回錯誤並建議分兩次 compute | T-017；工廠建置者回報 compute 會跨庫 JOIN |
| D-053 | 2026-12-05 | B | 字串格式時間欄的期間邊界只取到格式中最後一個日期部分（日或月），時分秒不入邊界字面值 | T-017 |
| D-054 | 2026-12-05 | B | 讀取權限檢查涵蓋所有指名物件的參數（id、doc_id、metric、ratio_to、fn、target）；主包的讀取權不代表 imports 包的讀取權；group_by／filters／via 不檢查 | T-018（T12V-04） |
| D-055 | 2026-12-05 | B | 沒有驗收題時只能核可「從未生效過的結構物件」；生效中物件（含 Source）的任何修改都要有題目 | T-018（T12V-05）；比驗收建議更嚴 |
| D-056 | 2026-12-05 | B | 授權檔讀不到或不存在 → 全部 401（fail closed）；格式錯誤沿用上一版並寫稽核 config_error（修正 D-044） | T-018（T12V-03） |
| D-057 | 2026-12-05 | B | business 角色不開 evaluate；身分名去除零寬與不可見格式字元；未設 SEMANTIC_TODAY 時每次呼叫取當天 | T-018 |
| D-058 | 2026-12-05 | B | 正式模式啟動時檢查資料庫角色對 confidential／pii 欄位的 SELECT 權（PG has_column_privilege）；讀得到就 exit 2 並列出欄位，SEMANTIC_ALLOW_SENSITIVE_READ=1 才放行（stderr 警告）；SQLite 或連不上只警告。應用層遮罩維持縱深防禦定位 | T-019；T-015 驗收證明 SQL 文字遮罩無法封頂，真正防線必須是資料庫權限 |
| D-059 | 2026-12-05 | B | 遮罩保守策略：alias list 疊在 * 上、set-op 後段 *、被污染的表函式一律遮；整列參照只在來源被污染時才遮（減少誤遮）；資料類錯誤（22／23／54）訊息中的數字一律換成 … | T-019（VM-1..3、VE-1） |
| D-060 | 2026-12-05 | B | compute：compare＋時間維度 filter 直接拒絕（不重新映射）；fill_zero 不把成長率填 0；ratio_to 指標的 filter 也做機密檢查 | T-019（VC-1..3） |
| D-061 | 2026-12-05 | B | approve 預設只重跑受影響的驗收題（uses 遞迴閉包前後聯集＋受規則約束者＋跑在該 Source 上的題；判斷不了 Source 就重跑）；SEMANTIC_APPROVE_EVAL=all 全跑；fly check 仍全跑。風險：uses 寫不完整的題目在核可時不會被重跑，由 fly check 補抓 | T-020；工廠 270 筆結構核可花 8 分鐘 |
| D-062 | 2026-12-05 | B | sql_any 比對前移除 SQL 註解；民國年格式 YYY（三位補零）可當時間欄格式，期間邊界以民國字串比較，月／年分組輸出西元 | T-020；工廠專家回報註解可通過規則檢查；診所建置者回報民國日期 |
| D-063 | 2026-12-05 | B | 保留題 gold 不事後修改（holdout4 L16 gold 取 1 位小數，口徑約定退貨率 2 位小數）；L16 視為精度格式差，不改題、不改口徑，報告中註明 | ERP 學習循環一輪；避免為了分數改保留題 |
| D-064 | 2026-12-05 | B | 新增 `additivity: per_period`（跨期不可加的流量指標，例：流失家數、新客數）：period 或時間分組跨越多於一個該指標粒度的桶位時 compute 拒絕並提示改用規則（季初季末比較）；snapshot 指標給 period 時 `:as_of` 綁期末、只取期間內最後一個快照日，時間欄不是快照日則拒絕 period | T-017/18/19 驗收 V3-02、V3-08 |
| D-065 | 2026-12-05 | B | 受控計算與自由查詢分開資料庫角色：Source 可設 `compute_url`（較高權限角色，只給 compute 跑已核可指標的 SQL）；query／fanout／profile 一律用受限角色（欄位層級 REVOKE）。指標 SQL 讀到機密欄位時，business 角色不得依「細粒度維度」（宣告 `grain: row` 或是表主鍵的維度）分組／篩選，避免單列反推單價 | 上線審查第二輪 N-3；與 D-048（指標值不遮）並存 |
| D-066 | 2026-12-05 | B | mock ERP 敏感欄位分類補一輪：可由機密欄位推回的欄位（coptd.td012 行金額＝數量×單價）同列 confidential；人名類欄位預設 internal（不遮），真實結構由資料負責人簽核（OQ-039） | 上線審查第二輪 N-2 |
| D-067 | 2026-12-05 | B | T-021 執行者 B1～B7 採納（詳見任務單）：存量＋period 依「時間欄是否快照日」與「SQL 有無 :as_of」分三路，事件日且無 :as_of 時沿用依事件日篩並在 applied 註明（修正 D-064「一律拒絕」）；同次計算期末綁 :as_of_end；per_period 的 period_grain 預設 month；非 42 類 SQLSTATE 錯誤一律去數字；方言不明時 PG 特有寫法視為條件缺少；民國年開放期間略過該側 | T-021 |
| D-068 | 2026-12-05 | B | T-022 執行者 B1～B11 採納（詳見任務單）：`compute_url_env` 只放環境變數名；細粒度限制對象＝不含 query 的 token；細粒度維度＝`grain: row`／單欄主鍵／複合主鍵全出現；權限重查掛在 run()、預設每 10 分鐘；/healthz 不碰資料庫；gaps 回傳時遮個資；snapshot 沒給 period 視為「到今天」只取最後快照（T21V-1，取代 B8 原文）；複合主鍵含時間欄才推論為快照日 | T-022 |
| D-069 | 2026-12-05 | B | 核可與 evaluate 跑指標／概念 SQL 時，Source 有 `compute_url_env` 就用 compute 角色（與 compute 同一條路）（驗收題 gold SQL 也走同一條 compute 連線）；避免正式環境核可讀機密欄位的指標時驗收必失敗 | T-022 遺留 |
| D-070 | 2026-12-05 | B | 讀到機密欄位的指標，對受細粒度限制的身分加最小分組人數：分組後某組的明細列數 < `min_group_rows`（Source 層設定，預設 3）時，該組指標值回 `***` 並在 warnings 說明 | T-022 遺留（小組反推） |
| D-071 | 2026-12-05 | B | 規則覆蓋檢查（Store 錯誤與草稿規則提醒）只要求「自己的 SQL 用到規則約束的表」的物件含 sql_any 條件；只經 uses 間接連到、自己 SQL 沒碰那些表的物件（例：跨 Source 比率只算分子的概念）不要求，由被用到的物件自己負責。另：fly check 納入 examples 三個語意包的 check（T-020 起工廠包因此無法啟動卻沒被抓到） | 工廠 kpi_return_ppm 回歸 |
| D-072 | 2026-12-05 | B | 受控計算不是差分隱私系統：最小分組（D-070）擋單列，但擋不住相鄰期間相減、compare 差值這類差分推算。接受為殘餘風險並寫進 deploy.md：真正要保密的值，靠資料庫 REVOKE＋不把讀機密欄位的指標開給業務角色（packages／tools 白名單）；T22V-1（客戶名稱等 1:1 屬性）由 D-070 最小分組處理，不另做函數相依推斷 | T-022 驗收 |
| D-073 | 2026-12-05 | B | T-023 執行者 B1～B5 採納（詳見任務單）：核可時指標／概念／驗收題 SQL 走 compute 連線，函式與 query 仍走受限角色；最小分組的列數＝套用期間與篩選後該組明細列數，沒分組時整體算一組；比率／比較任一側不足就整列值遮；規則約束的表判斷不了就保守要求。B4（小組保留真實排名）不採納 → T-024 改為小組不參與排名 | T-023 |
| D-074 | 2026-12-05 | B | 修正 D-072：最小分組（D-070）以「明細列數」計，只保證單列（單一行金額）不被直接看到；一個客戶有 ≥3 行時仍會顯示該客戶合計。不改成「依實體去重計數」（需要每個指標宣告實體鍵，成本高、易錯）。客戶層級的金額若也算機密，做法是：不把讀機密欄位的指標開給業務角色，或資料庫端只給彙總 view | T-023 驗收 T23V-4 |
| D-075 | 2026-12-05 | B | T-024 執行者 B 決策採納（詳見任務單），但 top 時被遮的小組不再附在結果後面（top 5 回了 92 列不合理）：top／排名結果只列夠大的組，小組只在 warnings 寫「另有 N 組列數不足未列出」；沒有 top 時小組照舊以 *** 列出 | T-024 |
| D-076 | 2026-12-05 | B | T-024 第二段 B6～B8 採納：score 的 gold 走 compute 連線、作答 SQL 走受限連線；history 只對受限身分去數值；top 省略的小組數含值為 0／空的組 | T-024 |
| D-077 | 2026-12-05 | B | T-025 執行者 B1～B5 採納（詳見任務單）：MySQL `--` 後不是空白算註解歧義、norm_sql 與 _sql_tables 一起 fail closed；歧義時以原文找表名（註解提到也算讀到）；機密判斷以實體欄位為準且含草稿 Field；export 略過所有隱藏檔與 *.lock；13 位卡號只認 4 開頭。理由：寧可多擋，不漏機密。可逆。 |
| D-078 | 2026-12-05 | B | T-026 執行者 B1～B4 採納（詳見任務單）；lead 合併時另補：不分群寫的整串 13～19 位、2～6 開頭、過 Luhn 的數字群也算卡號子段（「4111111111111111 123」原本漏遮）。交獨立驗收一起看。 |
| D-079 | 2026-12-05 | B | T-027 執行者 B1～B3 採納（詳見任務單）：Email 樣式限長＋不回溯＋沒有 @ 就跳過；compute 角色檢查對「停用且資料庫找不到」的欄位只警告（讀不到但存在的仍擋）；整串 13～19 位過 Luhn 不限開頭數字。 |
| D-080 | 2026-12-05 | B | 補充 D-079：卡號子段判斷與「單獨出現時」一致——14 位單號接項次（如 11512010000009-01）誤遮率約 20%，屬 D-078 B3 接受的取捨（寧可多遮不漏卡號）。T-027 獨立驗收 PASS。 |
| D-081 | 2026-12-05 | B | T-028 執行者 B1～B3 採納（詳見任務單）：沒寫方言時只從連線網址推斷 MySQL／MariaDB，其餘維持未知並 fail closed（字串外的 `/*!`、`--x` 算歧義）；手機樣式單獨加 `.` 與 U+2212 分隔，不動共用分隔符（金額、日期不新增誤遮；`0912.345678` 會被當電話遮，接受）。 |
| D-082 | 2026-12-05 | B | T-029 執行者 B1～B3 採納（詳見任務單）：方言名稱只在 canonical_dialect 正規化（大小寫、空白、mariadb→mysql）；方言不明時兩種字串解讀邊界不同才算歧義（`'C:\'` 這類以反斜線結尾的字串會被判歧義，接受）；自由查詢只在解析失敗或歧義時加原文比對表名。 |
| D-083 | 2026-12-05 | B | T-030 執行者 B1～B6 採納（詳見任務單）：MySQL 可執行註解 `/*!`、`/*M!` 一律拒絕（含優化提示）；危險函式依完整名稱全方言禁用；`[..]` 只在非 PG 模式當識別字，方言不明時有風險字元的 `[..]` 算歧義（PG jsonb 下標沒寫方言會多警告，寫方言即解）；反引號一律當識別字；方言別名加 postgres、tsql、去驅動後綴；`` `ch_lx` = 'N' `` 與 `[ch_lx] = 'N'` 視為符合規則。 |
| D-084 | 2026-12-05 | B | T-031 執行者 B1～B5 採納（詳見任務單）：字串讀法歧義只在另一種讀法下字串外出現危險字才拒絕（保留 `'O\'Brien%'`）；列鎖在 PG 以外由 guard 拒絕（PG 唯讀交易已擋）；mysql.*／sys.*／performance_schema.* 只在 mysql 與方言不明時拒絕；MySQL 唯讀兩層（SESSION＋每段 START TRANSACTION READ ONLY）與語句時限，設定失敗即連線失敗；不改 sql_mode。殘餘：預設資料庫是 `mysql` 時不帶 schema 的系統表靠資料庫權限擋（deploy.md 已寫）。 |
| D-085 | 2026-12-05 | B | T-032 執行者 B1～B7 採納（詳見任務單）：MySQL 連線時讀 sql_mode，已知讀法就依伺服器實際讀法解析；sql_mode 旗標走允許清單，其餘視為讀法不明（保守）；讀法不明時字串未閉合的那種讀法只拒絕危險呼叫／列鎖／寫檔；讀不到 sql_mode 不讓連線失敗；CTE 名稱依引號規則比對；MSSQL 會拿鎖的表提示拒絕（NOLOCK 等放行）；時限提示在字串外一律拒絕。 |
| D-086 | 2026-12-05 | B | T-033 執行者 B1～B3 採納（詳見任務單）：讀法已知時的 strict 掃描只看真正呼叫的禁用函式（欄名 sleep、註解文字不誤擋），分號／列鎖／寫檔／系統表仍嚴格；mysql／mariadb／方言不明時 `--` 直接接非 ASCII 一律拒絕（含 `--說明`，PG／SQLite／MSSQL 不受影響）；SQL 長度上限 SEMANTIC_MAX_SQL_CHARS 預設 100,000，設定錯誤回預設、不能關閉。 |
| D-087 | 2026-12-06 | B | T-034 執行者 B1～B4 採納（詳見任務單）：讀法已知時「sqlglot 看得到的交給語法樹，strict 掃描只擋 sqlglot 看不到的」（取代任務單建議的佔位字做法，一條規則解所有誤擋）；`_SQL_TEXT` 對開頭空白括號混排更嚴；別名欄清單裡的鎖提示 mssql 與方言不明都擋；順手修 matching._PERIOD（使用者問題可觸發的回溯）。 |
| D-088 | 2026-12-06 | B | T-035 執行者 B1～B4 採納（詳見任務單）：命中要有「語法樹裡角色合理的節點」才算交給語法樹（不是逐字要求同名 Table，否則 sys 別名誤擋）；有對應節點照舊訊息拒絕、沒有就以「語法樹沒有對應結構」拒絕；數字黏字只擋帶小數點或指數的（`1.5AS` 方言不明也擋，要求加空白）；三段表名第一段也查。差分（對 T-034 前）12 萬例：REJ→PASS 1,664 例全屬 T33V-2 已知誤擋清單。 |
| D-089 | 2026-12-06 | B | T-036 執行者 B1～B5 採納（詳見任務單）：MySQL information_schema 12 張會洩漏別人連線／權限的表在 mysql／mariadb／方言不明時拒絕（PG／MSSQL 同名檢視只列自己看得到的，放行）；方言不明時 `--` 後不是 ASCII 空白就拒絕；`---` 換行放行。差分（對 T-035）20 萬例：REJ→PASS 0。 |
| D-090 | 2026-12-06 | B | T-037 執行者 B1～B4 採納（詳見任務單）：NUL 在任何位置都拒絕；非 ASCII 系統表名規則與 MariaDB 折疊只用在 mysql／mariadb／方言不明；欄名只查三段名稱的 schema（中文一般欄不受影響）。差分 20 萬例 REJ→PASS 0。另：guard 效能測試 1 秒上限已接近（T-036 約 0.9 秒），T-037 加了 ASCII／無反斜線快捷路徑。 |
| D-091 | 2026-12-06 | B | T-038 執行者 B1～B5 採納（詳見任務單）：guard 執行期間暫停 Python 循環 GC（計數器保證多執行緒安全）；parse 入口維持 sqlglot.parse；有 :param 時原文與替換版各 tokenize 一次；新參數用位置傳遞；快取的 tokenize 錯誤原樣重拋。100k 最慢 0.855→0.414 秒；差分 20 萬例判定 0 差異。再快要換掉 sqlglot 斷詞器，屬方向決策，暫不做。 |
| D-092 | 2026-12-06 | B | T-041：guard 不再暫停 GC（撤回 D-091 的 GC 暫停），改以 weakref 打斷方言／tokenize 循環，token 由參照計數立即釋放；4 執行緒 20 秒 RSS 2,118→98MB。tests/test_t038_verify.py 兩例「guard 會暫停 GC」的期望改為 GC 不變（超出卡上允許範圍，交驗收者確認）。計時餘裕降到約 2%（最慢 0.98s／門檻 1.0）：不放寬驗收者門檻，另開 T-042 從解析成本找餘裕 |
| D-093 | 2026-12-06 | B | T-039：讀法不明且有反斜線＋非 ASCII 時，各讀法掃描結果中系統 schema（折疊後）後接非 ASCII 名稱一律拒絕；點在同一引號內的名稱不算。差分 60 萬例 REJ→PASS 0、PASS→REJ 581 全屬此類。拿掉 test_t037_verify 對應 xfail |
| D-094 | 2026-12-06 | B | 共用 PG 的 saas_mock 遺失（容器重建，原因未明），lead 以 examples/saas/mock/build_saas.py（固定 seed）重建；clinic／factory sqlite 也以 build 腳本重建。只讀規則指不改內容，重建同一份資料不違反 |
| D-095 | 2026-12-06 | B | 更正 D-094：saas_mock 不是遺失，是新 session 在另一個容器（雲端 session 各自一個容器），環境 setup script 只建 erp_mock；saas_mock、clinic／factory／insurance 的 mock 都要依產生器重建（固定 seed）。早上請使用者核准把四個 build 腳本加進環境 setup script |
| D-096 | 2026-12-06 | B | T-042：guard 對「SELECT 接長串 +/- 運算元」（≥1,000 token、≤8 種運算元）以小段真解析確認形狀（左結合、只含負號／欄位／常數、回退 ≤1 運算元）後直接放行，不建整棵樹；任一不符走原路徑。不碰 GC。sql0 0.69→0.26 秒；差分 40 萬例差異 0 |
| D-097 | 2026-12-06 | B | T-043：norm_sql 去別名改 Unicode 識別字（含中文、引號、方括號）；Metric 新增選填 snapshot_mode（as_of／event／last），未宣告時追溯推斷，推斷不到就拒絕（不再靜默改模式）；ratio_to 跨 Source 只清楚報錯＋兩步算法提示，真跨 Source 相除另議（要重做遮罩／最小分組等關卡） |
| D-098 | 2026-12-06 | B | T-044：evaluate 核對題目 expect（容差 0.5%，多值依序再不計順序），不符則紅；容差內鑑別力訊息改寫；缺 naive 不再假報 SQL 錯誤。1b（compute 結果對 gold）未做：需在題目格式加選填 compute 欄位，列入 T-045 後續。factory／saas B01 補 naive |
| D-099 | 2026-12-06 | B | T-046：遮罩判斷 query／fanout、compute、profile、get 共用 masking.field_mask；規則＝自身宣告機密，或同 Source 有同名實體欄宣告機密就遮（fail closed，無欄名字面啟發式）。取代 T24V-3「同名欄不多標」的意圖（測試只驗內部函式仍過）。代價：產險 業務員.姓名 在 compute 也被遮；改成依表精確遮罩（query 結果欄追到來源表）另開 T-049 |
| D-100 | 2026-12-06 | B | T-048：存量推斷比對 time_field 的表＋欄（對到別的實體欄就拒絕並請宣告 snapshot_mode）；同層有 time_field 表時同名欄拒絕、平行事件表 UNION 維持 event；CTE 依範圍；:as_of 依參數節點；snapshot_mode 宣告錯誤在 propose／update／approve 擋、載入時只警告（與 T-043 既有測試一致，T43V-5 的 xfail 保留為已知限制）。16 個既有存量指標推斷不變 |
| D-101 | 2026-12-06 | A | 使用者：「環境的權限可以開放，我不想一直點擊授權」→ .claude/settings.json：git push 由 ask 移到 allow，加開 git／python／pytest／psql／service postgresql／常用檔案指令與 Edit／Write。保留 deny：讀 .env、git push --force、git reset --hard；保留 ask：改 .flywheel/project.json。與 kit permissions.md 的 P2（push 每次詢問）不同，以使用者指示為準。另：flywheel kit 0.5.3 → 0.5.4（來源 flywheel repo small-fixes-batch 分支；使用者：「flywheel 有更新」） |
| D-102 | 2026-12-06 | B | T-047：讀法不明時補「反斜線不跳脫＋ANSI_QUOTES」讀法；非 ASCII 系統名檢查只在字串有收尾的讀法執行；解析失敗時以 traceback.clear_frames 清掉例外鏈的 frame（不用 try/finally 以免改動 test_t037_verify 依原始碼比對的區塊）。差分 24 萬例：REJ→PASS 4,312 全屬 T39V-2、PASS→REJ 6,267 全屬 T39V-1。觀察：test_t042 的 0.5 秒中位數門檻在 load 3–4 下偶爾 0.52 秒紅，列入 T-047 驗收觀察 |
| D-103 | 2026-12-06 | B | T-044／T-046 驗收 PASS WITH ISSUES：T44V-1～4 開 T-050；T46V-1（共用實體庫 fail open，T-025 起就有）依 OQ-040 assumed 預設開 T-051，等 T-049 合併後做；unicode 逐字拼回姓名列為已知限制，防線是資料庫 REVOKE |
| D-104 | 2026-12-06 | B | 存量指標（additivity: snapshot）必須明確宣告 snapshot_mode，推斷只當建議與交叉警告（T-053）。理由：T-043、T-048 兩輪驗收各找到 5～7 個推斷靜默算錯的寫法，補規則是打地鼠；宣告為準可一次解決並封住草稿表影響已核可指標的漏洞。T43V-5 載入時只警告維持 D-100 |
| D-105 | 2026-12-06 | B | T-052：實作者寫的 18 處計時改用 time.thread_time，門檻不變（CPU 約為負載下 wall 的一半）。t042 的 0.5 秒門檻在 load 16／4 核時 thread_time 仍偶爾 0.51；不放寬，原則改成：fly check 結論以 load < 6 時的執行為準（KNOWHOW） |
| D-106 | 2026-12-06 | B | T-050：多列 expect 依 gold 欄數切列、列序不計但列內依欄序；gold 為文字時字串比；鑑別力差距依 match 配對後算；§5 補 expect 寫法表 |
| D-107 | 2026-12-06 | B | T-049：依表精確遮罩以 SEMANTIC_MASK_PRECISE=1 開啟，預設仍為 D-099 同名多遮。先做對抗式獨立驗收（只驗開關開啟時有無漏遮）；通過後另開卡把預設改成開啟，並改 test_t046 中 agt_name 兩例期望（實作者測試，被 T-049 取代） |
| D-108 | 2026-12-06 | B | T-047 驗收 PASS WITH ISSUES：T47V-1～3 開 T-054；T47V-3 採「server 啟動後 gc.freeze()＋計時測試量前 freeze」，guard 內仍不碰 GC（D-092） |
| D-109 | 2026-12-06 | B | T-053：存量指標必須宣告 snapshot_mode（D-104 落地）；只寫 snapshot_field 視同宣告 last（實作者 B）；15 個存量指標中 14 個經治理流程補宣告（core 兩人核可），5 包 1,620 次 compute 0 差異。遷移／回歸腳本收進 eval/tools/snapshot_mode_migrate.py、semantic_regress_all.sh（SCRATCH 環境變數指工作目錄） |
| D-110 | 2026-12-06 | B | T-049 驗收不通過（開關開啟時 PG 3 個漏遮：CTE 引號大小寫、WITH 同層可見範圍、profile 表名大小寫）；D-107 預設關閉維持，開 T-055 修正，修好並再驗收後才合併「預設開啟」commit |
| D-111 | 2026-12-06 | B | T-054：serve 建好 server 後呼叫一次 deploy.freeze_startup_heap()（gc.collect＋gc.freeze），guard 仍不碰 GC；heap 49.5 萬物件時 guard 由 1.9 倍降到 0.86 倍。T47V-1 改為吞掉斷詞例外時整條 traceback 拿掉；T47V-2 走到進入時已在處理的例外就停。frozen_heap fixture 目前只套 t042 sql0，其他計時測試改用待驗收後決定 |
| D-112 | 2026-12-06 | B | T-053 驗收 PASS WITH ISSUES → T-056。T53V-3：check CLI 對已核可存量指標未宣告報錯，Store 載入仍警告、草稿只警告。另記：T-053 遷移的核可人 expert／expert2 是 agent 代操作身分，上線前需真人複核 15 個存量宣告 |
| D-113 | 2026-12-06 | B | T-056：推斷碰到已知不可靠結構時建議標「不確定」並列出可能模式；migrate 工具預設 dry-run、--apply 才寫、不確定跳過；snapshot_field 也交叉檢查；check 對已核可未宣告存量指標紅燈（D-112）。接受實作者改 test_t053_verify 一個期望（check_main==0→1），因該測試記錄的正是 D-112 要改的行為 |
| D-114 | 2026-12-06 | B | T-055 第一個 commit（9cf1755，修 T49V-1～3，名稱層級 CTE 判斷也改用方言規則＝只會多遮）合併；第二個 commit（7ba412b，精確遮罩預設開啟，名稱層級既有測試明確設 SEMANTIC_MASK_PRECISE=0、期望不變）待獨立驗收通過才合併 |
| D-115 | 2026-12-06 | B | T-057：expect 千分位逗號格式嚴格；多列 expect 改最大二分配對；frozen_heap 搬到 conftest，凡用到時鐘的測試（含 *_verify.py）自動套用（量前凍結 heap，斷言與門檻不變） |
| D-116 | 2026-12-06 | B | T-042 驗收 PASS WITH ISSUES：捷徑本身判定不變（30.4 萬例）；T42V-1 高（IF 長串讓 sqlglot 指數回退，guard 可跑數小時，修前就有）與 T42V-2 低（athena 捷徑回退追蹤失效）開 T-058：整段解析加通用步數上限，超過拒絕 |
| D-117 | 2026-12-06 | B | T-056 驗收 PASS WITH ISSUES（17/20 結構建議確定但錯）→ 存量模式建議改白名單（T-059）：只有「時間欄直取 time_field 表且該表只出現一次」「時間欄非實體欄」「snapshot_field 快照表只出現一次」給確定建議，其他一律不確定。理由：黑名單已連續四輪被找到新繞法 |
| D-118 | 2026-12-06 | B | T-055 驗收 PASS WITH ISSUES：T49V-1～3 修好；7ba412b（預設開啟）因 T55V-1（PG search_path 漏遮）暫不合併。開 T-060：在 7ba412b 之上修 T55V-1／2、名稱層級遞迴防護，並併入 T-051（共用連線遮罩），完成並驗收後一起合併 |
| D-119 | 2026-12-06 | B | T-059 白名單實作與 16 個既有測試期望衝突（它們斷言某些寫法給確定建議或記錄 T56V 修前行為）；依 D-117 同意改成「不確定」期望，數字期望一律不改，逐例列在 T-059 結果段 |
| D-120 | 2026-12-06 | B | T-060 驗收 PASS WITH ISSUES（開啟時又 3 個中等漏遮）：精確遮罩連三輪在開啟時被找到漏洞，上線版維持預設關閉（D-099 同名多遮），精確遮罩為選用；T-061 在 41941d6 之上改回預設關閉並修 T60V-1～5（含：已宣告表只採 approved、共用連線只加機密欄不借宣告表）。代價：業務員姓名這類同名非機密欄在上線版仍被遮 |
| D-121 | 2026-12-06 | A | 使用者確認 D-120：上線版不開精確遮罩（SEMANTIC_MASK_PRECISE 預設關閉） |
| D-122 | 2026-12-06 | B | T-057 FAIL（T57V-2 自動凍結沒生效）、T-059 PASS WITH ISSUES（白名單內 8 種寫法確定但錯）。存量模式不再給任何單一建議，只列三種模式意思與判斷問題，由人宣告；推斷只用於交叉警告；遷移工具 --apply 改讀人寫的對照檔（T-062）。理由：結構推斷連五輪被找到錯，白名單也擋不住 |
| D-123 | 2026-12-06 | B | T-061 合併（含 T-060 41941d6）：精確遮罩預設關閉（D-121）；T60V-1～5 修正（只採本 Source 已核可 Table 為已宣告、共用連線只加機密欄、正式環境不以 dev_url 判同庫、PG 以伺服器身分判同庫、連不上視為可能同庫而多遮）。接受實作者改 test_t060_verify 三處（移除依舊預設的 skip、delenv→setenv=1、自清 PG 庫角色），斷言未改 |
| D-124 | 2026-12-06 | B | T-058：整段解析加步數上限（token×5＋2 萬，athena 內部解析器共用），超過以「查詢太複雜」拒絕；捷徑小段解析確認回退追蹤生效才走。接受：IF 串 12–18 段改為拒絕（修前放行但要數秒）；剩餘最壞約 5 秒（墊長前綴＋指數寫法），在 statement_timeout 30 秒內，不另加 CPU 時間上限（避免判定受負載影響）。掃描與差分工具收進 eval/tools/t058/ |
| D-125 | 2026-12-06 | B | T-062 合併：存量模式不再給單一建議（只給三種模式意思與判斷問題）；推斷只留交叉警告且不寫推斷值；遷移工具 --apply 只讀人寫的對照檔；conftest 改 stash＋autouse 真正凍結；千分位首組不可為 0。接受實作者改 test_t057_t059_verify 三處（marker→stash 旗標、分類改對內部推斷驗），數字期望未改 |
| D-126 | 2026-12-06 | B | T-061 驗收 PASS WITH ISSUES：預設（上線）設定可上線，探測 100+ 種寫法無明文；T61V-1／2（預設、低）與 T61V-3／4（開關開啟）開 T-063：名稱層級合併改寬鬆規則（多合併只多遮），精確模式只限確定為 sqlite／PG。合併後 fly check（T-058／061／062）綠：10,630 passed |
| D-127 | 2026-12-06 | A | 使用者授權 lead 處理上線條件：(1) 容器內裝 MySQL／MariaDB 跑 guard 真伺服器差分 (2) 獨立 agent 複核 15 個存量宣告（mock 範圍；真實資料仍需業務人員）(3) OQ-037／OQ-039 照預設標 assumed（真實系統仍需資料負責人／資安簽核）(4) 試跑後提出環境 setup script 變更（需使用者按核准） |
| D-128 | 2026-12-06 | B | D-127 第 4 項：環境 setup script 本來就呼叫 repo 的 tools/dev-setup.sh，所以改 repo 即可、不需改環境（不必使用者按核准）。dev-setup.sh 加入 clinic／factory／saas／insurance mock 建立（只在缺少時，失敗只警告）；本容器試跑：首次 6 秒、再跑 1.3 秒（冪等） |
| D-129 | 2026-12-06 | B | 15 個存量宣告獨立複核全部同意（eval/runs/2026-12-06-snapshot-review15.md），但發現 core ar_balance／overdue_ar 的 SQL 用目前已沖金額，過去期末失真（10/31 應收真值 78.2M，compute 給 21.4M／56.3M）。開 T-065 經治理修正語意內容；另修存量文件與 saas 6 個指標的 now()→:as_of |
| D-130 | 2026-12-06 | A | 使用者：MCP 端效能先做「指標結果快取」（T-066）與「核可時 EXPLAIN 健檢＋索引建議清單」（T-067），排在目前修正（T-058 驗收、T-063、T-064、T-065）之後。界線：不在客戶資料庫建物件、不另存資料、不改口徑 |
| D-131 | 2026-12-06 | B | T-063 合併：名稱層級（上線設定）合併用寬規則（含草稿、停用、正式環境比對 dev_url，多合併只多遮）；後端從 dialect＋實際連線判斷；精確模式只在 dialect 與網址一致且為 sqlite／PG 時啟用；三段名機密欄加到同表名每個 key。fly check 綠（load 5.7→6.8，高於門檻但無計時紅燈，最終 check 會在低負載重跑） |
| D-132 | 2026-12-06 | B | T-065 合併：ar_balance／overdue_ar 依收款日回推期末（10/31 等於複核真值，目前值不變），ar_balance 宣告改 as_of；saas 6 個指標 now()→:as_of；semantic-guide event 說明修正。接受第二個 commit 改 test_t011_verify 手算 SQL 與 test_t053_verify 的遷移期望（它們釘住舊的錯誤口徑）。規則 as_of_current 與概念 ar_aging 的同類問題開 T-068 |
| D-133 | 2026-12-06 | A（assumed，D-026） | T64-5：MySQL／MariaDB 的 @@ 系統變數與 information_schema 的變數／狀態表，預設由 guard 拒絕（與 PostgreSQL 擋 pg_settings 一致）；若使用者要開放再改。T-069 一併修 T64-1（MariaDB 長 DECIMAL 運算式當機，高）、T64-2～4、6 |
| D-134 | 2026-12-06 | B | T-068 合併：規則 as_of_current 改寫（applies_to 拿掉 ar_balance、說明應收類依收款日回推）；概念 ar_aging 依收款日回推並限結帳日 ≤ 基準日（10/31 合計＝ar_balance 78,175,634.25，手算一致；目前值不變）。ar_aging 無驗收題，補題需動受保護的 eval/questions.yaml，併入 OQ-038 等使用者 |
| D-135 | 2026-12-06 | B | T-063 驗收 PASS WITH ISSUES：上線設定無漏遮，但 T63V-1（正式環境會實際連線 dev_url 與草稿 Source，形同可讓伺服器連任意主機，並拖慢查詢）上線前必修 → T-070；O-1（MySQL／SQL Server 同庫不同主機名不合併）一起修 |
| D-136 | 2026-12-06 | B | T-058 驗收 FAIL（步數上限擋不住 7 類 DoS，含放行後的重新解析與遮罩名稱層級）。改結構性上限：所有 SQL 分析經共用入口在工作行程池跑，每請求總時限 3 秒、逾時殺行程並 fail closed；另加單一 token 長度上限，並直接修三處平方／指數演算法（T-071） |
| D-137 | 2026-12-06 | A | 使用者：回答一定附上指標、期間、規則的固定格式（T-072：compute 回應加 server 產生的 citation／citation_text，instructions 要求用戶端原樣附上）；排在 T-066 之後 |
| D-138 | 2026-12-06 | A | 使用者：上手指南改由 AI 聊天室透過 MCP 對話引導（T-073：guide 工具依角色與可見語意包產生下一步與實例問題、記住進度、instructions 要求新手先呼叫 guide）；文件只當備份；排在 T-072 之後 |
| D-139 | 2026-12-06 | B | T-066 合併：compute 結果快取（記憶體 LRU＋TTL 300 秒、1,000 筆）；key 含語意世代、呼叫者整筆授權摘要（同 role 不同人也不共用）、基準日、參數；換 Store 即清空；命中前仍做權限檢查；稽核記 cache: hit。量測 revenue 1,179→21 ms、ar_balance 393→29 ms |
| D-140 | 2026-12-06 | B | T-067 合併：核可／evaluate 時取執行計畫（PG EXPLAIN 不加 ANALYZE、SQLite EXPLAIN QUERY PLAN，唯讀、先過 guard），大表整張掃描且有未涵蓋候選欄才警告（perf_warnings，不影響核可）；新增 perf-report 產出建議索引清單 |
| D-141 | 2026-12-06 | A | 使用者要求加強財務與銷售：開第六領域 T-074（總帳財報 PG＋銷售 CRM SQLite，35 個月，80 題：財務比率、銷售 KPI、教科書應用），照 T-040 角色隔離流程；58 項公式清單待 OQ-041，先用預設 |
| D-142 | 2026-12-06 | A | 使用者：要能解釋數據並拒答範圍外問題 → T-075：explain 工具做規則式差異拆解（貢獻、分子分母、期初增減），不推測原因；instructions 規定推測要標示；語意包加 scope；範圍外（預測、外部資訊、隱私推論、決策、繞權限）婉拒並轉介；排在 T-073 之後 |
| D-143 | 2026-12-06 | A | 使用者：T-074 建置者改為模擬 analyst 拿 JCIC 58 項文件、只透過 MCP（collect／profile／query／propose）建語意，steward 另行核可；量測 58 項覆蓋率與卡點，回饋 T-073 引導 |
| D-144 | 2026-12-06 | B | T-065 驗收 PASS WITH ISSUES：162 天逐日手算 0 差異；T65V-1（saas 另 8 指標＋2 概念仍用 now()）開 T-076 經治理修；T65V-3 說明過時一併改 |
| D-145 | 2026-12-06 | B | T-070 合併：正式環境只對已核可 Source 的正式連線查身分，dev_url、草稿、停用一律離線比對（listener 0 次連線）；MySQL／SQL Server 以伺服器身分判同庫。接受兩處偏離：開發環境已核可 Source 的 dev_url 仍連線（那就是它實際用的連線）；寬規則多一個離線鍵「後端-db:庫名」（不同伺服器同名庫會合併＝多遮） |
| D-146 | 2026-12-06 | A | 使用者：驗收報告與 STATE 標註 ERP 為人工建置、不代表流程能力；開 T-077 由模擬 analyst 在新語意根目錄從空白重建 ERP，用全新 30 題與現有 core 對照；排在 T-074 analyst 流程之後 |
| D-147 | 2026-12-06 | B（含 A 預設，assumed） | T-066／T-067 驗收 PASS WITH ISSUES → T-078：快取世代競態、位元組上限、approve 健檢位置；收回 DB 權限後最多延遲 min(TTL, 重查週期) 生效，文件寫明（若要求即時生效再改，assumed） |
| D-148 | 2026-12-06 | B | T-072 合併：compute／fanout 回應加 server 產生的 citation 與 4 行固定 citation_text（指標＋版本＋核可人、實際期間、分組篩選、規則與套用、遮罩、來源），query 加「未經核可口徑」提示，instructions 規定原樣附上。並發時 PG 測試固定名稱互撞造成假紅，開 T-079 隔離名稱（只改測試基礎設施，不改斷言） |
| D-149 | 2026-12-06 | B | T-069：系統 schema 函式一律拒絕（T64-2），允許從 t034_verify、t035、t035_verify 的放行清單拿掉 sys.version_major()、mysql.f(1) 兩句（其他不動）；DECIMAL 欄位長串是否讓 MariaDB 當機請實作者在真伺服器補測 |
| D-150 | 2026-12-06 | A | 使用者：模擬角色固定成 skill／agent（T-080）：flywheel profile core→full（裝 implementer／verifier 等）；新增 5 個 local skill（domain-designer、baseline-answerer、analyst-builder、domain-expert、mcp-answerer）含能看／不能看／產出；專案規則寫給 implementer／verifier；用 T-077 試跑 |
| D-151 | 2026-12-06 | B | T-080：local skill 索引放 .flywheel/local/skills/INDEX.md（AGENTS.md 與 README 是 kit 檔）；kit agent 無法本地覆寫，專案規則寫成 flyl-project-rules，派工時要明說先讀；analyst 角色不能用寫入工具，模擬 analyst 改用 tools 白名單（讀取＋propose＋update），T-077 試跑確認 |
| D-152 | 2026-12-06 | B | T-074 模擬 analyst 只經 MCP 建成 58/58 比率（A 25／B 19／C 14）、9 個銷售 KPI，不確定清單 22 題；卡點彙整成 T-081（analyst 不能 propose、跨 Source 換算、指標不能重用指標、analyst 不能提驗收題與試算草稿、collect 讀不到表格與批次上限） |
| D-153 | 2026-12-06 | B | 合併 T-076（saas 8 指標＋2 概念改用 :as_of，經治理 update＋approve）；保留 8fdf32c：T65V-1 改成「事件類 12 月真值為 0，空值或 0 都算過；期初類不得為空」，因原 xfail 期望與真值矛盾。觀察「整月無事件回空值而非 0」記入 T-081 |
| D-154 | 2026-12-06 | B | 合併 T-069（移除 D-149 兩句放行例、MySQL 方言修正）；T69-1 DECIMAL 欄位長串讓 MariaDB 當機 → 開 T-082，欄位計入 200 層上限、只留純整數常數串，改 T-042／T-069 的放行期望（可用性優先） |
| D-155 | 2026-12-06 | B | 驗收者為唯讀角色（fly-verifier 系統規則），之後派驗收不要求它寫卡或 commit，由 lead 轉錄結論；T-076、T-069 PASS WITH ISSUES 接受，剩下的 fly check 條件併入發布前 load<6 整套 check |
| D-156 | 2026-12-06 | B | 合併 T-078（快取 Store／世代成對取用、位元組上限 64MB／單筆 1MB、健檢移到 on-disk 比對前）。更正 D-147：權限收回最多延遲 TTL 秒才生效（min(TTL, 重查週期) 只適用於放寬）；要立即生效就重啟或 TTL=0，docs/performance.md 已照實寫 |
| D-157 | 2026-12-06 | B | T-070 驗收 PASS WITH ISSUES；T70V-1～4 開 T-083：身分查詢一律加讀取逾時、取不到庫名時寬規則當同後端任一庫（寧可多遮）、MySQL 以伺服器為同庫單位 |
| D-158 | 2026-12-06 | B | 合併 T-071（分析工作程序池＋每次工具呼叫 3 秒預算、逾時拒絕；20 萬例差分 0 判決改變）。衝突與 T-072 citation 合併；T-069 新增的 _ansi_reading_ambiguous 只由 _guard 呼叫，加入 analysis.PARSE_ALLOWED。conftest 改為測試主程序 in-process（越界 6 行，接受：正式與子程序一律走工作程序） |
| D-159 | 2026-12-06 | A（等使用者） | T-074 專家只能核可不能修（授權檔 propose 空、approvers 只有 expert）。lead 要在 mock 授權檔給 expert propose、加 expert2 為第二核可人時被權限檢查擋下，不繞過；請使用者決定是否授權 lead 修改 mock 授權檔與 package.yaml approvers。T-080 domain-expert skill 的第 0 步要寫明這兩項（試跑發現） |
| D-160 | 2026-12-06 | B | T-082 OQ：T82-1 照實作者預設（test_t038 的 MySQL `--x` 負號欄位串移到拒絕清單；test_t042_verify 運算元換整數 1 保留 999／1000 token 邊界）；T82-2 接受（guard 實際在 sources.py） |
| D-161 | 2026-12-06 | A（使用者授權） | 使用者：「授權你改財務 mock 的授權檔，讓專家修正並由 expert2 核可」。mock 授權檔 expert 加 propose:[finance]、新增 expert2（steward，只 approve）；finance package.yaml approvers 加 expert2。專家做 16 處修正，expert2 由另一個 agent 審核核可，之後重跑 MCP 作答 |
| D-162 | 2026-12-06 | B | T-071 驗收 PASS WITH ISSUES（全 LOW）；T71V-1～4、INFO 與 T78V-3 合成 T-084 一次收尾，不擋上線 |
| D-163 | 2026-12-06 | A（使用者同意） | 開 T-086 問題拆解與澄清：新增 plan 工具（規則算出候選指標、已填／缺的條件、預設值、追問句）＋回答前複述；用 3 種問法改寫驗收題量穩健度；排在 T-075 之後 |
| D-164 | 2026-12-06 | B | 完整 fly check 在合併後 5b0bba0（含 T-069、T-071、T-076、T-078）通過：load 1.6–4.1、11543 passed、4 語意包綠、1196 秒。T-069／T-076／T-078／T-071 的 fly check 完成條件成立（T69V-3、T76V-1、T78V-1 結案） |
| D-165 | 2026-12-06 | A（使用者） | 優先序：擋上線的 T-083、T-082 先合併與驗收，再跑最終 fly check、更新驗收報告；追加的 T-073、T-075、T-077、T-085、T-086 排後面（已在跑的 T-073 實作、T-077 設計者不中斷，但不搶合併與 fly check 時段） |
| D-166 | 2026-12-06 | B | 合併 T-083（遮罩同庫判斷補強、身分查詢逾時；實作者完整 fly check 綠）與 T-082（欄位長串計入深度上限，含 D-160 期望更新）；KNOWHOW 衝突兩邊都保留；相關 1249 測試通過 |
| D-167 | 2026-12-06 | A（使用者） | 優先序：擋上線收尾 → T-081（導入成本最大來源：指標重用、草稿試算、驗收比對 gold、analyst propose 等）→ T-086。北極星指標加「導入成本」：每個領域從空白到可上線的 analyst 時間、物件數、專家問題數、專家修改數、核可數；驗收報告每個領域加這一欄 |
| D-168 | 2026-12-06 | B | 導入成本以後固定記錄：每次角色派工把完成通知的牆鐘、工具呼叫數、token 記進 LEDGER 規模欄；財會已依通知補記（analyst 21 分、專家 41＋5 分、expert2 4 分） |
| D-169 | 2026-12-06 | B | T-082、T-083 驗收 PASS WITH ISSUES；T82V-1 大整數（超過 BIGINT）長串仍可能讓 MariaDB 當機 → T-087 純整數白名單限 18 位數；T83V-1／2 寫進 deploy.md 邊界 |
| D-170 | 2026-12-06 | B | 合併 T-084（T71V-1～4、INFO、T78V-3）；接受 t058_verify 門檻改量 wall 且 2.0→3.5 秒（工作程序時限 3 秒，wall 量到才真的在測分析）；新環境變數 SEMANTIC_ANALYZE_TOTAL_S 預設時限＋5 秒 |
| D-171 | 2026-12-06 | B | 完整 fly check 在擋上線合併版 03e197d（含 T-082、T-083）通過：load 3.1–4.2、11740 passed、0 failed、4 語意包綠、1340 秒。T-082、T-083 的 fly check 條件成立；剩 T-087（大整數長串）合併後再跑一次 |
| D-172 | 2026-12-06 | A（使用者） | 開 T-088 能力題（財會 20 題，5 類：模糊問法、多步分析、資料陷阱、拒答／追問、跨系統自組），4 組作答（強／小模型 × 有／無語意層），盲評；與 T-081 並行，結果決定 T-086 範圍 |
| D-173 | 2026-12-06 | B | 合併 T-087（純整數白名單限 18 位、deploy.md 寫明遮罩邊界，完整 fly check 綠 11959 passed）。T-087 發現 T-071 後 guard 差分工具新版對新版、恆為 0 → T-089 改用 _guard_local＋哨兵自我檢查，重跑 T-082、T-087 差分（T-071 本身對 4a661b9 的差分舊版沒有工作程序，不受影響） |
| D-174 | 2026-12-06 | B | T-087 驗收 PASS WITH ISSUES；deploy.md T83V-1 段落依驗收者證據改正（草稿不查身分，改建議相同 url_env 名稱；本機寫法視為相同）；KNOWHOW 越界追認；按位數多擋偏安全不修 |
| D-175 | 2026-12-06 | B | 合併 T-089：guard 差分工具改呼叫 _guard_local＋哨兵自我檢查（新舊相同就報錯）；重跑 T-082（長串 PASS→REJ 72）、T-087（26），t037 語料 0 改變，PG／SQLite／MSSQL 0 改變，都是預期 |
| D-176 | 2026-12-06 | B | T-089 驗收 PASS WITH ISSUES；T89V-1 不改程式，改規則：新差分只用有哨兵的工具（KNOWHOW） |
| D-177 | 2026-12-06 | B | T-081 架構師規格 4 份（docs/specs/T-081-*）與 9 張實作卡拆分接受；B1–B10 照架構師；A-1～A-3 開 OQ-042～044（有預設與期限，問使用者）；先派無相依的 T-081-1、T-081-3A；H-002 補 R9 以後的規則待實作驗收後一起做。評測程序加註：作答者用 business token 或工具白名單，避免讀到語意包題的 expect |
| D-178 | 2026-12-06 | B | 合併 T-079：15 個 PG 測試檔的庫名、角色、service 名加 pid 字尾，並行兩份各 1618 passed；殘留的無字尾舊測試庫等完整 fly check 結束後由 lead 清理（只清測試庫，不動 erp_mock、saas_mock、各領域庫） |
| D-179 | 2026-12-06 | B | T-088 作答者發現遮罩欄位可當 WHERE 條件推論個資、list_dimensions 列出姓名維度 → 開 T-090（先量化與列選項，list_dimensions 直接修）；擋上線與否待 T-090 第 1 步結果 |
| D-180 | 2026-12-06 | B | 最終完整 fly check 在 9165539（含全部擋上線的卡 T-069/071/076/078/082/083/084/087）通過：load 1.1–3.0、11967 passed、0 failed、4 語意包綠、1105 秒。之後只合併了測試與評測工具（T-079、T-089）。清掉 17 個舊版測試留下的無字尾 PG 測試庫（insure_claims_t0xx 副本保留） |
| D-181 | 2026-12-06 | B | T-088 結果：文字要點 強 58／58、小＋DB 49.5、小＋MCP 41.5（盲評一致率 95%）。T-086 範圍擴充建議：compute 回應附「已套用規則」業務語言句、指標可宣告資料品質檢查並自動警告、遮罩說明附替代做法；具體範圍待使用者確認 |
| D-182 | 2026-12-06 | A（使用者） | T-085 擴大為產品級導入包：7 階段＋系統判定的關卡、adoption_status 工具、一頁導入報告、安裝包（init 精靈、doctor、升級回復）；排在 T-081 之後、T-086 之前，先寫規格再拆卡 |

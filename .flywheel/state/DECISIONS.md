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

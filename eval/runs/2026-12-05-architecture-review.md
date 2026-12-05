# 架構審查（Fable 顧問，2026-12-05，唯讀）

（原文摘要；處置見 DECISIONS D-037～D-039、T-012、T-013）

1. 資料安全只到語意層：遮罩應在資料庫（部門 role＋view／欄位 GRANT）；函式白名單；業務 token 預設不開 query → T-010c、T-012
2. Metric 靠隱性慣例：time_field 與輸出欄名不一致、ratio 以 numerator 欄慣例且核可比較 SUM(numerator) 錯量、overdue_ar／ar_aging 寫死 2026-12-01 → T-011（outputs、衍生比率、:as_of）、T-012（語意修正）
3. 規則是散文＋子字串檢查：改為具名可執行過濾器，可宣告可覆寫 → T-012 第二階段（延後到 compute 上線後）
4. 泛化靠補同義詞、未碰真實規模：量 context 召回、追蹤「只補別名」比例、真實結構前不宣稱達 H-004
5. 治理對通用產品太薄：每包核可人名單、作者不可自核、無驗收題覆蓋的 metric 不得核可、token 到期 → T-012
6. compute：只做單指標、衍生比率、n-1 維度、期間比較、排名；不做通用查詢規劃器；目標 holdout 可由 compute 表達 ≥ 75%
7. 評測：樣本小（31/35 的 95% CI 約 73–97%）；2×2 消融（結構＋資料／語意檔／MCP＋自由 SQL／MCP＋compute）、重跑 3–5 次、題目分「資料推不出的口徑」與「可推斷」兩層、封存題組、一致性、無聲答錯率、工具呼叫數、弱模型提升 → T-013
8. 砍或延後：Action、Shortcut、API 來源、無 target 全展開 fanout、mssql／oracle 宣稱、merge、文件收集器自動草稿、aggregate: ratio

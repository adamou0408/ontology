# T-046 query 與 compute 對同一欄位的遮罩不一致（產險第 3 組作答發現）

- 誰要的：lead（T-040 第 3 組 MCP 作答者回報，lead 已重現）；對應 H-004（治理／遮罩）
- 擁有者：新 session（舊 session 不改 src）
- 嚴重度：中（同一個值，一條路徑遮、另一條路徑不遮；任一邊錯都是缺陷：若是 PII 則 compute 外洩，若非 PII 則 query 誤遮）
- 允許路徑：src/semantic_mcp/**、tests/test_t046.py（新）、docs/semantic-guide.md、本卡結果段

## 重現（examples/insurance，SEMANTIC_TODAY=2026-12-01）
- `get agt_name` → field `業務員.姓名`，`sensitivity: internal`，沒有 pii／semantic_type。
- `query {"source":"policy","sql":"SELECT 業務員代號, 姓名 FROM 業務員 LIMIT 2"}` → `[['A001','***'],...]`，`masked: ['姓名']`（看起來是依欄名「姓名」的啟發式判 PII）。
- `compute {"metric":"written_premium","period":"2026","group_by":["agt_name"],"top":2}` → `[['周俊翰', 46561382.3, 1], ...]` 明文。

## 完成條件
- [ ] 決定單一來源：欄位遮罩判斷 query 與 compute 共用同一函式（宣告優先；欄名啟發式若保留，兩條路徑都套用）
- [ ] 若 query 會因欄名啟發式遮罩，compute 以同欄當維度也要遮（或兩邊都不遮且 query 在 warnings 說明依據）；寫明在 docs
- [ ] 測試：同一欄位經 query、compute group_by、get 樣本值三條路徑結果一致（至少 SQLite 中文欄名、PG 英文欄名各一）
- [ ] 既有 4 個語意包與產險包不破；fly check 綠

## 結果（實作者，2026-12-06）

**根因**：不是欄名啟發式。query 的遮罩是 SQL 名稱層級：`server.sensitive_columns` 以「同 Source 的實體欄名」收集機密欄，
`被保險人.姓名`（ins_name，pii）讓 `SELECT 姓名 FROM 業務員` 也遮；compute 的 `_sensitive` 卻精確到（實體表, 欄），
`業務員.姓名`（agt_name，internal）不算 → 明文。全 5 包掃過，只有 insurance.agt_name 受影響（另外 4 包 0 個）。

**修法（B 級，fail closed）**：單一來源 `masking.field_mask(store, field)`／`masking.sensitive_names(store, source)`：
宣告 confidential／pii → 遮；否則同 Source 有同實體欄名（不分大小寫）的欄位宣告機密 → 也遮（basis=same_column_name）。
沒有依欄名字面猜的啟發式。
- query／fanout：`sensitive_columns` 改呼叫 `sensitive_names`；回應加 `mask_basis`（{欄名: 宣告的欄位}）與說明
- compute：`_sensitive_physical`、`_sensitive` 改用同一函式（維度遮罩、篩選拒絕、受限分組都跟著一致）；只因同名遮時 `applied` 寫依據
- profile 樣本值：本來就走 `sensitive_columns`，自動一致（governance.py 未改）
- get（及 describe_source 欄位資訊）：加 `masked: true`＋`mask_note`
- docs/semantic-guide.md：`sensitivity` 段寫明規則、例子、依據欄位與「改 view 欄名」的解法；compute 段補一句

**驗證**：tests/test_t046.py 6 項（SQLite 中文欄名、PG 英文欄名〔自建 t046_mask 庫〕各一：get／query／compute group_by／profile 四路一致；
拿掉宣告則四路都不遮；field_mask 單一來源；同名遮罩欄不能當篩選）。產險包重現：query `[['A001','***'],…]`、
compute `[['***', 46561382.3, 1], …]`、get `masked: true`；產險包 check 綠（policy.db 在 scratchpad、PG insure_claims_t046）。
`fly check` 綠：8482 passed、6 skipped、25 xfailed；4 包 check 綠。

**與既有測試的張力（未改測試，請 lead 決定）**：`tests/test_t025_verify.py::test_same_column_name_other_table_not_overflagged`
（T24V-3）的文件字串是「別張表剛好也叫 cost 的欄，不因 hdr.cost 機密而被判機密」。它斷言的是 compute 私有輔助
`_field_phys`／`_sensitive_cols`（精確到表＋欄的宣告集合），我保留這兩個函式原語意（改為 `_sensitive` 的快速路徑），測試照過；
但 compute 的實際行為依 T-046 已改成同名欄也遮，與該測試文件字串的意圖相反。預設假設：T-046「一致、寧可多遮」取代 T24V-3 的
「不過度標記」；若 lead 不同意，替代方案是讓 query 的遮罩能追到表（較大改動）。

# T-040 第五領域端到端驗收：安和產險（核心保單 SQLite ＋ 理賠 PostgreSQL）

日期 2026-12-06；SEMANTIC_TODAY=2026-12-01；程式用快照 eval_code8（本輪沒有改 src/）。
目的：用一個和前四個領域（工廠 ERP、SaaS 訂閱、連鎖診所、門市）完全不同種類的 mock，從空白走完「設計 → 建置 → 專家審 → 只用 MCP 作答 → 評分」，確認產品不綁應用類型。

## 1. 結果

| 項目 | 條件 | 結果 | 判定 |
| --- | --- | --- | --- |
| 基準（無語意層，強模型直查兩庫） | 記錄 | b1 19/20、b2 8/10 | — |
| 只用 MCP 作答 b1 | ≥ 80% | **20/20** | 通過 |
| 只用 MCP 作答 b2（未見題） | ≥ 80% | **9/10** | 通過 |
| 專家修改次數 | ≤ 20 | 10（update 7、propose 3）；核可 205 筆 | 通過 |
| evaluate | 全綠 | builder.yaml 16/16、expert.yaml 13/13 | 通過（但見 §4 T-044） |
| src/ 為此領域修改 | 0 | 0（通用缺陷寫成 T-043、T-044、T-045 交新 session） | 通過 |

```mermaid
flowchart LR
  D[設計者：資料＋機密題] --> B[建置者：MCP 從空白建 203 物件] --> E[專家：truth＋MCP 改 10 次、核可 205] --> A[作答者：只用 MCP] --> S[lead 評分]
```

## 2. 通用性證據

- 兩種資料庫一次接（SQLite 中文表名欄名＋PG 英文縮寫欄名），跨系統題（I16–I18、I23、I26、I30）全部靠語意層描述的兩段算法答對 5/6。
- 建置、審核、作答全部經 MCP；只有 package.yaml、docs/ 複製、eval/builder.yaml 三樣是直接寫檔（工具沒有對應操作，已列 T-045）。
- 程式碼零修改；遇到的問題都是「所有領域都會遇到」的通用缺陷，不是產險專屬。

## 3. 答錯與不確定

| 題 | 狀況 | 原因 | 歸屬 |
| --- | --- | --- | --- |
| I26（b2） | 錯：答自留口徑 | 語意層把「淨已發生賠款」設成 `retained_incurred_losses` 的同義詞；題意是扣追償殘值、未扣再保 | 語意內容（專家漏審同義詞），非程式 |
| I14（b1） | 對，但作答者猶豫 | 同上的同義詞歧義；作答者靠題目上下文推翻語意層 | 同上 |

基準與 MCP 對照：基準 b1 唯一錯的 I04（退費沒乘承保比例），MCP 答對；基準 b2 錯 I24、I29，MCP 都答對；MCP 錯的 I26 基準答對。
解讀：這個領域的陷阱多半寫在欄位上，強模型直查已經很高分，所以本次主要證明「通用」，不宣稱「語意層大幅提升正確率」。

## 4. 發現的通用缺陷（交新 session）

| 卡 | 嚴重度 | 內容 |
| --- | --- | --- |
| T-043 | 中 | sql_any 去別名只認 ASCII（中文欄 `p.本公司承保比例`）；存量期末模式靠欄名推斷、會靜默走錯；ratio_to 不能跨 Source |
| T-044 | 中 | evaluate 不讀 `expect`（改成 '1' 仍全綠）、不察覺語意改版後 gold 過時（B04、B06）；容差內訊息寫「相同」誤導 |
| T-045 | 中／低 | compute 不能指定評估日（as_of）；理賠指標不能依保單端維度分組（跨 Source 維度）；概念（如平均每件淨賠款）不能 compute；建包資料夾與文件沒有 MCP 工具；compute 缺 source 時不自動判斷 |

語意內容問題（屬此語意包，記錄不修）：「淨已發生」同義詞歧義；`ri_treaties` 欄位說明仍寫「依簽單年度」與已核可規則（生效年度）矛盾；builder.yaml B04、B06 gold 過時（應 21,849,827、11,910）。

## 5. 檔案

- 資料與文件：examples/insurance/mock/build_insurance.py、docs/、schema_only/
- 語意包：examples/insurance/semantics/insurance/（205 物件，全核可）
- 驗收題：examples/insurance/eval/builder.yaml（B01–B16）、expert.yaml（E01–E13）
- 紀錄：examples/insurance/runs/builder-report.md、expert-log.md、baseline-b1/b2.json、mcp-b1/b2.json
- 機密題與評分（只在本容器）：/root/insurance_secret/、/root/score_any.py

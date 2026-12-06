# 導入成本表（D-167）：各領域從空白到可上線的紀錄

> 類型：驗收報告附表｜讀者：使用者、lead｜日期：2026-12-06｜依據：D-167（驗收報告每個領域加「導入成本」一欄）
> 規則：數字只取 repo 內已有的紀錄；查不到寫「未記錄」，不推估。**所有領域都沒有記錄 analyst 實際工時與專家實際回答時間**（見第 4 節）。

## 1. 主表

| 領域 | 建置方式 | 物件數 | 經治理比例 | analyst 建置花費 | 不確定清單／訪談題 | 專家修改（上限 20） | 核可數 | 專家驗收題（通過） | 最終 MCP 作答（基準＝無語意層直查） |
| --- | --- | ---: | --- | --- | --- | --- | --- | --- | --- |
| ERP core | 手寫＋lead 看錯題後直接補（非 analyst 流程）；analyst 重建 T-077 尚未建置 | 138 | 14/138＝10%（其餘約 124 個無 propose／update 紀錄） | 未記錄（不適用：非 analyst 建置） | 未記錄 | 未記錄（沒有專家流程；lead 另有 69 次檔案修改） | 核可事件 44 次（涉及 14 個物件） | 保護題 35 題（eval/questions.yaml；通過數未記錄於本次來源） | K 題 20/20；L 題 18–19/20；封存題 18/20（基準：L 約 7–8/20、封存 8/20） |
| 診所 clinic（SQLite×2） | builder 經 MCP propose／update，全部 draft 再核可（舊式 builder 身分，非 analyst 角色） | 219 | 219/219＝100% | 未記錄（LEDGER 無此列） | 12 題（builder-report §3） | 16；學習循環後共 18（update 6＋propose 10，再加 2） | 核可事件 273 次、219 個物件全數核可 | 15 題 15/15；學習循環後 23 題 23/23 | b1 嚴格 19／寬鬆 20（基準 16）；b3 20（基準 8）；b2 未見題 嚴格 8、數值 9/10（學習後數值 10/10，但 b2 已用於學習） |
| 工廠 factory（SQLite×2） | builder 經 MCP propose／update（同上） | 347 | 347/347＝100% | 未記錄 | 12 項（builder-report §3；第 12 項是請求補驗收題，實質疑問 11） | 19 | 核可事件 348 次、347 個物件全數核可（expert 326、expert2 20、steward 2） | 16 題 16/16 | b1 20/20（基準 7/20）；b2 未見題 嚴格 8/10、數值 10/10 |
| SaaS 訂閱 saas（PG） | builder 經 MCP propose／update（同上） | 266 | 266/266＝100%（之後 T-053／T-065／T-076 的 25 次改版也經治理） | 未記錄 | 13 題（builder-report §4） | 8 | 核可事件 298 次、266 個物件全數核可（expert 289、expert2 8、steward 1） | 15 題 15/15 | b1 20/20（基準 0/20）；b2 未見題 嚴格 6/10、數值 10/10 |
| 產險 insurance（SQLite＋PG） | builder 經 MCP propose／update（同上），單一 session 批次 client | 206（報告記 203 經 MCP 建置，其後專家新增） | 206/206＝100% | 未記錄（LEDGER 無此列） | 13 題（builder-report §4） | 10（update 7、propose 3）；expert2 另覆核修改 6 次 | 核可事件 216 次、205 筆（專家紀錄）／206 個物件 | 13 題 13/13（builder 16/16） | b1 20/20（基準 19/20）；b2 9/10（基準 8/10）；b3 14/15（基準 15/15，數值 15/15） |
| 財會＋銷售 finance（PG＋SQLite） | **analyst 角色**（analyst1）只經 MCP propose／update，不能核可 | 367（analyst 建 363＋專家新增 4） | 367/367＝100% | LEDGER 規模 **L**（T-074 analyst 建置，無時間／工具呼叫數） | 22 題（analyst-build 第 5 節）；專家答覆：對 12、不對 2、truth 未寫 8 | 17（第一輪 0，授權檔缺 propose 權，D-159／D-161 後才改） | 核可事件 375 次；專家核可 355＋expert2 18，367 個物件全數核可 | 修正前 24/29；修正後 32/32 | 修正前 75/80；修正後 **78/80**（b1 28/30、b2 30/30、b3 20/20）；基準 b1 20/30（b2、b3 基準未記錄） |

註：
- 「經治理」＝該物件的 `.history` 有 propose 或 update 紀錄（計法見第 3 節）。
- 「基準」＝同題組沒有語意層、直接查資料庫的分數。診所、工廠、SaaS 的基準與作答分數引自驗收報告彙整，題組不同者並列。
- 產險與診所等的「未見題」＝建置與專家審核時沒看過的題組；b2 已用於學習者不再算未見題。
- 物件數為語意包資料夾內的 yaml 數（不含 package.yaml），含 source、document 等；與各報告當時的數字（診所 205 草稿、工廠 343、SaaS 263）差異是之後專家新增與核可後補件。
- 診所、工廠、SaaS 的 builder 與專家流程早於「analyst 角色」設計，使用 builder 身分；只有財會是 analyst 角色、驗證 D-161 起的流程。

## 2. 每列出處

| 領域 | 欄位 | 出處（檔案路徑） |
| --- | --- | --- |
| ERP core | 手寫比例、69 次修改、分數 | eval/runs/2026-12-05-acceptance-report.md（第 4 行註記、第 2 節表）；.flywheel/state/tasks/T-077-ERP由analyst重建.md（背景）；semantics/.history/core/*.jsonl |
| ERP core | 驗收題 35 題 | eval/runs/2026-12-05-acceptance-report.md；eval/questions.yaml |
| 診所 | 建置、疑點 12 題 | examples/clinic/runs/builder-report.md、builder-pass2.md |
| 診所 | 專家修改、驗收題、核可 | examples/clinic/runs/expert-log.md（§1、§7–§9）；examples/clinic/eval/expert.yaml；examples/clinic/semantics/.history/clinic/*.jsonl |
| 診所 | 作答與基準 | eval/runs/2026-12-05-acceptance-report.md 第 2 節；examples/clinic/runs/mcp-b1.json、baseline-b1.json、baseline-b3.json、mcp2-b3.json、mcp-postloop-b2.json |
| 工廠 | 疑點、專家修改、驗收題 | examples/factory/runs/builder-report.md（§3）、expert-log.md（Summary）；examples/factory/eval/expert.yaml |
| 工廠 | 作答與基準 | examples/factory/runs/mcp-score.md；examples/factory/runs/baseline-b1.json |
| SaaS | 疑點、專家修改、驗收題 | examples/saas/runs/builder-report.md（§4）、expert-log.md（Result）；examples/saas/eval/expert.yaml；.flywheel/state/tasks/T-076-saas剩餘now.md（後續 10 個物件經治理改版） |
| SaaS | 作答與基準 | examples/saas/runs/mcp-score.md；examples/saas/runs/baseline-b1.json |
| 產險 | 設計、結果、疑點 | .flywheel/state/tasks/T-040-第五領域產險端到端.md；eval/runs/2026-12-06-insurance-e2e.md；examples/insurance/runs/builder-report.md（§4）、expert-log.md（§0） |
| 產險 | 作答與基準 | eval/runs/2026-12-06-insurance-e2e.md §3、§3b；examples/insurance/runs/mcp-b1／b2／b3.json、baseline-b1／b2／b3.json |
| 財會 | 建置、不確定清單 22 題、363 物件 | eval/runs/2026-12-06-finance-analyst-build.md；.flywheel/state/tasks/T-074-第六領域財務與銷售.md |
| 財會 | 專家、驗收題、作答 | examples/finance/runs/expert-log.md；eval/runs/2026-12-06-finance-e2e.md；examples/finance/eval/expert.yaml |
| 全部 | 規模欄（analyst 花費） | .flywheel/state/LEDGER.md（僅 T-074 analyst 建置列有規模 L；其餘領域的建置者沒有列；T-077 只有設計者列，規模 M） |
| 全部 | 物件數、經治理、核可事件、作者 | examples/*/semantics/.history/*/*.jsonl、semantics/.history/core/*.jsonl（統計見第 3 節） |

## 3. 統計方式（可重跑）

對每個語意包：物件數＝`<root>/<package>/**/*.yaml`（排除 package.yaml）；每個物件一個 `.history/<package>/<id>.jsonl`，每行有 `action`（propose／update／approve／baseline）、`by`。
經治理＝該物件有 propose 或 update 行；核可事件＝`approve` 行總數；作者＝propose／update 的 `by`；核可者＝approve 的 `by`。

| 領域 | propose | update | approve 事件 | 作者（by） | 核可者（by） |
| --- | ---: | ---: | ---: | --- | --- |
| ERP core | 3 | 19 | 44 | analyst 16、t053_migrate 2、t065 2、t068 2（多為後續程式卡的遷移，非建置） | steward1 16、steward2 16、expert 6、expert2 6 |
| 診所 | 219 | 72 | 273 | builder 272、expert 18、t053_migrate 1 | expert 271、steward 2 |
| 工廠 | 347 | 37 | 348 | builder 365、expert 19 | expert 326、expert2 20、steward 2 |
| SaaS | 266 | 88 | 298 | builder 315、t076 10、t053_migrate 9、t065 6、analyst 6、expert 8 | expert 289、expert2 8、steward 1 |
| 產險 | 206 | 24 | 216 | builder 211、expert 11、expert2 6、t053_migrate 2 | expert 197、expert2 11、expert3 6、steward 2 |
| 財會 | 367 | 14 | 375 | analyst1 364、expert 17 | expert 357、expert2 18 |

說明：`.history` 的 expert 次數與各專家紀錄略有出入（產險 11 vs 紀錄 10；診所 18 含學習循環）；主表「專家修改」以專家紀錄為準，歷史檔為交叉核對。核可事件含修改後的再核可，所以高於物件數。

## 4. 以後要開始記錄的欄位（建議）

| 欄位 | 為什麼現在查不到 | 建議記在哪 |
| --- | --- | --- |
| analyst 實際工時（牆鐘分鐘、起訖時間） | 所有建置報告都沒寫；LEDGER 只有「規模 S／M／L」，且診所、工廠、SaaS、產險建置者沒有列 | LEDGER 加「起訖時間」「牆鐘分鐘」；建置報告開頭固定一行 |
| analyst 的 MCP 工具呼叫數與 token 數（依工具分：propose、query、profile、collect） | 產險報告只提到 `mcp_call.py` 每次起一次 server，未計次；財會有每分鐘 120 次上限事件但無總數 | 稽核 JSONL（audit.py）已有呼叫紀錄時，由 `fly` 產生彙整；否則建置報告記 |
| 專家實際回答時間（每題、整份訪談單） | 專家紀錄只有題目與答覆，沒有耗時 | expert-log 每題一欄「分鐘」；整體記總分鐘 |
| 專家審核＋核可總工時 | 同上 | LEDGER 專家列加牆鐘分鐘 |
| 被擋與重送次數（失敗呼叫、被權限或驗證擋下） | 診所專家有 10 次被擋沒計入（26 vs 16）；財會第一輪 1 次授權被拒 | expert-log／builder-report 分欄記「成功寫入」「被擋」 |
| 不確定清單題的處理結果（對／不對／truth 未寫） | 只有財會有統計（12／2／8），其餘沒有 | 每份訪談單固定統計行 |
| 領域設計者與 lead 的準備時間（手冊、授權檔、第 0 步） | 財會第 0 步由 steward 代做，沒有計時 | LEDGER 設計者列加牆鐘分鐘 |
| 建置到「可上線」的總日曆時間與中斷次數 | 只能從 commit 時間推，不可當正式紀錄 | LEDGER「中斷次數」已有欄；補開始與結束日期時間 |
| ERP 基準與分數的統一口徑（核可事件數、經治理比例由 `.history` 自動產生） | 本表是手動腳本統計 | 寫成 `fly` 子指令或 tools 腳本（需另開任務） |

## 5. 解讀限制

- 五個非 ERP 領域的導入成本只能比較「物件數、專家修改、疑點題數、核可數」，**無法比較時間成本**。
- ERP core 不是 analyst 流程產物，成本欄位不具可比性；T-077（analyst 重建 erp_rebuild）完成後再補一列。
- 診所、工廠、SaaS、產險是 builder 身分；財會是第一個 analyst 角色紀錄，其專家第一輪因授權檔缺 propose 權修改為 0，D-161 授權後才修 17 次（中間多一輪等待授權），流程不同，不宜直接與前四者比。

## 補充：財會＋銷售的 agent 實際花費（lead 依派工完成通知的用量紀錄，2026-12-06）

| 角色 | 牆鐘 | 工具呼叫 | token（agent 內） |
| --- | --- | --- | --- |
| analyst 建置（只經 MCP，58 比率＋9 銷售 KPI，363 物件） | 21 分 | 72 | 24.4 萬 |
| 專家第一輪（答 22 題、核可 355、寫 29 題驗收） | 41 分 | 64 | 21.4 萬 |
| 專家第二輪（修改 17 次） | 4.6 分 | 26 | 3.9 萬（增量） |
| expert2 審核核可 18 筆 | 3.8 分 | 34 | 12.5 萬 |
| MCP 作答 80 題（第一次／第二次） | 6.6 分／7.0 分 | 41／38 | 19.7 萬／18.9 萬 |

- 合計從空白到 78/80：約 1 小時 10 分 agent 牆鐘（不含 lead 第 0 步與設計者）；真人導入時，專家的 22 題訪談與 18 筆審核是主要人力
- 以後每次派工都把完成通知的牆鐘、工具呼叫、token 記進 LEDGER（D-168）

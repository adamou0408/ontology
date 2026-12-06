# spec: 草稿試算與 analyst 提驗收題（T-081 第 4 項）

> 類型：規格｜讀者：implementer、verifier、lead｜結論：(A) 驗收題變成語意包裡的一種物件 `question`，analyst 可提案、steward 核可後才進核可關卡；(B) 有提案或核可權的人可以用 `compute(..., drafts=true)` 試算草稿，結果標「草稿試算，未核可」、不進快取、只走受限連線，看到的不會比他自己用 query 看到的多。

## 背景與術語

- 現況一：驗收題只在題目檔（`SEMANTIC_EVAL`，core 是受保護的 `eval/questions.yaml`）。MCP 沒有提案工具，T-074 的 analyst 一題都出不了，`evaluate` 回「找不到 examples/finance/eval/questions.yaml」，指標、規則、概念都不能核可（核可要驗收題）。
- 現況二：compute 只用核可指標。analyst 只能用 query 自己跑 SQL，看不到 compute 實際怎麼篩期間（per_period、snapshot as_of），要等核可後才知道。
- **題目檔題**：題目檔裡的題目，由 lead／管理者經檔案維護（不變）。
- **語意包題**：`kind: question` 的語意物件，放在 `semantics/<包>/questions/<id>.yaml`，經 propose → approve。
- **草稿檢視**：把呼叫者有提案或核可權的語意包裡的所有草稿（新物件與已核可物件的待核可變更）疊上去後的語意。
- **受限連線**：Source 的 `url_env`（query、profile 用的角色，D-065）；**計算連線**：`compute_url_env`（讀得到機密欄位，只跑已核可 SQL）。

## 需求擁有者

使用者（數據部門）。排程：lead（D-167）。

## 追溯來源

- H-002 R4（AI 寫的是草稿；核可前標示「未核可」）、目標 2
- `eval/runs/2026-12-06-finance-analyst-build.md` 第 6 節第 4、5 條
- `examples/finance/runs/expert-log.md` 第 5 節（builder.yaml 不存在）、第 3 節（專家用 query 驗草稿 SQL）
- D-065（計算連線只跑已核可 SQL）、D-034／D-099（遮罩）、T-066（快取只存已核可）

## 邊界

- (A)：`entities.py` 新種類 `question`；`store.py`（不進同義詞層、不進 search／context）；`governance.py`（`_questions` 合併兩種來源、approve 題目的關卡、`_eval_unavailable`）；`evaluation.py`（草稿題的 SQL 走受限連線）。
- (B)：`server.py`／`compute.py`（`drafts` 參數、草稿檢視的 Store、受限連線、遮罩）、`auth.py`（權限）、`compute_cache.py`（略過）。
- 依賴它的：第 7 項（題目的 `compute` 欄位與 gold 比對）。

```mermaid
stateDiagram-v2
    [*] --> draft: analyst propose(kind=question)
    draft --> draft: update
    draft --> approved: steward approve（非作者；gold 跑得出、有鑑別力、expect 相符）
    approved --> pending_change: update（另存待核可）
    pending_change --> approved: approve
    approved --> deprecated: deprecate＋approve
    note right of draft: 不進核可關卡；evaluate 另列「草稿題」預覽，SQL 走受限連線
    note right of approved: 與題目檔題一樣進核可關卡與 evaluate 分數
```

```mermaid
sequenceDiagram
    participant A as analyst1
    participant S as server
    participant DB as Source（受限連線）
    A->>S: propose metric jcic_e7d（草稿）
    A->>S: compute(jcic_e7d, period=2025, drafts=true)
    S->>S: 權限：analyst1 對 finance 有 propose → 可以
    S->>S: 建草稿檢視（finance 的草稿疊上去）
    S->>DB: 組好的 SQL（url_env 角色，guard）
    DB-->>S: 結果
    S->>S: 遮罩（query 規則＋維度遮罩，取較嚴的敏感度）
    S-->>A: rows＋draft_run=true＋「草稿試算，未核可」＋drafts_used（不寫快取）
```

## 模型與不變式

### (A) 語意包題

| # | 規則 | 不變式 |
| --- | --- | --- |
| DQ-R1 | 有提案權的人可以提案驗收題，steward（非作者）核可後才生效 | DQ-I1：`kind: question` 走現有 propose／update／approve／deprecate；作者不能核可（現有第 7 關） |
| DQ-R2 | 只有核可的語意包題進核可關卡與 evaluate 分數 | DQ-I2：核可關卡用的題目集合＝題目檔題 ∪ 可見語意包中 status=approved 的 question；草稿題不影響任何核可結果 |
| DQ-R3 | 核可一題前要確認它本身可信 | DQ-I3：approve question 時：gold 跑得出結果、gold 與 naive 差距超過容差、有 expect 時 expect 相符、uses 解析得到；任一不成立拒絕 |
| DQ-R4 | 題號不能和題目檔撞 | DQ-I4：語意包題 id 與題目檔題 id 相同 → `fly check` error、approve 拒絕（題目檔為準） |
| DQ-R5 | 題目不進作答路徑 | DQ-I5：question 不在任何同義詞層；`search`、`context`、`match_terms` 不回傳；business 對 question 的 `get` denied |
| DQ-R6 | 未核可的題目 SQL 只在受限連線執行，回報的值經 query 遮罩 | DQ-I6：草稿題的 gold／naive 由 query 同一路徑執行（`url_for`、guard、`masking`）；只有 approved 題才用計算連線（現有 D-069） |
| DQ-R7 | 「還沒有任何驗收題」改看兩種來源 | DQ-I7：題目檔不存在但有核可的語意包題時，evaluate 與 approve 照常執行；兩者都沒有時沿用現有起步規則（結構物件可 untested 核可，其他拒絕） |

### (B) 草稿試算

| # | 規則 | 不變式 |
| --- | --- | --- |
| DQ-R8 | 只有對該語意包有 propose 或 approve 權的身分能試算草稿 | DQ-I8：business 與只有 read 權的身分呼叫 `drafts=true` → denied；指標所在包不在呼叫者 propose∪approve 清單 → denied |
| DQ-R9 | 草稿試算永遠標示「草稿試算，未核可」 | DQ-I9：回應有 `draft_run: true`、`label`、`drafts_used`；`citation_text` 第 1 行是「草稿試算，未核可口徑（不可當正式數字）」 |
| DQ-R10 | 草稿試算不進快取 | DQ-I10：`drafts=true` 不讀也不寫 compute 快取；稽核紀錄的 cache 欄為空 |
| DQ-R11 | 草稿試算看到的不會比同一人用 query 看到的多 | DQ-I11：一律用受限連線（不用 `compute_url_env`）；結果經 query 的遮罩規則；欄位敏感度取「已核可版」與「草稿版」較嚴者（草稿不能放寬遮罩） |
| DQ-R12 | 草稿 Source 仍不連線 | DQ-I12：指標的 Source 是草稿 → 拒絕（與 query、compute 相同，V-02） |
| DQ-R13 | 草稿檢視只疊呼叫者有權寫或核可的語意包 | DQ-I13：其他包的草稿不疊（用已核可版）；`drafts_used` 只列實際用到的草稿 id 與版本 |

## 介面契約

### (A) `question` 物件

```yaml
# semantics/finance/questions/e7_2025.yaml（analyst1 propose 產生）
id: e7_2025
name: 2025 年總資產週轉率
status: draft
source: fin_gl                    # 可省略：題目檔層的 source 規則照舊（多 Source 包要寫）
uses: [jcic_e7d]
question: 2025 年的總資產週轉率是多少？
gold: |
  WITH ta AS (...) SELECT rev / ((ta25 + ta24) / 2.0) FROM ...
naive: SELECT rev / ta25 FROM ...          # 用期末數代替平均數
expect: '0.5455'                           # 可選；格式同題目檔（docs/semantic-guide.md 第 5 節）
compute: {metric: jcic_e7d, period: 2025}  # 可選；第 7 項
```

| 欄位 | 型別 | 必填 | 說明 |
| --- | --- | --- | --- |
| `question` | str | 是 | 問句 |
| `uses` | list[Ref["*"]] | 是 | 至少一個 |
| `gold`、`naive` | str（SQL） | 是 | `executable`：propose 時在受限連線驗證可執行（DQ-R6） |
| `expect` | str 或 list | 否 | 同題目檔 |
| `source` | Ref["source"] | 多 Source 包必填 | 同題目檔每題的 `source` |
| `compute` | dict | 否 | 第 7 項規格 |

工具：沿用 `propose("question", id, data)`、`update`、`approve`、`deprecate`、`pending`、`history`。`gaps()` 不列 question（它沒有 gap 欄位）。

`evaluate()` 回應加：

```json
{"questions": 33, "sources": {"file": 32, "package": 1},
 "draft_questions": [{"id": "finance.e7_2025", "gold_ok": true, "would_pass": true, "reasons": []}],
 "score": "32/33", "...": "其餘欄位不變"}
```

`draft_questions` 只是預覽，不算進 `score`。

### (B) compute／list_dimensions 的 `drafts` 參數

| 工具 | 新參數 | 預設 |
| --- | --- | --- |
| `compute` | `drafts: bool` | `false`（行為完全不變） |
| `list_dimensions` | `drafts: bool` | `false` |

`drafts=true` 回應（在現有 compute 回應上增加）：

```json
{
  "path": "compute_draft",
  "draft_run": true,
  "label": "草稿試算，未核可",
  "drafts_used": [{"id": "finance.jcic_e7d", "version": 3, "by": "analyst1"},
                  {"id": "finance.total_assets", "version": 5, "by": "analyst1", "pending_action": "update"}],
  "rows": [["2025", 0.5455]],
  "citation_text": "草稿試算，未核可口徑（不可當正式數字）\n..."
}
```

- 草稿檢視裡沒有用到任何草稿時：`drafts_used: []`，`label` 寫「草稿試算（這次沒有用到草稿，結果等同核可版）」。
- 回應的 `sql` 照列（呼叫者本來就能 query）。

## 錯誤情況

| 情況 | 回應 |
| --- | --- |
| business 呼叫 `drafts=true` | denied：「草稿試算只給對該語意包有提案或核可權的身分」 |
| analyst 只有 read | 同上 |
| 指標的 Source 是草稿 | 「Source X 還沒核可，不連線；請先 approve」（現有字串） |
| 草稿指標讀到受限角色被 REVOKE 的欄位 | 資料庫錯誤照 query 的方式回報（safe_error），附一句「草稿試算走受限連線；核可後的正式 compute 用計算連線」 |
| approve question：gold 沒結果／沒鑑別力／expect 不符 | 拒絕，原因同 `check_questions` 的訊息 |
| question id 和題目檔撞 | 拒絕：「題號 E09 已在題目檔，請換 id」 |
| business `get` question | denied |

## 權限

| 身分 | propose question | approve question | compute drafts=true | evaluate（含 draft_questions） |
| --- | --- | --- | --- | --- |
| business | 否 | 否 | 否 | 否（現有） |
| analyst，propose: [finance] | finance | 否 | finance 的指標 | 是 |
| steward，approve: [finance]（expert2） | 依 propose 清單 | finance（非作者） | finance 的指標（審核要用） | 是 |

## 與現有機制的互動

| 機制 | 互動 |
| --- | --- |
| `snapshot_mode`、per_period | 草稿試算完全走 compute 的邏輯，所以 analyst 能在核可前看到 as_of／last／event 的實際期間（`applied`） |
| 治理 | 草稿題不影響核可；核可的題進 `_affected_questions` 的重跑範圍（同題目檔題）。`impact(x)` 的 questions 列出兩種來源 |
| 快取 | DQ-R10；核可版 compute 照舊快取，與草稿試算互不影響 |
| 遮罩 | DQ-R11。最小分組（D-070）只套受限身分；analyst 不受限，與 query 一致 |
| 題目檔保護 | 不寫題目檔；`eval/questions.yaml` 仍只由 lead 改（project.json protected） |
| 量測污染 | 作答角色若用 analyst token，`get` 讀得到核可的語意包題（含 expect）。DQ-R5 擋了 search／context，但 `get(id)` 仍可讀。評測時作答者要用不含 question 讀取的 token（建議 business 或 tools 白名單），寫進 lead 的評測程序 |

## 驗收情境

| # | 前提 | 動作 | 期望 |
| --- | --- | --- | --- |
| DQ-S1 | finance 沒有題目檔；analyst1 有 propose | propose question e7_2025（uses 草稿 jcic_e7d） | ok、draft |
| DQ-S2 | DQ-S1 | analyst1 approve e7_2025 | denied（角色）；steward expert2 approve → 成功 |
| DQ-S3 | DQ-S2；jcic_e7d 草稿、作者 analyst1 | expert approve jcic_e7d | 驗收題關卡跑 e7_2025（不再回「找不到題目檔」） |
| DQ-S4 | question 的 gold＝naive | approve | 拒絕：沒有鑑別力 |
| DQ-S5 | 草稿題的 gold 讀機密欄位 | evaluate | 草稿題的值經遮罩；SQL 走受限連線（用兩個不同權限的 DB 角色驗） |
| DQ-S6 | business 呼叫 `search("總資產週轉率")` | | 不回 question |
| DQ-S7 | analyst1 propose 草稿 jcic_e7d | `compute(jcic_e7d, period=2025, drafts=true)` | 有值、`draft_run: true`、`drafts_used` 含 jcic_e7d |
| DQ-S8 | DQ-S7 | 同參數不帶 drafts | 「還沒核可」錯誤（不變） |
| DQ-S9 | DQ-S7 | 連續兩次 drafts=true | 兩次都不命中快取（稽核 cache 欄為空） |
| DQ-S10 | 草稿 update 把欄位 sensitivity 從 confidential 改成 internal | drafts=true 以該欄分組 | 仍遮罩（DQ-I11） |
| DQ-S11 | Source 設了 compute_url_env（讀得到機密）與 url_env（REVOKE 機密欄） | 草稿指標 SUM 機密欄 drafts=true | 資料庫拒絕（走 url_env），不是回值 |
| DQ-S12 | business token | compute drafts=true | denied |
| DQ-S13 | 已核可 total_assets 有待核可 update | drafts=true 算 jcic_e7d | 用待核可版；`drafts_used` 標 pending_action update |

## 非功能需求

- 草稿試算時限與一般 compute 相同（沿用 statement timeout 與 3 秒分析預算）。
- 稽核：`tool: compute`、args 含 `drafts: true`；回應的 `path: compute_draft` 寫進稽核 path 欄，查得到誰試算了什麼。
- evaluate 的草稿題預覽：每題一次 gold、一次 naive，在受限連線；草稿題 ≤ 50 題時另加的時間 ≤ 題數 × 單題 gold 時間 × 2。

## 假設中的 OQ

- A-1（核可的語意包題是否和題目檔題一樣擋核可），預設「是」。見任務單。

## 不做的事

- 不讓 MCP 寫題目檔（`eval/questions.yaml` 或任何 `SEMANTIC_EVAL`）。
- 草稿試算不給 business，也不給 fanout（fanout 只用核可函式，不變）。
- 不做「草稿 Source 試連線」。
- 不做 `evaluate(drafts=true)` 以草稿語意評分（放在第 7 項的 T-081-7C）。

## 實作卡

| 卡 | 內容 | 獨立驗收 | 相依 |
| --- | --- | --- | --- |
| T-081-4A 語意包題 | `question` 種類；不進同義詞層與 search／context；business get denied；`_questions` 合併兩種來源（只取 approved）；approve question 的關卡（DQ-R3、R4）；草稿題 SQL 走受限連線＋遮罩（DQ-R6）；`_eval_unavailable` 與起步規則（DQ-R7）；evaluate 回 `sources`、`draft_questions`；semantic-guide 第 5 節、analyst-guide 第 4 節 | DQ-S1～S6 | T-081-1（analyst 才能提案；用 steward 測也可獨立驗） |
| T-081-4B 草稿試算 | `compute`／`list_dimensions` 的 `drafts`；權限（DQ-R8）；草稿檢視 Store；受限連線＋query 遮罩＋較嚴敏感度；略過快取；回應標示與 citation；稽核 path | DQ-S7～S13；guard／遮罩有改動要做差分（project-rules 第 2 條） | 無 |

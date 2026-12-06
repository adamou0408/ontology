# spec: analyst 角色可以提案（T-081 第 1 項）

> 類型：規格｜讀者：implementer、verifier、lead｜結論：`analyst` 角色預設多開 `propose`、`update` 兩個工具，寫入範圍仍由授權檔的 `propose` 清單決定；analyst 永遠不能 approve／revert／deprecate／delete。

## 背景與術語

- **提案**：`propose`（新增草稿）與 `update`（改草稿或替已核可物件另存待核可變更）。兩者都只產生草稿，核可前不影響任何人。
- **授權檔**：`SEMANTIC_AUTH_FILE`，每位使用者有 `role`、`tools`、`read`、`propose`、`approve`。
- 現況：`auth.py` 的 `ANALYST_EXCLUDED = WRITE_TOOLS`，所以 `role: analyst`＋`propose: [finance]` 呼叫 propose 會得到「角色 analyst 不含工具 propose」。這和 `docs/analyst-guide.md` 第 4 節「請 Claude 整理成語意草稿 propose」矛盾。T-074 靠 steward 在授權檔加 `tools` 白名單繞過（D-151）。

## 需求擁有者

使用者（數據部門）。排程：lead，D-167（T-081 為擋上線收尾後第一順位）。

## 追溯來源

- H-002 R4（AI 寫的是草稿）、R5；H-002 目標 2（人工只做核可）
- `eval/runs/2026-12-06-finance-analyst-build.md` 第 6 節第 1 條
- D-038（角色分流）、D-151（T-074 用 tools 白名單繞過）、D-159／D-161（專家沒有 propose 權，修不了錯）

## 邊界

- 模組：`src/semantic_mcp/auth.py`（`User.allows`、`ANALYST_EXCLUDED`、授權檔載入警告）。
- 不動：`governance.py` 的寫入邏輯、作者不能核可自己的提案（approve 第 7 關）、每包權限檢查（`ToolHook.check`、`authorize_write`）。
- 依賴它的：`docs/deploy.md` 3.1 角色表與範例、`docs/analyst-guide.md` 第 2、4 節、`.flywheel/local/skills/` 的 analyst-builder（不再需要 tools 白名單）。

```mermaid
flowchart LR
    T[token] --> H[ToolHook.check]
    H -->|1 角色或 tools 白名單| R{工具在白名單?}
    R -->|否| D1[denied]
    R -->|是| P{propose 清單含語意包?}
    P -->|否| D2[denied：沒有提案權限]
    P -->|是| G[Governance.propose/update<br/>鎖內再檢查 authorize_write]
    G --> DR[存成草稿]
    DR --> A[steward approve<br/>作者不能核可]
```

## 模型與不變式

| # | 規則 | 不變式 |
| --- | --- | --- |
| AP-R1 | `analyst` 角色的工具白名單＝全部讀取工具＋`propose`、`update` | AP-I1：`User(role="analyst").allows(t)` 對 `propose`、`update` 為真；對 `approve`、`revert`、`deprecate`、`delete` 為假 |
| AP-R2 | 寫入範圍只看授權檔 `propose` 清單；清單空＝不能寫 | AP-I2：analyst 的 propose 清單不含語意包 P 時，對 P 的 propose／update 一律 denied（與現在 steward 的判斷相同） |
| AP-R3 | analyst 永遠不能核可，即使授權檔寫了 `approve` | AP-I3：`role: analyst` 且 `approve` 非空時，載入時寫一筆 `config_warning` 稽核與 stderr 警告；approve／revert 仍 denied |
| AP-R4 | `tools` 白名單優先於 role（不變）；例外（T-081-1b、D-190）：role analyst 時 approve、revert、deprecate、delete 不論 tools 一律拒絕，並發 config_warning | AP-I4：有 `tools` 的使用者，結果與這次修改前完全相同 |
| AP-R5 | analyst 的提案和其他人一樣是草稿，作者不能核可 | AP-I5：analyst 寫過的變更，`pending().authors` 含他；他不在 approvers 中，核可只能由別人做 |

為什麼 deprecate、delete 不開（B 級決定 AP-B1）：停用已核可物件仍要核可，但刪除草稿物件會**直接生效**，可能刪掉別人的草稿；要限制「只能刪自己寫的草稿」需要新的作者判斷。analyst 寫錯的草稿可以 `update` 改正或請 steward 刪除。之後真有需要再開，屬可逆。

## 介面契約

工具參數與回應都不變；只改「誰可以呼叫」。

| 呼叫 | 授權檔（analyst1） | 結果 |
| --- | --- | --- |
| `propose("metric", "jcic_e7d", {...}, package="finance")` | `role: analyst`、`propose: [finance]` | `{"ok": true, "status": "draft", ...}`（與 steward 相同） |
| 同上 | `role: analyst`、`propose: []` | `{"error": "analyst1 沒有在語意包 finance 提案（propose）的權限；請 steward 在授權檔 propose 加上 finance", "denied": true}` |
| `update("jcic_f4", {...})`（已核可物件） | `propose: [finance]` | `{"ok": true, "target": "draft", ...}`，現行版本照常生效 |
| `approve("jcic_e7d")` | `approve: [finance]`（設定錯誤） | `{"error": "analyst1 的角色 analyst 不含工具 approve（analyst 不能核可，請找 steward）", "denied": true}` |
| `delete("jcic_e7d")` | 任何 | denied，訊息同上格式（不含工具 delete） |

錯誤訊息只在現有字串後補一句建議，`denied: true` 與欄位不變。

## 權限與其他機制的互動

| 機制 | 互動 |
| --- | --- |
| 每分鐘上限（T-022 N-9） | 不變；批次提案的上限另見第 5 項建議 |
| 核可關卡 | 不變；analyst 的草稿要 steward 核可，驗收題關卡照舊 |
| compute 快取 | 不受影響：快取 key 已含使用者整筆設定（`user_summary`），角色白名單改了，舊快取自然不共用 |
| 遮罩、細粒度限制（D-065） | 不變；analyst 本來就能用 query，不受細粒度限制 |
| `gaps` 的未命中問句 | 不變（`role in GAPS_QUESTION_ROLES and tools is None`） |

## 驗收情境

| # | 前提 | 動作 | 期望 |
| --- | --- | --- | --- |
| AP-S1 | analyst1：`role: analyst`、`read/propose: [finance]` | HTTP propose 一個 concept 到 finance | ok、draft，歷史 by=analyst1 |
| AP-S2 | 同上 | update 一個已核可指標 | ok、target=draft；compute 仍用舊版 |
| AP-S3 | analyst2：`propose: []` | propose 到 finance | denied，訊息提示找 steward |
| AP-S4 | analyst1 另有 `approve: [finance]` | 載入授權檔 | 載入成功、有 config_warning 稽核；approve 仍 denied |
| AP-S5 | analyst1 | approve、revert、deprecate、delete 各一次 | 全部 denied |
| AP-S6 | 只有 `tools: [search, get]`、`role: analyst` | propose | denied（tools 優先，AP-I4） |
| AP-S7 | analyst1 提案後，steward（不是作者）核可 | approve | 照現有關卡；analyst1 自己核可的路徑不存在 |

## 非功能需求

- 稽核：每次 propose／update 的稽核紀錄 user＝token 名稱（現有）；授權檔警告寫 `status: config_warning`，一個檔案版本只寫一次。
- 相容性：沒寫 role、steward、business 的行為完全不變。

## 受影響的既有對象（破壞性變更）

- `tests/test_t012.py::test_role_tool_allowlists`：`not ana.allows("propose")` 改成可用，另加 approve／delete 不可用的斷言。
- `tests/test_t012_verify.py::test_analyst_and_tools_allowlist_over_http`：ana 的授權是 `propose: ["*"]`，propose／update 不再 denied；改成斷言 deprecate／delete／approve／revert denied，並另加一位 `propose: []` 的 analyst 驗 AP-S3。
- 已上線的授權檔裡 `role: analyst` 又寫了 `propose` 清單的人，會從「寫了沒用」變成「真的能提案」。deploy.md 要寫一句提醒，上線前檢查。
- 需要 DECISIONS 一筆修改 D-038 的 analyst 列。

## 假設中的 OQ

無。

## 不做的事

- 不讓 analyst deprecate、delete、revert、approve。
- 不加「只能改自己寫的草稿」的限制（同包有 propose 權的人都能改同一份草稿，與 steward 現況一致）。
- 不改 business 角色。

## 實作卡

| 卡 | 內容 | 獨立驗收 |
| --- | --- | --- |
| T-081-1 | `ANALYST_EXCLUDED` 改成 `APPROVE_TOOLS ∪ {deprecate, delete}`；拒絕訊息補建議；授權檔 analyst＋approve 的警告；改上列兩個測試；deploy.md 角色表、analyst-guide 第 2 節「你不能」與第 4 節；analyst-builder skill 拿掉 tools 白名單繞路 | AP-S1～S7 |

# T-081-1 analyst可以提案

- 誰要的：使用者 D-167（T-081 降低導入成本第一順位）；架構師規格 d248946
- 規格：docs/specs/T-081-1-analyst-propose.md（照規格實作，規格以外不做；有疑問寫 OQ 不自己擴大）
- 允許路徑：src/semantic_mcp/auth.py、src/semantic_mcp/governance.py、tests/test_t012.py、tests/test_t012_verify.py（只改 D-038 相關期望）、tests/test_t081_1.py、docs/analyst-guide.md、本卡結果段
- 注意：test_t012 期望改動需在結果段逐條列出；開工前先讀 flyl-project-rules
- 相依：無

## 完成條件

- [x] 規格的驗收情境逐條有測試
- [x] fly check 綠（load < 6 判讀）

## 結果

狀態：待驗收（implementer 2026-12-06，worktree 分支 worktree-agent-a53e80899d9f0890a；含 c694d09）

### 改動

| 檔案 | 內容 |
| --- | --- |
| src/semantic_mcp/auth.py | `ANALYST_EXCLUDED = APPROVE_TOOLS ∪ {deprecate, delete}`（AP-R1）；analyst 被擋的工具訊息補「（analyst 不能核可／停用／刪除，請找 steward）」；propose 類沒包權限的訊息補「；請 steward 在授權檔 propose 加上 <包>」（所有角色共用這行）；`AuthTable.warnings()`／`report_warnings()`：role analyst（無 tools）又寫 approve → stderr＋稽核 `status: config_warning`（tool `(auth)`），每個使用者表版本只報一次；`ToolHook.__init__` 接上稽核後補報，refresh 換版時再報；模組說明更新 |
| tests/test_t081_1.py | 新增 9 條：AP-I1／I2／I4 單元、介面契約訊息、AP-S4（載入成功＋config_warning 只寫一次、改檔再寫、approve／revert 仍 denied）、HTTP 的 AP-S1、S3、S5、S6、S7（含 AP-I5 authors）、AP-S2（update 已核可指標 target=draft、compute 不變）。測試身分帶字尾 `t0811`；不用 PG |
| tests/test_t012.py | 見下 |
| tests/test_t012_verify.py | 見下 |
| docs/analyst-guide.md | 第 1 節授權寫 read／propose、不需 tools（原文的 `packages` 不是授權檔欄位，順手改成 read）；第 2 節表格加「提語意草稿」列、「你不能」改成 approve／revert／deprecate／delete；第 4 節補 update、作者以外 steward 核可、沒權限時的訊息 |
| .flywheel/state/KNOWHOW.md | 一條（設定警告的掛點、訊息空格） |

### test_t012／test_t012_verify 期望改動（逐條）

1. `test_t012.py::test_role_tool_allowlists`：`... and not ana.allows("propose")` 拿掉；改為斷言 `ana.allows("propose") and ana.allows("update")`，並加 `not any(ana.allows(t) for t in (approve, revert, deprecate, delete))`。
2. `test_t012_verify.py::test_analyst_and_tools_allowlist_over_http`：原本 `BIZ_DENIED[2:8]`（propose、update、deprecate、delete、approve、revert）全部 denied，改成 `BIZ_DENIED[4:8]`（deprecate、delete、approve、revert）denied、`BIZ_DENIED[2:4]`（propose、update）不 denied；新增 ana0 propose 驗 AP-S3（denied 且訊息含「請 steward」）。
3. `test_t012_verify.py` fixture `role_server`：使用者表多一位 `ana0`（role analyst、read ["*"]、propose []），`TOK` 多一個 `ana0`。其他測試不受影響（相關 11 檔 318 passed）。

### 檢查

- 相關測試：`PYTHONPATH=$PWD/src SEMANTIC_ALLOW_SUPERUSER=1 SEMANTIC_TODAY=2026-12-01 pytest` test_t081_1、t012、t012_verify、t018、t021、t022、t066、governance、generic(_verify)、http_auth → 318 passed。先寫的 test_t081_1 在改程式前 6 failed／3 passed（失敗原因：analyst 不含 propose／update、沒有警告、訊息沒建議）。
- `fly check --fast`：通過（2 秒）。
- `fly check`：通過（1146 秒；11984 passed、7 skipped、11 xfailed）。

```
load：開始 1.99、結束 3.60（以 14:44 開始的那次完整 check 為準，全程 < 6）
fly check --fast：通過
改動檔案：上表 6 檔（皆在允許路徑內：是；KNOWHOW 為 implementer 可寫）
merge：開工時 fetch claude/eloquent-faraday-o5nh8z 後 merge rc=0（Already up to date，含 c694d09），衝突檔：無
規則 1–11 例外：無（未動 guard／遮罩，規則 2 不適用；不 push 依派工指示）
```

### 規格範圍內沒做、留給 lead（不在本卡允許路徑）

- 規格「實作卡」列的 `docs/deploy.md` 3.1 角色表與「上線前檢查 analyst 寫了 propose 的人」提醒、`.flywheel/local/skills/` analyst-builder 拿掉 tools 白名單繞路、DECISIONS 修改 D-038 analyst 列：允許路徑沒列，未改。
- `governance.py` 不需改（規格邊界也寫不動寫入邏輯）。

### 新 OQ

- OQ（技術、低）：規格介面契約例子「的角色 analyst 不含工具 approve」中間有空格，現行字串是「的角色 analyst不含工具」（how 與「不含」之間無空格）。規格也說「只在現有字串後補一句」，所以照現行字串；預設假設：維持無空格。deprecate／delete 的建議用「analyst 不能停用／刪除，請找 steward」（規格寫「同上格式」）。

### 獨立驗收（2026-12-06，fly-verifier，唯讀；lead 轉錄）：PASS WITH ISSUES

- AP-S1～S7、AP-I1～I5 成立；提案範圍受 propose 清單限制；business 不變；158 passed
- T811V-1（中）role analyst＋tools 白名單列 approve 時 approve／revert／deprecate／delete 放行、也沒有警告 → T-081-1b（D-190：analyst 不論白名單一律不能核可／還原／停用／刪除）
- T811V-2（低）訊息缺空格 → 併入 T-081-1b
- T811V-3 範圍外項目已併入 T-085（D-189）

# T-089 guard 差分工具在 T-071 之後失效（T-087 實作者發現）

- 誰要的：lead（T-087 新 OQ）；對應 H-004（guard 改動一律差分，project-rules 規則 2）
- 問題：eval/tools/guard_differential_t037.py 呼叫 `guard()`；T-071 起 guard() 轉給分析工作程序，工作程序只載得到新版 → 舊版也跑新版，差分恆為 0。實測：23 位數×450，舊版 `_guard_local` 放行、舊版 `guard()` 拒絕
- 決策（B，D-173）：差分工具兩邊都直接呼叫 `_guard_local`（不經工作程序）；加自我檢查：對一組已知會改變的句子，舊新版必須不同，否則工具報錯
- 能做小一點嗎：只改工具＋重跑 T-082、T-087 的 t037 差分

## 做什麼

1. guard_differential_t037.py（與其他 eval/tools/guard_differential_*）改呼叫 `_guard_local`；舊版用 `git archive` 抽出的 src 載入時也同樣
2. 自我檢查：工具啟動時用一句「舊版放行、新版拒絕」的哨兵句（參數指定或內建 T-087 的 23 位數長串）確認兩版確實不同，否則失敗退出
3. 重跑：T-082（536e651 vs deffbb4）、T-087（511fa46 vs 119f444）各 40000 句；結果寫進本卡與 T-082、T-087 卡的結果段（只增）
4. project-rules 規則 2 加註：差分工具要用 `_guard_local`

- 允許路徑：eval/tools/guard_differential_*.py、tests/test_t089.py、.flywheel/local/skills/project-rules/SKILL.md（只加註）、T-082／T-087／本卡結果段
- 開工前先讀 flyl-project-rules

## 完成條件

- [ ] 工具在新舊版確實不同時能抓到差異（哨兵自我檢查）
- [ ] T-082、T-087 重跑差分，只有預期改變
- [ ] fly check --fast 綠

## 結果
狀態：待驗收（執行者：T-089 implementer agent；驗收者須另派）

**改動**
- 新增 `eval/tools/guard_differential_common.py`：`local_guard(mod)`（有 `_guard_local` 用它；T-071 前的版本沒有，退回當時本地的 `guard()`）、`selfcheck(old, new, spec)` 哨兵（舊版須放行、新版須拒絕，否則 RuntimeError）。內建哨兵 t087（23 位數×450）、t082（欄位 x×450）；換版本對用環境變數 `GUARD_DIFF_SENTINEL`（內建名或整句 SQL）。
- `guard_differential.py`、`_t037`、`_t039` 的 main 啟動即做哨兵檢查；t037 經 `local_guard` 呼叫。其餘 `_t038v／_t039v／_t042v／_t042v_b／_t047v／_t058v` 的 `.guard(` 改成 `._guard_local`（沒有加哨兵，因為它們各自綁特定版本對；舊於 T-071 的版本對會 AttributeError 大聲失敗，不會變假 0）。
- `.flywheel/local/skills/project-rules/SKILL.md` 規則 2 加註。（`.claude/skills/flyl-project-rules` 是 sync 產物，不在允許路徑，沒改，下次 sync 會帶上。）
- `tests/test_t089.py`（8 例）：哨兵新舊不同回 PASS／REJ、相同版本報錯、t082 內建與自訂句、`guard()` 陷阱對照（舊版 guard() 拒絕＝差分變 0）、相同版本 200 句 0 差異、工具原始碼不得直接呼叫 `.guard`、端到端：`semantic_mcp_old` 是同份程式時 t037 工具非 0 退出並印「自我檢查失敗」。

**重跑差分**（40000 句 t037 語料＋3000 句長串語料；結果同寫入 T-082、T-087 卡）
| 對 | t037 40000 | 長串 3000 |
| --- | --- | --- |
| T-082：536e651→deffbb4 | 0 改變 | PASS→REJ 72、REJ→PASS 0，全 mysql 系、超過 200 層 |
| T-087：511fa46→119f444 | 0 改變 | PASS→REJ 26、REJ→PASS 0，全 mysql 系、含 >18 位整數 |

**檢查**
- load：0.71（跑 test_t089 時）；差分 1.2
- test_t089：8 passed；fly check --fast：通過（2 秒）；未跑完整 fly check（只動 eval/tools、tests、skill 文字，不碰 src）
- 改動檔案：eval/tools/guard_differential*.py（含新 common）、tests/test_t089.py、.flywheel/local/skills/project-rules/SKILL.md、T-082／T-087／T-089 卡（皆在允許路徑內：是）
- merge：rc=0（Already up to date，含 T-089 卡），衝突檔：無；未改 eval/questions.yaml
- 規則 1–11 例外：無（worktree 的 `.venv` 是未追蹤 symlink，不提交）

**資產**：tests/test_t089.py、`guard_differential_common.py`；scratch `T-089-implementer/extract.py`（git archive 抽新舊版成 semantic_mcp_old／semantic_mcp）與 `diffchain.py`（長串語料差分）。

### 獨立驗收（2026-12-06，fly-verifier，唯讀；lead 轉錄）：PASS WITH ISSUES

- 511fa46→119f444 自跑 t037 4000 句：哨兵通過、0 翻轉；同版當新舊 → 退出碼 1「自我檢查失敗」；test_t089 8 passed；範圍在允許路徑
- T89V-1（中→lead 判低）更正：「T-071 前的版本會大聲失敗」只對有哨兵的 t037、t039、guard_differential.py 成立；t038v、t039v、t042v、t042v_b、t047v 的 run_one 會把 AttributeError 吞成 EXC。這五支綁特定舊版本對、不再用於新差分 → 不改程式，規則：**新的 guard 差分一律用有哨兵的 t037／guard_differential.py**（記入 KNOWHOW）
- T89V-2（低）.claude/skills 待下次 fly sync

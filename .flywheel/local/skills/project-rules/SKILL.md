---
name: project-rules
description: 在這個專案擔任 implementer、verifier 或任何被派工的角色時，開工前先讀。列出本專案在 kit 通用規則之外的硬規則：誰不能驗收、guard 差分、計時與負載、PG 隔離、機密檔、提交流程。
---

# project-rules：本專案的硬規則（implementer／verifier 必讀）

> 來源：KNOWHOW.md、DECISIONS.md（D-101、D-105）、T-079，lead 2026-12-06｜狀態：未驗證
> kit 的 agent 定義（`.claude/agents/fly-implementer.md`、`fly-verifier.md`）不支援本地覆寫，所以寫在這裡；派工訊息會叫你先讀這份。

## 規則與檢查方式

| # | 規則 | 怎麼確認自己有做到 |
| --- | --- | --- |
| 1 | **寫的人不驗收**。implementer 不能當同一張卡的 verifier；verifier 不改任何檔案 | 任務單「執行者」與「驗收者」是不同 session／agent |
| 2 | **guard 改動要差分**：動到 SQL 守門（guard）或遮罩的程式，要用舊版與新版對同一批輸入跑差分，列出 REJ→PASS、PASS→REJ 並逐類解釋 | 工具範本 `eval/tools/guard_differential*.py`；舊版快照用 `git show <commit>:<path>` 現抽，不用 scratchpad 舊檔；**差分一律呼叫 `_guard_local`，不要呼叫 `guard()`**（T-071 起 guard() 轉給只載得到新版的工作程序，新舊都會變新版、差分恆為 0；T-089）。工具啟動時用 `guard_differential_common.selfcheck` 的哨兵確認兩版確實不同 |
| 3 | **計時與 fly check 以 load < 6 為準**。紅燈先看 `uptime`；load 高時記錄 load、等降下來或單跑重跑該測試；計時測試量 `time.thread_time` | 結果段寫 `uptime` 與哪一次執行為準（D-105） |
| 4 | **PG 測試名稱隔離**（T-079）：測試建的資料庫／schema／表名要帶唯一字尾，不和其他同時跑的 session 撞 | grep 自己新增的測試，沒有寫死的共用名稱 |
| 5 | **共用 PG `erp_mock`、`saas_mock` 只讀**；要重建先查 `pg_stat_activity` 沒人連線 | 沒有對這兩庫的 DROP／INSERT／UPDATE |
| 6 | **不改 `eval/questions.yaml`**（project.json `paths.protected`） | `git diff --name-only` 不含它 |
| 7 | **不讀 `/root/*_secret`、`/root/sealed`、`/root/score_*.py`**，除非你的角色 skill 明列允許（例 domain-designer 讀自己領域、domain-expert 只讀 truth.md） | 指令紀錄裡沒有這些路徑 |
| 8 | **在 worktree 跑測試要設 `PYTHONPATH=$PWD/src`**，否則 .venv 會測到主 repo 的程式 | 檢查指令前綴 |
| 9 | **檢查一律用 fly**：`python3 .flywheel/bin/flywheel.py check --fast`／`check`；mock 驗收另設 `SEMANTIC_ALLOW_SUPERUSER=1 SEMANTIC_TODAY=2026-12-01` | 結果段貼的是 fly 的輸出 |
| 10 | **提交流程**：見下節 | 結果段寫 merge rc 與衝突檔清單 |
| 11 | **scratchpad 用自己的子目錄**：`<scratchpad>/<任務號>-<角色>/`，不用通用檔名（`notes.md`、`out.json`） | 沒有寫到別人的子目錄 |

## 提交流程（一步一步，不要串成一行）

1. `git status --short`：只 `git add` **自己這張卡的檔案**（逐一列路徑）。不要 `git add -A`、不要用 WIP 自動提交，會把別人還沒提交的檔帶走。
2. `git fetch origin <分支>`，再單獨執行 `git merge FETCH_HEAD`。
3. 檢查 merge 的 rc 與 `git diff --name-only --diff-filter=U`。有衝突先解（LEDGER／DECISIONS 這類只增檔兩邊都保留），確認檔內沒有 `<<<<<<<`。
4. 無衝突才 `git commit`（訊息結尾照 system 給的 Co-Authored-By），再 `git push`。

不要寫 `git merge ... && git add -A ... && git commit`：merge 有衝突時會把衝突標記一起提交（已發生兩次）。

## fly install／sync 之後

fly 每次 install／sync 都會把 `Bash(git push *)` 加回 `.claude/settings.json` 的 `ask`（kit 的預設 P2），蓋掉 D-101「git push 放在 allow」的效果（ask 優先於 allow）。執行 sync 後檢查 `ask` 清單，只留 `Edit(/.flywheel/project.json)`，把 `Bash(git push *)` 拿掉。

## 回報時附上（implementer 結果段／verifier 結論都要）

```
load：<uptime 的 1 分鐘值>（以哪次執行為準）
fly check --fast：<通過／失敗與摘要>
改動檔案：<清單>（皆在允許路徑內：是／否）
merge：rc=<n>，衝突檔：無／<清單>
規則 1–11 例外：無／<哪條、為什麼>
```

案例見 `cases.md`。

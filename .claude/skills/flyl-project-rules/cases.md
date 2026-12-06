# project-rules 案例（2026-12-05～06 實際發生）

## 1. merge 後同一行指令 commit，把衝突標記提交

- 情況：`git merge ... && git add -A .flywheel/state && git commit`，merge 衝突時仍繼續，衝突標記進了 commit（兩次）。
- 做法：merge 單獨跑，看 rc 與 `--diff-filter=U`，無衝突才提交（KNOWHOW 2026-12-06 lead）。

## 2. WIP 自動提交帶走別人的檔

- 情況：多個 session 共用同一個工作目錄，有人用 `git add -A` 或 WIP 自動提交，把別的 session 還在改的檔一起提交。
- 做法：只 add 自己卡上列的路徑；看到 `git status` 有不是自己的變更就不碰。

## 3. 共用 scratchpad 檔名互撞

- 情況：兩個 agent 都寫 scratchpad 根目錄的同名檔（例如答案 JSON、筆記），後寫的蓋掉先寫的，計分拿到錯的檔。
- 做法：每個角色寫 `<scratchpad>/<任務號>-<角色>/`。

## 4. 高負載下計時測試紅燈不是退步（D-105）

- 情況：同時跑 5 個以上 agent，load 到 12（4 核），fly check 的計時測試紅 3 例，單跑全綠。
- 做法：先看 `uptime`；以 load < 6 時的執行為準，結果段寫出依據。

## 5. 不適用：verifier 發現小錯想順手改

- 情況：verifier 看到一個錯字或漏掉的 import。
- 做法：不改，寫進退回原因與最小修正建議（寫的人不驗收，反過來驗收的人也不寫）。

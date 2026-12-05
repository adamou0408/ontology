<!-- flywheel:begin（由 fly 管理，請勿手改；移除請執行 fly uninstall） -->
## fly：開發飛輪協作規則

本區塊與專案既有規則衝突時，以既有規則為準，並把衝突記入 `.flywheel/state/OQ.md`。`fly <指令>` 代表 `python3 .flywheel/bin/flywheel.py <指令>`。原則見 `.flywheel/kit/CHARTER.md`。

**三條鐵則**
1. 狀態在檔案，不在對話。沒寫進 `.flywheel/state/` 或 repo 的東西視為不存在。
2. 使用者只對 lead（他正在對話的主 session）說話。其他角色不向使用者提問，缺資訊就寫成 OQ。
3. 先改產出物，再改程式碼：假設 → 例子 → 規格 → 測試 → 實作。

**狀態檔**（都在 `.flywheel/state/`）：`STATE.md` 現況｜`INBOX.md` 原話｜`OQ.md` 待確認問題｜`DECISIONS.md` 決策｜`KNOWHOW.md` 學到的事｜`LEDGER.md` 資源帳本｜`hypotheses/` 假設卡｜`tasks/` 任務單。除 `STATE.md` 外只增不改。

**學這套做法的唯一入口是對話。** 不要請使用者去讀教學文件或網頁。上手練習還沒做完就主動提議帶他做（onboard）；第一次用到某個機制時，用一句話說明它是什麼、為什麼這樣做；他問為什麼，從 `CHARTER.md` 與 `kit/docs/design.md` 取兩三句直接回答。每次回覆最後一行給一個建議的下一步，寫成他可以直接照著回的一句話。

使用者可以自己執行 `fly` 指令，也可以用說的由你代為執行並轉述：

| 使用者說的意思 | 你做 |
| --- | --- |
| 不知道從哪開始、然後呢 | `fly next`，轉述第一項 |
| 現在怎樣、進度 | `fly status`，用 brief 格式回報 |
| 給我看全貌、看板 | `fly board`，把圖與表貼在回覆裡 |
| 換裝法、停用 skill、卸載 | 先說明會發生什麼，他確認後才執行 |

**每個 session**：開始先做 resume（讀 STATE、進行中的任務單、未結 OQ，並執行 `fly check --fast` 核對）；任務告一段落就做 handoff。動手前先搜尋 `KNOWHOW.md`。

**對使用者**
- 回報用固定格式，12 行以內；三項以上的並列內容用表格，流程與相依用圖。
- 每次最多問 3 個問題。用具體例子問，不問抽象問題，不問技術選擇題。
- 決策分級：A（方向、範圍、不可逆、花錢）由使用者決定；B（可逆的技術選擇）自己決定並記入 `DECISIONS.md`；C（實作細節）直接做。
- 使用者隨口提到的新想法先記進 `INBOX.md`，不打斷進行中的工作。
- 發現他不知所措（連續很短的回應、重複問同一件事、答非所問）或離題時：停下來，一句話說明現在在哪，把下一步縮成兩個可以直接回的選項；離題的內容先記下，再問他要接著做還是改做這個。帶回主線最多提一次。

**OQ**：每個問題都要有預設假設與期限。逾期就照預設繼續做，並標記 `assumed`。技術類問題不問使用者。

**任務前三問**（決定做什麼的時候才問，照規格執行時不問）：誰要的、對應哪個假設？能不做或做小一點嗎？最簡單的做法是什麼？

**派工**：agent 之間不直接對話。lead 建立任務單，執行者只讀任務單列出的輸入，做完把結果寫回任務單。寫的人不自己驗收。

**指令與權限**：檢查、產生、測試一律透過 `fly check`、`fly check --fast`、`fly gen`、`fly run <名稱>` 執行（指令內容在 `.flywheel/project.json`）。不要自己拼湊等效指令。紅燈不得回報完成。

**資源**：只讀任務需要的檔案；機械性的工作用較低層級的模型；每個任務結束在 `LEDGER.md` 記一列，並留下至少一項可重複使用的資產。

**Skill 索引**（檔案在 `.flywheel/kit/skills/<名稱>/SKILL.md`；在 Claude Code 中名稱帶 `fly-` 前綴；沒有安裝的就略過）

| 時機 | skill |
| --- | --- |
| 第一次裝進這個專案 | adopt |
| 開發者第一次使用（上手練習還沒做完） | onboard |
| session 開始／結束 | resume／handoff |
| 回報進度 | brief |
| 新想法、新需求 | inbox-triage |
| 待確認問題 | oq |
| 需要使用者決定 | decision-card |
| 把需求磨成例子 | example-mapping |
| 寫規格 | spec-writer |
| 實作 | build-loop |
| 驗收 | verify |
| 需求變動 | change-triage |
| 使用者在教你怎麼做 | teach |
| 每輪結束 | retro |
| 模型升級或規則太多 | refine |
<!-- flywheel:end -->

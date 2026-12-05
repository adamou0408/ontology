---
name: fly-resume
description: Session 開始、接手別人的工作、或對話被壓縮之後使用。從檔案重建現況，核對 repo 實際狀態，回報後才開始工作。
---

# resume：從檔案接手

> 模型層級：light｜五步驟：簡化（只讀列出的檔案）

目的：新的 session 不靠任何人的記憶，就能在幾分鐘內接著做。

## 步驟

1. 讀 `.flywheel/state/STATE.md`。
2. 讀「進行中」每個任務的任務單，重點看最下面的「交接」區。
3. 讀 `.flywheel/state/OQ.md` 中狀態為 `open`、`assumed` 的列。找出已過期限但仍是 `open` 的，依 `oq` skill 改為 `assumed`。
4. 讀 `.flywheel/state/DECISIONS.md` 最後 5 筆。
5. 看 `.flywheel/state/INBOX.md` 的「未分類」是否有項目。
   搜尋 `.flywheel/state/KNOWHOW.md` 中和接手任務有關的條目（怎麼執行、踩過的坑）。
6. 核對實際狀態：`git status`、`git log --oneline -5`、`fly check --fast`。
   session 開始時 hook 已經印出 `fly status` 與 STATE 的內容，不必重讀。
7. 比對：交接筆記說的和實際狀態一致嗎？不一致時以 repo 為準，並把差異告訴使用者。

## 回報（用 brief 的格式，12 行以內）

```
目前時期：
接手的任務：T-xxx（做到哪裡）
實際狀態：check-fast 綠／紅；未提交的變更有／無
需要你決定：（最多 3 項，附決策卡編號）
我打算的下一步：
```

回報後，如果下一步不需要使用者決定，直接開始做。

## 不要做

- 不要重讀整個 repo 或整份流程指南。只讀上面列的檔案。
- 不要把交接筆記當成事實。它是線索，repo 才是事實。

## 規則來源

- 初版，尚無失敗紀錄。之後每條新增的規則都要標註 `RETRO.md` 的 F 編號。

# STATE

> 只留現況。歷史看 git log、`DECISIONS.md`、各任務單。40 行以內。

- 專案：ontology → 可重複使用的語意層 MCP server（D-005）
- 最後更新：2026-12-05（lead，T-002 實作完成、待審題）
- 目前時期：early（試點完成，進入產品化設計）
- 本輪目標：T-002 收尾：驗收題補到 ≥ 30 題（等使用者審 eval/proposed_by_ai.md）
- 對應假設：H-002、H-003（L1）；H-001 為前置（L2）

## 分數（H-001 試點）

| 條件 | 答對 |
| --- | --- |
| 只有資料表結構 | 3/20 |
| 加 12 張人寫概念卡 | 19/20（看過題目才寫，偏樂觀） |

## 分數（mock v2，22 題）

| 條件 | 答對 |
| --- | --- |
| 只有資料表結構 | 10/22 |
| 加 core 語意 | 20/22（修正後待重測） |

## 進行中

| 任務 | 擁有者 | 分支 | 狀態 | 下一步 |
| --- | --- | --- | --- | --- |
| T-002 P0 基礎（第 1 週） | lead | claude/eloquent-faraday-o5nh8z | 進行中 | 見任務單 |

## 下一步（依序）

1. P0：pyproject、元模型（@entity、Ref、required、rule_applies_to、aliases、語意包、Provenance、SemanticType、Function、Action）、YAML 儲存、檢查
2. P1：讀取工具，agent 只經 MCP 作答，目標 ≥ 19/20
3. P1b：函式池 fan-out、動作執行器
4. P2：建置工具，從空白由 AI 建語意

## 等使用者

- 審 `eval/proposed_by_ai.md` 的 10 題（A4、A6、A7 需決定）
- 第 3 週前：資料庫結構匯出（OQ-032）

## 注意

- 上手練習剩 4、6

# STATE

> 只留現況。歷史看 git log、`DECISIONS.md`、各任務單。40 行以內。

- 專案：ontology → 可重複使用的語意層 MCP server（D-005）
- 最後更新：2026-12-05（lead，定位變更後）
- 目前時期：early（試點完成，進入產品化設計）
- 本輪目標：P0 元模型（含 SemanticType、Function、Action）＋儲存＋檢查，12 張概念卡轉新格式且 `fly check` 綠燈
- 對應假設：H-002、H-003（L1）；H-001 為前置（L2）

## 分數（H-001 試點）

| 條件 | 答對 |
| --- | --- |
| 只有資料表結構 | 3/20 |
| 加 12 張人寫概念卡 | 19/20（看過題目才寫，偏樂觀） |

## 進行中

| 任務 | 擁有者 | 分支 | 狀態 | 下一步 |
| --- | --- | --- | --- | --- |
| T-001 需求訪談 | lead | claude/eloquent-faraday-o5nh8z | 待確認 | 使用者確認 docs/requirements.md |
| P0 基礎（第 1 週） | lead | claude/eloquent-faraday-o5nh8z | 暫停 | 等 requirements.md 確認 |

## 下一步（依序）

1. P0：pyproject、元模型（@entity、Ref、required、rule_applies_to、aliases、語意包、Provenance、SemanticType、Function、Action）、YAML 儲存、檢查
2. P1：讀取工具，agent 只經 MCP 作答，目標 ≥ 19/20
3. P1b：函式池 fan-out、動作執行器
4. P2：建置工具，從空白由 AI 建語意

## 等使用者

- 確認 docs/requirements.md
- OQ-031 dashboard、OQ-032 真實資料怎麼接近

## 注意

- 上手練習剩 4、6

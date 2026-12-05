# STATE

> 只留現況。歷史看 git log、`DECISIONS.md`、各任務單。40 行以內。

- 專案：ontology → 可重複使用的語意層 MCP server（D-005）
- 最後更新：2026-12-05（lead，自主推進到可試用）
- 目前時期：early（試點完成，進入產品化設計）
- 本輪目標：v1 可交給業務部試用：獨立 agent 只經 MCP 作答 35 題 ≥ 90%，每項獨立驗收，fly check 綠燈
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
| 加 core 語意 | 20/22 → 修正後 35/35 |
| 只經 MCP（35 題，看過） | 35/35 |
| 只經 MCP（holdout 15 題，沒看過，第一次） | 13/15（86.7%） |

## 進行中

| 任務 | 擁有者 | 分支 | 狀態 | 下一步 |
| --- | --- | --- | --- | --- |
| T-003 MCP 讀取工具 | implementer | 同上 | 完成；只經 MCP 作答 35/35 | 沒看過的新題（holdout） |
| T-004 函式池 fan-out | implementer | 同上 | 完成 | — |
| T-005 文件語意 | implementer | 同上 | 完成 | 文件工具接到 MCP（T-006） |
| T-006 建置與治理工具 | implementer | merge-t006 | 驗收 PASS WITH ISSUES，修正中（1 高） | 修完合併 |
| holdout 第二批 20 題 | 作答 agent | — | 作答中 | 計分、補缺口 |

## 下一步（依序）

1. P0：pyproject、元模型（@entity、Ref、required、rule_applies_to、aliases、語意包、Provenance、SemanticType、Function、Action）、YAML 儲存、檢查
2. P1：讀取工具，agent 只經 MCP 作答，目標 ≥ 19/20
3. P1b：函式池 fan-out、動作執行器
4. P2：建置工具，從空白由 AI 建語意

## 等使用者

- OQ-033：文件（datasheet、SOP）接進語意層的範圍
- 第 3 週前：資料庫結構匯出（OQ-032）

## 注意

- 上手練習剩 4、6
- mock 已重建（已交數量只在銷貨單確認時回寫，OQ-035）
- 計分改為只用相對 0.5% 誤差（舊的 0.01 絕對誤差會讓比例題放水）

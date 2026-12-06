# analyst-builder 案例

## 1. 建置者看到答案就失效

- 情況：建置者若讀到 truth.md、questions.yaml 或作答紀錄，建出來的語意會「剛好」對題，量到的是記憶不是能力。
- 做法：派工訊息只列「能看」清單；scratchpad 用自己角色的子目錄（見 project-rules），不要和設計者、作答者共用同一個資料夾。

## 2. 第 0 步不算建置者的工作（T-074 追加）

- 情況：空白 package.yaml、授權檔、啟 HTTP server、核可 Source 都需要 steward 權限或檔案操作，MCP 做不到。
- 做法：由 steward 代做並在報告寫明；不要讓 analyst 自己寫 yaml「順便」補。產險建置報告把這些列為「例外（MCP 做不到的檔案操作）」。

## 3. 預期問題（未驗證）：role: analyst 不能 propose

- 情況：src/semantic_mcp/auth.py 的 `ANALYST_EXCLUDED = WRITE_TOOLS`，所以只寫 `role: analyst`＋`propose: [pkg]` 時 propose 會被工具白名單擋掉。
- 做法：授權檔用 `tools:` 白名單（analyst 讀取工具＋propose、update），不給 approve。T-077 試跑時確認，若確實如此，回報為 MCP 角色缺口（analyst 提案需求）。

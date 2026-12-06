# domain-expert 案例

## 1. 同義詞掛錯也會丟分（T-040 I26）

- 情況：「淨已發生」別名掛在錯的指標，MCP 作答 b2 錯一題；之後 expert2 覆核把別名移到 incurred_losses。
- 做法：審核時除了口徑，也要看同義詞是否指向正確指標；別名衝突用 `search` 實際查一次。

## 2. 自己改的不能自己核可

- 情況：作者不可核可自己的提案（docs/deploy.md 第 3 節）；產險 expert 改了 10 處，由 expert2 核可。
- 做法：派工時就準備第二個 steward token；沒有就在回報寫「pending x 筆等第二核可人」，不要換 token 假裝別人。

## 3. 不適用：truth 沒寫的口徑

- 情況：訪談單問到 truth.md 沒定義的規則（例：理賠週期起點）。
- 做法：不要自己發明答案；答「truth 沒寫」，維持建置者做法並標「未確認」，由 lead 決定要不要補 truth。

## 案例：T-074 財務（2026-12-06）— 專家沒有修正權

- 現象：授權檔 expert 的 propose 是空的、package.yaml approvers 只有 expert；專家第一次 update 就被拒，修改 0/20，16 次修正只能寫進紀錄
- 專家想自己改授權檔被權限檢查擋下（正確：角色不能自己擴權）
- 修正：第 0 步由 lead 在派工**前**建好：expert `propose: [<包>]`＋`approve: [<包>]`，另設第二核可人 expert2（只 approve），兩人都寫進 package.yaml approvers；專家修過的物件由 expert2 核可（作者不能自核）

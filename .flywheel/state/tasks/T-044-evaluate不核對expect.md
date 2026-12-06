# T-044 evaluate 不核對 expect；鑑別力訊息誤導（產險專家審核發現）

- 誰要的：lead（T-040 專家審核回報，examples/insurance/runs/expert-log.md）；對應 H-002（語意層可驗收）
- 擁有者：新 session（舊 session 不改 src）
- 能做小一點嗎：只做 1 即可上線；2 是訊息文字
- 輸入：src/semantic_mcp/governance.py（evaluate）、examples/*/eval/expert.yaml（都有 expect 欄位）、expert-log.md「工具問題」段
- 允許路徑：src/semantic_mcp/**、tests/test_t044.py（新）、docs/semantic-guide.md、本卡結果段

## 重現
1. 把 examples/insurance/eval/expert.yaml 的 E01 `expect` 改成 `'1'`，用 SEMANTIC_EVAL 指到該檔跑 evaluate，仍回 13/13 綠。src/ 內沒有任何地方讀 `expect`。
2. builder.yaml 的 B04、B06 在專家依正式口徑改了語意後，gold SQL 還是舊口徑（B04 應 21,849,827 而非 21,849,778；B06 應 11,910 而非 11,758），evaluate 仍全綠——evaluate 只看「gold 跑得出、含規則片段、gold≠naive」，不看語意物件 compute 的結果是否等於 gold/expect。
3. gold 與 naive 差距 < 0.5% 容差時訊息寫「gold 與 naive 結果相同」，實際不同（E10 差 0.24%）。

## 完成條件
- [ ] 1（中）題目有 `expect` 時，evaluate 比對 gold 結果與 expect（數值容差同既有規則），不符則該題紅並說明
- [ ] 1b（低，可選）題目 `uses` 單一指標時，比對 compute 結果與 gold，不符則警告（語意改了但題目沒跟上）
- [ ] 2（低）容差內的訊息改成「gold 與 naive 差距 x% 小於容差 0.5%，鑑別力不足」
- [ ] 既有 4 個語意包 evaluate 仍綠（若因 expect 不符變紅，列出並修題目，不放寬）；fly check 綠

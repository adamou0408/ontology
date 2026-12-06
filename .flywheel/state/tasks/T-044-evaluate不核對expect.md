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
- [x] 1（中）題目有 `expect` 時，evaluate 比對 gold 結果與 expect（數值容差同既有規則），不符則該題紅並說明
- [ ] 1b（低，可選；未做，見結果）題目 `uses` 單一指標時，比對 compute 結果與 gold，不符則警告（語意改了但題目沒跟上）
- [x] 2（低）容差內的訊息改成「gold 與 naive 差距 x% 小於容差 0.5%，鑑別力不足」
- [x] 既有 4 個語意包 evaluate 仍綠（若因 expect 不符變紅，列出並修題目，不放寬）；fly check 綠

## 結果（實作者，2026-12-06）

- 1：`evaluation.check_questions` 在題目有 `expect` 時比對 gold 結果（`expect_problem`：多值用「 / 」分隔，依列攤平依序比；多列結果再試不計順序；數字用 `same`，相對 0.5%）。不符 → gold_problems 一條＋`evaluate` 該題 failing（ok=False），`check` CLI 同樣紅。重現（產險 E01 expect 改 '1'）：13/13 → 12/13、gold_ok=false，訊息「gold 結果 329552181 與題目的 expect 1 不符…」。
- 2：`no_discrimination`：容差內寫「gold 與 naive 差距 0.24% 小於容差 0.5%，鑑別力不足（gold …、naive …）」；完全相同照舊「結果相同」。容差改用常數 `TOLERANCE`（same 共用）。
- 順手：缺 naive 的題只回「缺 naive」，不再多一條 `SQL 錯誤："…"`（原本拿 KeyError 'naive' 去跑）。
- 1b 未做：題目沒有可機械取得的 compute 參數（期間、篩選都寫在 gold 的 WHERE 裡），從 `uses` 單一指標推 compute 呼叫只能猜；要做需先定題目欄位（例如選填 `compute: {metric, from, to, filters}`）——屬題目格式變更，留給 lead 決定是否開卡。
- 既有語意包 evaluate（builder／expert）：clinic 0/0、23/23；factory 1/1、16/16；saas 19/19、15/15；insurance 16/16、13/13；全部 gold_ok。expect 共 28 題（insurance 13、saas 15）全部相符，沒有因 expect 變紅的題。
- 題目檔修正（examples/*/eval，未動 eval/questions.yaml）：
  - factory builder.yaml B01、saas builder.yaml B01：冒煙題缺 naive（gold_ok=false 的原因）。補 naive＝套用業務排除的讀錯題：factory `COUNT(*) FROM bg WHERE zf <> 'Y'`（8846 vs 8723，差 1.4%）；saas `COUNT(*) FROM accounts WHERE NOT is_test`（2702 vs 2655，差 1.7%）。
  - 產險 builder.yaml B04、B06：本分支已是新口徑（expert2 第二輪已改，21,849,827／11,910），不需再改；builder.yaml 無 expect 欄位。
- 測試：tests/test_t044.py 8 例；文件：docs/semantic-guide.md §5 加 `expect` 說明。
- fly check（SEMANTIC_TODAY=2026-12-01）：通過，8484 passed、6 skipped、25 xfailed。產險以 build_insurance.py 建在 scratchpad（policy.db）＋PG 庫 insure_claims_t044（自建，可刪）。

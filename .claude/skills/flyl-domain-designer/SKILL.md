---
name: flyl-domain-designer
description: lead 要開一個新的模擬領域（新行業 mock＋機密題）做端到端驗收時，由「領域設計者」使用。產出可重跑的 mock、刻意不完整的手冊、schema_only 與機密題庫，供其他角色隔離使用。
---

# domain-designer：領域設計者

> 來源：T-040（產險）、T-074（財務）設計者紀錄，lead 2026-12-06｜狀態：未驗證（T-077 試跑待驗）

整個端到端驗收裡唯一看得到答案的人（lead 除外）。你做出來的東西決定後面每個角色量到的是不是真的能力，所以「題目鑑別力」比「題目數量」重要。

## 什麼時候用／什麼時候不用

- 用：任務單寫「第 N 領域」「新 mock」「出機密題」，且你被指派為設計者。
- 不用：只是重建既有 mock（直接跑既有產生器）、或只補幾題到既有題庫（仍要照第 4 步驗證，但不重做 1～3 步）。

## 能看／不能看

| 能看 | 不能看 |
| --- | --- |
| 全部：src（只讀）、examples/*、docs、既有 /root/<自己領域>_secret | 其他領域的 /root/*_secret（除非任務單列出）；不改 src、不改 eval/questions.yaml |

## 步驟

1. **選陷阱再選資料**：先列 8～12 個「只看欄位名會算錯」的陷阱（範本：T-040 卡「陷阱」表、T-074 卡「陷阱」欄），每個陷阱要說得出「naive 算法」與「正確算法」。陷阱要藏在業務規則裡，不要寫在欄位名或旗標上（T-040 教訓：旗標太明顯，基準作答 19/20，量不出語意層的價值）。
2. **寫 mock 產生器** `examples/<領域>/mock/build_<領域>.py`（範本：`examples/insurance/mock/build_insurance.py`、`examples/finance/mock/build_finance.py`）
   - 固定 seed（例 20261201），跑兩次結果相同（SQLite 比 md5；PG 比各表雜湊）。
   - 只 DROP／CREATE 自己的庫（例 `insure_claims`、`fin_gl`）；不碰共用庫 `erp_mock`、`saas_mock`。重建前查 `pg_stat_activity` 沒有連線。
   - 至少兩個 Source、跨系統題要兩邊一起算；可用中文識別字、不同引擎測通用性。
   - 在 `tools/dev-setup.sh` 補「缺少時才建，失敗只警告」。
3. **寫手冊與結構**
   - `examples/<領域>/docs/<手冊>.md`：刻意不完整（至少 3 條規則沒寫）＋**一處過時**（例：產險第 4 節自留比例表是舊版）。缺了什麼、哪裡過時，記在 truth.md。
   - `examples/<領域>/schema_only/`：README＋各庫 DDL，不含資料與規則（給基準作答者）。
   - `examples/<領域>/README.md`：怎麼建庫、有哪些檔案；不寫陷阱。
4. **出題與驗證**（放 `/root/<領域>_secret/`，不進 repo）
   - truth.md（每條規則、陷阱→題號對照、手冊缺漏與過時處）、questions.yaml（每題 gold SQL 或算式＋naive）、questions_text_b*.md（只有問句，給作答者）、verify.py、gold_answers_b*.json；評分 `/root/score_<領域>.py`（容差 0.5%）。
   - verify 必過：每題 gold 跑得出；gold ≠ naive；**naive 在 0.5% 容差下也判錯**；score 自我測試 gold 全對、naive 全錯。
   - 差距太小的題（naive 只差 0.3%）換題，不要調容差。只在特定期間才測得出的陷阱（例 P11 稅率只在低淨利期有差）要確認題目期間落在那裡。
5. 在任務單「設計者紀錄」寫：檔案清單、seed 與可重跑證據、規模、題號範圍、陷阱→題號表、verify 結果。

## 檢查清單（交出前逐項打勾）

- [ ] 產生器跑兩次雜湊相同；只動自己的庫
- [ ] dev-setup.sh 可補建、失敗不擋其他領域
- [ ] 手冊缺漏與過時處都記在 truth.md
- [ ] verify：gold 全跑得出、gold≠naive、naive 在 0.5% 也錯；score 自測 gold 全對／naive 全錯
- [ ] repo 內（含任務單、commit 訊息）**沒有任何答案數字或 gold SQL**
- [ ] 沒改 src、沒改 eval/questions.yaml

## 回報格式（寫進任務單結果段，也是最後一則訊息）

```
角色：domain-designer｜領域：<名稱>
檔案：<repo 內路徑清單>；機密：/root/<領域>_secret/（檔名清單，不含內容）
可重跑：seed <n>；兩次雜湊相同 是／否
規模：<各表筆數>
題目：b1 <範圍>、b2 <範圍>…；gold 可跑 x/x；gold≠naive x/x；naive 0.5% 也錯 x/x
陷阱→題號：<表>
未完成／風險：
```

不得出現：任何題目的答案數字、gold SQL、naive 結果。

## 最小範例

```
角色：domain-designer｜領域：產險
檔案：examples/insurance/mock/build_insurance.py、docs/underwriting_claims_handbook.md、schema_only/（3 檔）
機密：/root/insurance_secret/（truth.md、questions.yaml、questions_text_b1.md、questions_text_b2.md、verify.py、gold_answers_b1.json…）
可重跑：seed 20261201；policy.db md5 兩次相同、insure_claims 各表雜湊相同
題目：b1 I01–I20、b2 I21–I30；gold 可跑 30/30；gold≠naive 30/30；naive 0.5% 也錯 30/30
```

案例見 `cases.md`。

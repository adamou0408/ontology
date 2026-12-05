# T-016：compute 第二輪修正（T-011 驗收 V-01..V-09）

- 狀態：進行中
- 執行角色：implementer
- 擁有者：lead 派工（agent）
- 分支：claude/eloquent-faraday-o5nh8z（在自己的 worktree 做，完成後合併）
- 追溯：T-011 驗收 eval/runs/2026-12-05-t011-verify.md；D-033、D-037、D-038

## 目標

compute 在核可、可見性、基數、遮罩、compare 對齊上與 query 一致，T-011 驗收的 11 個 strict xfail 轉為通過。

## 輸入（只讀這些）

- eval/runs/2026-12-05-t011-verify.md
- tests/test_t011_verify.py
- src/semantic_mcp/compute.py、src/semantic_mcp/server.py（compute 工具部分）、src/semantic_mcp/sources.py（遮罩）
- docs/semantic-guide.md（compute 慣例段）

## 允許修改的路徑

- src/semantic_mcp/compute.py、src/semantic_mcp/server.py 中 compute 相關、tests/test_compute.py、tests/test_t011_verify.py（只移除已修好項目的 xfail 標記，不改斷言）、docs/semantic-guide.md compute 段

## 完成條件

- [ ] V-01：只有目標欄位等於目標表 key 才沿 n-1 走；否則拒絕並說明
- [ ] V-02/V-03：compute 要求 Source 已核可；全名參照受 imports 可見性限制（含 ratio_to）
- [ ] V-04：機密／個資欄位不能當 filter（或只允許 =，B 級自決並記 DECISIONS）
- [ ] V-06：compare＋時間分組要嘛以偏移對齊，要嘛明確拒絕
- [ ] V-07：遮罩只看維度欄，不遮指標值（值欄機密時另行判斷，記 DECISIONS）
- [ ] V-08：PG 上 metric CTE 不被 materialize（各用各的或 NOT MATERIALIZED）
- [ ] V-05、V-09：參數型別錯誤與對不到代碼的 filter 回可讀錯誤
- [ ] `fly check` 通過

## 建議的模型層級

- strong

## 不做的事

- 不改 query 的安全規則（T-015 在做）；不改語意檔

---

## 結果（執行者填寫）


執行者：implementer（worktree，從 5e95639 分出）。

| 項目 | 做法 | 驗證 |
| --- | --- | --- |
| V-01 | 沿關聯走時，目的端欄位要剛好等於目的表 `keys`；不是就跳過，原因寫進 `list_dimensions.problems`，「到不了」錯誤也附 problems | verify 測試轉過；core 指標沒有任何關聯被跳過 |
| V-02 | `Computer.metric` 要求 Source `status: approved`（訊息與 query 一致） | verify 轉過 |
| V-03 | 拿掉 `ref in store.objects` 退回；全名只經 `store.resolve`（受 imports 限制），ratio_to 同路徑 | verify 轉過 |
| V-04 | 機密／個資維度（欄位 sensitivity，或指標輸出欄血緣）一律不能當篩選，任何 op 都拒絕 | verify＋test_compute 新測試 |
| V-05 | top／limit 要整數、group_by／via 要字串清單、order 要字串、metric 要字串，否則 ComputeError | verify＋新測試 |
| V-06 | compare＋時間分組：比較期桶位依順序對齊本期（CASE 對照），回應附 `compare_buckets`；桶位數不同或期間無界就拒絕 | test_compute 新測試（手算 gold）；verify 斷言見下方問題 |
| V-07 | 遮罩移到 compute.py，只看維度欄（含 `_label`）；指標值不遮，若源自機密欄在 applied 註明 | verify（core unshipped_amount）轉過 |
| V-08 | 每次使用各給一份指標 CTE（m1、m1_cmp、m1_g{i}、m2、m2_cmp），各只被引用一次，PG 內聯 | verify EXPLAIN 轉過 |
| V-09 | 代碼欄位用 =／!=／in／not_in 對不到代碼、名稱、同義詞時報錯並附 `valid_codes`；範圍 op 不檢查 | verify＋新測試 |

B 級決策（請 lead 編號記入 DECISIONS.md）：
1. V-04 機密／個資維度完全不能當篩選（連 `=` 也不行）：`=`／`in` 也能逐值列舉，只開 `=` 擋不住。
2. V-07 指標值即使源自機密欄位也不遮（依 D-034 彙總可查），只在 applied 註明；與 query 的 SUM 規則一致。
3. V-06 選「依順序對齊」而非拒絕；兩期桶位數不同（例如 11 月對 10 月依 day）就拒絕，不做部分對齊。
4. V-01 不信任宣告：目的端非鍵的關聯直接略過並列在 problems，不嘗試去重。
5. 遮罩邏輯從 server.compute 移到 compute.py（server 端只剩轉呼叫），依維度判斷而非依結果欄名比對。

未完全轉過的項目（需 lead／verifier 處理）：
- `test_compare_with_time_grouping_aligns_or_refuses` 仍是 strict xfail（已更新 reason）。對齊已實作且正確：2026Q3 對 Q2 逐月為 (35,70)(5,0)(70,20)；2026-05 只有 ok='N' 的單，比較值本來就是 0，但斷言要求兩期都非 0。依任務單不改斷言，建議 verifier 改成比對手寫 gold。其餘 10 個 xfail 已移除並通過。

修改的檔案：src/semantic_mcp/compute.py、src/semantic_mcp/server.py（compute 方法縮成轉呼叫）、tests/test_compute.py（+2 測試）、tests/test_t011_verify.py（移除 10 個 xfail 標記、更新 1 個 reason）、docs/semantic-guide.md（compute 段）。

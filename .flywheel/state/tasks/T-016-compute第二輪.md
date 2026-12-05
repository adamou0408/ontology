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


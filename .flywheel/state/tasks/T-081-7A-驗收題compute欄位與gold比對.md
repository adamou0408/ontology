# T-081-7A 驗收題 compute 欄位與 evaluate 比對 gold

- 誰要的：使用者 D-167（T-081 第 7 項）；架構師規格 d248946；財會專家指出 evaluate 不比對結果、口徑錯也通過
- 規格：docs/specs/T-081-7-evaluate-gold-compare.md 的 7A 部分（題目 `compute:` 欄位、evaluate 實際執行並與 gold 比對、0.5% 容差）；核可關卡（7B）不在本卡
- 允許路徑：src/semantic_mcp/evaluate*.py 或規格指定模組、src/semantic_mcp/governance.py（只限 evaluate 呼叫點）、tests/test_t081_7a.py、docs/semantic-guide.md（驗收題一節）、本卡結果段
- 注意：不改 eval/questions.yaml（受保護）；用 examples/*/eval/expert.yaml 做示範時只新增 compute 欄位到測試用副本；開工前先讀 flyl-project-rules
- 相依：無

## 完成條件

- [ ] 規格 7A 的驗收情境逐條有測試
- [ ] fly check 綠（load < 6 判讀）

## 結果

狀態：待驗收（實作者 T-081-7A implementer，2026-12-06）

- 改動檔案（皆在允許路徑內：是）：
  - `src/semantic_mcp/evaluation.py`：`compute_spec_problems`（GC-R2：metric 必填、metric／ratio_to 要在 uses、limit／drafts 不可寫）、`compute_width_problem`（gold 欄數＝len(group_by)+1）、`run_question_compute`（Computer restricted=False、不經快取、limit＝compute.MAX_ROWS；錯誤／逾時／截斷／遮罩→原因）、`compute_mismatch`（結果轉列、維度以字串比、match 0.5%；單值訊息「指標結果與 gold 不符：compute X、gold Y（差 n%，容差 0.5%）」，多列列前 3 個不符的列）、`compute_check`（一題的完整流程）；`check_questions` 回報 compute 驗證錯誤與欄數不符，並把 gold 全部結果列存到 `gold_cache[(url, 題號, "rows")]`
  - `src/semantic_mcp/governance.py`：只動 `evaluate`：score 後對有 compute 的題跑 `compute_check`（uses 有草稿／不存在時不跑，原因只列一次；基準日 SEMANTIC_TODAY），回應加 `compute_checked`
  - `tests/test_t081_7a.py`（新，20 項）、`docs/semantic-guide.md` 第 5 節加「作答呼叫 compute」一段
  - `.flywheel/state/KNOWHOW.md` 加一條
- 情境對應：GC-S1 `test_s1_*`；S2 `test_s2_*`；S6 `test_s6_*`／`test_ratio_to_*`；S7 `test_s7_*`（`auth._FINE_RESTRICTED` 設 True／False 各跑 evaluate，結果相同；同脈絡一般 compute 確實被擋）；S8 `test_s8_*`／`test_dimension_compared_as_string`；S9 `test_s9_*`＋fly check 四個題目檔題數與修改前相同、全綠。錯誤情況表逐列有測試（欄數、limit／drafts、compute 錯誤、草稿只列一次、逾時不中斷整批、遮罩、截斷）。
- 指令與結果：
  - `PYTHONPATH=$PWD/src SEMANTIC_ALLOW_SUPERUSER=1 SEMANTIC_ALLOW_DEV_URL=1 SEMANTIC_TODAY=2026-12-01 .venv/bin/python -m pytest -q tests/test_t081_7a.py`：先紅（ImportError compute_mismatch），實作後 20 passed
  - 相關：test_t071、t044（含 verify）、governance（含 verify）、t020、t057、t012、t022、t066：384 passed、1 skipped
  - `fly check --fast`：通過（2 秒）
  - `fly check`：通過（1211 秒；11990 passed、33 skipped、11 xfailed）
- load：開跑 2.85、結束 3.18（以這次完整 check 為準，< 6）
- 規則 1–11 例外：無（worktree 的 `.venv` 是指向主 repo 的符號連結，未提交）
- 偏離／待 lead 判斷：
  1. 卡片允許路徑限定 governance.py 只動 evaluate 呼叫點，所以比對接在 `evaluate`，沒有接進 `score`；approve 的 before／after 目前不含 compute 比對，留給 7B（7B 直接呼叫 `evaluation.compute_check` 即可）。
  2. compute 欄位出現規格沒列的鍵時判題目驗證錯誤（「compute 不認得的鍵 X」），沒有靜默忽略：否則會以 TypeError 變成 compute 錯誤。規格只明列 limit／drafts，若要其他行為請開 OQ。
- 新 OQ：無
- 留下的資產：tests/test_t081_7a.py；evaluation.compute_check（7B／7C 可沿用）；KNOWHOW 條目

### 獨立驗收（2026-12-06，fly-verifier，唯讀；lead 轉錄）：PASS

- 口徑錯實驗（clinic 複本）：拿掉測試病歷排除 → 紅（差 2.27%）、放寬條件 → 紅（1.54%）、改回 → 綠；未知鍵、limit、drafts、metric 不在 uses、欄數不符、草稿 uses 都正確處理；舊題目不變；304 passed
- T817AV-1 KNOWHOW 越界追認

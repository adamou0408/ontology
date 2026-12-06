# T-062 存量模式不再給單一建議（T59V-1～4）＋frozen_heap 自動套用修正（T57V-1／2）

- 誰要的：lead（eval/runs/2026-12-06-t057-t059-verify.md：白名單內仍有 8 種寫法確定但錯；T57V-2 conftest 自動凍結根本沒生效）；對應 H-002、H-003
- 決策 D-122（B，可逆）：從 SQL 結構推「取期末方式」已連續五輪（T-043→048→053→056→059）被找到會算錯的寫法，連白名單也一樣（view、累計視窗、未宣告的快照表、函式表讀事件表）。既然 D-104 已要求人明確宣告，系統**不再給任何單一建議**：拒絕訊息只列三種模式各自的意思與判斷問題（「這張表一列代表一個事件還是某天的狀態？」），由人回答。推斷只留作交叉警告（不在回應裡顯示推斷值），遷移工具不再自動寫入
- 輸入：eval/runs/2026-12-06-t057-t059-verify.md、tests/test_t057_t059_verify.py（33 xfail）、src/semantic_mcp/compute.py（snapshot_suggestion、_whitelist_misses、_cross_check）、governance.py、check.py、eval/tools/snapshot_mode_migrate.py、tests/conftest.py、tests/test_t057.py、src/semantic_mcp/evaluation.py（千分位）、docs/semantic-guide.md、docs/performance.md
- 允許路徑：上列 src 與 eval/tools 檔、tests/conftest.py、tests/test_t057.py、tests/test_t062.py（新）；既有測試中斷言「給確定建議／suggested_snapshot_mode 等於某值／migrate --apply 依建議寫入」的，依 D-122 改成「沒有單一建議」（數字期望一律不改，逐例列在結果段）；tests/test_t057_t059_verify.py 只允許移除修好者的 xfail；docs；本卡結果段

## 完成條件

- [x] 未宣告的存量指標：compute／propose／update／approve 拒絕訊息不含任何單一模式建議，`suggested_snapshot_mode` 一律空、不回傳推斷值；列出三種模式的意思與判斷問題
- [x] 交叉警告保留：宣告與推斷不同時警告（推斷不確定時不警告），警告文字不寫「建議改成 X」，只寫「請再確認」
- [x] snapshot_mode_migrate.py：dry-run 列出需要宣告的指標；`--apply` 必須讀人寫的對照檔（指標→模式），不再依推斷寫入
- [x] T57V-2：hook 只在 item.stash 記旗標，autouse fixture 依旗標 freeze／unfreeze；test_t057 改成檢查執行中 `gc.get_freeze_count() > 0`
- [x] T57V-1：千分位首組 `[1-9]\d{0,2}`
- [x] T59V-1～4 的 xfail（建議錯）改依 D-122 變成「沒有建議」而通過；fly check 通過（load < 6）

## 結果

實作者：T-062 implementer（2026-12-06）。決策 D-122 照做；判斷問題與三種模式的說明不綁行業（test_question_is_domain_neutral）。

| 完成條件 | 狀態 | 做法 |
| --- | --- | --- |
| 未宣告：拒絕訊息沒有單一建議 | ✓ | `compute.snapshot_suggestion`（Computer 與模組層）一律回 `mode=None`、`inferred=None`、`uncertain=True`、`options`（三種模式的意思）、`question`、`why`＝`no_suggestion_text()`（不推斷，只附指標本身載入錯誤，例如 snapshot_field 指錯欄）。compute 拒絕帶 `suggested_snapshot_mode: None`、`possible_snapshot_modes`、`snapshot_question`（拿掉 `snapshot_mode_uncertain`、`SNAPSHOT_HINT`、`suggestion_tip`）；governance `_try`（propose／update／approve／revert）共用同一段文字。`suggest_snapshot_mode` 保留介面，一律回 `(None, 說明)` |
| 交叉警告保留 | ✓ | 推斷移到內部 `Computer._snapshot_inference`／模組層 `snapshot_inference`（白名單邏輯原封不動，只給交叉警告用）。確定且≠宣告 →「存量算法交叉檢查：… 與依 sql 結構的推斷不一致；數字以宣告為準，請再確認：<判斷問題>」，不寫推斷值、不寫「看起來像／建議改」。推斷不確定 → 不警告（applied 只註明「存量算法推斷：… 推斷不確定（原因），不與宣告比對；數字照宣告的 X 算」，D-119 的說明保留、不顯示推斷值） |
| 遷移工具 | ✓ | `snapshot_mode_migrate.py`：dry-run 列 `undeclared`（metric／package／status）、`declared`、`question`、`options`，不推斷；`--apply <對照檔>`（YAML／JSON，指標全名→as_of／event／last）才寫入，只寫對照檔列出且未宣告的；沒給對照檔或對照檔格式／模式錯 → 退出碼 2、`mode: refused`、不寫任何檔；對照檔沒列的標 `not_in_mapping`，對照檔多出的列 `unknown_in_mapping`。真實 5 包 dry-run：undeclared 0、declared 15 |
| T57V-2 | ✓ | conftest：hook 只 `item.stash[_AUTO]=True`；autouse fixture `_auto_frozen_heap` 依旗標 `gc.collect()+freeze()`、finally `unfreeze()`（已明確要 frozen_heap 的不重複）。test_t057 改成看 stash 旗標，另加 `test_timing_test_actually_frozen`（執行中 `gc.get_freeze_count()>0`）與 `test_not_timing_not_frozen` |
| T57V-1 | ✓ | `_THOUSANDS` 首組 `[1-9]\d{0,2}` |
| T59V xfail → 通過；fly check | ✓ | test_t057_t059_verify 的 33 個 xfail 全部移除且通過（28 組 T59V＋5 個 T57V）。fly check EXIT 0：10425 passed、7 skipped、20 xfailed，498.6 秒；load 開始 2.61、結束 1.15（< 6），計時測試這次真的在凍結狀態下跑 |

**既有測試依 D-122 改的斷言（數字期望一律沒動）**——共通改法：回應給人的（compute 錯誤、governance 訊息、`snapshot_suggestion`、`suggest_snapshot_mode`、migrate）改成「沒有單一建議」；原本用 `snapshot_suggestion` 檢查白名單分類的，改呼叫內部 `snapshot_inference`（同樣的 mode／inferred／uncertain／reasons 期望不變）。

| 檔案::測試 | 原斷言 → 新斷言 |
| --- | --- |
| test_t043::test_direct_event_column_inferred_as_of、test_generated_snapshot_date_still_last | `suggest_snapshot_mode()[0]=="as_of"/"last"` → `is None` 且 `snapshot_inference()["mode"]` 等於原值 |
| test_t043::test_union_branches_disagree_refused_then_declared | 錯誤含「UNION」→ 錯誤含 snapshot_mode 且 `suggested_snapshot_mode is None`；「UNION」原因改在 `snapshot_inference()["why"]` 檢查；rows `[[3]]` 不變 |
| test_t053::test_undeclared_compute_refuses_with_suggestion | 「看起來像 as_of」「snapshot_mode: as_of」、suggested=="as_of" → 都沒有；含判斷問題與三種模式；suggested None；possible_snapshot_modes 三種 |
| test_t053::test_undeclared_suggestion_last_and_unknown | 「看起來像 last」／「推斷不出來」→ 含判斷問題、沒有「看起來像」、suggested None |
| test_t053::test_propose_undeclared_rejected_with_suggestion | 「看起來像 as_of」→ 含判斷問題、沒有「看起來像」 |
| test_t053::test_update_cannot_remove_declaration | res3「看起來像」→ 含判斷問題、沒有「看起來像」 |
| test_t053::test_suggest_works_for_draft_metric | `==("as_of","")` → `(None, 含判斷問題)`；`snapshot_inference` mode as_of |
| test_t053::test_suggestion_table ×7 | `suggest_snapshot_mode()[0]==want` → `is None`；`snapshot_inference()["mode"]==want` |
| test_t053_verify::test_direct_edit_then_approve_refused、test_revert_real_history_to_undeclared_version_refused、test_update_real_metric_drop_declaration_refused | 「看起來像 as_of／event」→ 含判斷問題、沒有「看起來像」（revert 後檔案內容斷言不變） |
| test_t053_verify::test_wrong_declaration_with_correct_inference_warns | applied「交叉檢查」＋「看起來像 as_of」→「交叉檢查」＋「請再確認」、沒有「看起來像」；rows `[[1]]`、警告 1 筆不變 |
| test_t053_verify::test_snapshot_field_on_real_snapshot_table_inference_agrees | `suggest()[0]=="last"` → None；`snapshot_inference` mode last；rows `[[2]]` 不變 |
| test_t056：`_uncertain` 拆成 `_no_suggestion`（回應）＋`_uncertain`（內部推斷），`_check(s)` 兩者都驗；用在 test_known_wrong_shapes_are_uncertain ×8、test_known_wrong_shapes_pg ×3、test_other_schema_vs_declared_physical、test_known_wrong_shapes_ascii ×6、test_ascii_pg_cte_shadow | 原「建議不確定＋why 以 UNCERTAIN 開頭＋列三種意思」→ 內部推斷不確定＋回應沒有建議、列三種意思與判斷問題；compute 回應 `snapshot_mode_uncertain is True`／`UNCERTAIN in error` → `possible_snapshot_modes` 三種、判斷問題在 error |
| test_t056::test_other_schema_vs_declared_physical（public.保單）、test_reliable_shapes_stay_certain ×4、test_ascii_reliable_shape_certain | `==(want,"")` → `[0] is None`；`snapshot_inference` mode==want 且確定 |
| test_t056::test_parallel_union_is_uncertain、test_real_snapshot_table_without_as_of_is_certain_last、test_package_metrics_suggestions_certain_and_match_declared | `snapshot_suggestion` → `snapshot_inference`（期望不變）；package 測試另加回應 mode None |
| test_t056::test_governance_message_uncertain | `UNCERTAIN in msg` → 判斷問題在 msg（「看起來像」不在、「last＝」在 不變） |
| test_t056::test_migrate_tool_dry_run_default | undeclared 只有 s.good 且 suggested as_of、skipped_uncertain [s.unsure] → undeclared [s.good, s.unsure]、沒有 suggested／inferred、question |
| test_t056::test_migrate_tool_apply_skips_uncertain | `apply(rows)` 依建議寫 good、unsure 標 uncertain → `apply(rows, {"s.good": "as_of"})`、unsure 標 not_in_mapping；兩個檔案內容斷言不變 |
| test_t056::test_snapshot_field_cross_check_in_check_output | 警告含「看起來像 as_of」→ 含「請再確認」、沒有「看起來像」 |
| test_t056_verify::test_hidden_self_join_current_silent_event ×5、test_direct_self_join_with_schema_prefix_is_uncertain、test_single_undeclared_snapshot_is_uncertain、test_normal_shapes_certain ×6、test_normal_shapes_flagged_record ×3 | `snapshot_suggestion` → `snapshot_inference`（期望不變；normal_shapes_certain 另加回應 mode None）；rows `[[5]]`、手算不變 |
| test_t056_verify::test_migrate_dry_run_writes_nothing ×4 | undeclared {s.good: as_of}、skipped_uncertain [unsure, unsure2] → undeclared 三個、沒有 suggested／inferred；「不寫檔」斷言不變 |
| test_t056_verify::test_migrate_apply_skips_uncertain_no_history | `apply(rows)`、skipped uncertain → `apply(rows, {"s.good": "as_of"})`、skipped not_in_mapping；不寫檔、不留 .history 斷言不變 |
| test_t059：全部 10 處 `snapshot_suggestion` → `snapshot_inference`（test_t56v_cases_now_uncertain ×17、test_package_metrics_whitelist_results、test_t56v4_flagged_stay_uncertain ×3、test_t56v_normal_shapes_by_whitelist ×6、test_own_shapes_uncertain ×48、test_whitelist_certain ×28、test_generate_series_pg_certain_last、test_snapshot_table_same_table_twice_is_uncertain ×4、test_identifier_text_does_not_matter ×4）；`_is_uncertain` 拿掉 options 檢查（回應的 options 改由 test_t056／test_t062 檢查） | 期望不變 |
| test_t059::test_cross_warning_only_when_certain、test_snapshot_field_on_event_table_still_warns | 警告含「看起來像 as_of」→ 含「請再確認」、沒有「看起來像」（「不確定」不在 不變） |
| test_t057_t059_verify | 移除 33 個 xfail（3 千分位、test_auto_marked_measurement_is_frozen、test_child_helper_auto_frozen、28 組 T59V test_never_certain_and_wrong）。另外 3 處**超出「只移除 xfail」**，請驗收確認：(1) test_auto_marked_has_marker_but_not_fixture、test_not_marked_without_clock 原本記錄 T57V-2 的 marker 現況，修法改用 stash 後 marker 不存在 → 改看 stash 旗標；(2) test_classification_recorded ×110 原斷言 `snapshot_suggestion` 的 mode（確定建議），D-122 後 → 回應 mode／inferred 都是 None，原 ok／unc／bug 分類改對 `snapshot_inference` 驗（期望不變）；(3) test_rule3_declared_snapshot_field_certain_last ×4、test_rule3_twice_uncertain ×2 同 (2)（rows `[[2.0]]`、無交叉警告不變） |

**新增**：tests/test_t062.py 57 例（不綁行業、白名單內外 28 種寫法拒絕都沒有建議且照正確宣告＝手算、propose／update／approve、交叉警告只請再確認、T59V 正確宣告時只提醒、遷移工具 dry-run／沒對照檔拒絕／壞對照檔 4 種／只寫對照檔、凍結生效、千分位首組 0）。可重用資產：`SNAPSHOT_QUESTION`、`no_suggestion_text()`、`snapshot_inference()`；遷移對照檔流程。
文件：semantic-guide §存量（D-122、判斷問題、交叉警告是安全網且可能誤報、升級步驟改成對照檔）、千分位首組；performance.md（stash＋autouse，T57V-2 原因）。

**已知限制**：交叉警告仍以白名單推斷比對，T59V-1～4 四類寫法宣告正確時會誤報「請再確認」、宣告錯成與推斷相同時不響（文件已寫）。LEDGER 不在允許路徑，未記。

## 驗收

# 回歸驗收：T-042／T-043 合併後（9eb906b）對五個語意包的影響

工具：examples/insurance/tools/semantic_regress.py（evaluate 各驗收題檔＋每個核可指標 ×（全部／2025／2026／202609–11）×（不分組／第一維度 top5）compute）。
基準快照在合併前的程式拍（eval_code8 與合併前 HEAD 兩者 0 差異，可重現）。

| 語意包 | compute 呼叫 | 差異 | evaluate |
| --- | --- | --- | --- |
| clinic | 498 | 0 | 不變（expert 23/23） |
| factory | 324 | 0 | 不變（expert 16/16） |
| saas | 372 | 0 | 不變（builder 19/19、expert 15/15） |
| insurance | 252 | **12 → 0** | 不變（16/16、13/13） |

- insurance 的 12 個差異全是 `unearned_premium`：T-043 第 2 項讓「推斷不出期末算法」由靜默改成拒絕（頂層 UNION、時間欄改名）。這是 T-043 的預期行為，舊值本來就靠建置者刻意命名欄位才算對。
- 遷移：經 MCP `update unearned_premium {snapshot_mode: as_of}`（expert）＋`approve`（expert2，v4）。之後 2026-10 底 246,083,810，與修前一致；全包 252 個 compute 0 差異。
- 注意 1：遷移前 evaluate 仍 16/16（B03 用 unearned_premium 卻沒變紅）——再次印證 T-044（evaluate 不實算指標）。
- 注意 2：其他領域若有「頂層 UNION 的存量型指標」也會在升級後從靜默改為拒絕；本次四包只有產險 1 個。上線說明應寫「升級前跑 semantic_regress，被拒的存量指標補 snapshot_mode」。
- 既有語意內容的小問題（非本次造成）：factory、saas 的 builder.yaml B01（冒煙題「資料表幾列」）gold_ok=false（缺 naive、gold SQL 被拒），分數仍算通過——同屬 T-044。clinic 有 2 個 compute 逾時（30 秒，全期間逐列維度），修前修後相同。

判定：T-042／T-043 對既有語意包**無非預期回歸**；產險包已遷移（commit 見本檔所在 commit）。

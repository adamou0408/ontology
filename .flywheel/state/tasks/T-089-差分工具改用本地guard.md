# T-089 guard 差分工具在 T-071 之後失效（T-087 實作者發現）

- 誰要的：lead（T-087 新 OQ）；對應 H-004（guard 改動一律差分，project-rules 規則 2）
- 問題：eval/tools/guard_differential_t037.py 呼叫 `guard()`；T-071 起 guard() 轉給分析工作程序，工作程序只載得到新版 → 舊版也跑新版，差分恆為 0。實測：23 位數×450，舊版 `_guard_local` 放行、舊版 `guard()` 拒絕
- 決策（B，D-173）：差分工具兩邊都直接呼叫 `_guard_local`（不經工作程序）；加自我檢查：對一組已知會改變的句子，舊新版必須不同，否則工具報錯
- 能做小一點嗎：只改工具＋重跑 T-082、T-087 的 t037 差分

## 做什麼

1. guard_differential_t037.py（與其他 eval/tools/guard_differential_*）改呼叫 `_guard_local`；舊版用 `git archive` 抽出的 src 載入時也同樣
2. 自我檢查：工具啟動時用一句「舊版放行、新版拒絕」的哨兵句（參數指定或內建 T-087 的 23 位數長串）確認兩版確實不同，否則失敗退出
3. 重跑：T-082（536e651 vs deffbb4）、T-087（511fa46 vs 119f444）各 40000 句；結果寫進本卡與 T-082、T-087 卡的結果段（只增）
4. project-rules 規則 2 加註：差分工具要用 `_guard_local`

- 允許路徑：eval/tools/guard_differential_*.py、tests/test_t089.py、.flywheel/local/skills/project-rules/SKILL.md（只加註）、T-082／T-087／本卡結果段
- 開工前先讀 flyl-project-rules

## 完成條件

- [ ] 工具在新舊版確實不同時能抓到差異（哨兵自我檢查）
- [ ] T-082、T-087 重跑差分，只有預期改變
- [ ] fly check --fast 綠

## 結果

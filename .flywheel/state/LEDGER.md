# LEDGER：資源帳本

> 每個任務結束時由 lead 新增一列（`handoff` 或 `verify` 之後）。只增不改。
> 目的：看得出算力花在哪、哪裡在重工、每次花費留下了什麼可以重複使用的資產。
> 模式：full（多角色）／single（單一 session）／low。中斷次數：因為逾時、服務不穩、額度用完而被迫換模型或重來的次數。
> 規模：S（一次對話內完成）／M（需要交接一次）／L（多次交接）。有實際 token 數就寫在備註。

| 日期 | 任務 | 角色 | 模式 | 模型層級 | 地端或雲端 | 規模 | 退回次數 | 問使用者次數 | 中斷次數 | 留下的資產 | 備註 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-05 | H-001 mock＋驗收題＋概念卡＋兩次量測 | lead＋2 個作答 agent | full | strong | 雲端 | M | 0 | 4 | 0 | mock 產生器、20 題驗收題、計分程式、12 張概念卡 | 作答 agent 各約 8 萬 token |
| 2026-12-05 | T-002 P0 元模型＋mock v2＋core 語意＋兩次量測＋獨立驗收 | lead＋2 作答＋1 驗收 agent | full | strong | 雲端 | M | 1 | 1 | 1 | semantic_mcp 套件、mock v2、core 語意 103 件、53 個測試、匯出題包工具 | 中斷 1 次：測試 setup 時重建 mock 擋到作答 agent |
| 2026-12-05 | T-003/T-004/T-005 並行開發（worktree）＋各自獨立驗收＋35 題重測 | lead＋3 implementer＋3 verifier＋2 作答 | full | strong | 雲端 | M | 0 | 0 | 0 | MCP server、fan-out 引擎、文件切段與收集器、tools/mcp_call.py、驗收測試檔 | 每個 agent 約 10–18 萬 token |
| 2026-12-05 | T-007 通用化（去除寫死的 core／erp_pg／行業用語、方言集中 sources.py、空白起步整合測試） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | tests/test_generic.py（圖書館 SQLite，從空白建語意到答題）、store.pick_package／pick_source、sources.columns／quote／sample_sql | 單一 agent |
| 2026-12-05 | T-009 context 比對強化（n-gram 模糊比對、期間規則、簡報精簡、未命中回饋） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | src/semantic_mcp/matching.py（n-gram＋IDF 比對、期間詞偵測、未命中紀錄）、tests/test_context_match.py（氣象站中性語意 21 測試） | holdout2 前三名 19/20（補同義詞前的語意 10/18，完整命中只有 5/18） |
| 2026-12-05 | T-010b 部署加固（streamable-HTTP＋token、每包權限、稽核 JSONL、啟動檢查、mcp 版本鎖定） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | auth.py／audit.py／deploy.py、tests/test_http_auth.py（真 HTTP server＋SDK client）、requirements.lock、`semantic_mcp token` | 單一 agent |
| 2026-12-05 | T-011 受控計算 compute（固定 SQL 答題；D-033、D-037） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | src/semantic_mcp/compute.py、sources 時間粒度 AST 函式、Metric.outputs／additivity、tests/test_compute.py（中性 SQLite＋holdout2 14 題對照 gold）、semantic-guide 指標輸出欄慣例 | holdout2 只用 compute 14/20，＋簡單判斷 17/20；中途依 D-037 改為 AST 組 SQL |
| 2026-12-05 | T-014 換說法比對（指標目錄、指示文字、通用片段、跨詞累加、期間詞、紀錄輪替） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | matching.catalog_lines／通用片段／_term_cover／紀錄輪替與檔尾讀取、10 個新測試、eval/runs/2026-12-05-t014-size.py | 字面 top1 7→9/30、top3 8→10/30；core 目錄 1635 字 |
| 2026-12-05 | T-012 治理與指標修正（:as_of、比率比較、revenue 時間欄、角色、核可人、token 到期；併 V-01～V-08、驗收題多 Source、空白起步、文件雜湊、收款率衍生比率） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | tests/test_t012.py（20 測試）、auth 角色／到期／重載、AuthFailureLog、check.date_literal_warnings、evaluation.question_target、deploy.md 角色表與 nginx 範例、semantic-guide 起步順序 | 中途追加三次範圍（V-01～V-08、T-011 合併後收款率遷移、新領域通用缺口） |
| 2026-12-05 | T-015 查詢安全第二輪（修 T-010c 驗收 I-1～I-12） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | src/semantic_mcp/masking.py（整列參照／別名欄位清單遮罩）、sources 位元組上限（伺服器端游標）與錯誤去值、tests/test_t015_safety.py | 23 個 strict xfail 轉為通過 |
| 2026-12-05 | ERP 學習循環一輪（13 個未對應說法 → 新增 order_count、return_rate，8 個物件補別名／not_） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | eval/runs/2026-12-05-learning-loop-erp.md；context 命中 12→19/20；驗收題 35/35 |
| 2026-12-05 | 診所學習循環一輪（10 個說法全部對到；新增 denial_case_count；cut_points 可依醫師分組；診次鍵加院區；E21–E23） | implementer＋expert | full | strong | 雲端 | M | 0 | 0 | 0 | examples/clinic/runs/expert-log.md §7；evaluate 23/23；專家修改 18/20 |
| 2026-12-05 | T-021 驗收第三輪修正（V3-01～10、T20V-1～4、SQLite 雙引號） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | tests/test_t021.py 41 個；移除 12 個 xfail；fly check 1154 passed |
| 2026-12-05 | T-022 上線審查第二輪修正（N-3～N-11、snapshot_field、T21V-1～7） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | tests/test_t022.py 49 個；移除 16 個 xfail；fly check 1266 passed |
| 2026-12-05 | T-023 核可走 compute 角色、最小分組、規則覆蓋只看直接引用（D-069～D-071）；fly check 納入 3 個 examples 包 | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | tests/test_t023.py 21 個；工廠包恢復可啟動 |
| 2026-12-05 | T-024 驗收第五輪修正（T22V-2～8、gold 規則檢查依 D-071、小組不參與排名） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | tests/test_t024.py 27 個；工廠 expert 16/16；fly check 1391 passed |
| 2026-12-05 | T-024 第二段（T23V-1～4、D-075 top 不列小組） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | fly check 1395 passed |
| 2026-12-05 | 封存題組 S01–S20 一次（C1／C4 強／C4 小模型） | answerer×3 | full | strong＋light | 雲端 | S | 0 | 0 | 0 | eval/runs/ablation/S_*.rows.json；8／18／15（數值 8／19／19） |
| 2026-12-05 | T-025（T24V-1～6 修正） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 874939a；tests/test_t025.py 21 項；worktree 內 fly check 1489 passed |
| 2026-12-05 | T-025 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-05-t025-verify.md；tests/test_t025_verify.py 46 passed＋10 xfail |
| 2026-12-05 | T-026（T25V-1、T25V-2）＋lead 補整串卡號 | implementer＋lead | full | strong | 雲端 | S | 0 | 0 | 0 | 8c0f762＋合併補丁；fly check 1567 passed |
| 2026-12-05 | T-026 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-05-t026-verify.md；PASS WITH ISSUES（T26V-1～3 低） |
| 2026-12-05 | T-027（T26V-1～3） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 432965d；tests/test_t027.py 22 項；500k 字元遮個資 <0.1 秒 |
| 2026-12-05 | T-027 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-05-t027-verify.md；PASS，160 passed |
| 2026-12-05 | T-028（T25V-3、T25V-4） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 7269825；tests/test_t028.py 58 項；12 萬筆差異比對無新增誤遮 |
| 2026-12-05 | T-028 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-05-t028-verify.md；PASS WITH ISSUES（T28V-1～3 低），198 passed |
| 2026-12-05 | T-029（T28V-1～3） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 9836f2e；tests/test_t029.py 51 項；worktree fly check 1933 passed |
| 2026-12-05 | T-029 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-05-t029-verify.md；PASS WITH ISSUES（T29V-1 中、T29V-2 低），196 passed |
| 2026-12-05 | T-030（T29V-1／2＋MySQL guard） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 6605470；tests/test_t030.py 148 項；worktree fly check 2147 passed |
| 2026-12-05 | T-030 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-05-t030-verify.md；PASS WITH ISSUES（T30V-1～5 低），360 passed |
| 2026-12-05 | T-031（T30V-1～5＋MySQL 連線層） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | addb8ec；tests/test_t031.py 191 項；可重用資產：_fake_dbapi（測 MySQL 連線層） |
| 2026-12-05 | T-031 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-05-t031-verify.md；PASS WITH ISSUES（T31V-1 中、T31V-2 低～中），467 passed |
| 2026-12-05 | T-032（T31V-1～4＋MSSQL 鎖提示） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 3d58af1；tests/test_t032.py 119 例；worktree fly check 2751 passed |
| 2026-12-05 | T-032 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-05-t032-verify.md；PASS WITH ISSUES（T32V-1 中、T32V-2 低～中），440 passed；窮舉 55 萬次無繞過 |
| 2026-12-05 | T-033（T32V-1～3＋SQL 長度上限） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 0bb2bb5；tests/test_t033.py 267 例；worktree fly check 3223 passed |
| 2026-12-05 | T-033 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-05-t033-verify.md；PASS WITH ISSUES（T33V-1 中），1411 passed；差分 135 萬次無繞過 |
| 2026-12-06 | T-034（T33V-1～3＋正規式掃描） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 3084b93；tests/test_t034.py 384 例；改寫 3 個回溯正規式；worktree fly check 4554 passed |
| 2026-12-06 | T-034 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-06-t034-verify.md；**FAIL**（T34V-1 高：已知讀法下 `1.FROM` 黏字讓 mysql.user 繞過） |
| 2026-12-06 | T-035（T34V-1 高） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | b075665；tests/test_t035.py 478 例；可重用資產：eval/tools/guard_differential.py（新舊 guard 差分） |
| 2026-12-06 | T-035 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-06-t035-verify.md；PASS WITH ISSUES（T35V-1 低，只影響離線檢查），1094 passed；無真 MySQL 可比對 |
| 2026-12-06 | T-036（T35V-1＋information_schema） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 7edd96d；tests/test_t036.py 265 項；差分 20 萬例 REJ→PASS 0 |
| 2026-12-06 | T-036 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-06-t036-verify.md；PASS WITH ISSUES（T36V-2 中：MariaDB 土耳其 ı 折疊），825 passed |
| 2026-12-06 | T-037（T36V-1～3） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 9be5fca；tests/test_t037.py 324 項；資產：eval/tools/guard_differential_t037.py（加 NUL／Unicode 折疊案例） |
| 2026-12-06 | T-037 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-06-t037-verify.md；PASS WITH ISSUES（T37V-1 低；T37V-2 中＝計時測試不穩，T-038 處理）；快捷路徑差分 0 |
| 2026-12-06 | T-038（guard 效能） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 8975393；377 個 100k 輸入總時間 38.0→15.2 秒；tests/test_t038.py 97 例 |
| 2026-12-06 | T-038 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | eval/runs/2026-12-06-t038-verify.md；PASS WITH ISSUES（**T38V-1 高**：併發時 GC 永不恢復，記憶體 54MB→2GB）；判定 30 萬例 0 差異 |
| 2026-12-06 | T-041（T38V-1/2 GC） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 3d5386b；RSS 2,118→98MB；差分 20 萬例差異 0；資產：tests/test_t041.py 12 例 |
| 2026-12-06 | T-039（T37V-1） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 0ac4f41；差分 60 萬例；資產：tests/test_t039.py 244 例、eval/tools/guard_differential_t039.py |
| 2026-12-06 | T-040 專家審核 | expert | full | strong | 雲端 | S | 0 | 0 | 0 | 修改 10、核可 205；builder 16/16、expert 13/13；資產：examples/insurance/eval/expert.yaml 13 題、runs/expert-log.md |
| 2026-12-06 | T-040 MCP 作答＋評分 | answerer×2＋lead | full | strong | 雲端 | S | 0 | 0 | 0 | b1 20/20、b2 9/10（基準 19/20、8/10）；資產：eval/runs/2026-12-06-insurance-e2e.md、T-044、T-045 卡 |
| 2026-12-06 | T-040 追加第 3 組＋expert2 覆核 | designer＋expert2＋answerer×2 | full | strong | 雲端 | S | 0 | 0 | 0 | MCP 14/15（數值 15/15）、基準 15/15；資產：examples/insurance/runs/mcp-b3.json、baseline-b3.json、T-046 卡 |
| 2026-12-06 | T-042（guard 計時餘裕） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 15f4c48；sql0 0.69→0.26s、併發最慢 0.92→0.38s；差分 40 萬例差異 0；資產：tests/test_t042.py 342 例 |
| 2026-12-06 | T-043（產險發現的通用缺陷） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | e49d730；中文別名、snapshot_mode、跨 Source ratio_to 報錯；資產：tests/test_t043.py 22 例 |
| 2026-12-06 | T-043 合併後回歸（五包） | lead | full | strong | 雲端 | S | 0 | 0 | 0 | 1,446 個 compute；非預期差異 0；產險 unearned_premium 補 snapshot_mode；資產：examples/insurance/tools/semantic_regress.py、四包基準快照 |
| 2026-12-06 | T-043 獨立驗收 | verifier（舊 session 派） | full | strong | 雲端 | S | 0 | 0 | 0 | PASS WITH ISSUES：T43V-1/2 中（存量推斷仍可靜默錯：非 time_field 事件日欄、同名日曆表），3–8 低；fly check 綠 8444 passed；資產：tests/test_t043_verify.py 42 例（10 xfail strict） |
| 2026-12-06 | 舊 session 交接關閉 | lead（舊） | full | strong | 雲端 | S | 0 | 0 | 0 | T-044/T-046 後回歸：fly check 綠、四包 0 非預期差異；產險重答與 T-042 驗收 B 中止未完成，交新 session；資產：T-040 卡交接段 |
| 2026-12-06 | T-044（evaluate 核對 expect、鑑別力訊息） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | expect 不符判紅、容差內訊息寫差距；factory／saas builder B01 補 naive；資產：tests/test_t044.py 8 例 |
| 2026-12-06 | T-046（遮罩一致） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | bd245a7；masking.field_mask 單一來源；資產：tests/test_t046.py 6 例 |
| 2026-12-06 | T-048（T43V-1～6） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | ac6962a；16 個存量指標推斷不變；資產：tests/test_t048.py 24 例 |
| 2026-12-06 | T-047（T39V-1/2、T41V-2） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | d38e706；差分 24 萬例分類全符合；資產：tests/test_t047.py 96 例 |
| 2026-12-06 | T-052（計時改 CPU） | implementer | full | mid | 雲端 | S | 0 | 0 | 0 | e43ceb6；9 檔 18 處；6 個 busy-loop 下 222 測試 3 次全綠 |
| 2026-12-06 | T-050（T44V-1～4） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 9c6b129；資產：tests/test_t050.py 27 例 |
| 2026-12-06 | T-049（依表精確遮罩） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | SEMANTIC_MASK_PRECISE=1 開啟、預設維持 D-099；四包回歸 0 差異；資產：tests/test_t049.py 38 例、masking._Tracer |
| 2026-12-06 | lead 合併錯誤 | lead | — | — | 雲端 | S | 0 | 0 | 0 | 42b1c3e 把 LEDGER 衝突標記一起提交，下一個 commit 修正；之後合併改用 git merge 檢查回傳值再 commit |
| 2026-12-06 | T-053（存量必須宣告） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 9deab02；1,620 compute 0 差異；資產：tests/test_t053.py 40 例、eval/tools/snapshot_mode_migrate.py |
| 2026-12-06 | T-049 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | 50b2a4c；不通過（T49V-1/2 高、T49V-3 中，皆只在開關開啟時）；資產：tests/test_t049_verify.py 69 例 |
| 2026-12-06 | T-054（heap 凍結、T47V-1/2） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 80f5d18；差分 20 萬例 0 差異；資產：tests/test_t054.py 18 例、deploy.freeze_startup_heap |
| 2026-12-06 | T-053 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | a0b283d；PASS WITH ISSUES（T53V-1 中）；1,296 compute 0 差異 |
| 2026-12-06 | T-050／T-052／T-054 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | 43b1211；三張 PASS；fly check load<6 連兩次綠 |
| 2026-12-06 | T-056（T53V-1～3） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 77b4cf8；fly check 綠（load<6，9,538 passed）；資產：tests/test_t056.py 41 例 |
| 2026-12-06 | T-055（T49V-1～3） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 9cf1755＋7ba412b（待驗）；資產：tests/test_t055.py 25 例 |
| 2026-12-06 | T-057（低等級收尾） | implementer | full | mid | 雲端 | S | 0 | 0 | 0 | 861a189；fly check load 3.2 綠（9,598 passed）；資產：tests/test_t057.py 20 例 |
| 2026-12-06 | T-042 獨立驗收 | verifier | full | strong | 雲端 | L | 0 | 0 | 0 | 74a110a；PASS WITH ISSUES（T42V-1 高 DoS）；差分 35 萬例；資產：eval/tools/guard_differential_t042v.py |
| 2026-12-06 | T-056 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | 7b4cfb7；PASS WITH ISSUES（17/20 建議錯）；fly check load 3.5 綠 |
| 2026-12-06 | T-055 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | b21f5b6；PASS WITH ISSUES（T55V-1 中高）；fly check load 2–4.5 綠 |
| 2026-12-06 | T-059（存量建議白名單） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | b075b6b＋4357465；16 個測試依 D-119 改期望；fly check load 1.6–2.5 綠（9,985 passed）；資產：tests/test_t059.py 164 例 |
| 2026-12-06 | T-060（遮罩收尾＋T-051） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 41941d6（含 7ba412b，待驗收才合併）；fly check load ~2 綠（9,852 passed）；資產：tests/test_t060.py 42 例 |
| 2026-12-06 | T-060 獨立驗收 | verifier | full | strong | 雲端 | M | 0 | 0 | 0 | 85c0525；PASS WITH ISSUES（T60V-1～3 中）；檢查工作樹 fly check 綠 |
| 2026-12-06 | T-057／T-059 獨立驗收 | verifier | full | strong | 雲端 | M | 0 | 0 | 0 | e0bd44c；T-057 FAIL、T-059 PASS WITH ISSUES；fly check load ~5.5 綠 |
| 2026-12-06 | T-061（遮罩 T60V＋預設關閉） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | a8bcdaf＋57ece29；fly check load 2.3–2.9 綠（10,447 passed）；資產：tests/test_t061.py 24 例、sources.pg_identity |
| 2026-12-06 | T-058（解析步數上限） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | d9e0eb3；11,520 例掃描 0 不合格；差分 22 萬例只有預期類；資產：tests/test_t058.py 86 例、eval/tools/t058/ |
| 2026-12-06 | T-062（不給單一建議、凍結修正） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 146c488；fly check load 1.2–2.6 綠（10,425 passed）；資產：tests/test_t062.py 57 例 |
| 2026-12-06 | T-061 獨立驗收 | verifier | full | strong | 雲端 | M | 0 | 0 | 0 | 26d76ba；PASS WITH ISSUES（預設可上線）；fly check 綠 10,741 passed |
| 2026-12-06 | 15 個存量宣告獨立複核 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | cbb2b76；15/15 同意；找到 ar_balance 口徑錯誤 |
| 2026-12-06 | T-063（合併規則） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | c43a694；fly check 綠 10,769 passed；資產：tests/test_t063.py 19 例 |
| 2026-12-06 | T-065（應收期末口徑） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 74979ca＋7f26468；10/31 兩數字＝真值；fly check 綠 10,778 passed（load 7.5–10.4）；資產：tests/test_t065.py 7 例 |
| 2026-12-06 | T-068（應收規則與帳齡） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 8f0a773；fly check 綠 11,019 passed；資產：tests/test_t068.py 4 例 |
| 2026-12-06 | T-063 獨立驗收 | verifier | full | strong | 雲端 | M | 0 | 0 | 0 | 70ed1c3；PASS WITH ISSUES（T63V-1 中）；fly check 綠 11,015 passed（load 4） |
| 2026-12-06 | T-058 獨立驗收 | verifier | full | strong | 雲端 | L | 0 | 0 | 0 | 6003c70；FAIL（7 類 > 2 秒 CPU）；資產：eval/tools/guard_differential_t058v.py |
| 2026-12-06 | T-064（真 MySQL／MariaDB 差分） | verifier | full | strong | 雲端 | L | 0 | 0 | 0 | 391653e；放行 13.7 萬例越界 0、讀法邊界不一致 0、過度保守 1.2%；T64-1 高（MariaDB 當機）→ T-069；資產：eval/tools/mysql_real_diff.py |
| 2026-12-06 | T-066（指標結果快取） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 快取 29 例綠；fly check 11,102 passed／1 failed（T-065 verify XPASS strict，T-068 遺留，非本卡）；revenue 10 次 1179→21 ms；資產：compute_cache.py、tests/test_t066.py |
| 2026-12-06 | lead 合併錯誤（第 2 次） | lead | — | — | 雲端 | S | 0 | 0 | 0 | 53fccea 又把 LEDGER 衝突標記提交（合併失敗後同一行指令接著 commit）；本 commit 修正。之後合併與提交分開下指令，先看 rc |
| 2026-12-06 | T-066（compute 快取） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 1dd3229；revenue 1,179→21 ms；資產：compute_cache.py、tests/test_t066.py 29 例 |
| 2026-12-06 | T-067（EXPLAIN 健檢） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 214fe77；perf-report；資產：perf.py、tests/test_t067.py 20 例 |
| 2026-12-06 | T-065 獨立驗收 | verifier | full | strong | 雲端 | M | 0 | 0 | 0 | 85f9115；PASS WITH ISSUES（T65V-1 中）；資產：tests/test_t065_verify.py 61 例 |
| 2026-12-06 | T-070（正式環境不連 dev_url） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 9a7c70f；資產：tests/test_t070.py 17 例（含真 MySQL／MariaDB）、sources.db_identity |
| 2026-12-06 | T-066／T-067 獨立驗收 | verifier | full | strong | 雲端 | M | 0 | 0 | 0 | a1d1a19；PASS WITH ISSUES（T66V-1、T66V-3 中） |
| 2026-12-06 | T-072（回答固定附出處） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 1ca7c8c；資產：citation.py、tests/test_t072.py 12 例 |
| 2026-12-06 | T-080（角色 skill 化） | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 5374acd；profile full；6 個 local skill（含 project-rules）；注意 fly sync 會把 git push 加回 ask，需手動移除 |
| 2026-12-06 | T-074 analyst 建置 | analyst-builder | full | strong | 雲端 | L | 0 | 0 | 0 | 2a69b47；363 物件、58/58；資產：eval/runs/2026-12-06-finance-analyst-build.md |
| 2026-12-06 | T-076 saas now()→as_of | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 3798918、8fdf32c；資產：tests/test_t076.py（34 例） |
| 2026-12-06 | T-069 MySQL 修正（含 D-149 追加） | implementer | full | strong | 雲端 | L | 0 | 0 | 0 | 5e7e3d6；資產：tests/test_t069.py、scratchpad/t069/dec_col.py |
| 2026-12-06 | T-076／T-069 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | 兩張 PASS WITH ISSUES；verifier 唯讀，lead 轉錄結論；資產：scratchpad/T-076-verifier/run.sh |
| 2026-12-06 | T-078 快取與健檢修正 | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 66918ec；資產：tests/test_t078.py（10 例） |
| 2026-12-06 | T-078 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | PASS WITH ISSUES；資產：scratchpad/T-078-verifier/race.py、bytes.py |
| 2026-12-06 | T-070 獨立驗收 | verifier | full | strong | 雲端 | M | 0 | 0 | 0 | 45bdd06；資產：tests/test_t070_verify.py（194 例）、eval/runs/2026-12-06-t070-verify.md |
| 2026-12-06 | T-071 分析時間上限 | implementer | full | strong | 雲端 | L | 0 | 0 | 0 | 2246e28、合併 5b0bba0；資產：src/semantic_mcp/analysis.py、tests/test_t071.py（37 例）、20 萬例差分 |
| 2026-12-06 | T-074 領域專家 | domain-expert | full | strong | 雲端 | M | 0 | 0 | 0 | e4906ab；355 核可、expert.yaml 29 題 24/29；資產：examples/finance/eval/expert.yaml、runs/expert-log.md |
| 2026-12-06 | T-074 MCP 作答＋計分 | mcp-answerer | full | strong | 雲端 | M | 0 | 0 | 0 | 75/80（b1 28/30 vs 基準 20/30）；資產：eval/runs/2026-12-06-finance-e2e.md |
| 2026-12-06 | T-071 獨立驗收 | verifier | full | strong | 雲端 | M | 0 | 0 | 0 | PASS WITH ISSUES；資產：scratchpad/T-071-verifier/（真 server 實測、故障注入、孤兒檢查） |
| 2026-12-06 | T-074 專家修正＋expert2 核可 | domain-expert ×2 | full | strong | 雲端 | M | 0 | 0 | 0 | a614223、823d8b3；修改 17/20、核可 18/18、expert.yaml 32/32 |
| 2026-12-06 | T-077 設計者 | domain-designer | full | strong | 雲端 | M | 0 | 0 | 0 | 8205d5a；30 題 verify 4 項全過；資產：examples/erp_rebuild/、skill 案例 5 |
| 2026-12-06 | T-083 遮罩補強＋逾時 | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 81c5810；資產：tests/test_t083.py（19 例）、2700 例差分 |
| 2026-12-06 | T-082 欄位長串深度 | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | deffbb4、c4b914f；資產：tests/test_t082.py、chain_diff.py、maria_check.py |
| 2026-12-06 | T-074 作答② | mcp-answerer | full | strong | 雲端 | M | 0 | 0 | 0 | 78/80；報告更新 eval/runs/2026-12-06-finance-e2e.md |
| 2026-12-06 | T-082／T-083 獨立驗收 | verifier | full | strong | 雲端 | M | 0 | 0 | 0 | 兩張 PASS WITH ISSUES；資產：scratchpad/T-082-083-verifier/（scen083、hung083、diff082） |
| 2026-12-06 | T-084 低風險收尾 | implementer | full | sonnet | 雲端 | S | 0 | 0 | 0 | 19a78d1；資產：tests/test_t084.py（8 例） |
| 2026-12-06 | T-074 作答③ haiku | mcp-answerer | full | haiku | 雲端 | M | 0 | 0 | 0 | 77/80；11.2 分、53 呼叫、24.8 萬 token |
| 2026-12-06 | T-084 獨立驗收 | verifier | full | sonnet | 雲端 | S | 0 | 0 | 0 | PASS；資產：scratchpad/T-084-verifier/exp4.py |
| 2026-12-06 | T-087 大整數長串 | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 119f444；資產：tests/test_t087.py（219 例）、diff087.py、私有 MariaDB 驗證 |
| 2026-12-06 | T-087 獨立驗收 | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | PASS WITH ISSUES；4.1 分、16 呼叫；資產：scratchpad/T-087-verifier/probe.py、rdiff.py、docprobe.py |
| 2026-12-06 | T-089 差分工具 | implementer | full | sonnet | 雲端 | S | 0 | 0 | 0 | 176cba4；資產：eval/tools/guard_differential_common.py、tests/test_t089.py |
| 2026-12-06 | T-089 獨立驗收 | verifier | full | sonnet | 雲端 | S | 0 | 0 | 0 | PASS WITH ISSUES |
| 2026-12-06 | T-088 設計者 | domain-designer | full | strong | 雲端 | M | 0 | 0 | 0 | 39aa28b；20 題、rubric 62 要點、verify 全過 |
| 2026-12-06 | T-081 架構師規格 | architect | full | strong | 雲端 | M | 0 | 0 | 0 | d248946；10.4 分、51 呼叫；資產：docs/specs/T-081-1/3/4/7 |
| 2026-12-06 | T-079 PG 測試名稱隔離 | implementer | full | strong | 雲端 | M | 1 | 0 | 0 | 0af46f3；卡住一次（舊 t070）由 lead 停掉重跑 |
| 2026-12-06 | T-088 作答 MCP haiku | mcp-answerer | full | haiku | 雲端 | S | 0 | 0 | 0 | 20 題，拒答／追問 4 題 |
| 2026-12-06 | T-088 作答 DB-only haiku | baseline-answerer | full | haiku | 雲端 | S | 0 | 0 | 0 | 20 題，拒答／追問 2 題 |
| 2026-12-06 | T-088 作答×4＋盲評×2 | answerer/judge | full | 混合 | 雲端 | M | 0 | 0 | 0 | 一致率 95%；資產：eval/runs/2026-12-06-capability.md、/root/finance_secret/capability/ |
| 2026-12-06 | flywheel 代決 OQ-042～044、T-086 範圍 | analyst | full | strong | 雲端 | S | 0 | 0 | 0 | D-183～D-187；2 分、26 呼叫 |
| 2026-12-06 | T-073 上手引導 | implementer | full | strong | 雲端 | L | 0 | 0 | 0 | e8d5954；資產：src/semantic_mcp/onboarding.py、tests/test_t073.py |
| 2026-12-06 | T-081-1 analyst 可提案 | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 7aa2864；資產：tests/test_t081_1.py |
| 2026-12-06 | T-073 獨立驗收 | verifier | full | sonnet | 雲端 | S | 0 | 0 | 0 | PASS WITH ISSUES；資產：scratchpad/T-073-verifier/ |
| 2026-12-06 | T-081-1b | implementer | full | sonnet | 雲端 | S | 0 | 0 | 0 | 825446a；tests/test_t081_1b.py |
| 2026-12-06 | T-081-1b 獨立驗收 | verifier | full | sonnet | 雲端 | S | 0 | 0 | 0 | PASS |
| 2026-12-06 | T-081-3A | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 12b927e；資產：src/semantic_mcp/derived.py、tests/test_t081_3a.py |
| 2026-12-06 | T-081-3A 獨立驗收 | verifier | full | sonnet | 雲端 | S | 0 | 0 | 0 | PASS WITH ISSUES；資產：scratchpad/T-081-3A-verifier/ |
| 2026-12-06 | T-090 第 1、3 步 | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 82a71f9；26 個洩漏重現 xfail、選項代價量測；資產：tests/test_t090.py、scratchpad/T-090-implementer/cost.py、diff_dims.py |
| 2026-12-06 | T-081-7A | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | d67424a；資產：evaluation.compute_check、tests/test_t081_7a.py |
| 2026-12-06 | T-090 獨立驗收（含 PG 實測） | verifier | full | strong | 雲端 | S | 0 | 0 | 0 | PASS WITH ISSUES；資產：scratchpad/T-090-verifier/forms.txt、leak.py、dims.py |
| 2026-12-06 | T-081-7A 獨立驗收 | verifier | full | sonnet | 雲端 | S | 0 | 0 | 0 | PASS；資產：scratchpad/T-081-7A-verifier/exp.py |
| 2026-12-06 | flywheel 代決 T-090 三件 | analyst | full | strong | 雲端 | S | 0 | 0 | 0 | D-198～D-200、T-091 卡 |
| 2026-12-06 | T-091 遮罩政策落實（D-198～D-200） | implementer | full | strong | 雲端 | S | 0 | 0 | 0 | 待驗收；資產：tests/test_t091.py、scratchpad/T-091-implementer/dump_dims.py、cmp_dims.py、view_probe.py |
| 2026-12-06 | T-081-3B | implementer | full | strong | 雲端 | L | 0 | 0 | 0 | 1bb2af7；資產：compute_derived、tests/test_t081_3b.py（40） |
| 2026-12-06 | T-092 第 0–1 站 IT | it（演練） | full | strong | 雲端 | S | 0 | 0 | 0 | 10 分鐘；8 token、欄位級 GRANT 實測擋住；缺口 G1–G3 |
| 2026-12-06 | T-092 第 2 站 分析師 | analyst（演練） | full | strong | 雲端 | S | 0 | 0 | 0 | 6 分鐘；訪談單 8 題；卡點 K1–K6 |
| 2026-12-06 | T-092 第 2 站 業務專家 | expert（演練） | full | sonnet | 雲端 | S | 0 | 0 | 0 | 5 分鐘；答 4、未確認 4 |
| 2026-12-06 | T-081-4A | implementer | full | strong | 雲端 | M | 0 | 0 | 0 | 7a10116；資產：tests/test_t081_4a.py（24） |
| 2026-12-06 | T-081-4A 獨立驗收 | verifier | full | sonnet | 雲端 | S | 0 | 0 | 0 | PASS WITH ISSUES |
| 2026-12-06 | T-093 架構師規格 | architect | full | strong | 雲端 | S | 0 | 0 | 0 | 5fec427 |
| 2026-12-06 | flywheel 代決 T-093 A-1／A-2 | analyst | full | strong | 雲端 | S | 0 | 0 | 0 | D-205（建置者預設看彙總）、D-206（上線後不關、範圍不超過彙總） |
| 2026-12-06 | T-092 第 3 站 分析師建草稿 | analyst（演練） | full | strong | 雲端 | M | 0 | 0 | 0 | 15 分鐘；249 物件、衍生 9、sensitivity 43；總帳 22 指標未驗 |
| 2026-12-06 | T-081-3B 獨立驗收 | verifier | full | strong | 雲端 | M | 0 | 0 | 0 | PASS WITH ISSUES；資產：scratchpad/T-081-3B-verifier/ |
| 2026-12-06 | T-092 第 4 站 業務專家出題 | expert（演練） | full | strong | 雲端 | S | 0 | 0 | 0 | 15 題、8 個疑問 |
| 2026-12-06 | T-081-3C | implementer | full | sonnet | 雲端 | S | 0 | 0 | 0 | 17e0670；tests/test_t081_3c.py（13） |
| 2026-12-06 | T-092 第 4 站後半 分析師轉題 | analyst（演練） | full | strong | 雲端 | S | 0 | 0 | 0 | 15 題 3 成功、12 題卡 T-093A |

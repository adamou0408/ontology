# T-042 guard 計時餘裕（T-041 撤掉 GC 暫停後 100k 例 0.98–1.03 秒）

- 誰要的：lead（fly check 在 T-039＋T-041 合併後紅：test_t036_verify::test_100k_under_one_second[sql0-mysql-None]）；對應 H-003
- 能做小一點嗎：不能放寬驗收者寫的門檻（1.0 秒），也不能再暫停全域 GC（T38V-2）
- 輸入：src/semantic_mcp/sources.py（_guard、讀法不明時的多讀法掃描、probe_tokens、解析）、tests/test_t036_verify.py、tests/test_t038.py、tests/test_t041.py、.flywheel/state/tasks/T-041-guard併發GC.md 結果段（GC 觸發分析）
- 想法（實作者自行剖析決定）：讀法不明＋可判定拒絕的檢查再提前；`--x\n`×25000 這類輸入在 parse 前就能確定結果時不建語法樹；減少 parse 產生的物件；讀法不明時多讀法共用一份 token；用 `gc.freeze()` 之外不改全域 GC 的做法
- 允許路徑：src/semantic_mcp/**、tests/test_t042.py（新）、本卡結果段

## 完成條件

- [ ] 所有 100k 計時測試單跑最慢 ≤ 0.5 秒（中位數），兩個 pytest 行程同時跑最慢 ≤ 0.8 秒
- [ ] 不碰全域 GC 狀態（tests/test_t041.py 全綠）
- [ ] 判定與訊息不變：eval/tools/guard_differential_t038v.py 與 guard_differential_t039.py 對修前 HEAD 各 ≥ 20 萬例，差異 0
- [ ] `fly check` 連兩次通過

## 結果

實作者（2026-12-06）。基準：修前 HEAD 9161a17。

**剖析**（sql0＝`("SELECT 1 " + "--x\n"*25000)[:100000]`，MySQL 把 `--x` 讀成兩個減號，即 `1 - -x - -x …`，guard 放行）

| 階段（mysql None，單跑中位數） | 時間 | 其中循環 GC |
| --- | --- | --- |
| guard 全部 | 0.65–0.69s | 0.20s |
| sqlglot 斷詞（75,000 token，只做一次） | 0.15s | 0.05s |
| sqlglot 解析（99,994 個節點、左深 Sub 鏈） | 0.19s（＋GC 0.21s） | 0.21s |
| 走訪語法樹 | 0.04s | 0 |
| _mysql_scan 兩次＋其他檢查 | 0.05–0.10s | 0 |

mysql "" 同形（多一次 strict 掃描），t038 `still_accepted[sql7]` 是同一種輸入 24,000 行。GC 時間來自建樹期間觸發的全代回收（堆小時 25% 門檻反覆被跨過）。t034 最慢例（open_parens、name_brackets 等，皆拒絕）約 0.22s，不是瓶頸。結論：時間大頭是「為一棵一定放行的 10 萬節點樹」解析＋GC。

**改動**（只動 src/semantic_mcp/sources.py；新增 tests/test_t042.py）

| 項目 | 內容 |
| --- | --- |
| `_plain_chain(toks, dia)` | 斷詞後、整段解析前：token 是 `SELECT` ＋「運算元（NUMBER／VAR，前面最多 4 個 ±）」用 `+`／`-` 連成的長串（≥1,000 token、不同運算元寫法 ≤8 種）時，每種運算元用**真的解析器**各解析 4 小段（`SELECT u a u b u`，a、b ∈ {-,+}）確認：一段、Select、左結合 `((u a u) b u)`、每個 u 只含負號／欄位／常數、解析時往回退不超過一個運算元加一個運算子。都成立就直接放行，不建整棵樹；任何一項不成立照原本整段解析 |
| `_backtrack_parser(cls)` | 方言解析器的子類，記錄 `_advance` 往回退最遠的距離。抓 `if` 這類「把後面整串當條件試解、失敗再退回」的字（整段解析會遞迴太深而拒絕，小段解析形狀卻正常）；test_t042 的特殊字測試在加這項前抓到 `if` 不一致 |
| 不碰 GC | 沒有 gc 呼叫、沒有 gc.freeze；token 小段用複本解析，不動斷詞快取 |

**計時**（單跑：同一行程每例 5 次中位數／最大；併發：兩個 pytest 行程同時跑 t029v、t030v、t034v、t036v、t038、t041，取 --durations）

| 例 | 修前 單跑 | 修後 單跑 | 修前 併發最慢 | 修後 併發最慢 |
| --- | --- | --- | --- | --- |
| t036 sql0-mysql-"" | 0.770／0.909 | 0.303／0.344 | 0.62 | 0.23 |
| t036 sql0-mysql-None | 0.675／0.793 | 0.256／0.279 | 0.92 | 0.32 |
| t038 still_accepted[sql7-mysql-] | 0.604／0.700 | 0.300／0.344 | 0.82 | 0.38 |
| 其餘 100k 例最慢（t030／t034 拒絕類） | 0.26 | 0.26 | — | 0.31 |

全部 100k 計時例單跑中位數最慢 0.30s（≤0.5）；兩行程併發最慢 0.38s（≤0.8）。

**判定與訊息差分**（對修前 HEAD 9161a17 抽成 semantic_mcp_old）

| 工具 | 例數 | 判定差異 | 訊息差異 |
| --- | --- | --- | --- |
| guard_differential_t038v.py seed 4201＋4202 | 200,000 | 0 | 0（REJ→REJ 175,200、PASS→PASS 24,800） |
| guard_differential_t039.py seed 4203 | 200,000 | 0 | —（只比判定；PASS→PASS 27,500、REJ→REJ 172,500） |
| 快速路徑專用長串差分（scratch chain_diff.py，40 seed×50） | 2,000（快速路徑命中 258） | 0 | 0 |

tests/test_t042.py（342 例）：sql0 在 5 種 MySQL 模式下不呼叫 sqlglot.parse；4 種極端長串（5 萬個運算子）×6 方言快速／整段結果相同；隨機長串 144 例與 76 個特殊字（next、if、case、interval、date、straight_join、top、0x1F、`a`、"a"…）×4 方言×3 寫法，快速路徑開／關的判定與訊息全文相同；長串後接系統表、函式、結尾運算子、正負號太多、運算元太多、別名都退回整段解析；sql0 中位數 <0.5s。

`fly check`（PYTHONPATH=$PWD/src SEMANTIC_ALLOW_SUPERUSER=1 SEMANTIC_TODAY=2026-12-01）連兩次通過：8303 passed、6 skipped、2 xfailed；296 秒／303 秒。tests/test_t041.py 全綠（GC 狀態不被改）。

環境備註：worktree 用 symlink 接主 repo .venv（未 commit）；examples 的 sqlite 用 dev_url 指到主 repo 已建好的檔；共用 PG 只讀。注意 .venv 以 editable 方式裝的是主 repo 的 src，worktree 跑測試一定要設 PYTHONPATH=$PWD/src。scratchpad 裡有前人留下的 `old/semantic_mcp_old`（內容是更舊的版本），第一次差分誤用而出現 393 例差異，換成新抽的 9161a17 後為 0。
可重複使用資產：tests/test_t042.py 的「快速路徑開／關對照」寫法（monkeypatch 掉捷徑後比判定＋訊息全文）；`_backtrack_parser` 偵測解析器回溯距離的做法。

## 驗收

# T-040 guard 併發時 GC 不恢復（T38V-1 高、T38V-2 低）

- 誰要的：lead（T-038 獨立驗收 eval/runs/2026-12-06-t038-verify.md）；對應 H-003（上線穩定）
- 能做小一點嗎：不行，高風險（server 併發時記憶體無上限成長）。但範圍只限 `_gc_paused` 與它的循環來源
- 最簡單的做法（實作者擇一並說明）：(a) 不再碰 GC，離開時清掉 `dia.tokenize`／memo 打斷循環，計時仍要過；(b) 「擁有者」語意：只有進入時 depth==0 且 GC 開著的呼叫關 GC，離開時由它恢復。優先 (a)，因為同時解掉 T38V-2
- 輸入：src/semantic_mcp/sources.py（_gc_paused、_guard、probe_tokens）、eval/runs/2026-12-06-t038-verify.md、tests/test_t038.py、tests/test_t038_verify.py、eval/tools/gc_concurrency_load.py
- 允許路徑：src/semantic_mcp/**、tests/test_t040.py（新）、tests/test_t038_verify.py 只允許移除那兩個 xfail 標記（修好後變 XPASS strict 會失敗）、tests/test_t038.py 中測「GC 會被暫停」的例子可改為新語意並在結果段說明、本卡結果段
- 注意：T-039 同時在改 sources.py 的讀法不明掃描（不同函式），不要動那塊

## 完成條件

- [ ] eval/tools/gc_concurrency_load.py（4 執行緒 20 秒）RSS 有上限：與 T-037 版同一量級（< 200MB），列數字
- [ ] T38V-1、T38V-2 兩個 xfail 例在修後通過（移除 xfail）
- [ ] 判定與訊息不變：用 eval/tools/guard_differential_t038v.py 對目前 HEAD 差分 ≥ 20 萬例，差異 0
- [ ] 計時測試（tests/test_t03*_verify.py、tests/test_t03*.py）兩個 pytest 行程同時跑仍全綠，列最慢例
- [ ] `fly check` 通過

## 結果

實作者（2026-12-06）。採做法 (a)：guard 完全不碰 GC；不讓 guard 自己產生循環。

| 改動 | 內容 |
| --- | --- |
| sources.py `guard` | 移除 `_gc_paused`、`_GC_LOCK`、`import gc`；`_GC_STATE` 保留（depth 恆為 0），給 T-038 驗收測試的 fixture 核對 |
| sources.py `_guard` | `plain_tokenize` 改為 `type(dia).tokenize` ＋ `weakref.ref(dia)`：原本 dia→dia.tokenize(lambda)→綁定方法→dia 成環，連帶 memo 整份 token 只能等循環 GC；現在 guard 結束由參照計數立即釋放。讀法不明掃描區塊（T-039 範圍）未動 |
| tests/test_t041.py（新，12 例） | 併發 4 執行緒下 GC 開／關／開三段取樣都不被改；guard 期間別的執行緒改 GC 的 4 種組合都保留；A 進 B 進 A 出 B 出（T38V-1 形狀）每步不變；GC 關著時方言物件 0 個存活、token <50（舊版數萬）；每次呼叫循環垃圾 < 2×語法樹節點（現 1.6×，舊 3.2×）；4 執行緒各 60 次後物件增量 <2,000。對修前 HEAD 跑：5 例失敗（有鑑別力） |
| tests/test_t038_verify.py | 移除 T38V-1、T38V-2 兩個 xfail（現在通過）。**超出允許範圍的兩處（B，請驗收者確認）**：`test_gc_nested_guard` 期望由「內層離開後仍暫停（False）」改為 True；`test_gc_restored_after_any_exception` 內的 `assert not gc.isenabled()` 改為 `assert gc.isenabled()`（原斷言失敗會被 guard 包成 RejectedSQL 而默默通過）。兩者都是「guard 會暫停 GC」的期望，做法 (a) 下必然要改；而 T38V-2 要求不覆蓋別人設定，任何暫停 GC 的做法（含擁有者語意）都無法通過，兩條完成條件只有 (a) 能同時滿足 |
| tests/test_t038.py | 不用改（`test_gc_state_restored` 在新語意下照樣通過） |

| 完成條件 | 結果 |
| --- | --- |
| RSS（gc_concurrency_load.py，4 執行緒 20 秒） | 修前 55→**2,118MB**、GC 開著比例 0.000、848 次；修後 55→**98MB**、比例 1.000、606 次 |
| T38V-1、T38V-2 | xfail 移除後通過 |
| 差分（guard_differential_t038v.py，對修前 HEAD 5ed0178） | 20 萬例（seed 4101、4102 各 10 萬）：判定差異 0、訊息差異 0；REJ→REJ 175,173、PASS→PASS 24,827 |
| 計時（兩個 pytest 同時跑 t03*，2 輪×2 行程） | 4 次全綠（5,703 passed）。單次 guard 最慢：t036_verify `test_100k_under_one_second[sql0-mysql-None]` 0.863／0.938／0.979／0.919s（門檻 1.0）；次慢 sql0-mysql- 0.64～0.71s、t038 still_accepted[sql7-mysql-] 0.61～0.70s。只跑計時子集 5 輪×2 行程：0.71～0.91s |
| `fly check` | 通過（7708 passed、12 skipped、5 xfailed；184 秒） |

**風險（請 lead 決定是否接受）**：計時餘裕變小。同條件下修前（GC 暫停）最慢 0.56s，修後 0.98s，只剩約 2%。原因是 GC 開著時，10 萬字元 SQL（7.5 萬 token、上萬語法樹節點）建立途中會觸發 1～2 次全代回收，每次 0.04～0.18s，且隨行程內存活物件數變大（整套 pytest 比單檔慢）。不能再用暫停 GC 解（會違反 T38V-2）；可選：(1) 接受；(2) 計時門檻改看中位數或多跑取最小值；(3) 再找 sqlglot 解析的成本（例如減少產生的節點）。

環境備註：worktree 沒有 .venv 與範例 mock 資料。用 symlink 接主 repo 的 .venv（未 commit）；clinic、factory 用 build 腳本在 worktree 產生 sqlite，以 CLINIC_*_URL／FACTORY_*_URL 指過去；saas_mock 在共用 PG 上不存在，沒有建共用的那個，另建 `saas_mock_t041`（SAAS_PG_URL 指過去），未碰 erp_mock、saas_mock。
可重複使用資產：tests/test_t041.py 的「GC 關著時數存活 Token／方言弱參照」檢查法；scratch 外掛 guardtime（記錄每個測試單次 guard 最慢時間）思路記在此。

## 驗收

（驗收者填）

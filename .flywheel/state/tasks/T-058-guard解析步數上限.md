# T-058 guard 解析沒有時限（T42V-1 高：IF 長串指數解析；T42V-2 低：athena 捷徑）

- 誰要的：lead（eval/runs/2026-12-06-t042-verify.md）；對應 H-003（上線安全：一個請求可佔住一條執行緒與一顆 CPU 數小時）
- 能做小一點嗎：不行，阻斷服務。最簡單＝給整段解析加通用的步數上限（不只擋 IF，任何指數回退都擋），超過就以「查詢太複雜」拒絕（fail closed）
- 輸入：eval/runs/2026-12-06-t042-verify.md、tests/test_t042_verify.py（5 xfail）、src/semantic_mcp/sources.py（_guard 解析、_backtrack_parser、_plain_chain）、tests/test_t042.py、tests/test_t041.py（guard 不碰 GC）
- 允許路徑：src/semantic_mcp/sources.py、tests/test_t058.py（新）、tests/test_t042_verify.py 只允許移除修好者的 xfail、docs/performance.md、本卡結果段

## 完成條件

- [ ] T42V-1：解析步數上限（例如 parser `_advance`／回退次數，與 token 數成比例＋常數上限），超過就拒絕；`guard("SELECT " + " - ".join(["IF"]*n), d)` 對 n=1..60、所有支援方言，每例 ≤ 1 秒（thread_time）且判定為拒絕或與修前相同
- [ ] 不只 IF：自己找 ≥ 3 種其他會讓 sqlglot 指數回退的寫法（例如其他可當函式也可當名稱的關鍵字），一併證明有界
- [ ] T42V-2：小段解析後確認回退追蹤真的生效，否則不走捷徑；athena IF 長串判定回到修前
- [ ] 正常查詢不受影響：差分（eval/tools/guard_differential_t042v.py 與 t047v）對修前 HEAD ≥ 20 萬例，判定與訊息差異只允許「原本逾時／指數」那類，逐類列數
- [ ] fly check 通過（load < 6）

## 結果

實作者 2026-12-06。完成條件五項都做了（勾選留給驗收）。修前＝0e3c7e1（sources.py 與整包現抽到 scratch `t058/old/`）。

| 項目 | 做法 | 數字 |
| --- | --- | --- |
| T42V-1 上限 | `_step_limited(cls)`：解析器子類別，每次 `_advance`（前進、退回都算）扣共用剩餘步數，扣完丟 `_ParseBudgetExceeded`（非 ValueError／ParseError，sqlglot 不會攔）。上限＝token 數×5＋2 萬，放在這次 guard 自己的方言物件上（`dia.t058_left`、`dia.parser_class`）；解析器建立時連同屬性裡的解析器（athena 的 trino／hive）一起換類別、共用同一份；`/*+ */` 提示另建的解析器也扣同一份。`guard` 接住後 `_drop_frames` 再回「查詢太複雜（解析時要反覆往回重試），無法在時限內檢查，拒絕執行；請簡化查詢」 | 正常查詢：整個測試套件 67,119 次整段解析，長查詢每 token 1.0–2.0 步、短查詢最多約 500 步；41 種常見寫法×4 方言最高 1.88 步／token。額外成本：解析本身 +5%（27.5k 步 0.123→0.129 s），guard 10 萬字元 +0–13%（load 7 時量，雜訊大） |
| 不只 IF | 隨機短串找「步數／token」高者再量成長，另找到 4 種：`x JOIN y, x JOIN y, …`、`JOIN START JOIN START …`、`STRUCT ( STRUCT ( …`、`BINARY(BINARY(…1…))`（mysql ×3／段，其他方言 ×2）。掃描過：4,455 字連成單字串（7 種分隔×6 方言、21 種分隔×3 方言）、42 種巢狀模板×9 方言、66 種語句模板×14 方言、每個字的 `W(`／`W ` 巢狀×16 方言、隨機短串 2 萬例×10 方言 | sweep（每例子行程，新版逾時 10 s、修前 5 s）：6 種（IF 大小寫）×n=1–60×32 方言設定＝**11,520 例，0 例不合格，每例最長 0.303 s CPU**。9,119 例「查詢太複雜」拒絕（約 n≥12 起；修前 n=12–18 放行但要 0.06–3.6 s，19 起逾時）、1,760 例放行與修前相同、641 例拒絕且訊息與修前相同 |
| T42V-2 | `_backtrack_parser` 也數 `_advance` 次數；小段解析後次數 < 小段 token 數（追蹤沒生效）就不走快速路徑 | athena 一律退回整段解析；IF 長串回到修前（≥45 段「巢狀太深」、短的被上限拒絕）。其他方言快速路徑照舊（測試確認 postgres／mysql／trino／presto／不明） |
| 差分 | scratch `t058/tools/diff_t058.py`（沿用 t042v 的 case_word／case_random 與 t047v 的 gen，判定＋訊息全文，每例新舊各限 3 s） | **22 萬例**：t042v 語料 12 萬（seed 5801）＝相同 119,976、修前逾時→新版「太複雜」19、athena T42V-2 類 5（4 例修前快速路徑放行→新「巢狀太深」、1 例→新「太複雜」）、其他 0；t047v 語料 10 萬（seed 5802）＝**全部相同** |
| fly check | 一次通過（497 s；開始 load 3.3、結束 2.5） | 9,810 passed、6 skipped、30 xfailed；4 個語意包 ✓ |

- 新測試 `tests/test_t058.py` 86 例（約 110 s）：IF 1–60×6 主要方言、IF 抽樣×其他 24 方言、其他 4 種寫法×9 方言（都在子行程、設逾時）；4 種寫法無上限時確實指數；訊息；athena 內部解析器與 hint 解析器共用上限；6 種正常大查詢用量 < 上限一半；長 `IF(…)` 函式放行；athena 不走快速路徑、其他方言照走；GC 關著時被上限拒絕的呼叫不留方言與 token。對修前：非子行程的 10 例失敗，子行程的會逾時。
- tests/test_t042_verify.py 只移除 5 個 xfail 標記（T42V-1×2、T42V-2×3），檔頭 docstring 沒動。tests/test_t041.py 全綠，guard 內沒有 gc 呼叫。
- 剩餘風險（寫進 docs/performance.md）：上限與 token 數成比例，前面墊 10 萬字元便宜 token 再接指數寫法可吃滿：多數 1.0–2.5 s，最壞 MySQL `JOIN START` 串約 5 s（修前是幾小時到無限）。要更緊需另加 CPU 時間上限（會讓判定受負載影響），未做，交 lead 決定。
- 可重複使用資產：scratch `t058/tools/`：`sweep.py`（每例子行程＋kill 的指數案例掃描）、`fuzz_ratio.py`／`find_exp.py`／`find_nest.py`（找回退寫法）、`stepstats_plugin.py`（pytest 外掛記每次整段解析步數）、`padded.py`（最壞情況）、`diff_t058.py`。

## 驗收

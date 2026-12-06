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

## 驗收

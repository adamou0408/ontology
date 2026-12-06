# 效能與容量建議

依 2026-12-05 規模測試（約 100 萬列明細的 PostgreSQL 16，完整報告 `eval/runs/2026-12-05-perf-report.md`）。

## 測得的數字（中位數）

| 動作 | 時間 | 說明 |
| --- | --- | --- |
| 啟動 server | 1.9 s | 載入語意 0.5 s |
| context／search／get／describe_source | 毫秒級 | 與資料量無關 |
| 常見彙總查詢（40 萬～100 萬列） | 50–170 ms | |
| 每客戶子查詢（Q35） | 只有主鍵 6.7 s → 加索引 0.12 s | 索引是最大的槓桿 |
| fanout 單一區域完整鏈 | 2.4–4.4 s | |
| fanout 全公司（47 萬列起） | 35–54 s | 超過一般用戶端逾時，應縮小範圍 |
| 5 個 server 同時跑驗收題 | 每支慢 2–3 倍，無錯誤 | |

### SQL 檢查（guard）與 heap 大小（T-054，2026-12-06）

guard 檢查一段 10 萬字元的 SQL 會配置 10 萬級的 token，常觸發 Python 的老年代回收；回收要掃整個行程的 heap，所以 heap 越大 guard 越慢。server 載入語意包、建好服務後呼叫一次 `gc.freeze()`（`deploy.freeze_startup_heap`，只在啟動時；guard 內不碰 GC），啟動時的長期物件就不再被掃。

| 量的時點（同一個 pytest 行程，CPU 時間中位數，mysql、sql_mode 不明） | 物件數 | SQL0（`SELECT 1 --x` ×2.5 萬） | `x-x-…` 10 萬字元 |
| --- | --- | --- | --- |
| 行程開始 | 約 7.9 萬 | 0.224 s | 0.252 s |
| 跑完 8,700 個測試，不凍結 | 約 49.5 萬 | 0.428 s（1.91 倍） | 0.479 s（1.90 倍） |
| 同上，`gc.collect(); gc.freeze()` 之後 | 約 49.5 萬（凍結） | 0.192 s（0.86 倍） | 0.215 s（0.85 倍） |

凍結後的耗時不再隨 heap 變大（還略低於開始時，因為開始時的 7.9 萬個物件也被凍結）。計時測試同樣在量之前凍結、量完解凍（`tests/test_t042.py` 的 `frozen_heap`）。

注意：`gc.freeze()` 是永久的。啟動時已存在、之後才變成循環垃圾的物件永遠收不回。目前執行期會被換掉的大物件只有語意 Store（重新載入時），已確認沒有循環；將來若加入會在執行期替換、內含循環的啟動物件（例如快取 sqlglot 語法樹），要先確認不會累積。計時測試用的 `frozen_heap` 在 `tests/conftest.py`，用到時鐘的測試自動套用：收集時的 hook 只在 `item.stash` 記旗標，由 autouse fixture `_auto_frozen_heap` 依旗標凍結、結束一定解凍（T-062；在 `pytest_collection_modifyitems` 裡 `add_marker(usefixtures(...))` 不會生效，因為 fixture 清單在建立 item 時就算好了，T57V-2）。

## 上線前要做

1. **建索引**（以鼎新為例；其他系統依同樣原則：以客戶、日期、來源單號查詢的欄位）：

   ```sql
   CREATE INDEX ON coptc (tc004); CREATE INDEX ON coptc (tc003);
   CREATE INDEX ON coptg (tg004); CREATE INDEX ON coptg (tg003);
   CREATE INDEX ON copth (th014, th015);
   CREATE INDEX ON copti (ti004); CREATE INDEX ON copti (ti005, ti006);
   CREATE INDEX ON acrta (ta004);
   CREATE INDEX ON acrtb (tb005, tb006);
   CREATE INDEX ON acrtk (tk004);
   CREATE INDEX ON acrtl (tl005, tl006);
   CREATE INDEX ON copma (ma018);
   ```

   若函式池的 SQL 用「欄位相接」比對鍵值（`a || '-' || b IN :list`），一般索引用不上，需另建運算式索引，或把函式改寫成分欄比對。

2. **限制記憶體**：以 systemd `MemoryMax`（或容器記憶體上限）限制 server 行程，例如 2 GB。

3. **連線數**：每個 server 行程一個連線池（預設 2＋溢出 3）。人數多時估算 `max_connections`，或在前面放 pgbouncer。

4. **問題範圍**：全公司明細層級的 fanout 會碰到列數與時間上限；請 AI 先縮小到單一區域或期間，或先彙總。

## 驗收檢查（`check`）

約 6 秒，主要是跑驗收題；資料量變大時時間跟著長。很大的資料庫可只在核可時跑，日常用 `check --fast`。

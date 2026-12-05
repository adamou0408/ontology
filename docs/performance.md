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

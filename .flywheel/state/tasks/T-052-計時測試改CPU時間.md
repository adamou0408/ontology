# T-052 實作者寫的計時測試改量 CPU 時間（負載下 fly check 不穩）

- 誰要的：lead（T-047 合併後 fly check 在 load 12／4 核時紅 3 例：test_t042::test_sql0_median_under_half_second[mysql-、mysql-None]、test_t047::test_100k_four_readings_under_one_second[mysql-None]；不是程式退步，是同時跑多個 agent）；對應 H-003
- 能做小一點嗎：只改「實作者自己寫的」計時測試（tests/test_t0NN.py，不含 *_verify.py）；門檻數字不變，只把 time.perf_counter 換成 time.thread_time（只算本執行緒 CPU 時間，不受其他行程搶 CPU 影響）
- 輸入：tests/test_t0*.py（不含 _verify）中用 perf_counter 量 guard 的測試
- 允許路徑：tests/test_t0*.py（不含 *_verify.py）、本卡結果段

## 完成條件

- [ ] 列出所有被改的測試（檔名::函式），門檻不變
- [ ] 每個被改的測試在無負載單跑時，修前修後量到的數字相近（列表），證明沒有放寬
- [ ] 用 `stress`-式負載（例如另開 6 個 `python3 -c "while 1: pass"` 行程）跑被改的測試 3 次全綠；跑完記得結束那些行程
- [ ] `fly check` 通過

## 結果

## 驗收

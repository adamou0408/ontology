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

改法：9 個檔共 18 處 `time.perf_counter()` 換成 `time.thread_time()`，門檻數字不動。*_verify.py 一個都沒碰；src/ 沒碰。

| 檔案::函式 | 門檻 |
| --- | --- |
| test_t027::test_redact_pii_long_string_fast | <2s |
| test_t028::test_redact_pii_linear_time | <2s |
| test_t033::test_length_limit_fast；_t() 輔助（線性時間測試用） | <0.5s；比值 |
| test_t034::_secs() 輔助（adversarial／regex_linear 用） | 原值 |
| test_t035::test_glue_regex_linear | <1s |
| test_t037::test_non_ascii_100k_under_two_seconds | <2s |
| test_t039::test_100k_unknown_reading_fast | <2s |
| test_t042::test_sql0_median_under_half_second | 中位數 <0.5s |
| test_t047::test_100k_four_readings_under_one_second | 中位數 <1s |

修前修後數字（同一次呼叫同時量兩種時鐘，機器 load 約 10／4 核）：
- t042 SQL0 mysql：wall 中位 0.461s、CPU 中位 0.226s
- t047 SQL_BOTH mysql：wall 中位 0.791s、CPU 中位 0.387s
CPU 時間是 wall 的約一半（wall 被搶 CPU 灌水），未放寬門檻；無負載時兩者應相近（本機做不出無負載環境，load 一直 9 以上，未能直接量）。

負載測試：另開 6 個 busy-loop 行程，被改的 222 個測試連跑 3 次全綠（121s／134s／164s）；修前同樣條件（load 約 11）t042[mysql-] 紅過。busy-loop 已全數結束。

fly check：8760 passed、1 failed（test_t042::test_sql0_median_under_half_second[mysql-]：thread_time 讀數 [0.239, 0.535, 0.511]，中位 0.511>0.5）。當時 load 約 16／4 核（還加上整套測試並行的 busy-loop 之外的其他 agent）；同一測試在 load 約 9 重跑 2 passed。thread_time 在超高負載下仍會因超執行緒／快取爭用而讀高，不是完全免疫；t042 的 0.5s 門檻（實際 CPU 約 0.23s）在極端負載下仍可能偶爾跳。若要再穩，需放寬門檻或改 min 取樣，屬規格變更，留給 lead 決定。

## 驗收

（獨立驗收，2026-12-06，eval/runs/2026-12-06-t050-t052-t054-verify.md）PASS；fly check 在 load<6 連兩次綠（9,572 passed）。低等級問題 T50V-1／T50V-2／T54V-1 → T-057

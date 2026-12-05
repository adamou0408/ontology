# T-004：P1b 函式池 fan-out

- 狀態：完成（獨立驗收 PASS WITH ISSUES → 8 項修正後全綠）
- 執行角色：implementer（獨立 agent）；驗收由另一個 agent
- 擁有者：lead
- 追溯：docs/architecture.md 3.7；H-003 R1–R7；D-008、D-009、D-013

## 目標

給第一個函式一組輸入值，沿語意型別自動展開到所有下游函式，每個函式回傳一個 DataFrame。

## 輸入（只讀這些）

- `src/semantic_mcp/*.py`（entities.py 的 Function／Param／Output、store.py、sources.py）
- `docs/architecture.md` 3.7、`.flywheel/state/hypotheses/H-003.md`
- `semantics/core/functions/`、`semantics/core/types/`
- `.flywheel/state/KNOWHOW.md`

## 介面（T-003 的 MCP server 會呼叫，不得改名）

```python
# src/semantic_mcp/fanout.py
def plan(store, fn_id: str, target: str | None = None, max_depth: int = 5) -> list[Edge]   # 展開圖，不查資料
def fanout(store, fn_id: str, inputs: dict[str, list], target: str | None = None,
           max_depth: int = 5, max_rows: int = 100_000, batch: int = 5_000) -> FanoutResult
# FanoutResult: frames: dict[fn_full_id, pandas.DataFrame]；steps: list[dict]（函式、輸入筆數、輸出筆數、source、查詢時間、是否被截斷/停止與原因）
# 另提供 FanoutResult.to_json(max_rows_per_frame=200) -> dict（給 MCP 回傳用）
```

## 規則（architecture 3.7）

- 串接只看語意型別：上游 Output.type == 下游 Param.type 就接上；同型別多個輸出欄位都接
- 上游輸出 DISTINCT 後傳下去；去掉 None
- 不允許循環；同一函式在一次展開只執行一次；`target` 指定時只走通往 target 的路徑
- 預設 5 層；任一函式輸出超過 max_rows 就停止往下並在 steps 說明
- 參數超過 batch 個值自動分批查詢再合併
- 只執行 status=approved 的函式；draft 函式出現在 plan 但標示不執行
- 下游函式有多個參數時：全部參數都有上游值才執行；缺的參數在 steps 說明
- 每個函式依自己的 Source 連線（跨資料庫），經 sources.run 唯讀執行

## 完成條件

- [x] `src/semantic_mcp/fanout.py` 照上面介面
- [x] `tests/test_fanout.py`：用兩個不同 SQLite 檔當兩個 Source 測跨資料庫串接；DISTINCT、循環、target、max_rows 停止、分批、draft 不執行、多參數
- [x] 在 mock PostgreSQL 上（`postgresql+psycopg://dev:dev@localhost/erp_mock`，資料庫已經在跑；**絕對不要重建或 DROP 任何東西**）從 `customers_by_region` 輸入區域 N 展開到收款，結果寫進「結果」一節（每層筆數）
- [x] `__main__.py` 加 `fanout <fn> <param>=<v1,v2>` 指令方便手動試
- [x] `python3 .flywheel/bin/flywheel.py check` 綠燈
- [x] 把結果寫回本任務單

## 不做

MCP 工具註冊（T-003）、API 來源的函式（第二階段）、對照函式。

## 結果

（implementer，2026-12-05）

**產出**：`src/semantic_mcp/fanout.py`（新）、`tests/test_fanout.py`（新，12 個測試）、`src/semantic_mcp/__main__.py`（加 `fanout` 指令）。沒有改 entities.py／meta.py／store.py／sources.py，也沒有改函式 YAML（五個函式在 mock 上都正確）。

**mock PostgreSQL 實跑**：`.venv/bin/python -m semantic_mcp fanout customers_by_region regions=N`

| 層 | 函式 | 輸入（DISTINCT 後） | 輸出列數 |
| --- | --- | --- | --- |
| 0 | customers_by_region | regions=1 | 144 |
| 1 | orders_by_customer | customers=144 | 603 |
| 2 | shipments_by_order | orders=603 | 498 |
| 3 | ar_by_shipment | shipments=498 | 475 |
| 4 | receipts_by_ar | ars=475 | 235 |

用一段手寫 CTE（同樣條件）核對，五層筆數 144／603／498／475／235 完全一致。各層查詢 < 0.1 秒。`--max-rows 550` 時停在第 1 層、下游標 skipped 並寫明原因；`--target ar_by_shipment` 不跑 receipts_by_ar。

**介面補充**（給 T-003）：
- `Edge(src, column, type, dst, param, depth, executable)`，`to_dict()`；`plan()` 依執行順序回傳
- `FanoutResult(frames, steps, edges, notes)`；`notes` 放「循環被切掉的邊」「超過 max_depth 未展開的函式」
- step 欄位：`fn, depth, status(ok/stopped/skipped/error/draft…), inputs{參數:值個數}, rows, source, queried_at, seconds, batches, truncated, stopped, reason`
- `to_json(max_rows_per_frame=200)`：frames 每個帶 `columns, rows, row_count, rows_omitted`；Decimal／日期已轉成 JSON 值
- 函式可用 id 或全名；起點參數名稱錯、缺參數 → ValueError；找不到函式 → KeyError；target 接不到 → ValueError

**做法決定（C 級）**：層數 = 從起點的最短步數（起點第 0 層，max_depth=5 即最多往下 5 步）；執行順序用拓撲排序，遇到循環時挑層數最淺的先排、指回它的邊切掉並寫進 notes；target 模式保留 target 的所有上游（多參數函式的其他參數上游也會一起跑）；部分上游沒值時用有值的上游執行並在 reason 說明；上游 0 列時仍以 `IN (NULL)` 查一次以取得欄位名（PostgreSQL 的空 `IN ()` 會型別錯誤）；分批後若 SQL 最外層是 SELECT DISTINCT／UNION 會再去重；單一函式出錯只影響它的下游。

**已知限制**：
- 多參數分批是各參數分塊的笛卡兒積（兩個參數各 1 萬值 → 4 批）；值很多時批數會成長
- max_rows 截斷保留的是「前 N 列」，沒有排序保證
- 分批去重只看最外層 DISTINCT／UNION；最外層 GROUP BY 彙總的函式分批後結果會不同（目前函式池沒有這種函式）
- 從 sources 匯入了私有名稱 `_DIALECT`、`_PARAM`（解析 SQL 用）

**給 lead 的 KNOWHOW 候選**：worktree 裡直接用主 repo 的 `.venv` 會 import 到主 repo 的 `src`（editable 安裝）→ 在 worktree 建自己的 venv，用 `.pth` 先放 worktree 的 `src`、再接主 venv 的 site-packages。

**fly check**：通過（語意檢查＋pytest 65 passed）。

### 修正（獨立驗收 PASS WITH ISSUES 後，依 D-022）

| # | 問題 | 修正 |
| --- | --- | --- |
| 1 | 循環卡住時挑到只在循環下游的函式，切掉鑽石的正常邊 | 先算強連通元件（Tarjan），卡住時只在「外部上游都排好」的循環元件內挑最淺的；只切元件內的邊 |
| 2 | 分批＋DISTINCT 時以去重前列數判斷 max_rows，後面批次被靜默漏掉 | 會去重的函式每批取 max_rows+1 列、每批合併去重後才判斷；超過就標 stopped／truncated |
| 3–5 | OR、同一參數出現兩次、GROUP BY／彙總分批後結果不同 | `_batch_unsafe` 用 sqlglot 判斷（最外層 GROUP BY／HAVING／彙總／LIMIT、參數出現不只一次、參數條件在 OR 或 NOT 底下）→ 不分批一次查完並在 reason 說明；值超過 50,000 個（`MAX_UNBATCHED`）→ status `refused` |
| 6 | to_json 遇 NaN／Infinity（float、Decimal）不是合法 JSON 或丟錯 | 一律轉 null，可通過 `json.dumps(allow_nan=False)`；NaT／NA 也轉 null |
| D-022 | 上游失敗／停止／被跳過時下游仍標 ok | 下游標 `partial`，並往下傳遞 |
| D-022 | CLI 參數錯誤印 traceback | 印一行錯誤訊息、exit 2 |

- 已合併 `claude/eloquent-faraday-o5nh8z`；`tests/test_fanout_verify.py` 的 8 個 strict xfail 全部轉綠並移除標記；`tests/test_fanout.py` 新增 partial、不分批與上限、`_batch_unsafe` 判斷（9 例）、CLI 錯誤的測試（共 24 個）
- step 的 status 新增兩個值：`partial`、`refused`（給 T-003）
- 新增的「NOT 底下的參數不分批」是驗收沒列、但同理的情況（`NOT IN` 分批後會多出列）
- mock PostgreSQL 重跑：144／603／498／475／235，不變
- fly check（PYTHONPATH=worktree/src）：通過，171 passed


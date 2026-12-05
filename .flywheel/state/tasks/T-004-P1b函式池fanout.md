# T-004：P1b 函式池 fan-out

- 狀態：進行中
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

- [ ] `src/semantic_mcp/fanout.py` 照上面介面
- [ ] `tests/test_fanout.py`：用兩個不同 SQLite 檔當兩個 Source 測跨資料庫串接；DISTINCT、循環、target、max_rows 停止、分批、draft 不執行、多參數
- [ ] 在 mock PostgreSQL 上（`postgresql+psycopg://dev:dev@localhost/erp_mock`，資料庫已經在跑；**絕對不要重建或 DROP 任何東西**）從 `customers_by_region` 輸入區域 N 展開到收款，結果寫進「結果」一節（每層筆數）
- [ ] `__main__.py` 加 `fanout <fn> <param>=<v1,v2>` 指令方便手動試
- [ ] `python3 .flywheel/bin/flywheel.py check` 綠燈
- [ ] 把結果寫回本任務單

## 不做

MCP 工具註冊（T-003）、API 來源的函式（第二階段）、對照函式。

## 結果

（執行者填）

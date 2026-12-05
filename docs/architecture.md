# 架構：可重複使用的語意層 MCP server

> 類型：參考｜讀者：開發這個專案的人與 agent｜結論：用 Python 修飾符把「語意的元模型」定義一次，自動長出儲存格式、驗證、關聯檢查與 MCP 工具；語意內容本身是資料，由 AI 透過 MCP 分析原生系統後填空、專家核可。任何 agent 掛上這個 MCP server 就能用對語意。

## 1. 定位（使用者 2026-12-05，D-005）

| # | 使用者的要求 | 設計上的意思 |
| --- | --- | --- |
| 1 | 最後的接口是 MCP server | 所有能力都以 MCP tool／resource／prompt 提供；沒有另一套 UI 是必要的 |
| 2 | Python，用修飾符與各種關聯技巧，SSOT，不容易出錯 | 每種語意物件只在一個 Python 類別定義一次，其他東西（驗證、JSON schema、MCP 工具、空格清單、文件）都從它產生 |
| 3 | 語意層由 AI 透過 MCP 分析資料、填空來 CRUD | MCP 同時提供「讀語意」與「建語意」兩組工具；建的那組要能看資料、找空格、寫草稿 |
| 4 | 可重複使用：任何 agent 掛上就懂語意，能理解原生系統的 API、資料庫、資料解讀 | 語意內容與程式分離；換一個系統只換語意內容，不改程式 |

## 2. 全貌

```mermaid
flowchart LR
    subgraph 原生系統
        DB[(資料庫)]
        API[API / OpenAPI]
    end
    subgraph semantic-mcp
        MM[元模型<br/>Python 類別＋修飾符<br/>唯一真相]
        ST[(語意內容<br/>YAML，git 管版本)]
        RT[讀取工具<br/>search / get / context / query]
        BT[建置工具<br/>profile / gaps / propose / approve]
        CK[檢查<br/>欄位、關聯、SQL 可執行、驗收題]
        MM --> RT & BT & CK
        RT --> ST
        BT --> ST
    end
    A1[任何 agent] -->|問數、呼叫 API| RT
    A2[建置用 agent] -->|分析資料、填空| BT
    H[資料負責人] -->|核可| BT
    BT -.讀樣本與統計.-> DB & API
    RT -.唯讀查詢.-> DB
```

元模型是唯一真相；語意內容是資料；MCP 工具和檢查都從元模型產生，不手寫第二份。

## 3. 元模型：要描述哪些東西

| 物件 | 描述什麼 | 從試點來的例子 |
| --- | --- | --- |
| Source | 一個原生系統：資料庫或 API | `retail_db`（SQLite） |
| Table / Endpoint | 一張表或一個 API 端點 | `orders`、`GET /orders` |
| Field | 欄位或參數，以及它的業務意思 | `orders.paid_at`＝付款時間 |
| CodeSet | 代碼對照 | `cust_type`：1 個人、2 企業、3 內部員工 |
| Relation | 物件之間的關聯路徑 | 交易地區：`orders.store_id → store.region_code` |
| Concept | 業務用語 | 活躍客戶、新客戶 |
| Metric | 可計算的指標：公式、日期欄位、粒度 | 營收、訂單數、客單價 |
| Rule | 跨物件的共通規則，明確宣告套用範圍 | 內部員工不計入任何業務指標 |
| Example | 正面與反面例子 | 「營收」不是 `SUM(amount)` |

每個物件都有 `status`：`draft`（AI 寫的）→ `approved`（專家核可）→ `deprecated`。

## 4. SSOT 怎麼做到：修飾符與關聯

```python
@entity("metric")                      # 註冊到 registry：決定存放位置、產生 MCP 工具與 JSON schema
class Metric(Semantic):
    name: str
    aliases: list[str] = []
    definition: str
    not_: list[str] = required(min=1, label="不是")   # 缺了就列進空格清單
    base_sql: SQL = executable()                       # 檢查時真的在來源上執行
    time_field: Ref[Field]                             # 指向 Field，不存在就驗證失敗
    rules: list[Ref[Rule]] = []                        # 明確套用的共通規則
    examples: list[Example] = required(min=1)

@rule_applies_to(Metric, Concept)       # 共通規則自動展開到所有適用物件
class ExcludeInternal(Rule): ...

@mcp_tool(reads=Metric)                 # 工具的輸入輸出 schema 由元模型產生
def get(id: str) -> Expanded[Metric]: ...
```

| 技巧 | 解決什麼 |
| --- | --- |
| `@entity` 註冊表 | 新增一種物件只寫一個類別，CRUD 工具、schema、檔案位置自動跟上 |
| `Ref[T]` 型別化的參照 | 關聯是型別，不是字串；指到不存在的東西，存檔就失敗 |
| 反向索引 | 由 `Ref` 自動建立「誰用到我」，刪除或改名時列出影響範圍 |
| `required()`、`executable()` 等欄位修飾 | 規則寫在欄位上；同一份宣告同時用來驗證、找空格、產生提示 |
| `@rule_applies_to` | 共通規則只寫一次，讀取時自動合併進每個適用物件（解決試點 Q18 的矛盾） |
| `Expanded[T]` | 回給 agent 的永遠是展開後的完整語意：參照、代碼、規則、例子都一起附上 |

## 5. MCP 介面（第一版）

| 組別 | 工具 | 做什麼 |
| --- | --- | --- |
| 讀 | `search(text)` | 依名稱與別名找語意物件 |
| 讀 | `get(id)` | 取得展開後的完整定義 |
| 讀 | `context(question)` | 給一個問題，回傳回答它需要的所有語意（agent 最常用） |
| 讀 | `describe_source(source)` | 原生 schema＋每個欄位的業務意思 |
| 讀 | `query(sql)` | 唯讀執行查詢（是否提供見 OQ-011） |
| 建 | `profile(source, table)` | 欄位統計、相異值、樣本，讓 AI 推斷代碼與意思 |
| 建 | `gaps()` | 空格清單：沒有意思的欄位、沒有對照的代碼、缺「不是」或例子的指標 |
| 建 | `propose(kind, data)`／`update`／`delete` | 寫入草稿，先過元模型驗證 |
| 建 | `approve(id)` | 專家核可（是否需要見 OQ-009） |
| 建 | `evaluate()` | 用驗收題量分數，防止改壞 |

另提供 MCP prompt「建立語意層」：引導建置 agent 照「profile → gaps → propose → 請人核可」的順序做。

## 6. 從試點帶過來的東西

| 試點產出 | 在新架構中 |
| --- | --- |
| `mock/build_db.py` | 測試用原生系統 |
| `eval/questions.yaml`、計分程式 | `evaluate()` 與回歸測試；分數不能退步 |
| `concepts/*.yaml` 12 張卡 | 轉成新格式，作為「人寫的標準語意」，用來比較 AI 填出來的語意 |

## 7. 分階段

```mermaid
flowchart LR
    P0[P0 元模型＋儲存＋檢查<br/>12 張卡轉新格式] --> P1[P1 讀取工具<br/>agent 經 MCP 作答 ≥ 95%]
    P1 --> P2[P2 建置工具<br/>從空白由 AI 建語意，量分數與人工核可次數]
    P2 --> P3[P3 API 來源、其他資料庫、打包發佈]
```

P2 是 H-002 真正的考驗：AI 自己填出來的語意，能不能接近人寫的分數。

## 8. 技術選擇（B 級，lead 決定，見 DECISIONS）

| 項目 | 選擇 | 理由 |
| --- | --- | --- |
| MCP 實作 | 官方 Python SDK（`mcp`，FastMCP） | 修飾符式定義工具，和元模型風格一致 |
| 驗證 | pydantic v2 | 型別即驗證，可直接輸出 JSON schema |
| 語意內容儲存 | 一個物件一個 YAML 檔，git 管版本 | 人看得懂、diff 可審核、不需要另一個資料庫 |
| 原生資料庫連線 | SQLAlchemy（第一版測 SQLite） | 換資料庫只換連線字串 |
| 套件管理 | `pyproject.toml`＋uv | 掛 MCP 時可用 `uvx` 一行啟動 |

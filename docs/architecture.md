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
| SemanticType | 語意型別：跨表、跨 API 都是同一種東西的值 | `CustomerId`：`customer.cust_id`、`orders.cust_id`、API 參數 `customerId` |
| Function | 函式池裡一個參數化的 SQL 函式，輸入輸出都標上語意型別 | `orders_by_customer(cust_id: CustomerId[])` |
| Action | 可以對原生系統做的事，指定執行器與副作用 | 查營收（sql）、Hold 訂單（http）、核可語意（human） |
| Provenance | 每個物件與欄位值的出處：來源、位置、可信度、收集器、核可者 | 營收口徑出自「Metabase 月報 #12 的計算欄位」，可信度高 |

每個物件都有 `status`：`draft`（AI 寫的）→ `approved`（專家核可，D-007）→ `deprecated`。只有 approved 的物件會給問數的 agent 使用。

## 3.5 元模型和語意內容的關係

```mermaid
classDiagram
    class Metric {
      <<元模型：Python 類別>>
      name: str
      not_: list~str~ 必填
      base_sql: SQL 可執行
      time_field: Ref~Field~
      rules: list~Ref~Rule~~
    }
    class revenue_yaml {
      <<語意內容：一個 YAML 檔>>
      name = 營收
      not_ = [orders.amount ...]
      time_field = orders.paid_at
      rules = [exclude_internal]
    }
    Metric <|.. revenue_yaml : 是它的一個實例
```

| | 元模型 | 語意內容 |
| --- | --- | --- |
| 比喻 | 表單的格式（有哪些欄、哪些必填、填什麼型別） | 填好的一張張表單 |
| 寫在哪 | Python 類別＋修飾符 | YAML 檔 |
| 誰改、多常改 | 開發者，很少改 | AI 填空、專家核可，天天改 |
| 數量 | 全公司一套 | 每個原生系統一套 |
| 關係 | 規定內容長什麼樣、怎麼驗證、產生哪些 MCP 工具 | 必須通過元模型驗證才能存檔 |

可重複使用就是這個分工：換一個系統，元模型和 MCP server 不動，只換一套語意內容。

## 3.6 動作（Action）在哪裡執行

動作本身是語意內容（寫在 YAML，要核可）；「怎麼執行」是元模型裡用修飾符註冊的執行器（`@executor("sql")`、`@executor("http")`、`@executor("human")`）。在哪裡執行，依**副作用**決定：

| 動作類型 | 例子 | 誰執行 | 守門 |
| --- | --- | --- | --- |
| 讀資料庫 | 查 11 月營收、跑函式池 | MCP server（唯讀連線） | 自動套用共通規則；只能跑 approved 的 SQL／函式 |
| 讀 API（GET） | 查某張訂單的物流狀態 | MCP server | 依 Endpoint 定義組請求；限定白名單主機 |
| 寫 API／寫資料庫 | Hold 訂單、建立退款 | MCP server，但先回傳「準備好的請求＋前置條件檢查結果」 | 每次都要人確認才送出（OQ-012）；全部留稽核紀錄 |
| 人工 | 核可語意、確認退款 | 人，透過 MCP 的 approve 類工具 | 記錄誰、何時、核可了哪一版 |
| 設計階段 | AI 分析資料、填空、提出新動作 | 建置用 agent 經 MCP | 寫出的都是 draft，不能被執行 |

```mermaid
flowchart LR
    A[agent 呼叫 run_action] --> S{動作狀態}
    S -->|draft| X[拒絕：尚未核可]
    S -->|approved| E{副作用}
    E -->|讀| R[MCP 直接執行<br/>套規則、回結果]
    E -->|寫| P[回傳準備好的請求<br/>＋前置條件檢查] --> H{人確認}
    H -->|是| W[執行並留稽核紀錄]
    H -->|否| N[取消]
```

## 3.7 函式池與串接展開（fan-out）

函式池裡的每個函式是一段參數化 SQL：**輸入參數與輸出欄位都標上語意型別**。只要某個函式的輸出欄位型別，等於另一個函式的輸入型別，兩者就自動接上，不必手寫串接。

```mermaid
flowchart LR
    I([輸入 region_code = N]) --> F1[customers_by_region<br/>RegionCode → CustomerId]
    F1 -->|DISTINCT cust_id| F2[orders_by_customer<br/>CustomerId → OrderId, StoreId]
    F2 -->|DISTINCT order_id| F3[items_by_order<br/>OrderId → ProductId]
    F2 -->|DISTINCT order_id| F4[refunds_by_order<br/>OrderId]
    F2 -->|DISTINCT store_id| F5[store_info<br/>StoreId]
    F3 -->|DISTINCT prod_id| F6[product_info<br/>ProductId]
```

輸入第一個函式的參數，系統沿語意型別自動展開，每個函式回傳一個 DataFrame。

| 規則 | 理由 |
| --- | --- |
| 參數一律是「一組值」（`= ANY(:ids)`），不是單一值 | 展開時每個函式只查一次，不會因為有 1 萬個客戶就查 1 萬次 |
| 上游輸出先 DISTINCT 再傳下去 | 使用者的要求；也避免重複放大 |
| 串接只看語意型別，不看欄位名稱 | `orders.cust_id` 與 API 的 `customerId` 名字不同，但都是 `CustomerId` |
| 不允許循環；預設最多展開 5 層，可以指定目標函式只走需要的路徑 | 避免無限展開與不必要的查詢 |
| 每一層回報筆數；超過上限（預設 10 萬列）就停下並說明 | 防止一次撈爆資料庫 |
| 函式存成語意內容（YAML），核可後才能執行 | 和其他語意一樣有版本、可審核；不需要對客戶資料庫有建立函式的權限 |
| 共通規則照樣套用 | 例如 `orders_by_customer` 會自動排除內部員工，除非函式明確宣告不適用 |

需要時可以把函式匯出成 PostgreSQL 的 `CREATE FUNCTION`，但第一版不要求寫入客戶資料庫。

### 跨資料庫、跨 API 串接

串接靠語意型別，不靠資料庫內的 join，所以每個函式可以各自屬於不同的 Source（不同的 PostgreSQL、MySQL，或一個 API 端點）。值在 MCP server 的記憶體裡傳遞：上一個 Source 的結果 DISTINCT 後，變成下一個 Source 查詢的參數。

```mermaid
flowchart LR
    I([region = N]) --> F1[CRM 資料庫<br/>customers_by_region<br/>→ CrmCustomerId]
    F1 -->|DISTINCT| X[對照函式<br/>CrmCustomerId → ErpCustomerId]
    X -->|DISTINCT| F2[ERP 資料庫<br/>orders_by_customer<br/>→ OrderId]
    F2 -->|DISTINCT| F3[物流 API<br/>GET /shipments?orderIds=<br/>→ ShipmentStatus]
```

| 要處理的事 | 做法 |
| --- | --- |
| 同一個東西在不同系統的編號 | 使用者的系統編號一致（OQ-014），直接用同一個語意型別；若日後遇到不一致，再用「對照函式」接起來，對照函式也放在函式池、要核可 |
| 一次傳太多值 | 參數超過上限（預設 5,000 個）自動分批查詢再合併 |
| 不同系統的資料時間點不同 | 每個 DataFrame 附上來源與查詢時間；需要時可指定「截至某時間」 |
| 不同資料庫的 SQL 寫法不同 | 每個函式宣告自己的 Source 與方言；檢查時在該 Source 上實際執行 |
| 權限 | 每個 Source 各自設定唯讀連線；MCP 不把一個系統的帳密用到另一個系統 |

## 3.8 同義詞

同義詞是被指向物件的一個屬性（`aliases`），不是另一份對照表；反向索引由程式自動產生，所以只有一份真相。

| 層級 | 例子 | 掛在哪裡 |
| --- | --- | --- |
| 用語 | 「業績」「銷售額」→ 營收 | Concept／Metric 的 `aliases` |
| 欄位 | 「付款時間」「入帳時間」→ `orders.paid_at` | Field 的 `aliases` |
| 代碼值 | 「B2B」「公司戶」→ `cust_type = 2`；「北部」→ `N` | CodeSet 每個值的 `aliases` |
| 型別 | API 的 `customerId`、資料庫的 `cust_id` | 同一個 SemanticType |

| 規則 | 做法 |
| --- | --- |
| 同一個詞在同一個語意包裡只能指向一個東西 | 存檔時檢查，撞名就失敗並列出衝突 |
| 同一個詞在不同語意包裡意思不同（業務的「業績」＝營收、財務的「業績」＝毛利） | 允許；`search`／`context` 依 agent 掛載的語意包決定，同時掛兩個時回傳兩個候選，並要求 agent 說明用哪一個 |
| 新的同義詞從哪來 | 建置 agent 可依問句紀錄提出（例如常有人把「進帳」當營收），一樣是 draft，核可才生效 |

## 3.9 語意包：合併與移除

不同 agent、不同部門建的語意，各自放在一個**語意包**（namespace），例如 `core`、`sales`、`finance`。語意包可以引用別的語意包，像程式的函式庫。

```mermaid
flowchart TB
    core[core 公司共通<br/>客戶、訂單、內部員工規則]
    sales[sales 業務部<br/>業績＝營收] -->|引用| core
    finance[finance 財務部<br/>業績＝毛利] -->|引用| core
    A1[業務 agent] -->|掛載| sales
    A2[財務 agent] -->|掛載| finance
```

**合併**（`merge(from, into)`）依 id 與語意比對，產生一份合併報告，不會直接覆蓋：

| 比對結果 | 處理 |
| --- | --- |
| 只在來源有 | 加入目標，狀態 draft，等核可 |
| 兩邊完全一樣 | 合為一個 |
| 同 id、內容不同；或同義詞指向不同東西 | 列為衝突，由專家選：保留一邊、兩者並存（改名）、或寫成新版本 |
| 合併後有參照斷掉 | 合併失敗，列出斷在哪裡 |

常見用法：某個部門的定義被證明是全公司通用的，就從 `sales` 合併（升級）到 `core`。

**移除**分兩種，兩者都要核可：

| 方式 | 什麼時候用 | 效果 |
| --- | --- | --- |
| 停用（deprecate） | 定義過時，有替代品 | 保留歷史；agent 取用時看到警告與 `replaced_by` 指向的新定義 |
| 刪除（delete） | 定義是錯的、沒人用 | 若還有東西引用它（反向索引查得到），刪除失敗並列出影響清單；可選擇改指到替代品後再刪 |
| 卸載整個語意包 | 某個 agent 或部門不再使用 | 先列出哪些語意包引用它，沒有引用才能卸載 |

## 3.10 語意從哪裡累積

每個來源是一個用修飾符註冊的收集器（`@collector("pg_catalog")`），產出的一律是 draft，並帶上**出處**（來源類型、位置、可信度、哪個收集器），核可後才生效。

| 類別 | 來源 | 能得到什麼 | 自動程度 | 可信度 |
| --- | --- | --- | --- | --- |
| 系統結構 | PostgreSQL catalog：欄位註解（`COMMENT ON`）、外鍵、enum、CHECK、view 定義 | 欄位意思、關聯路徑、代碼範圍、已有的計算邏輯 | 全自動 | 高（但常常沒寫） |
| 系統結構 | 資料剖析：相異值、分佈、空值比例、欄位間相關 | 推斷代碼意思、哪個日期欄位是付款日、哪些欄位是同一個語意型別 | 全自動 | 低，只能當線索 |
| 系統結構 | API 規格：OpenAPI／Swagger、GraphQL schema | 端點、參數、語意型別、動作 | 全自動 | 高 |
| 系統結構 | 應用程式原始碼：ORM model、enum、畫面上的標籤與多語系檔 | 代碼值的正式名稱（`3 → "內部員工"`）、業務規則 | 半自動 | 高 |
| 既有分析資產 | BI 報表與儀表板的計算欄位、已存查詢（Metabase、Superset、Power BI、Tableau） | 指標口徑：營收實際怎麼算、排除了什麼 | 半自動 | 高：這是目前「大家相信的數字」 |
| 既有分析資產 | dbt 模型、ETL 腳本、預存程序 | 清洗規則、隱含過濾 | 半自動 | 中到高 |
| 使用紀錄 | `pg_stat_statements` 與查詢紀錄 | 大家實際怎麼 join、總是加哪些條件（例如一定有 `cust_type <> 3` → 推出共通規則） | 全自動 | 中 |
| 使用紀錄 | agent 問數對話與使用者的糾正 | 同義詞、新用語、常錯的地方 | 全自動收集，人核可 | 中 |
| 文件 | 資料字典、指標定義書、wiki、SOP、規格書 | 定義、例外、背景 | 半自動（AI 讀文件抽取） | 中：常常過時 |
| 人 | 專家核可與糾正、AI 依空格清單用例子提問 | 最終定義、隱性規則 | 人工 | 最高 |
| 外部標準 | 會計準則、稅務規則、國別與幣別碼、產業本體（例如金融業的 FIBO） | 通用定義與代碼 | 半自動 | 高 |
| 驗證回饋 | 驗收題答錯、和官方報表對帳不符 | 指出哪裡缺語意 | 全自動 | 只指出缺口，不提供答案 |

**來源互相矛盾時的優先順序**：專家核可 > 官方指標定義書與財報 > BI 報表計算欄位 > 程式碼與 API 規格 > 資料庫註解 > 查詢紀錄推斷 > 資料剖析推斷。矛盾本身會列進空格清單，請專家決定，不自動挑一邊。

```mermaid
flowchart LR
    S[各種來源] --> C[收集器<br/>產出 draft＋出處] --> M{和既有語意比對}
    M -->|新的| G[空格清單]
    M -->|一致| U[提高可信度]
    M -->|矛盾| G
    G --> H[專家核可] --> L[(語意層)]
    L --> E[agent 使用] --> F[答錯、糾正、新問法] --> S
```

語意層會隨使用一直變厚：每次答錯、每次被糾正，都回到收集的入口。

## 3.11 只有 MCP 一個入口時，核可與防護怎麼做（D-015）

所有治理動作都是 MCP 工具，不需要另一個網頁。

| 需要 | MCP 怎麼做 |
| --- | --- |
| 知道有東西待核可 | MCP 不能主動推播，所以任何人呼叫任何工具時，回應都附上一行「你有 3 筆待核可」；另有 `pending()` 列出清單 |
| 核可 | `approve(id)`：伺服器端先跑驗收題，分數退步就拒絕並說明哪幾題變錯；通過才生效 |
| 知道是誰核可 | 身分來自 MCP 連線的登入（每人一組憑證），不是 agent 自己報名字；見 OQ-027 |
| 共通語意要兩人核可 | `core` 語意包的物件要兩個不同身分各 `approve` 一次才生效；同一人核可兩次無效 |
| 改錯了還原 | `history(id)` 看每一版誰改誰核可；`revert(id, version)` 一鍵還原（還原本身也記錄） |
| 寫入動作的確認 | 支援 MCP elicitation 的用戶端：伺服器直接請使用者按確認；不支援的：回傳確認碼，使用者再呼叫 `confirm(code)` |

```mermaid
sequenceDiagram
    participant U as 使用者（經 agent）
    participant M as MCP server
    participant E as 驗收題
    U->>M: approve(revenue v3)
    M->>E: 用 v3 跑驗收題
    E-->>M: 19/20（原本 19/20）
    M-->>U: 已核可 1/2，core 需要另一人核可
    Note over M: 第二位不同身分核可後才生效
```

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
| 讀 | `search(text)` | 依名稱與同義詞找語意物件；同一個詞有多個意思時回傳全部候選 |
| 讀 | `get(id)` | 取得展開後的完整定義 |
| 讀 | `list_functions(input_type?)`、`fanout(fn, inputs, target?)` | 查函式池；從一個函式展開，回傳每個函式的 DataFrame |
| 讀／寫 | `run_action(id, params)` | 依 3.6 的規則執行動作 |
| 讀 | `context(question)` | 給一個問題，回傳回答它需要的所有語意（agent 最常用） |
| 讀 | `describe_source(source)` | 原生 schema＋每個欄位的業務意思 |
| 讀 | `query(sql)` | 唯讀執行查詢，自動套用共通規則（OQ-011：要） |
| 建 | `profile(source, table)` | 欄位統計、相異值、樣本，讓 AI 推斷代碼與意思 |
| 建 | `gaps()` | 空格清單：沒有意思的欄位、沒有對照的代碼、缺「不是」或例子的指標 |
| 建 | `propose(kind, data)`／`update`／`delete` | 寫入草稿，先過元模型驗證 |
| 建 | `approve(id)` | 專家核可（OQ-009：要） |
| 建 | `evaluate()` | 用驗收題量分數，防止改壞 |
| 建 | `merge(from, into)`、`deprecate(id, replaced_by)`、`impact(id)` | 合併語意包、停用、查影響範圍（見 3.9） |
| 治理 | `pending()`、`history(id)`、`revert(id, version)`、`confirm(code)` | 待核可清單、版本紀錄、還原、確認寫入動作（見 3.11） |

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
    P0[P0 元模型＋儲存＋檢查<br/>含 SemanticType、Function、Action<br/>12 張卡轉新格式] --> P1[P1 讀取工具<br/>agent 經 MCP 作答 ≥ 95%]
    P1 --> P1b[P1b 函式池與 fan-out<br/>動作執行器 sql／http]
    P1b --> P2[P2 建置工具<br/>從空白由 AI 建語意，量分數與人工核可次數]
    P2 --> P3[P3 API 來源、其他資料庫、打包發佈]
```

P2 是 H-002 真正的考驗：AI 自己填出來的語意，能不能接近人寫的分數。

## 8. 技術選擇（B 級，lead 決定，見 DECISIONS）

| 項目 | 選擇 | 理由 |
| --- | --- | --- |
| MCP 實作 | 官方 Python SDK（`mcp`，FastMCP） | 修飾符式定義工具，和元模型風格一致 |
| 驗證 | pydantic v2 | 型別即驗證，可直接輸出 JSON schema |
| 語意內容儲存 | 一個物件一個 YAML 檔，git 管版本 | 人看得懂、diff 可審核、不需要另一個資料庫 |
| 原生資料庫連線 | SQLAlchemy；正式目標 PostgreSQL（OQ-010），測試用 SQLite | 換資料庫只換連線字串；`= ANY(:ids)` 等寫法以 PostgreSQL 為準 |
| 函式池 | 參數化 SQL 存在語意內容，不在客戶資料庫建立函式 | 唯讀權限就能用；版本與核可流程和其他語意一致 |
| DataFrame | pandas | agent 與資料部門最熟悉；之後可換 polars |
| 套件管理 | `pyproject.toml`＋uv | 掛 MCP 時可用 `uvx` 一行啟動 |

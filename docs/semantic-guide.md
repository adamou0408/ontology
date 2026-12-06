# 語意維護指南（資料部門）

> 讀者：透過 MCP 建置、整理、核可語意的資料部門同仁。
> 前提：MCP server 啟動時設了 `SEMANTIC_USER`（你的身分）；沒有身分時只能讀，所有寫入都會被拒絕。
> 其他環境變數見 `docs/deploy.md`；設計背景見 `docs/architecture.md` 3.9–3.11。

## 1. 語意物件有哪些

所有種類只定義在兩個檔案：`src/semantic_mcp/entities.py`（有哪些種類、各有什麼欄位）與
`src/semantic_mcp/meta.py`（共同欄位與標記）。驗證、空格清單、MCP 工具的 schema 都從這兩個檔推得。

**共同欄位**（每種都有）：`id`、`name`、`aliases`（同義詞）、`description`、`status`（draft／approved／deprecated）、
`replaced_by`、`provenance`（出處：誰、何時、從哪來）、`basis`（依據哪份文件哪一段）。

**三個標記**，決定核可前要填什麼：

| 標記 | 意思 | 例子 |
| --- | --- | --- |
| `gap(...)` | 草稿可空，核可前必填；空著會出現在 `gaps()` | `Metric.definition`、`not_`、`examples` |
| `executable(...)` | SQL 欄位，檢查時真的在 Source 上執行一次 | `Metric.sql`（核可前必填）、`Concept.sql` |
| `Ref["kind"]` | 參照另一個物件，參照不到就驗證失敗 | `Field.table`、`Rule.applies_to` |

**同義詞分三層**（`layer`），同一層內不能撞名：business（指標、概念等業務用語）、schema（Source、表、欄位、關聯）、type（語意型別）。

| 種類 | 資料夾 | 用途 | 實例 |
| --- | --- | --- | --- |
| source | `sources/` | 一個原生系統；只寫連線字串的環境變數名 | `semantics/core/sources/erp_pg.yaml` |
| semantic_type | `types/` | 跨表跨系統是同一種值；函式靠它串接 | `types/customer_id.yaml` |
| codeset | `codesets/` | 代碼對照，代碼值也可有同義詞 | `codesets/confirm_code.yaml` |
| table | `tables/` | 實體表與「一列代表什麼」 | `tables/customers.yaml` |
| field | `fields/` | 實體欄位的業務意思、代碼、敏感度 | `fields/order_confirm.yaml` |
| relation | `relations/` | 關聯路徑與什麼情況走這條 | `relations/order_customer_link.yaml` |
| concept | `concepts/` | 非數值的業務用語（活躍客戶…） | `concepts/active_customer.yaml` |
| metric | `metrics/` | 可計算的指標（口徑） | `metrics/revenue.yaml` |
| rule | `rules/` | 共通規則，自動附到 applies_to 的物件 | `rules/confirmed_only.yaml` |
| function | `functions/` | 參數化 SQL，參數是一組值 | `functions/orders_by_customer.yaml` |
| document | `documents/` | SOP、定義書；可被 basis 引用 | `documents/collection_sop.yaml` |
| action | `actions/` | 可對系統做的事；寫入要人確認 | core 目前沒有 |
| shortcut | `shortcuts/` | 常用組合（例如週報） | core 目前沒有 |
| question | `questions/` | 語意包驗收題（不屬於任何同義詞層；見第 5 節） | core 目前沒有 |

以下例子都節錄自 `semantics/core/`（省略 `provenance`）。

**source**
```yaml
id: erp_pg
name: ERP 資料庫
aliases: [ERP, 鼎新]
type: database
dialect: postgresql
url_env: ERP_PG_URL            # 正式連線字串所在的環境變數（受限角色：query／fanout／profile 用）
# compute_url_env: ERP_PG_COMPUTE_URL   # 可省略；受控計算 compute 與驗收題用的角色（讀得到指標要用的機密欄位，D-065、D-069）
# min_group_rows: 3                     # 可省略（預設 3）；business 等身分算讀到機密欄位的指標時，明細列數少於它的組值回 ***（D-070）
#                                        # 數的是「列」不是「實體」：只擋單行被看到，一個客戶有 ≥3 行仍會顯示該客戶合計（D-074）
dev_url: postgresql+psycopg://dev:dev@localhost/erp_mock
refreshed: 每天從鼎新 ERP 抄寫一次（mock 資料截至 2026-11-30）
```

**semantic_type**
```yaml
id: customer_id
name: 客戶代號
aliases: [客戶編號]
base: string
examples: [C00001]
```

**codeset**
```yaml
id: confirm_code
name: 確認碼
values:
- {code: Y, label: 已確認}
- {code: N, label: 未確認}
- {code: V, label: 作廢, aliases: [取消]}
```

**table**
```yaml
id: customers
name: 客戶基本資料
aliases: [客戶主檔]
source: erp_pg
physical: copma
grain: 一位客戶
keys: [ma001]
```

**field**
```yaml
id: order_confirm
name: 訂單確認碼
table: order_headers
column: tc027
meaning: 只有 Y 已確認的訂單才算數
codeset: confirm_code
```

- `sensitivity: confidential`／`pii`：query、fanout、profile 結果遮罩，資料庫也要 REVOKE（docs/deploy.md 1.1）。
  **遮罩判斷只有一個來源**（`masking.field_mask`，T-046）：query、fanout、compute 的維度、profile 樣本值、`get`
  都用它，同一個欄位在每條路徑的結果一樣。規則（宣告優先、寧可多遮）：
  1. 欄位自己宣告 `confidential`／`pii` → 遮。
  2. **同一個 Source 裡實體欄名相同**（不分大小寫）的欄位，只要其中一個宣告機密／個資，其他同名欄位也遮
     （D-099 名稱層級；預設全面適用。選用的依表精確遮罩 `SEMANTIC_MASK_PRECISE=1` 只在追不到來源時用它）。
     原因：query 的遮罩在 SQL 名稱層級判斷，分不出結果欄來自哪張表；為了不讓 compute／profile 以明文洩漏 query 遮掉的值，
     各路徑都照名稱層級遮。例：產險包 `被保險人.姓名` 標 `pii`，`業務員.姓名`（internal）在 query、compute
     `group_by: [agt_name]`、profile 都回 `***`，也不能當 compute 篩選條件。
  3. 沒有依欄名字面（「姓名」「phone」…）猜的啟發式：沒有任何同名欄位宣告機密就不遮。
  4. **同一個實體資料庫註冊成多個 Source**（T-051／T-060，OQ-040）：上面的「同一個 Source」改成「連到同一個實體資料庫的
     所有 Source」合併判斷——任一個 Source 宣告機密／個資，從其他 Source 讀同一張表（或名稱層級的同名欄）也遮。
     同一個連線的判斷（T-061）：同一個連線環境變數，或實際連到的庫相同——SQLite 比檔案（裝置＋inode：相對路徑、symlink、
     hardlink、`?`／`#` 之後的參數、百分比編碼都算同一個）；PostgreSQL 連上後查伺服器啟動時間＋埠＋庫名
     （service file、主機名稱、hostaddr、socket、帳號、驅動的寫法差異都不算），**正式連線連不上就當成可能和每個 PostgreSQL
     Source 同庫**（多遮；後端看實際網址，Source 沒寫 dialect 也算，T-063）；MySQL／MariaDB 連上後查 `@@hostname`＋`@@port`＋
     `DATABASE()`、SQL Server 查 `@@SERVERNAME`＋`DB_NAME()`（同一台伺服器用不同主機名寫也算同庫，T-070），查不到就照正規化後的
     連線字串比對，`fly check` 會警告；其他資料庫比正規化後的連線字串。
     **只有伺服器本來就會連的連線才實際連線查身分**（T-070）：已核可 Source 的連線環境變數，以及開發環境
     （`SEMANTIC_ALLOW_DEV_URL=1`）已核可 Source 的 `dev_url`。草稿、已停用 Source 的連線設定，與正式環境的 `dev_url`，
     一律**不連線**、只離線比對（SQLite 看檔案；其他看正規化連線字串與「同後端同庫名」）：語意檔誰都能提案修改，
     不能讓它決定正式伺服器連到哪台主機（T-010 R-04、T-015 I-11）。所以「連不上＝可能任何一個庫」也只適用正式連線。
     名稱層級（預設）用寬規則（T-063）：草稿、已停用的 Source 也一起合併，正式環境也（離線、不連線）比對 `dev_url`，
     庫名相同就合併（多合併只會多遮）。
     精確遮罩的「同一張表同一欄」用嚴格規則：只合併已核可的 Source，正式環境不看 `dev_url`（草稿 Source 不會把兩群串在一起）。
     合併**只會多遮**：別的 Source 宣告的機密欄會加上，但別的 Source 宣告過的表不算本 Source 已宣告（精確遮罩時仍照名稱層級）。
     `fly check` 會對這種 Source 發警告。

  依據會寫在回應裡：`get` 的 `masked`／`mask_note`、query 的 `mask_basis`（{欄名: 宣告機密的欄位}）、compute 的 `applied`。
  被名稱層級連帶遮罩、但其實不是機密的欄位，彙總（SUM、COUNT…）照常可查；要看明文，只能讓實體欄名不再相同
  （例如資料庫加 view 改欄名，再把 Table 的 `physical` 指到 view），或開啟下面的依表精確遮罩（選用，預設關閉）。

  **依表精確遮罩（T-049；選用，預設關閉，環境變數 `SEMANTIC_MASK_PRECISE=1` 開啟；D-120：連三輪驗收在開啟時找到漏遮，上線版維持上面的名稱層級）**：
  - 只在 Source 的方言**確定**是 SQLite 或 PostgreSQL 時啟用（T-063：`dialect` 與實際連線網址一致；沒寫 `dialect` 時看網址，
    PostgreSQL 網址一樣查 search_path）；其他資料庫（SQL Server、MySQL…）、看不出方言、或 `dialect` 與網址不一致時一律名稱層級。
  - `get`、compute 維度、profile：只有同一個 Source、**同一張實體表（schema＋表名）的同一欄**有欄位宣告機密才遮
    （另一個 Table 物件指到同一張實體表也算）。「表已宣告」只採這個 Source **已核可**的 Table（T-061：草稿 Table 不算，
    仍照名稱層級多遮）；機密欄的宣告含草稿欄位與同庫的其他 Source（只會多遮）；機密欄所在表的寫法解析不了（三段名 `庫.schema.表` 等）時，加到同表名的每個寫法（T-063）。產險包 `業務員.姓名` 不再因 `被保險人.姓名` 而遮。
  - query（含 fanout）：結果欄沿著純欄位參照（改名、表別名、子查詢、CTE、每一段都追得到的 UNION）追到
    **語意層宣告過的實體表＋欄**時，依那一欄的宣告；追到宣告機密的欄一定遮。
  - 追不到一律照名稱層級多遮（fail closed）：運算式包裝（`UPPER(姓名)`、`姓名||''`、CASE、MIN、CAST…）、
    JOIN 時沒寫表別名的欄、`SELECT *`、表函式／VALUES／LATERAL、遞迴 CTE、名字撞 CTE 但範圍不明、
    **語意層沒宣告的表或 view**、別的 schema、實體表別名欄位清單、解析不了的 SQL。
  - 比對實體表名與 CTE 名（T-055）：SQLite 只對 ASCII 不分大小寫；PostgreSQL 未加引號只把 ASCII 轉小寫、加引號照原樣
    （`WITH "Insureds" AS (…) SELECT … FROM insureds` 讀的是實體表）；其他方言 CTE 名只差大小寫時算追不到；
    schema 名也照同樣的識別字規則比對（T-060）：SQLite 的 `main`、PostgreSQL 的 `public` 視同沒寫 schema；
    PostgreSQL 加引號的 `"PUBLIC"`、名叫 `main`／`dbo` 的 schema 都是別的 schema（未宣告 → 名稱層級遮）。
  - PostgreSQL 沒寫 schema 的表名（T-060；compute 的指標 SQL 與維度另外確認受控計算連線 `compute_url_env` 的角色，T-061）：伺服器對每個連線查 `current_schemas(false)`（快取 30 秒），
    結果**只有 `public`** 時才當成 public.表；有和登入角色同名的 schema（預設 search_path `"$user", public`）、
    `ALTER ROLE … SET search_path` 指到別的 schema、或查不到（連不上、沒設連線），未限定的表名（查詢裡與語意層宣告裡的）
    一律當成未宣告 → 名稱層級多遮。要精確放行就把 `physical` 寫成 `public.表名` 並在 SQL 裡寫 schema，或把 search_path 設成只有 public。
  - 同一個非 RECURSIVE 的 WITH 裡引用自己或排在後面的 CTE（T-055）：PostgreSQL 指實體表、SQLite 同層看得到
    （引用自己是遞迴 → 追不到）、其他方言追不到。
  - profile 依資料庫裡的實際表名（等同加引號）對宣告；資料庫有只差大小寫的同名表（PostgreSQL 的 `agents` 與 `"Agents"`）時
    profile 回錯誤，請改用 query 指定。
- `grain: row`（可省略）：每列幾乎唯一的欄位（單號、序號、流水號）。指標 SQL 讀到機密欄位時，business 角色不能依它分組或篩選
  （否則一組一列，等於看到明細值；D-065）。表的主鍵欄（`keys`）不用寫，自動算細粒度。

**relation**
```yaml
id: order_customer_link
name: 訂單 → 客戶
from_fields: [order_customer]
to_fields: [customer_code]
cardinality: n-1
use_when: 查訂單屬於哪位客戶
```

**concept**（`sql` 回傳符合概念的對象；`not_` 與 `examples` 寫最常見的錯法）
```yaml
id: active_customer
name: 活躍客戶
aliases: [活躍, 有效客戶, 活客]
source: erp_pg
definition: 往來中（ma019 = 'Y'）、不是關係企業，且最近 90 天有已確認一般銷貨的客戶。
not_: [往來狀態 Y 的所有客戶, 最近只有下單、沒有出貨的客戶]
sql: |-
  SELECT c.ma001 AS customer_id FROM copma c
  WHERE c.ma019 = 'Y' AND c.ma017 <> '3' AND EXISTS (...)
uses: [customers, shipment_headers, exclude_affiliates]
examples:
- {question: 北區活躍客戶幾家, correct: 上面 SQL 再加 c.ma018 = 'N', wrong: "COUNT(*) WHERE ma019 = 'Y'"}
```

**metric**（`sql` 回傳「每筆貢獻一列」的明細，彙總寫在 `aggregate`，期間依 `time_field`）
```yaml
id: revenue
name: 營收
aliases: [業績, 銷貨收入, 出貨淨額, 銷售額, 營業額]
source: erp_pg
definition: 已確認的一般銷貨（230）未稅金額，減去已確認的銷退金額；…排除關係企業。
not_: [訂單金額（那是接單，還沒出貨）, 含稅金額或應收金額, 依訂單日期歸屬]
sql: |-
  SELECT g.tg003 AS doc_date, g.tg004 AS customer_id, g.tg045 AS value
  FROM coptg g JOIN copma c ON c.ma001 = g.tg004
  WHERE g.tg023 = 'Y' AND g.tg001 = '230' AND c.ma017 <> '3'
  UNION ALL ...
value_column: value
aggregate: sum
time_field: shipment_date
uses: [shipment_headers, returns, customers, exclude_affiliates, confirmed_only, exclude_samples]
```

**metric 的 SQL 輸出欄慣例**（T-011／D-037；`compute` 靠這些組查詢，寫指標時一定要照做）

| 角色 | 建議：宣告 `outputs` | 沒宣告時的慣例（退回） |
| --- | --- | --- |
| 時間欄 | `outputs` 裡型別與 `time_field` 的語意型別相同的欄 | 欄名 `doc_date`，或與 `time_field` 的 id 同名 |
| 鍵欄 | `outputs` 裡型別是語意型別、且該型別是某張表主鍵（`keys` 只有一欄）的欄 | 欄名等於語意型別 id（例如 `customer_id`） |
| 度量欄 | `value_column`（預設 `value`） | 同左 |
| 加權 | `aggregate: avg` 且有 `weight` 欄 → SUM(value×weight)÷SUM(weight) | 同左 |

```yaml
outputs:
- {column: doc_date, type: date_ymd}
- {column: customer_id, type: customer_id}
- {column: value}
additivity: additive      # 餘額這類存量寫 snapshot；跨期不可加的流量（流失家數、新客數）寫 per_period
```

- `additivity: snapshot`（存量）：compute 不依時間分組、不做期間比較；給 period 時取**期末**的存量（D-064）：
  `:as_of` 綁期末（期間最後一天，不超過今天），回應的 `applied` 寫「存量：以 YYYY-MM-DD 計」。
  - 時間欄是快照日（SQL 產生的月底等，不是 time_field 的實體欄）：只取期間內最後一個快照日，
    `mrr` 給 `2026Q3` 等於 9 月底，不會把三個月底相加。
  - 時間欄是事件日（由 time_field 的實體欄算出，例如看診日）而且 SQL 用 `:as_of` 算存量：期末那天的結果就是答案，不再依事件日篩列。
  - 時間欄是事件日、SQL 沒有 `:as_of`（`snapshot_mode: event`）：period 照一般期間篩事件日，不是期末存量，`applied` 會註明。
    `period=2026-10` 只算 10 月的事件；要「10/31 以前的事件、現在仍有效」得給 `..2026-10-31`。兩者都不是 10/31 的期末數，
    因為 SQL 用的是**目前**的累計欄（例如已沖金額）。要問過去期末，SQL 要依 `:as_of` 回推並宣告 `as_of`
    （例如 `ar_balance`：應收金額減收款日 ≤ `:as_of` 的沖帳合計、結帳日 ≤ `:as_of`，T-065）。
  - **實體快照表**（表裡每個快照日存一整份存量，time_field 的實體欄本身就是快照日）：寫 `snapshot_field: <快照日欄位>`
    （與 `time_field` 相同；沒寫 `time_field` 時就當成時間欄）。給 period 時只取期間內最後一個快照日，多期不相加（T-022）。
    寫了 `snapshot_field` 就等於宣告 `snapshot_mode: last`，不必再寫。`snapshot_field` 只能配 `additivity: snapshot`。
  - **存量型必須宣告算法 `snapshot_mode`**（D-104、T-053；沒寫 `snapshot_field` 時）：`as_of`＝時間欄是事件日、SQL 用
    `:as_of` 算期末存量（期末求值，不依時間欄篩列）；`event`＝依期間篩事件日（目前的餘額）；`last`＝時間欄是快照日，
    只取期間內最後一個。**以宣告為準**：沒寫時 compute 拒絕，propose／update／approve 也擋下。草稿沒宣告：`fly check`
    列為 warning；**已核可**的沒宣告：`fly check`（`semantic_mcp check`）列為錯誤、紅燈（D-112），Store 載入仍只是 warning。
    **系統不給任何單一建議**（D-122、T-062）：從 SQL 結構推「取期末方式」連續五輪驗收（T-043～T-059）都找到會算錯的寫法，
    連白名單也一樣（view 或備份表藏自我 JOIN、依日期累計的視窗函式、沒宣告的快照表或總額表、函式表讀事件表），
    所以拒絕訊息只列三種模式的意思與判斷問題，由人回答後宣告（回應的 `suggested_snapshot_mode` 一律是空的，
    `possible_snapshot_modes` 是三種模式的意思，`snapshot_question` 是判斷問題）：
    > 這張表一列代表一個事件（例如一筆交易、一次登記，發生後不再變），還是某天的狀態（例如每天或每月底記一次的餘額、名單）？
    > 是事件的話，SQL 有沒有用 `:as_of` 篩出期末那天仍有效的對象（有＝`as_of`，沒有＝`event`）；是某天的狀態＝`last`。
    不確定時可以分別宣告後 compute，比對期末數字與手算。
    **交叉警告**（只是安全網）：系統內部仍從 SQL 推斷，只用來和宣告比對，不顯示推斷值。推斷只在白名單內的寫法算「確定」
    （只看語法樹結構，不看表名、欄名）：1. 時間欄只取自 time_field 的實體欄，而且那張表在整段 SQL 只出現一次；
    2. 時間欄完全不是實體欄（常數、`generate_series`、`VALUES`）；3. 宣告了 `snapshot_field` 的實體快照表只出現一次。
    確定的推斷與宣告不同時，compute 的 `applied` 與 `fly check` 會出「存量算法交叉檢查：… 與依 sql 結構的推斷不一致；
    數字以宣告為準，請再確認：…」，數字照宣告算；推斷不確定或推斷不出時不警告（`applied` 只註明沒有比對）。
    只寫 `snapshot_field` 的（＝宣告 last）也一樣比對。白名單內仍有已知會推錯的寫法（上面四類），所以**宣告與推斷相同
    不代表宣告是對的**，警告也可能是誤報；判斷以人回答上面的問題為準。`applied` 會寫「存量算法：… 用 as_of（snapshot_mode 宣告）」。
    `as_of` 要 SQL 真的用到 `:as_of` 參數（字串常數、註解裡的、`:as_of_x` 都不算）；寫了 `snapshot_field` 只能配 `last`；
    只能配 `additivity: snapshot`。這些宣告錯誤在 propose／update／approve 時就擋下，`fly check` 列為 warning（T-048）。
    既有語意包升級：
    1. 先跑 `examples/insurance/tools/semantic_regress.py` 拍快照。
    2. `python3 eval/tools/snapshot_mode_migrate.py` 列出每個沒宣告的存量指標與判斷問題（預設只印，不寫入；不推斷、不建議）。
    3. **逐一讀 SQL 回答判斷問題**：這張表一列是事件還是某天的狀態、期末要的是哪個數字；能手算的拿一個期間手算對照。
    4. 把答案寫成對照檔（YAML 或 JSON，`指標全名: as_of／event／last`），用 `--apply 對照檔` 經 update＋approve 寫入，
       再比對快照。沒給對照檔時 `--apply` 拒絕；對照檔沒列的指標不寫入。
    **回歸 0 差異只證明數字與舊算法一致，不證明舊算法是對的**：舊的錯的話，0 差異等於把錯的數字固定下來，
    所以第 3 步的人工確認不能省（T-053 對 5 個語意包 15 個存量指標遷移時，驗收逐一讀過 SQL 確認語意）。
    ```yaml
    additivity: snapshot
    time_field: 保單_簽單日
    snapshot_mode: as_of      # 必填；頂層 UNION、時間欄改名都照這個算
    ```
  - 不給 period 時當成 `..今天`：只取今天以前的最後狀態，不把所有快照相加；整段在今天之後的 period 拒絕（T-022）。
    時間欄是事件日、SQL 沒有 `:as_of` 時，不給 period 算的是今天以前所有事件日的列（目前的存量），`applied` 照實寫。
  - 存量型指標**沒有可用的時間欄**（沒寫 `time_field`，或 `snapshot_field` 的欄沒在 SQL 輸出／outputs 宣告）：
    分不出各次快照，不給 period 時 compute 直接拒絕，不會把所有快照相加（T-024）。請把快照日欄輸出並在 outputs 宣告型別。
  - 事件日＋`:as_of` 的期末求值也保留上界：期末之後的事件不算（SQL 只寫下界時也正確）。
    ```yaml
    time_field: balance_snapshot_date
    snapshot_field: balance_snapshot_date
    additivity: snapshot
    ```
- `additivity: per_period`（逐期流量，粒度 `period_grain`，預設 `month`）：每個桶位的值不能相加。
  period 跨多個桶位（或不給 period）時要依同粒度或更細的時間分組，否則 compute 拒絕；更粗的時間分組也拒絕。
  跨期的數字（例如季流失＝季初、季末直接比較）請另外寫指標。

### 衍生指標（`derived`）：比率、本期對前期，不寫 SQL

要寫「營業收入 ÷ 平均資產」「(本期 − 上年) ÷ 上年」這類由其他指標算出來的指標，用衍生指標：不寫 `sql`，改寫「用哪幾個已核可指標、各取哪一期、怎麼加減乘除」，伺服器依期間逐桶位組一段 SQL 算完。口徑改在被引用的基礎指標一處，用到它的比率一起跟著變。規格：`docs/specs/T-081-3-derived-metric.md`。

**欄位**

| 欄位 | 怎麼寫 |
| --- | --- |
| `additivity` | 一律 `per_period`（寫別的會被擋） |
| `period_grain` | `month`、`quarter` 或 `year`；選「這個比率一個值代表多長的期間」：年度比率（ROE、週轉率）寫 `year`，月毛利率寫 `month` |
| `derived.terms` | 1～8 項，每項 `{name, metric, shift?}`；`name` 小寫英文字母開頭、只用小寫英數字與底線、最多 31 字，不能用 value、rank、numerator、denominator、compare_value、diff、growth、day、month、quarter、year |
| `derived.terms[].metric` | 已核可的指標（同一個 Source；不能是衍生指標或 `aggregate: ratio`） |
| `derived.terms[].shift` | 取哪一期：`{years: -1}`＝上一年同桶位；`{months: -1}`＝上個月；`{quarters: -1}`＝上一季。只有一個鍵，值 -60～-1，單位不能比 `period_grain` 細（年度比率不能用 months）；不寫＝本期 |
| `derived.formula` | 只用項名、數字、`+ - * /`、括號（≤ 300 字）；數字只寫十進位（`0.17`，不用 `1e3`）；每個項都要用到、不能用沒宣告的名稱 |
| `sql`、`time_field`、`outputs`、`value_column`、`aggregate`、`snapshot_mode`、`snapshot_field` | 不寫 |

**每一項取哪一期**（和單獨 `compute` 那個指標完全一致）

| 項的指標種類 | 取值 |
| --- | --- |
| 可加（`additive`，例如營收） | 位移後桶位整段加總：`period_grain: year`、桶位 2025 → 2025-01-01～12-31 |
| 存量（`snapshot`，例如資產總額、權益） | 位移後桶位的**期末**（依該指標宣告的 `snapshot_mode`）：2025 → 2025-12-31；`shift: {years: -1}` → 2024-12-31。月度比率 2026-10 的 `{years: -1}` → 2025-10 月底 |
| 逐期（`per_period`） | 該指標的 `period_grain` 必須等於衍生指標的 `period_grain` |

- 桶位還沒結束（含今天）的年度比率值是空值，`incomplete` 會說明（只算完整期間）；桶位整段在今天之後不計算。前期沒有資料、分母為 0 也是空值，並說明哪一項、哪一期缺，不會用 0 代替。
- 除法一律是小數除法（整數項不會截斷）。
- 問法：`compute(metric=jcic_e7d, period="2025")`；跨桶位要 `group_by: ["year"]`；`ratio_to`、`compare` 不支援（用 period 範圍＋依 year 分組比較各期）。分組與篩選的維度要每個項都到得了；`list_dimensions(衍生指標)` 只列各項共通的維度。

**範例（finance 的基礎指標 `revenue`、`total_assets`、`total_equity`、`pretax_income` 已核可；以下新增衍生版，不改既有 `jcic_e7` 等物件）**

E7 總資產週轉率＝營業收入 ÷ ((本期資產 + 前期資產) ÷ 2)：
```yaml
id: jcic_e7d
name: 總資產週轉率（E7）
source: fin_gl
definition: 聯徵 58 項 E7：營業收入／【(本期資產總額＋前期資產總額)/2】。年度比率，本期＝當年 12 月底，前期＝上年 12 月底。
not_: [平均數直接用期末數代替]
additivity: per_period
period_grain: year
derived:
  terms:
    - {name: rev, metric: revenue}
    - {name: ta, metric: total_assets}
    - {name: ta_prev, metric: total_assets, shift: {years: -1}}
  formula: rev / ((ta + ta_prev) / 2)
```

ROE（P6，稅前）：
```yaml
derived:
  terms:
    - {name: pti, metric: pretax_income}
    - {name: eq, metric: total_equity}
    - {name: eq_prev, metric: total_equity, shift: {years: -1}}
  formula: pti / ((eq + eq_prev) / 2)
```

F13 總資產成長率（本期對前期；含常數、括號的公式也一樣寫）：
```yaml
derived:
  terms:
    - {name: ta, metric: total_assets}
    - {name: ta_prev, metric: total_assets, shift: {years: -1}}
  formula: (ta - ta_prev) / ta_prev
```
含常數：`formula: (pti_after_tax + fin_cost * (1 - 0.17)) / ((ta + ta_prev) / 2)`。

**常見錯誤訊息對照**

| 訊息（片段） | 原因與改法 |
| --- | --- |
| `additivity 要寫 per_period` | 衍生指標一律逐桶位；改成 `per_period` |
| `period_grain 只能是 month、quarter、year` | 沒寫或寫了別的粒度；年度比率寫 `year` |
| `不能寫 sql、…` | 衍生指標由伺服器組 SQL；刪掉那些欄位 |
| `shift 只能有一個鍵` ／ `shift 單位 … 比 period_grain 細` | 只寫 `years`、`quarters` 或 `months` 其中一個；年度比率用 `{years: -1}`，不是 `{months: -12}` |
| `項名「…」不合規則` ／ `是保留字` | 項名用小寫英文字母開頭的英數底線；避開 value、year 等保留字 |
| `公式用了未宣告的名稱 x` ／ `項 x 有宣告但公式沒用到` | `terms` 與 `formula` 的名稱要一一對應 |
| `公式第 N 個字「…」不認得` ／ `用了科學記號` ／ `括號沒有對應` | 公式只能用項名、十進位數字、`+ - * /` 與括號 |
| `衍生指標不能再引用衍生指標` ／ `指到 aggregate: ratio` | 項要指到一般指標；改用它的分子、分母指標當項 |
| `Source … 不同` | 第一版所有項要在同一個 Source；跨 Source 分兩步 compute 再相除 |
| `還沒核可`（compute／approve 時） | 先核可每個項的指標，再核可衍生指標 |
| `要給 period` ／ `period 跨了 N 個桶位 … 請在 group_by 加 "year"` | 衍生指標逐桶位算：給 period，跨年時 `group_by: ["year"]` |
| `分組與篩選維度要每個項都到得了` | 某個項到不了那個維度；用 `list_dimensions(衍生指標)` 查共通的維度 |
| `不支援 ratio_to、compare` | 改用 period 範圍＋依 year 分組比較各期 |


- 時間欄不要先轉型或套函式；期間條件會用欄位原生格式比較（例如 `'YYYYMMDD'` 字串），索引才用得到。
  含時分秒的字串（語意型別 `format: 'YYYY-MM-DD hh:mm:ss'`）可以直接用：邊界只排到日（`>= '2026-11-01' AND < '2026-12-01'`），
  格式要以年、月、日依序開頭。資料庫原生的 timestamp 欄，語意型別寫 `base: date`、不寫 `format`（T-017）。
- 民國年字串寫 `YYY`（三位、補零）：例如 `format: 'YYYMMDD'`（`1151201`）、`'YYY/MM/DD'`（`115/12/01`）。
  期間邊界會換成民國字串比較（`>= '1151101' AND < '1151201'`），欄位不套函式；依時間分組的桶位仍是西元（`202611`）（T-020）。
  不要為了 compute 另加一欄西元日期。
- 基準日（「今天」）不要寫死日期，寫成參數 `:as_of`，compute 會綁成今天（`SEMANTIC_TODAY`）。
- 不要再寫 `aggregate: ratio`：比率改成兩個指標，問的時候用 `compute(metric=分子, ratio_to=分母)`（各自在分組粒度彙總後相除）。
- 能分組的維度＝鍵欄接到的表的核可欄位，再沿**多對一**關聯（`n-1`，或 `1-n` 的反向、`1-1`）走最多 3 段；
  `1-n`（往多的那邊）與 `n-n` 不走，避免重複計算。同一個維度有兩條以上路徑時，問的人要用 `via` 指定。
  `list_dimensions(指標)` 會列出每個指標實際可用的維度與路徑；新增關聯或欄位後用它確認。
- 關聯的目的端欄位必須剛好是目的表的 `keys`，compute 才會沿它走（不只信 `cardinality`）；宣告成 `n-1`
  但目的端不是鍵的關聯會被略過，原因列在 `list_dimensions` 的 `problems`。
- compute 只用核可的指標＋核可的 Source；全名參照（含 `ratio_to`）也受 `imports` 可見範圍限制。
- compute 只 JOIN 與指標**同一個 Source** 的表（T-017）：別的資料庫的欄位不會出現在 `list_dimensions`，
  要求時回錯誤。跨系統的問題分兩次 compute（各自依共同的鍵分組，例如客戶代號）再對照；`ratio_to` 也要同一個 Source。
  `ratio_to` 指到別的 Source（例如損失率＝理賠系統的已發生賠款 ÷ 保單系統的已賺保費）時，compute 回錯誤並給兩步算法：
  同一個 `period`、`group_by`、`filters` 各算一次分子、分母，再依分組值對齊相除；錯誤回應的 `two_step`（每一步的
  metric、period、group_by、filters）、`shared_dimensions`（兩邊都有的維度）照著呼叫即可（T-043）。分母到不了的
  group_by／filters 不會放進第二步，錯誤訊息改說「分母整體一個數」或改用共同維度（T-048）。
  跨系統的關聯照實宣告 `n-1` 即可，compute 不會沿它走。
- 機密／個資（`confidential`／`pii`）欄位：當維度時值遮罩成 `***`，不能當篩選條件；指標值即使源自機密欄位，
  彙總後照常提供（D-034）。與 query 同一個判斷：同 Source 同實體欄名有欄位宣告機密時也算（見上方 `sensitivity`，T-046）。
- `compare` 搭配時間分組時，比較期的桶位依順序對齊本期（回應的 `compare_buckets` 列出對應）；兩期桶位數不同就拒絕。
- 代碼欄位的篩選值（`=`、`!=`、`in`、`not_in`）要是代碼、代碼名稱或同義詞，對不到會回錯誤並列出可用代碼。

**compute 與 fanout 的分工**

| 工具 | 做什麼 | 例子 |
| --- | --- | --- |
| `compute` | 單一指標（或兩指標相除）的彙總：期間、分組、篩選、排名、期間比較、補零。SQL 由伺服器用核可的指標 SQL 組，AI 不寫 SQL | 「10 月哪一區業績最高」「第三季每月出貨金額」「11 月比 10 月成長幾 %」 |
| `fanout` | 沿語意型別串接函式，取明細清單 | 「北區客戶的訂單出了哪些貨」 |
| `query` | 自由 SQL 備援（回應標 `path: free_sql`）；compute 表達不了才用 | 兩個集合相減、依彙總值再篩選 |

稽核紀錄（`.audit/audit.jsonl`）的 `tool` 欄就是走哪條路（compute／fanout／query）。

**回答固定附出處**（T-072）：compute 回應有 `citation`（結構化）與 `citation_text`（4 行繁中，server 產生，不經模型），
server instructions 要求用戶端模型在答案最後原樣附上 `citation_text`、不改寫數字。內容：指標全名＋中文名＋版本與核可人、
核可時間（取 `.history` 最近一次生效的 approve；手寫的語意檔沒有紀錄時照實寫）、實際起訖日期（存量寫「截至 期末」，含基準日）、
分組與篩選、必須套用的規則與 `applied` 的每一條、遮罩欄與小組隱藏數、Source 名稱。不放連線字串、SQL 參數值與資料列的值。
compute 快取（T-066）連 citation 一起存，命中時內容相同。query 回應的 `citation_text` 是「以下為自由查詢結果，未經核可指標口徑；
SQL：…（前 200 字，個資樣式遮掉）」；fanout 有 target 時寫串接的兩個函式。

**rule**（見第 3 節）
```yaml
id: confirmed_only
name: 只算已確認單據
statement: 訂單、銷貨、銷退、結帳、收款都只算確認碼為 Y 的單據；N 未確認與 V 作廢一律不算。
applies_to: [confirm_code, order_headers, shipment_headers, returns, ar_headers, receipt_headers]
condition_sql: 確認碼欄位 = 'Y'
sql_any: ["tg023 = 'Y'", "tc027 = 'Y'", "ti019 = 'Y'", "ta020 = 'Y'", "tk020 = 'Y'"]
```

**function**（`:customers` 是一組值，依方言展開成 IN 清單）
```yaml
id: orders_by_customer
name: 客戶的訂單
source: erp_pg
params: [{name: customers, type: customer_id}]
outputs: [{column: order_key, type: order_key}, {column: customer_id, type: customer_id}]
sql: SELECT o.tc001 || '-' || o.tc002 AS order_key, o.tc004 AS customer_id, ... FROM coptc o
  WHERE o.tc027 = 'Y' AND o.tc004 IN :customers
```

**document**（`sha256` 在 check 時重算；檔案在 `semantics/core/docs/`）
```yaml
id: collection_sop
name: 收款管理辦法
aliases: [收款SOP]
path: docs/collection_sop.md
version: 第 3 版
owner: 財務部
sha256: eb007ce8...
```

## 2. 建置流程（全部經 MCP）

工具清單與說明在 `src/semantic_mcp/server.py` 的 `_governance_tools`，邏輯在 `src/semantic_mcp/governance.py`。

```mermaid
flowchart LR
    A[describe_source<br/>profile] --> B[gaps]
    B --> C[propose / update<br/>草稿]
    C --> D[evaluate<br/>impact]
    D --> E[approve<br/>第 1 人]
    E --> F[approve<br/>第 2 人]
    F --> G[生效]
```

| 步驟 | 工具 | 你看什麼 |
| --- | --- | --- |
| 看資料 | `describe_source(table=...)`、`profile(table, columns)` | 哪些欄位「未定義」；常見值、非空比例、最小最大，用來猜代碼與日期格式 |
| 找空格 | `gaps()` | 草稿還缺哪些核可前必填欄位 |
| 寫草稿 | `propose(kind, id, data)`、`update(id, patch)` | 先驗證（欄位、參照、撞名、規則覆蓋、SQL 可執行）才寫檔；一律存成 draft，自動補出處 |
| 從文件找線索 | `list_documents`、`read_document(id, section)`、`collect(doc_id)` | 定義句、排除條件、還沒被引用的段落；只是線索，要寫成語意仍用 propose |
| 試算影響 | `impact(id)`、`evaluate()` | 誰引用它、哪些驗收題用到它、目前驗收題分數 |
| 核可 | `pending()`、`approve(id, accept_change)` | 見第 5 節 |
| 停用、刪除 | `deprecate(id, replaced_by)`、`delete(id)` | 被引用的物件不能刪，回傳影響清單 |
| 改錯了 | `history(id)`、`revert(id, version)` | 還原也記一筆，並回到草稿，要重新核可 |

要點：

- **改已生效的物件不會立刻生效。** 變更另存在 `semantics/.drafts/<語意包>/<id>.yaml`，核可前大家照用現行版本。
- **每次寫入都有版本**，記在 `semantics/.history/<語意包>/<id>.jsonl`。
- 每個工具回應都帶 `pending_count`（待核可筆數），不為 0 就提醒核可人。
- 業務同仁在對話中說「這個數字不對」「以後『大客戶』就是…」時，作答的 Claude 會用 `propose(..., source="conversation")` 記成草稿；你的工作是補齊空格、核對、核可。

## 3. 規則與 `sql_any`

規則寫一次，自動附到 `applies_to` 列出的物件，以及**用到它們**的物件（例如 `confirmed_only` 套到 `shipment_headers`，
所以用到銷貨單頭的 `revenue` 也受約束）。`context` 會把規則放進簡報，`query` 發現 SQL 可能漏了規則會回 warnings。

**每條規則都要寫 `sql_any`**：受約束的 SQL 至少要含其中一段。`fly check` 與核可時的驗收題評分都會驗證。
要求含條件的只有：`applies_to` 直接列出的物件、`uses` 直接寫了這條規則的物件，以及**自己的 SQL（去註解後）用到規則約束之表**的物件（D-071）。
只經 `uses` 間接連到、自己 SQL 沒碰那些表的物件（例如跨 Source 比率只算分子的概念）不要求，由被用到的物件自己負責；
規則仍會出現在它的簡報裡。規則約束的表＝`applies_to` 的表、欄位所在的表，或指標／概念等目標自己 SQL 與 `uses` 用到的表。
判斷只認**實體表名**：SQL 讀的是資料庫 view、synonym 或表值函式（例如包住受約束表的 `v_ship_all`）時看不出來，
不會要求條件；這種物件請直接在 `uses` 寫這條規則，或在規則的 `applies_to` 列出它。
驗收題的標準答案（gold）同樣：只有 gold SQL（去註解後）用到規則約束的表時才要求含條件；
例如分母在另一個 Source、只在註解寫出算法的題目不要求，gold 直接讀受約束的表卻沒寫條件仍算不一致（T-024）。

為什麼：`statement`（說明文字）和 `applies_to`（套用對象）是兩個欄位，會各自被改，人讀不出它們不一致。
T-002 量測的 Q07、Q21 就是這樣答錯的（`.flywheel/state/KNOWHOW.md`）。有了 `sql_any`，機器能直接檢查
「這個指標的 SQL 真的有排除關係企業嗎」。

寫法：

- 每個實體欄位寫一段，例如 `confirmed_only` 列出五種單據各自的確認碼欄位。
- 比對前會先去掉 SQL 註解（`--`、`/* */`；字串常數裡的不算），註解裡寫條件不能讓檢查通過（T-020）。
  依 Source 的 `dialect` 掃描（T-021）：PostgreSQL 認巢狀 `/* /* */ */`、`E'…'`（反斜線跳脫）、`$tag$…$tag$` 字串；
  其他方言（含沒寫 dialect）遇到這些寫法、兩種解讀不同時一律當成「條件缺少」。雙引號識別字（`AS "ok = 'Y'"`）不算條件。
  SQLite 的 Source：比較運算子後面、`IN (…)` 裡的 `"Y"` 與 `'Y'` 等價（SQLite 把找不到欄位的雙引號當字串）；
  再轉小寫、合併空白、統一運算子（`!=` 視同 `<>`），並去掉表別名（`c.ma017` → `ma017`）；
  別名與欄名照 Unicode 識別字認（T-043）：`p.本公司承保比例`、`"p"."本公司承保比例"`、`[p].[本公司承保比例]` 都等於
  `本公司承保比例`；字串常數裡的 `a.b` 不動。所以 `sql_any` 寫不帶別名的 `ma017 <> '3'`、`建檔來源 <> 'UAT測試'` 即可。只有草稿以外、已核可的規則會套用。
- 草稿規則也會先檢查（T-017）：`fly check` 與 propose／update 的 `warnings` 會列出「草稿規則核可後會約束、
  但 SQL 沒含它條件」的物件（含草稿指標），不必等核可；這只是提醒，核可後才變成錯誤。
- 有例外的規則（例如 `exclude_affiliates`：問到關係企業本身時要算進去），例外寫在 `statement`；
  驗收題若正是問例外，把規則直接列在題目的 `uses` 裡，評分就不會要求 gold 含排除條件。

## 4. 文件當依據（basis）與來源

- 文件放在語意包的 `docs/`（例如 `semantics/core/docs/collection_sop.md`），再建一個 document 物件登記它。
- 定義出自文件時，在物件上寫 `basis`：`document`、`section`（必須是文件裡存在的段落，例如 `§2.3`）、`quote`（原句）。
  例子：`metrics/overdue_ar.yaml` 引用 §2.1、§2.3；`rules/exclude_affiliates.yaml` 引用 §4。
- 文件改版時，檔案的 sha256 和登記的不符，`fly check` 會提醒；`list_documents` 會標出改版的文件與引用它的物件，逐一核對後用 `update` 更新 `sha256` 與 `version`。
- 新文件進來：`collect(doc_id)` 列出候選與尚未被引用的段落，逐段決定要不要寫成語意。

## 5. 驗收題與核可關卡

驗收題有兩種來源：**題目檔**（`eval/questions.yaml`，受保護檔，改動要經 lead）與**語意包題**
（`kind: question`，放在 `semantics/<包>/questions/<id>.yaml`，經 propose → approve；見本節最後「語意包題」）。題目檔每題：

```yaml
- id: Q01
  uses: [revenue]                 # 回答需要的語意
  question: 11 月的營收是多少？
  gold: |                         # 依 core 語意寫的標準答案
    WITH rev AS (...) SELECT SUM(v) FROM rev WHERE d >= '20261101' AND d < '20261201'
  naive: SELECT SUM(tc029) FROM coptc WHERE ...   # 只看欄位名的直覺寫法；check 確認兩者結果不同
  expect: '1234567'               # 可選：gold 應得的值；多個值用「 / 」分隔（依欄、列順序）
```

- 有 `expect` 時，`evaluate`／`check` 比對 gold 的結果（數字容許相對 0.5%）；不符時該題紅、`gold_ok` 為 false。
  語意改了口徑而題目沒跟上（或反過來）時，靠這一條發現；請以正式口徑核對後更新其中一方，不要放寬。
- 多列結果：expect 依 gold 的欄數切成列（例：gold 兩欄兩列寫 `北 / 120 / 南 / 80`），列的順序不計，
  但列內依欄位順序、配對不能拆開（`北 / 80 / 南 / 120` 判紅）。個數切不整齊就判紅。
  多列容差內可能有多種配法時採一對一最大配對（T-057），不會因寫的順序誤判。
- gold 值是文字時用字串比（只去頭尾空白）：代碼 `'007'` 要寫 `'007'`，寫 `7` 判紅；gold 是數字時 expect 才當數字比
  （可寫千分位、科學記號）。千分位逗號必須在正確位置（`1,234`、`1,234,567.8`），`12,34`、`12,5`（小數逗號）、`1_234` 一律判紅；第一組不能以 0 開頭（`0,123` 可能是小數逗號，判紅，T-062）。
- expect 寫 gold **原始輸出**的值，不寫格式化後的樣子：

  | gold 的值 | expect 寫法 |
  | --- | --- |
  | NULL | `None`（`NULL`、空字串都判紅） |
  | 布林（PG） | `True`／`False` |
  | 日期 | `2026-01-01`（YAML 不加引號的日期也可以） |
  | timestamp | `2026-01-01T00:00:00`（ISO 格式，中間是 `T`） |
  | 比例 | 原始小數 `0.125`，不寫 `12.5%`、也不寫 `12.5` |
  | 文字含「 / 」 | 改用 YAML 清單：`expect: ['A / B', 3]` |
- gold 與 naive 差距落在 0.5% 容差內也算沒有鑑別力，訊息會寫出差距（例：「差距 0.24% 小於容差 0.5%」）。
- **作答呼叫 `compute`**（可選，T-081-7A）：寫上作答者應該做的那一次 compute，`evaluate` 就會真的執行它，
  與 gold 的結果比對（數字相對 0.5%、列序不計）；指標口徑錯而 gold 對時該題紅，原因列出兩邊的值：

  ```yaml
  - id: E09
    uses: [jcic_f4]
    gold: SELECT ...
    compute: {metric: jcic_f4, period: 2025}            # 多列題再加 group_by: [year]
  ```

  - 鍵同 compute 工具：`metric`（必填）、`period`、`group_by`、`filters`、`via`、`ratio_to`、`order`、`top`、`fill_zero`；
    `limit`、`drafts` 不可寫。`metric`、`ratio_to` 必須在 `uses` 裡，否則 `gold_ok` 為 false。
  - gold 的欄數要等於 `group_by` 的維度數＋1（最後一欄是值）；維度值以字串比（`2025` 與 `'2025'` 相同）。
  - 評分用的 compute 以系統身分執行（不受呼叫者的細粒度限制、不用快取、基準日 `SEMANTIC_TODAY`），結果與誰按 evaluate 無關。
  - 該題判紅的情況：結果不符、compute 回錯誤或逾時、結果有遮罩值（`***`）、結果超過上限被截斷。
  - `evaluate` 回應的 `compute_checked`（例 `28/32`）是寫了 `compute` 的題數，代表多少題真的保護到指標。
    核可關卡（approve）的 compute 比對是 T-081-7B，還沒上線。

多個 Source 的語意包：每一題可以各自寫 `source`（與 `package`），覆蓋題目檔最上層的設定；
題目檔有多個 Source 可選、某一題又沒寫時，只有那一題回錯誤（evaluate／check 列出題號），核可則 fail closed。
題目是空的就是 0 題，不是錯誤。

`approve` 依序做這些事，任何一關沒過就拒絕：

1. 同一人不能核可同一版兩次；草稿若建在舊版本上（別人已核可新版），要重新 `update`。
   語意包的 `package.yaml` 有 `approvers` 時，只有名單上的人能核可。
2. 驗收題跑不了（沒有題目檔、資料庫連不上）時一律拒絕。例外是**起步**：還沒有任何驗收題時，
   結構類物件（source、table、field、semantic_type、codeset、relation、document）可以先核可，回應標 `untested: true`；
   指標、概念、規則、函式仍要有驗收題。
3. 套用變更後的語意要通過驗證。
4. **驗收題不能退步**：有題目從對變錯，列出題號與原因（uses 指到草稿、套用的規則 gold 沒含、gold 跑不出結果…）。
5. **口徑變了要明確確認**：被驗收題用到的指標或概念，SQL 結果前後不同時，回報前後數字，要 `approve(id, accept_change=true)`。
6. `require_eval: true` 的語意包：沒有任何驗收題用到的指標不得核可。
7. **作者不可核可自己的提案**（不論 `approvals_required`）：上次生效以來寫過這份變更的人都不算核可人。
8. 核可人數：依語意包的 `approvals_required`，`core` 是 2，要兩個不同身分（都不能是作者）。
   `approvers` 名單人數少於 `approvals_required` 時，`fly check` 會警告（永遠湊不齊）。

**只重跑受影響的題目**（T-020）：核可時只跑「核可前或核可後，`uses` 的參照閉包含這個物件」的題目；
規則另含「用到受它約束的物件」的題目；Source 另含在它上面執行的題目。回應的 `evaluation.rerun` 列出跑了哪些題，
`before`／`after` 是這些題的分數。要全部重跑，啟動 server 時設 `SEMANTIC_APPROVE_EVAL=all`。
題目要被關卡保護，`uses` 就要寫到它真正依賴的語意（只寫代碼表的題目，改表時不會重跑）。

`pending()` 每筆有 `authors`（上次生效以來寫過這份變更的身分，這些人不能核可）與 `by`（最後寫的人）。

新增一個語意時，建議同時補一題用到它的驗收題，否則它沒有關卡保護。

**語意包題**（T-081-4）：有提案權的人（analyst）可以用 `propose("question", id, data)` 提一題，
格式同題目檔一題（`question`、`uses`、`gold`、`naive` 必填；`expect`、`compute` 可選；`source` 在語意包只看得到一個
Source 時可省略，propose 會寫明它，多個 Source 時要寫）：

```yaml
# semantics/finance/questions/e7_2025.yaml
id: e7_2025
name: 2025 年總資產週轉率
uses: [jcic_e7d]
question: 2025 年的總資產週轉率是多少？
gold: WITH ta AS (...) SELECT rev / ((ta25 + ta24) / 2.0) FROM ...
naive: SELECT rev / ta25 FROM ...
expect: '0.5455'
```

- 草稿題**不進核可關卡、不算分**；`evaluate` 的 `draft_questions` 另列預覽（`gold_ok`、`would_pass`、`reasons`）。
  未核可的題目 SQL 一律走受限連線（`url_env`，與 query 同一條路：guard、遮罩），不用 `compute_url_env`。
- 核可（steward，非作者）前先確認題目本身可信：gold 有結果、gold 與 naive 有鑑別力、有 `expect` 時相符、`uses` 解析得到；
  題號和題目檔撞（例：`E09`）一律拒絕「題號 E09 已在題目檔，請換 id」，`fly check` 也報錯（題目檔為準）。
  還沒有任何驗收題時，第一題也能這樣核可。
- 核可後和題目檔題一樣進核可關卡與 `evaluate` 分數（gold 改走 compute 連線，D-069）；id 用全名（例 `finance.e7_2025`），
  `evaluate` 回應的 `sources` 分列兩種來源的題數（例 `{"file": 32, "package": 1}`）。
  題目檔不存在、但有核可的語意包題時，evaluate 與 approve 照常執行。
- 題目不進作答路徑：`search`、`context` 不回傳；不能用 query 的身分（business 等）`get` 題目被拒絕。
  **評測時作答者要用 business token**（或不含 query 的 tools 白名單）：analyst 的 token `get(id)` 讀得到核可題的 gold 與 expect。

### 5.1 從空白開始（起步順序）

1. 註冊 Source：`propose("source", …)`（只寫 `url_env`；連線字串由管理員設在伺服器）。
2. 另一位 steward 核可 Source（還沒有驗收題也可以，回應標 `untested`；草稿 Source 不能連線）。
3. `describe_source`、`profile` 看資料。
4. propose 結構：table、field、semantic_type、codeset、relation（document 的 `sha256` 沒給時依檔案自動算）；這些都可以先核可。
5. 寫驗收題（`eval/questions.yaml`，每題 gold／naive；多個 Source 時每題寫 `source`），或 `propose("question", …)` 提語意包題、由另一位 steward 核可。
6. propose 規則、指標、概念、函式。
7. 由作者以外的人 approve（這時驗收題關卡開始生效）。

### 5.2 基準日 `:as_of`

「今天」相關的指標（逾期、帳齡、截至今天的餘額）不要把日期寫死在 SQL，改用 `:as_of`：

```sql
SELECT …, :as_of - to_date(a.ta003, 'YYYYMMDD') AS aging_days FROM acrta a WHERE …
```

query、compute、fanout、evaluate、check、approve 執行時，伺服器把 `:as_of` 綁成 `SEMANTIC_TODAY`（沒設就是系統日期）。
`fly check` 會對語意 SQL 裡寫死的 `DATE 'YYYY-MM-DD'` 發出警告。問題指定日期時，把 `:as_of` 換成該日。

## 6. 語意包與 imports

- 一個資料夾就是一個語意包：`semantics/<名稱>/package.yaml`。目前只有 `semantics/core/package.yaml`：

```yaml
description: 公司共通語意（鼎新 ERP 抄寫到 PostgreSQL，mock v2）
imports: []
approvals_required: 2
# approvers: [alice, bob]   # 可選：只有這些身分能核可
# require_eval: true        # 可選：沒有驗收題覆蓋的指標不得核可
```

- `imports` 列出引用的語意包；引用是遞迴的，不能引用自己或循環引用（`src/semantic_mcp/store.py`）。
- 同一個詞在同一包內只能有一個意思；不同包可以不同（業務的「業績」＝營收、財務的「業績」＝毛利）。
- 參照可以寫短名（`revenue`）或全名（`core.revenue`）；都只能指到看得到的包（自己＋imports）。
- agent 掛哪個包由 `SEMANTIC_PACKAGE` 決定。

## 7. 新增一個系統（Source）

1. 請管理員在部署環境設好連線字串環境變數（例如 `CRM_PG_URL`）；正式環境用**只有 SELECT 權限**的帳號，並設 `SEMANTIC_ALLOW_DEV_URL=0`（`docs/deploy.md`）。
2. `propose("source", "crm_pg", {name, type: database, dialect, url_env: CRM_PG_URL, refreshed})`。
3. `describe_source(source="crm_pg")` 看有哪些表；挑回答問題需要的表，`profile` 後逐一 propose `table`、`field`。
4. 跨系統的同一種值（例如客戶代號）指到同一個 `semantic_type`，函式才串得起來；必要時建 `relation`。
5. 補規則（確認碼、作廢等）與 `sql_any`，再補指標與驗收題。Source 的核可會重跑全部語意的 SQL 檢查。

## 8. 新增一個部門語意包

1. 建 `semantics/sales/package.yaml`：`imports: [core]`，`approvals_required` 依部門決定（建議至少 1）。
   建資料夾與 package.yaml 是檔案操作，請 lead 經 PR 加入。
2. 之後的物件都用 `propose(..., package="sales")`。部門專屬口徑（例如「業績獎金口徑」）放部門包，不要改 core。
3. 部門的 agent 以 `SEMANTIC_PACKAGE=sales` 啟動，就同時看得到 sales 與 core。
4. 部門定義證明全公司通用時，再提案搬到 core（走 core 的兩人核可）。

## 9. 核可前檢查清單

- [ ] `gaps()` 裡這個物件沒有空格；`definition` 讀起來業務同仁看得懂。
- [ ] `not_` 至少寫一個最常見的錯誤口徑；`examples` 有一組正反例。
- [ ] SQL 自己用 `query` 跑過，抽查幾筆明細合理；metric 的明細「每筆貢獻一列」，彙總寫在 `aggregate`。
- [ ] 用到的表都有對應規則，SQL 含每條規則的 `sql_any` 其中一段；新規則有寫 `sql_any`。
- [ ] 同義詞不和既有物件撞名，也不會把常用說法誤導到這裡（`search(詞)` 看候選）。
- [ ] 出自文件的有寫 `basis`，段落與原句對得上。
- [ ] `impact(id)` 看過誰受影響；改口徑時通知用到它的部門。
- [ ] `evaluate()` 分數沒有下降；需要 `accept_change` 時，確定是**要改口徑**而不是 SQL 寫錯。
- [ ] 你不是提案人，或提案人之外還有另一位核可人（core 需兩人）。

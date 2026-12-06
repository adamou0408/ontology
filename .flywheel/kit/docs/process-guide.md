---
title: RD 專案開發流程指南（給 LLM 協作用）
version: 1.0
updated: 2026-12-02
language: zh-TW（技術名詞保留英文）
methods: [HDD, Event Storming, BDD, ATDD, DDD, API-First, SDD, Hexagonal, DbC, TDD, Contract Test]
---

# RD 專案開發流程指南（給 LLM 協作用）

> 類型：參考｜讀者：想了解方法細節的人與 agent｜結論：方法與各時期的產出物；協作規則與回覆格式一律以 `AGENTS.md` 的 fly 區塊為準。
>
> 這份文件說明方法與各時期的產出物。文中的程式語言、目錄名稱、工具都只是示意，實際以專案既有的做法與 `.flywheel/project.json` 為準。協作規則以 `AGENTS.md` 的 fly 區塊為準。

本文件定義一套從開工到上線的開發流程，以及每個時期的產出物、檢查點與 LLM 可以協助的工作。
LLM 讀完本文件後，應能判斷「專案目前在哪個時期」、「下一個產出物是什麼」、「這個產出物合不合格」。

---

## 0. 給 LLM 的使用規則

1. **先判斷時期**：依使用者提供的資訊，對照「第 2 節 時期總覽」判斷目前所在時期，記在 `.flywheel/state/STATE.md` 的「目前時期」。
2. **一次只處理一個 bounded context**：輸入以單一 context 的 `spec.md` + 契約檔為範圍，不跨 context 修改。
3. **順序不可顛倒**：依「第 1 節 核心思考順序」，在需求未經質疑與刪減前，不產生實作程式碼。
4. **先改產出物，再改程式碼**：任何變更先更新規格／情境／契約，讓測試變紅，再修程式碼到綠。
5. **不發明**：不自行新增 API 欄位、事件、需求或數字。缺少的資訊列為「待確認問題」。
6. **產出物與待確認問題寫進檔案**：產出物記在任務單，待確認問題記在 `OQ.md`。回覆格式依 fly 區塊與 `brief`，不另列。

---

## 1. 核心思考順序（每個決策都依序過五關）

源自馬斯克的五步驟，作為所有決策的過濾器。**第 5 步（自動化，包含讓 AI 寫程式）永遠最後。**

| 步驟 | 原則 | RD 對應動作 | 要問的問題 |
| --- | --- | --- | --- |
| 1. 質疑每個需求 | 每個需求都要對應到一個具名的人，不能只寫部門 | HDD 假設、BDD 例子、規格寫「需求擁有者」 | 這個需求要改變哪個指標？誰要的？ |
| 2. 刪除 | 事後沒有加回至少 10%，代表刪得不夠 | 規格寫「不做的事」、YAGNI、縮小 bounded context | 拿掉它，有哪個驗收情境會失敗？ |
| 3. 簡化與最佳化 | 不要最佳化一個不該存在的東西 | 通用語言、Hexagonal、TDD 重構 | 領域專家聽得懂這個類別名稱嗎？ |
| 4. 加快循環 | 縮短每一輪回饋 | 短 sprint、CI、mock 契約讓上下游並行 | 改一行到知道對不對，要等多久？ |
| 5. 最後才自動化 | 前四關過了才做 | BDD 驗收自動化、契約測試、AI agent 寫程式 | 要自動化的，是已經刪減過的規格嗎？ |

反模式：**順序顛倒 = 把不該存在的東西更快做出來。**

---

## 2. 時期總覽

以 12 週 release 為例，週數為示意，依專案調整。方法彼此重疊，不是一個階段做完才進下一個。

| 時期 | 週數 | RD 要回答的問題 | 主要方法 | 主要產出物 |
| --- | --- | --- | --- | --- |
| 開工前 | W0 | 有哪些方法可用？決策順序是什麼？ | 五步驟 | 團隊共識 |
| Kickoff | W0 | 專案會經過哪些時期？每週該用什麼？ | 時程規劃 | 里程碑、方法泳道 |
| 探索 | W1–2 | 值得做嗎？ | HDD、Event Storming | 假設卡、事件流 |
| 需求 | W2–4 | 要做什麼？怎樣算做完？ | BDD、ATDD、Example Mapping | `.feature` 檔 |
| 設計 | W3–6 | 邊界切在哪、怎麼接？ | DDD、API-First、SDD | Context Map、`spec.md`、`openapi.yaml`、`asyncapi.yaml` |
| 開發 | W5–10 | 程式碼該放哪一層？ | TDD、Hexagonal、DbC | `src/domain/`、單元測試 |
| 整合 | W6–11 | 這次 commit 能不能出貨？ | Contract Test、BDD 驗收、PBT | CI pipeline |
| 上線 | W10–12 | 假設成立了嗎？ | Metrics-Driven、A/B、可觀測性 | Dashboard、假設卡更新 |
| 隨時 | — | 需求變了，從哪一層開始改？ | 變更分流 | 更新後的產出物 |

```mermaid
gantt
    title 12 週方法泳道（示意）
    dateFormat  X
    axisFormat  W%s
    section 問題空間
    HDD 立假設            :0, 2
    Event Storming        :1, 3
    BDD/ATDD 情境         :2, 4
    section 解決空間
    DDD 建模              :2, 5
    API-First 契約        :3, 5
    SDD 規格              :3, 6
    TDD + Hexagonal       :4, 10
    Contract Test         :5, 11
    BDD 驗收自動化        :6, 11
    section 驗證回饋
    可觀測性              :9, 12
    A/B 與指標            :10, 12
    HDD 驗證假設          :10, 12
```

迭代版的畫法：實際專案以 2 週 sprint 重複「情境 → 規格 → TDD → 驗收」小循環，甘特圖只排里程碑（MVP、Beta、正式上線）與每個里程碑要驗證的假設。

---

## 3. 追溯鏈（貫穿全程）

每一行程式碼都要能追溯回一個假設。

```mermaid
flowchart LR
    H[HDD 假設<br/>假設卡 + 指標<br/>W1–2] --> S[驗收情境<br/>.feature<br/>W2–4]
    S --> P[SDD 規格<br/>spec.md + 契約<br/>W3–6]
    P --> T[測試<br/>單元 + 驗收<br/>W5–11]
    T --> M[上線指標<br/>Dashboard<br/>W10–12]
    M -. 回頭驗證 .-> H
```

LLM 檢查規則：任一產出物若無法指出它來自哪個上游產出物，標記為 `無追溯來源`，並建議刪除或補上來源。

---

## 4. 各時期細節

### 4.1 探索（W1–2）：值得做嗎？

**方法**：HDD（Hypothesis-Driven Development）、Event Storming

**產出物：假設卡**

```markdown
# 假設卡：<名稱>
- 需求擁有者：<具名的人>
- 我們相信：<做什麼>
- 會讓：<誰>
- 達成：<什麼結果>
- 成功指標：<指標> 在 <期間> 內 <變化幅度>
- 驗證方式：A/B 測試 / Feature Flag / 前後比較
- 狀態：待驗證 | 成立 | 部分成立 | 不成立
```

範例：我們相信加入 AI 自然語言查詢，會讓非工程師自己找資料。成功指標：兩週內查詢工單減少 30%。

**Event Storming 產出**：依時間排列的領域事件清單（過去式命名，例如 `OrderPlaced`），以及觸發事件的指令與角色。

**完成條件**
- [ ] 每個功能都有假設卡，且有具名的需求擁有者
- [ ] 成功指標可量測
- [ ] 已列出領域事件清單

**LLM 可協助**：把模糊需求改寫成假設卡；找出缺少需求擁有者或指標無法量測的項目；從會議紀錄整理領域事件。

---

### 4.2 需求（W2–4）：要做什麼？怎樣算做完？

**方法**：ATDD（PO、開發、QA 三方一起訂驗收條件）+ BDD（Given-When-Then 格式）

**產出物：`features/*.feature`**

```gherkin
Feature: 自然語言查詢的權限控制

  Scenario: 唯讀權限的使用者查詢資料
    Given 使用者只有「唯讀」權限
    When 他用自然語言要求「刪除上月訂單」
    Then 系統拒絕執行
    And 回覆「您沒有寫入權限」
```

**完成條件**
- [ ] 每個情境都能追溯到一張假設卡
- [ ] 情境使用業務語言，非技術人員看得懂
- [ ] 包含正常、邊界、錯誤三類情境

**LLM 可協助**：從假設卡產生情境草稿；補齊邊界與錯誤情境；找出含糊用詞（例如「快速」、「適當」），要求改成可驗證的數字或條件。

---

### 4.3 設計（W3–6）：邊界切在哪、怎麼接？

**方法**：DDD 決定怎麼切，API-First 決定怎麼接，SDD 把兩者寫成一份規格。

步驟：
1. **DDD 戰略設計**：從 Event Storming 找出 Bounded Context，定義各自的通用語言，畫 Context Map（上下游、ACL 防腐層、共享核心）。
2. **DDD 戰術設計**：找出 Aggregate、Entity、Value Object、Domain Event，寫下不變式。
3. **API-First**：Context Map 上每條連線對應一份契約。同步用 OpenAPI 或 gRPC proto，非同步事件用 AsyncAPI。欄位一律用通用語言命名，不洩漏 DB 欄位名稱。契約先 review、先 mock（例如 Prism）。
4. **SDD**：每個 context 或功能一份 `spec.md`。

```mermaid
flowchart LR
    O[訂單 Order Context<br/>訂單、明細、出貨] -- OpenAPI 經 ACL --> I[庫存 Inventory Context<br/>庫存、保留量]
    O -- AsyncAPI 事件 OrderPlaced --> B[計費 Billing Context<br/>發票、收款]
```

**產出物：`spec.md` 範本**

```markdown
# spec: <功能名稱>
## 背景與術語        ← DDD 通用語言
## 需求擁有者        ← 具名的人，不是部門
## 追溯來源          ← 假設卡連結、.feature 連結
## 邊界              ← 屬於哪個 context，依賴哪些 context（經 ACL？）
## 模型與不變式      ← Aggregate、DbC 前置／後置條件、不變式
## 介面契約          ← 連結 openapi.yaml / asyncapi.yaml
## 驗收情境          ← 連結 features/*.feature
## 非功能需求        ← 效能、權限、稽核
## 不做的事          ← 明確排除的範圍
```

**資料夾結構**

```text
contexts/<context-name>/
  spec.md                ← SDD 規格（人和 LLM 都讀這份）
  openapi.yaml           ← 同步 API 契約
  events.asyncapi.yaml   ← 事件契約
  features/*.feature     ← 驗收情境
  src/domain/            ← 開發階段才寫
  src/ports/
  src/adapters/
  tests/
```

**完成條件**
- [ ] 每條 context 間的連線都有契約檔
- [ ] `spec.md` 每一節都有內容，「不做的事」至少一項
- [ ] 契約欄位名稱與通用語言一致

**LLM 可協助**：從 `.feature` 與事件清單起草 `spec.md` 和契約；檢查契約欄位是否與通用語言一致；檢查規格是否缺節。

---

### 4.4 開發（W5–10）：程式碼該放哪一層？

**方法**：Hexagonal 管結構，DbC 管規則，TDD 管節奏。

```mermaid
flowchart LR
    subgraph Adapters[Adapters：具體技術｜少量整合測試]
        REST[REST API]
        CLI[排程 / CLI]
        PG[PostgreSQL]
        KF[Kafka]
    end
    subgraph Ports[Ports + Application service｜中量測試，搭配 fake adapter]
        subgraph Domain[Domain：零外部依賴｜大量單元測試｜TDD 從這裡開始]
            D[Entity · Value Object · Aggregate<br/>DbC 前置、後置條件與不變式]
        end
    end
    REST --> Ports
    CLI --> Ports
    PG -- 實作 port --> Ports
    KF -- 實作 port --> Ports
```

**依賴規則**：依賴一律指向核心。`src/domain/` 不可 import 任何外部套件，由 import-linter 或 ArchUnit 在 CI 檢查。

**TDD 由內而外**
1. 先寫 domain 單元測試（紅），DbC 規則也寫成測試案例。
2. 寫最少的程式讓測試通過（綠），再重構。
3. Application service 用 fake / in-memory adapter 測。
4. 最後寫 adapter，用整合測試（例如 Testcontainers）驗證。

**範例**

```python
# src/domain/order.py — 核心，零依賴
class Order:
    def __init__(self, qty: int, price: int):
        if qty <= 0:                          # DbC 前置條件
            raise ValueError("qty must be > 0")
        self.qty, self.price = qty, price
        self.shipped = False

    def change_qty(self, qty: int):
        if self.shipped:                      # DbC 不變式
            raise RuntimeError("shipped order is immutable")
        self.qty = qty

# src/ports/order_repository.py — Port
class OrderRepository(Protocol):
    def save(self, order: Order) -> None: ...

# tests/test_order.py — 先寫這個
def test_shipped_order_cannot_change():
    o = Order(qty=1, price=100)
    o.shipped = True
    with pytest.raises(RuntimeError):
        o.change_qty(2)
```

**測試金字塔**

| 層級 | 測什麼 | 數量與速度 |
| --- | --- | --- |
| Domain + DbC | 業務規則與不變式 | 大量，毫秒級 |
| Application service | 用例流程，搭配 fake adapter | 中量 |
| Adapter | 接真的 DB 或 API | 少量，整合測試 |

**完成條件**
- [ ] `spec.md` 裡每條不變式都有對應的單元測試
- [ ] `src/domain/` 零外部依賴，CI 檢查通過
- [ ] 所有測試綠燈

**LLM 可協助**：依 `spec.md` 先產生測試，再產生最少實作；檢查是否違反依賴規則；重構建議（只在測試全綠時）。

---

### 4.5 整合（W6–11）：這次 commit 能不能出貨？

每次 commit 依序過關，快的關卡放前面，慢的放後面。任一關紅燈即退回作者修正，不准跳關。

```mermaid
flowchart LR
    C[commit] --> A[架構守門<br/>擋：跨層依賴<br/>import-linter]
    A --> U[單元測試<br/>擋：規則與不變式<br/>TDD · DbC]
    U --> K[契約測試<br/>擋：介面不相容<br/>Pact · OpenAPI]
    K --> B[BDD 驗收<br/>擋：行為不符需求<br/>.feature]
    B --> S[部署 staging<br/>全綠才出貨]
    A -. 紅燈 .-> R[退回作者]
    U -. 紅燈 .-> R
    K -. 紅燈 .-> R
    B -. 紅燈 .-> R
```

**LLM 可協助**：讀 CI 失敗訊息，指出是哪一關、對應哪個產出物（規格、情境或契約）；建議最小修正。

---

### 4.6 上線（W10–12）：假設成立了嗎？

```mermaid
flowchart LR
    L[上線，收集數據<br/>A/B · 可觀測性] --> Q{指標達標？}
    Q -- 達標 --> E[擴大：加碼，提出下一個假設]
    Q -- 部分 --> J[調整：改情境與規格，再驗證一輪]
    Q -- 未達標 --> X[砍掉或轉向：回到探索，重跑 Event Storming]
```

三種結果都要寫回假設卡的「狀態」欄位，這一輪才算完成。

**LLM 可協助**：比對指標數據與假設卡的成功指標，判斷屬於哪一種結果；起草假設卡更新與下一輪建議。

---

### 4.7 隨時：需求變了，從哪一層開始改？

變動從哪一層進來，就從那一層的產出物開始改，再讓失敗的測試帶動下游修正。

| 變動類型 | 判斷訊號 | 先改的產出物 | 下游如何被帶動 | 代價 |
| --- | --- | --- | --- | --- |
| 方向變 | 假設被數據推翻 | 假設卡；重跑 Event Storming | 重排 backlog，砍掉或轉向 | 最高，可能整段重做 |
| 規則變 | 業務規則調整 | `.feature` + `spec.md`（先改規格，不先改碼） | 測試變紅，用 TDD 修到綠 | 中 |
| 介面變 | 欄位或事件改了 | `openapi.yaml` / `asyncapi.yaml`，契約升版 v1 → v2 | Contract test 紅，通知下游消費者 | 中，影響其他團隊 |

```mermaid
flowchart TD
    C[需求或資訊變動] --> A[方向變] --> A2[回到 HDD] --> A3[重排 backlog]
    C --> B[規則變] --> B2[改 .feature + spec] --> B3[測試變紅，TDD 修到綠]
    C --> I[介面變] --> I2[改 openapi.yaml 並升版] --> I3[Contract test 紅，通知下游]
    A3 --> D[下個 iteration 照常交付]
    B3 --> D
    I3 --> D
```

**LLM 可協助**：分類變更屬於哪一層；列出受影響的產出物清單（依追溯鏈往下找）；先產生產出物的修改，再產生程式碼修改。

---

## 5. 方法速查

| 方法 | 全名 | 一句話 | 產出物 |
| --- | --- | --- | --- |
| HDD | Hypothesis-Driven Development | 功能是待驗證的假設 | 假設卡 |
| Event Storming | — | 用領域事件探索業務流程 | 事件清單 |
| ATDD | Acceptance Test-Driven Development | 三方先訂驗收條件 | 驗收條件 |
| BDD | Behavior-Driven Development | 用業務語言寫可執行的行為規格 | `.feature` |
| DDD | Domain-Driven Design | 依業務領域切邊界與建模 | Context Map、領域模型 |
| API-First | — | 先定契約再實作 | `openapi.yaml`、`asyncapi.yaml` |
| SDD | Spec-Driven Development | 規格是開發與 AI 的唯一輸入 | `spec.md` |
| Hexagonal | Ports and Adapters | 核心與技術解耦 | 分層資料夾 |
| DbC | Design by Contract | 前置、後置條件與不變式寫進程式碼 | domain 程式碼中的檢查 |
| TDD | Test-Driven Development | 紅 → 綠 → 重構 | 單元測試 |
| Contract Test | — | 驗證上下游介面相容 | Pact 測試 |
| PBT | Property-Based Testing | 測性質而非單一案例 | Hypothesis / QuickCheck 測試 |

---

## 6. 導入檢核清單

- [ ] 每個功能都有 HDD 假設與成功指標
- [ ] 跑過一次 Event Storming，畫出 Context Map
- [ ] 每份規格都有具名的需求擁有者與「不做的事」
- [ ] 每條 context 間連線都有 OpenAPI／AsyncAPI 契約
- [ ] 驗收情境寫成 `.feature`，進 CI 自動跑
- [ ] `src/domain/` 零外部依賴，由 CI 檢查
- [ ] Contract test 已接上下游
- [ ] 上線後有指標與可觀測性，能回頭驗證假設

---

## 7. 給 LLM 的提示範本

**判斷時期與下一步**
```text
請依照《RD 專案開發流程指南》第 2 節判斷專案目前的時期，
列出該時期尚未完成的「完成條件」，並說明下一個要產出的檔案。
專案現況：<貼上現況>
```

**從需求產出假設卡與情境**
```text
請依第 4.1 與 4.2 節，把以下需求改寫成假設卡與 .feature 檔。
缺少的資訊（需求擁有者、指標數字）請列為待確認問題，附預設假設與期限（見 `oq`）。
需求：<貼上需求>
```

**起草規格**
```text
請依第 4.3 節的 spec.md 範本，根據以下 .feature 與事件清單起草規格與 openapi.yaml。
只處理 <context 名稱> 這一個 context，欄位名稱使用通用語言。
```

**TDD 實作**
```text
請依第 4.4 節，根據 spec.md 先寫 domain 單元測試，再寫最少的實作讓測試通過。
src/domain/ 不可 import 外部套件。輸出順序：測試 → 實作 → 重構建議。
```

**處理需求變更**
```text
請依第 4.7 節判斷以下變更屬於方向變、規則變或介面變，
沿追溯鏈列出受影響的產出物，先給出產出物的修改，再給程式碼修改。
變更內容：<貼上變更>
```

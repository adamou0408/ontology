# spec: 建置期看不到機密欄（T-093）

> 類型：架構提案＋規格｜讀者：lead、implementer、verifier｜結論：
> (1) **驗收題的 0 列檢查、核可關卡、fly check 改走計算連線**（與指標相同，D-069）；草稿題預覽仍走呼叫者的查詢連線。這部分是 B 級，可以馬上做（T-093A）。
> (2) **建置期看金額，不靠應用層遮罩，改由資料庫決定**：Source 可多設一個「建置連線」`build_url_env`，只給對該語意包有提案或核可權的身分，用在 query、profile、草稿試算、草稿題預覽。建置角色能讀到什麼（看不到／只看科目×月份合計／看逐筆）由資料負責人決定，是 A 級（A-1）。沒設建置連線時行為完全不變。
> (3) 卡上原案 (a)「計算連線＋遮罩」**不建議**：建置期語意包是空的，遮罩沒有任何宣告可套，等於明文；就算有宣告，D-198 已定「遮罩只遮輸出值，條件推論靠資料庫」，用 WHERE 試值或以唯一鍵 GROUP BY 再 SUM 就能還原逐筆金額。
> (4) T-081-4B 不取代、要小改：草稿試算的連線從「一律受限連線」改成「呼叫者的查詢連線」（建置連線有設且有權就用它，否則受限連線）。

## 背景與術語

- **受限連線**：Source 的 `url_env`，query、profile、fanout 用；PG 上對機密欄 REVOKE（D-065、deploy.md 1.1）。
- **計算連線**：`compute_url_env`，讀得到機密欄，只跑已核可的 SQL（compute、核可關卡、evaluate；D-065、D-069）。
- **建置連線**（本規格新增）：`build_url_env`，給「正在建這個語意包的人」查資料用的資料庫角色。它能讀什麼完全由 DBA 依資料負責人的決定授權，伺服器不再用應用層遮罩假裝擋住什麼。
- **建置者**：對 Source 所屬語意包有 `propose` 或 `approve` 權的身分（與 T-081-4 DQ-R8 草稿試算的權限相同）。
- **查詢連線**：某身分執行 query／profile 時實際用的連線＝建置者且 Source 設了建置連線 → 建置連線；否則受限連線。

### T-092 演練的實例（問題重述）

財會演練（examples/finance/rehearsal）照 deploy.md 做了欄位級 GRANT：`semantic_fin_t092` 讀不到 `je_line.dr_amt／cr_amt`、`tb_month` 的餘額、`gl_open_bal.bal_amt`、`bud_line.bud_amt` 等 12 欄（01c 第三節）。之後發生三件事：

| # | 誰、在哪一站 | 想做什麼 | 實際結果 | 根因 |
| --- | --- | --- | --- | --- |
| K3-1 | 分析師林宛蓉，第 2 站訪談 | 看重分類傳票 JV2507-00007 搬了多少運費、方向為何（02a 第 1 題） | `query` 只看得到「有一張不迴轉的重分類」，看不到金額與借貸方向，只能問人 | query 走受限連線，dr_amt 被資料庫擋 |
| K3-2 | 同上 | 用銷售系統算出 2025 銷貨淨額 1,906,333,345，想和總帳營收 1,907,024,630 對帳（差 69 萬） | 總帳金額查不到，差異原因只能猜（工程收入？匯率？） | 同上；IT 說「要看金額用 compute」，但第 2 站語意包是空的，沒有任何指標可算 |
| K3-3 | 分析師／維護者，第 4 站驗收題（T-081-4A OQ-a、OQ-b） | 提一題 gold 讀 `dr_amt` 的語意包題 | propose 的可執行檢查、核可關卡、fly check 全在受限連線跑，**這題永遠核可不了**；但核可後評分卻走計算連線 | `question` 不在 `COMPUTE_KINDS`，`_restricted_check` 借用 `Tools.query` |

雞生蛋：要算金額得先有核可指標；要寫出對的指標得先看得到金額；要核可指標得先有驗收題；驗收題又跑不動。

另外兩個加重條件：

- **G2（01c）**：sensitivity 要等第 3 站 propose 才存在。第 2 站時應用層遮罩沒有任何宣告，遮了等於沒遮。
- **OQ-a 的預設假設不成立**：卡上預設「改寫成彙總（SUM 等不遮罩）」。但在 PG 欄位級 GRANT 下 `SUM(dr_amt)` 一樣是 permission denied（01c 第三節實測），彙總寫法救不了。

## 需求擁有者

使用者（數據部門）；排程與 A 級轉達：lead。

## 追溯來源

- T-092 演練：`examples/finance/rehearsal/02a-訪談單.md` 第 1、2 題、操作表第 8、9、12 列、附錄 3 K3；`01c-設定紀錄.md` 第三節、G2、G3、G9
- T-081-4A 任務單「新 OQ」OQ-a、OQ-b；`docs/specs/T-081-4-draft-compute-and-questions.md` DQ-R6、DQ-R11
- H-002 目標 2（從空白建語意，人只做核可）；任務單指定 H-004（本卡把它當「機密不外洩」的需求來源；H-004 卡本身寫的是學習循環，見「假設中的 OQ」）
- D-034（遮罩、彙總允許）、D-065／D-068／D-069（計算連線只跑已核可 SQL；核可與 evaluate 走計算連線）、D-099／D-120／D-121（名稱層級遮罩，精確遮罩不開）、D-198（遮罩只遮輸出，條件推論靠資料庫）、D-199（正式模式 SQLite＋機密拒絕啟動）

## 選項比較

評分用的是「建置期的實際狀況」：語意包是空的或只有草稿，沒有 sensitivity 宣告（G2）。

| 選項 | 做法 | 解決 K3-1／2（看金額） | 解決 K3-3（驗收題） | 安全代價 | 與遮罩政策 D-198 一致 | 導入成本（每個導入案） | 實作量 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| (a) 卡上原案：建置者 query 走計算連線＋應用層遮罩、只給彙總 | 伺服器決定看什麼 | 是 | 是 | **高**：沒有宣告時遮罩是空的，等於明文；有宣告時以唯一鍵（je_no, ln_no）GROUP BY 再 SUM、WHERE dr_amt 二分試值都能還原逐筆（D-034 已列的繞法）。計算角色還讀得到全部機密欄，建置者實際權限＝計算角色 | **否**。D-198 明定應用層不擋條件推論、靠資料庫；此案把唯一防線換成應用層 | 0（不用建角色） | 中：連線選擇＋權限＋稽核 |
| (b) 草稿試算（T-081-4B）走計算連線＋遮罩 | 草稿指標 SQL 在計算連線跑 | 第 3 站後才有（第 2 站還沒有指標） | 否 | 與 (a) 相同：草稿指標的 SQL 是建置者自己寫的，等於在計算連線上自由查詢 | 否，同 (a)；也違反 D-065「計算連線只跑已核可 SQL」 | 0 | 中 |
| (b0) T-081-4B 照原規格（受限連線） | — | 否（dr_amt 被擋，DQ-S11） | 否 | 無新增 | 是 | 0 | 已規劃 |
| (c) 核可前 profile／固定樣板彙總工具在計算連線跑 | 伺服器產生 SQL（表、量值欄、分組欄由參數選），套最小分組人數 | 部分：K3-2 對帳可（科目×月）；K3-1 單張傳票金額做不到（一張傳票就是一組） | 否 | 中：沒有宣告就不知道哪些分組欄是細粒度；要自己從資料庫目錄推主鍵，邊界多、會漏 | 部分：不給自由 SQL，但仍是應用層決定可見範圍 | 0 | 大：新工具、樣板 SQL、分組安全規則、guard 差分 |
| (d) 維持現狀、文件說明 | 金額問資料負責人；讀機密欄的驗收題放題目檔 | 否（靠人） | 否（題目檔只有 lead 能改） | 無 | 是 | 每案多一輪人工往返（02a 有 3 題只能寫「看不到金額」） | 只改文件 |
| (e) DBA 建彙總 view 給受限角色 | 例：`v_gl_month(acct_no, prd, dr_sum, cr_sum)` GRANT 給 `url_env` 角色 | 部分（同 (c)） | 否 | 低：粒度由資料庫固定。但**所有**能 query 的人（不只建置者）、上線後也一直看得到 | 要改 D-198 的部署前提文字（目前寫「不可讀含機密欄的 view」） | DBA 每案寫 view | 0 程式；改文件 |
| **(f) 建置連線（建議）** | Source 加 `build_url_env`；建置者的 query／profile／草稿試算／草稿題預覽走它；角色讀什麼由 DBA 依資料負責人決定（可以只給 (e) 的彙總 view，也可以給逐筆） | 是（看資料負責人給到哪個粒度） | 搭配 (g) | 由資料負責人明確選；伺服器不宣稱應用層有擋。範圍只限建置者，業務與只讀的分析師不受影響 | **是**：仍是「資料庫決定能讀什麼」。D-198 的重新檢討條件 (1)「出現新角色且啟動檢查沒抓到」由本規格的啟動檢查與 doctor 列表滿足 | DBA 多建一個角色、設一個環境變數；資料負責人在 01b 多填一欄「建置者可看到」 | 小～中（約 1～1.5 天，見拆卡） |
| **(g) 驗收題比照指標（建議，B 級）** | 題目 SQL 的 0 列檢查與 fly check 走計算連線；核可關卡（steward、非作者）走計算連線，訊息不帶結果值；草稿題預覽走呼叫者的查詢連線 | — | 是 | 低：0 列執行不回任何值；關卡只有非作者 steward 觸發，與核可指標時跑計算連線（D-069）同一個信任等級 | 是：計算連線跑的是「正在被核可」的 SQL，與 D-069 相同 | 0 | 小（約 0.5 天） |

## 建議

1. **(g) 立刻做（B 級，本規格自行決定）**。理由：K3-3 是程式不一致（指標的 0 列檢查已走計算連線，題目沒有），可逆、不改任何人看得到的資料。
2. **(f) 做機制，預設關閉**。程式先做好，`build_url_env` 沒設時一切照舊；要不要在財會案打開、開到哪個粒度，等 A-1。
3. **不做 (a)、(b)**：在建置期它們的實際效果等於把計算角色的權限給建置者，卻讓人以為有遮。
4. **(c) 不做**；需要「只看彙總」時用 (e) 的 view，但 GRANT 給建置角色而不是受限角色（(f)＋(e) 組合），只有建置者看得到。
5. **T-081-4B 保留、小改**（見「與 T-081-4B 的關係」）。

## 邊界

- (g)：`check.py`（題目 SQL 用計算連線）、`governance.py`（`_question_gate` 改走計算連線、訊息去值）、`evaluation.py`（`draft_question_check` 的訊息模式）。
- (f)：`entities.py`（Source 新欄位）、`sources.py`（`build_url_for`）、`server.py`（`_source_url` 依呼叫者選連線、啟動檢查）、`masking.py`（`_conn_ids` 納入建置連線環境變數，共用實體連線合併遮罩）、`deploy.py`（啟動檢查／doctor）、`auth.py`（只讀：判斷呼叫者對包的權限，沿用 `User.can`）、`docs/deploy.md`（新 1.3 節、2、3.4、5、6.2）。
- 不動：guard、遮罩規則本身、compute 正式路徑、fanout（一律受限連線）、business 的工具範圍。
- 依賴它的：T-081-4B（草稿試算的連線）、導入地圖第 1、2 站（IT 與資料負責人的步驟）。

### 連線選擇

```mermaid
flowchart TD
    Call[工具呼叫] --> K{用途}
    K -->|compute 已核可指標／核可關卡／evaluate 已核可題／fly check 指標與題目 0 列| C[計算連線 compute_url_env]
    K -->|fanout| R[受限連線 url_env]
    K -->|query／profile／草稿試算／草稿題預覽| B{呼叫者是這個 Source 所屬包的建置者？}
    B -->|否| R
    B -->|是| E{Source 設了 build_url_env 且環境變數有值？}
    E -->|否| R
    E -->|是| BU[建置連線 build_url_env]
    C -.沒設 compute_url_env.-> R
```

### K3-2 在建議方案下的樣子（A-1 選「科目×月份合計」）

```mermaid
sequenceDiagram
    participant L as 林宛蓉（analyst，propose: finance_r）
    participant S as server
    participant DB as fin_gl（semantic_fin_build 角色）
    L->>S: query("SELECT prd, sum(dr_sum) FROM v_gl_month WHERE acct_no LIKE '41%' GROUP BY prd")
    S->>S: 林宛蓉對 finance_r 有 propose → 建置者；Source 有 build_url_env
    S->>DB: guard 後的 SQL（建置角色）
    DB-->>S: 12 列月合計
    S->>S: 套 query 遮罩（有宣告才遮；不宣稱擋條件推論）
    S-->>L: rows＋connection: "build"
    Note over S: 稽核 path=query、conn=build、user=lin_wanrong
    L->>S: query("SELECT dr_amt FROM je_line WHERE je_no='JV2507-00007'")
    S->>DB: 建置角色
    DB-->>S: permission denied（資料負責人只給月合計）
    S-->>L: 錯誤＋「你用的是建置連線；這欄資料負責人沒開給建置者」
```

## 模型與不變式

### (g) 驗收題比照指標

| # | 規則 | 不變式 |
| --- | --- | --- |
| BT-R1 | 題目的 SQL 和指標一樣，檢查「能不能執行」時用計算連線（不回任何值） | BT-I1：`check_sql` 對 `question`（任何狀態）的 gold／naive 用 `compute_url_for`、0 列執行；propose question 的可執行檢查因此在計算連線跑 |
| BT-R2 | 核可一題時，題目本身可不可信在計算連線驗，與核可指標相同（D-069） | BT-I2：`_question_gate` 的 gold／naive 在計算連線執行（guard 照舊）；只有 approve 會觸發，approve 只給非作者 steward |
| BT-R3 | 核可關卡不能變成把機密值帶出去的管道 | BT-I3：在計算連線跑的關卡，拒絕原因不含查詢結果的值（只寫「gold 沒有結果」「gold 與 naive 結果相同」「expect 不符」）；核可失敗紀錄同樣不含值 |
| BT-R4 | 未核可題目的預覽，看到的不比呼叫者自己用 query 看到的多 | BT-I4：evaluate 的 `draft_questions` 走呼叫者的查詢連線（受限或建置）＋query 遮罩；失敗原因是權限不足時附一句「預覽走你的查詢連線；核可時由 steward 在計算連線驗」 |
| BT-R5 | fly check 對已核可題目與評分一致 | BT-I5：已核可的語意包題在 fly check 走計算連線（與題目檔題、評分相同） |

### (f) 建置連線

| # | 規則 | 不變式 |
| --- | --- | --- |
| BT-R6 | 建置連線是選配；沒設時行為完全不變 | BT-I6：Source 沒寫 `build_url_env`，或環境變數沒值（開發模式），所有工具的連線與現在相同（既有測試全過） |
| BT-R7 | 只有建置者能用建置連線 | BT-I7：呼叫者對 Source 所屬語意包沒有 propose 也沒有 approve → 受限連線；business 本來就沒有 query／profile；`tools` 白名單不能讓非建置者取得建置連線 |
| BT-R8 | 建置連線能讀到什麼由資料庫決定，伺服器不加第二套條件過濾 | BT-I8：建置連線上照常套 guard 與 query 遮罩（縱深防禦），不新增應用層過濾；文件寫明「建置角色看得到的就是建置者看得到的」 |
| BT-R9 | 建置連線不能比計算連線危險 | BT-I9：建置角色過 `UnsafeRole` 檢查（非 superuser、無 pg_read_all_data 等）；PG 上必須是唯讀交易；不接受 dev_url 當建置連線（只能來自環境變數） |
| BT-R10 | 部署者要看得到「建置者實際能讀哪些機密欄」 | BT-I10：啟動檢查與 doctor 列出建置角色讀得到的已宣告機密欄（資訊，不擋）；寫了 `build_url_env` 但正式模式下環境變數沒設 → 啟動錯誤（同 compute_url_env） |
| BT-R11 | 每次用到建置連線都留紀錄 | BT-I11：稽核紀錄多 `conn: build`；回應帶 `connection: "build"`，讓建置者知道結果來自哪條連線 |
| BT-R12 | fanout、compute 正式路徑不用建置連線 | BT-I12：`build_url_for` 只被 query、profile、草稿試算、草稿題預覽呼叫 |
| BT-R13 | 同一實體庫的遮罩合併照舊 | BT-I13：`masking._conn_ids` 把 `build_url_env` 當成這個 Source 的連線之一（只會多遮） |

## 介面契約

### Source 新欄位

```yaml
# semantics/finance_r/sources/fin_gl.yaml
id: fin_gl
url_env: FIN_GL_R_URL
compute_url_env: FIN_GL_R_COMPUTE_URL
build_url_env: FIN_GL_R_BUILD_URL        # 新增，選配
```

| 欄位 | 型別 | 必填 | 說明 |
| --- | --- | --- | --- |
| `build_url_env` | str（環境變數名） | 否 | 建置連線的環境變數名。只放變數名（同 D-068 對 compute_url_env 的規定） |

### 工具回應

- `query`、`profile`、`compute(drafts=true)`、`evaluate` 的 `draft_questions[]`：用到建置連線時多一個欄位 `connection: "build"`；用受限連線時不加（回應不變）。
- 錯誤（權限不足）且呼叫者用的是建置連線：錯誤字串後補「（建置連線：這欄資料負責人沒有開給建置者）」。
- 錯誤（權限不足）且呼叫者是建置者、Source 沒設建置連線：補「（這個 Source 沒有設定建置連線，見 deploy.md 1.3）」。

### 函式（實作參考，不是對外契約）

- `sources.build_url_for(src, base) -> str | None`：`build_url_env` 有設且環境變數有值才回連線字串，否則 `None`；不看 dev_url。
- `Tools._source_url(source)` 依目前使用者決定回受限或建置連線，並回報用了哪一條。

## 錯誤情況

| 情況 | 回應 |
| --- | --- |
| 正式模式，Source 寫了 `build_url_env`、環境變數沒設 | 啟動錯誤：「build_url_env 指定的環境變數 X 沒有設定」 |
| 建置角色是 superuser 或有 pg_read_all_data | 啟動錯誤（UnsafeRole），同計算角色 |
| 核可題目，gold 在計算連線有結果但 expect 不符 | 拒絕：「expect 不符」（不列實際值） |
| 草稿題預覽遇到受限欄位 | `would_pass: false`，原因含「預覽走你的查詢連線；核可時由 steward 在計算連線驗」 |

## 權限

| 身分（演練名冊） | query／profile 連線 | 草稿題預覽 | 題目核可關卡 |
| --- | --- | --- | --- |
| 陳文彬（business） | 沒有 query（不變） | 沒有 evaluate（不變） | 否 |
| 林宛蓉（analyst，propose: finance_r） | 建置連線（有設時） | 建置連線（有設時） | 否（analyst 不能核可） |
| 周怡君、蔡明憲（steward，propose／approve: finance_r） | 建置連線（有設時） | 建置連線（有設時） | 計算連線（非作者時） |
| 只有 read 的 analyst | 受限連線 | 受限連線 | 否 |

## 與 T-081-4B 的關係

- **不取代**：4B 解決的是「指標核可前看不到 compute 怎麼篩期間」，與看不看得到金額無關，仍要做。
- **要改一條**：DQ-R11／DQ-I11 由「一律用受限連線」改為「用呼叫者的查詢連線（BT-R7 的規則）」；遮罩與「較嚴敏感度」規則不變。DQ-S11 改成兩條：沒設建置連線 → 資料庫拒絕（原情境）；有設且建置角色讀得到 → 有值、`connection: "build"`。
- **順序**：4B 可以先做（用受限連線），T-093B 合併後再把連線選擇接上；或 T-093B 先做，4B 直接呼叫同一個選擇函式。建議後者，少改一次。
- 規格文字修改由 lead 決定是否回寫到 `docs/specs/T-081-4-draft-compute-and-questions.md`（不在本卡允許路徑）。

## 驗收情境

| # | 前提 | 動作 | 期望 |
| --- | --- | --- | --- |
| BT-S1 | PG：受限角色 REVOKE `je_line.dr_amt`；計算角色讀得到；finance 包有一題草稿題 gold＝`SELECT sum(dr_amt) FROM je_line` | analyst propose 這題 | 成功（0 列檢查在計算連線）；現況會失敗 |
| BT-S2 | BT-S1 | steward（非作者）approve | 關卡在計算連線跑，通過；現況拒絕 |
| BT-S3 | BT-S1，expect 故意寫錯 | steward approve | 拒絕「expect 不符」，訊息與核可紀錄都不含實際金額 |
| BT-S4 | BT-S1，沒設建置連線 | analyst evaluate | `draft_questions` 該題 `would_pass: false`，原因含「預覽走你的查詢連線」 |
| BT-S5 | BT-S2 之後 | fly check | 該題 gold 在計算連線執行，無錯誤（OQ-b） |
| BT-S6 | Source 沒寫 `build_url_env` | 既有全部測試 | 全過（BT-I6） |
| BT-S7 | 設了建置連線，建置角色讀得到 `dr_amt` | analyst（propose: finance）`query("SELECT sum(dr_amt) FROM je_line")` | 有值、`connection: "build"`、稽核 `conn: build` |
| BT-S8 | BT-S7 | 只有 read 權的 analyst 同一句 | permission denied（受限連線），回應沒有 `connection` |
| BT-S9 | BT-S7 | analyst 用 tools 白名單加 query，但對 finance 沒有 propose／approve | 受限連線 |
| BT-S10 | 建置角色只 GRANT `v_gl_month`（月合計 view），沒有 `je_line.dr_amt` | analyst 查 JV2507-00007 的 dr_amt | permission denied＋「建置連線：這欄資料負責人沒有開給建置者」 |
| BT-S11 | 正式模式，寫了 `build_url_env`、沒設環境變數 | 啟動 | 啟動錯誤 |
| BT-S12 | 建置角色是 superuser | 啟動 | UnsafeRole 拒絕 |
| BT-S13 | 設了建置連線 | fanout、compute（drafts=false） | 不用建置連線（用受限／計算連線） |
| BT-S14 | 設了建置連線，Field `dr_amt` 已宣告 confidential | analyst `query("SELECT dr_amt FROM je_line LIMIT 1")` | 回 `***`（遮罩照舊套）、`connection: "build"` |
| BT-S15 | doctor | 設了建置連線 | 列出建置角色讀得到的已宣告機密欄 |

驗收要用兩個以上不同權限的 PG 角色（受限、建置、計算），角色名帶唯一字尾（project-rules 第 4 條）；不動 `erp_mock`、`saas_mock`。

## 非功能需求

- 連線池：建置連線與受限連線各自計入 `SEMANTIC_POOL_SIZE`，每個 Source 最多多 1 個池。
- 啟動檢查多一個角色，啟動時間增加 ≤ 1 次連線檢查（同計算角色，連不上只警告）。
- 稽核：100% 用到建置連線的呼叫都有 `conn: build`；可用稽核查「某建置者在某段期間對某 Source 的所有查詢」。
- 權限重查（D-068）沿用 `_PrivGuard` 的週期，不另設。
- masking.py 有改（`_conn_ids`），依 project-rules 第 2 條做新舊版差分。

## 假設中的 OQ

| 編號 | 問題 | 類型 | 預設假設 |
| --- | --- | --- | --- |
| A-1 | 建置期，分析師與維護者能看到總帳金額到什麼粒度？ | 業務（A） | 看不到（不設建置連線＝現狀）；(g) 照做 |
| A-2 | 上線後建置連線要不要關？ | 業務（A） | 保留，但只給建置者；doctor 每次啟動列出建置角色能讀的機密欄 |
| OQ-a、OQ-b（T-081-4A） | 讀機密欄的語意包題核可不了 | 技術 | 由 (g) 解決，本規格決定（B 級） |
| 追溯 | 任務單把 H-004 列為「機密不外洩」來源，但 H-004 卡內容是學習循環；H-002、H-004 成熟度都是 L1 | 流程 | 照 lead 派工與前例（T-081 系列規格同樣在 L1 寫）進行；請 lead 確認是否另立「機密不外洩」假設卡 |

## 不做的事

- 不做 (a)、(b)：不讓建置者的自由 SQL 在計算連線上跑。
- 不做 (c) 固定樣板彙總工具。
- 不新增應用層條件過濾（維持 D-198）。
- 不讓 fanout、正式 compute 用建置連線。
- 不在授權檔新增「建置期」旗標或期限；建置者由既有 propose／approve 權決定，期限沿用 token 的 `expires`。
- 不處理 G1（名冊到 Source 層級）、G2（01b 匯入成 sensitivity）、G3（profile 列出無權限欄名）；各自另案（OQ-045 等）。
- 不改 `eval/questions.yaml`。

## 拆卡建議

| 卡 | 內容 | 驗收 | 相依 | 估計 |
| --- | --- | --- | --- | --- |
| T-093A 驗收題比照指標 | BT-R1～R5：`check.py` 題目用計算連線；`_question_gate` 走計算連線、原因去值；草稿題預覽走查詢連線並補說明；semantic-guide 第 5 節 | BT-S1～S5 | 無，可馬上做 | 0.5 天 |
| T-093B 建置連線 | BT-R6～R13：Source 欄位、`build_url_for`、query／profile 連線選擇、回應與稽核欄位、啟動檢查與 doctor、`_conn_ids`；deploy.md 新 1.3 節（DBA 範本：全讀／只給彙總 view 兩種）、2、3.4、5、6.2；遮罩差分 | BT-S6～S15 | A-1 決定「看不到」時可延後，但機制本身不依賴 A-1 | 1～1.5 天 |
| T-081-4B 草稿試算（既有規劃，改一條） | DQ-R11 改成呼叫 T-093B 的連線選擇 | DQ-S7～S13（S11 拆兩條） | T-093B | 不變 |
| 導入地圖／01b 範本（文件） | 01b 加一欄「建置者可看到：不行／彙總／逐筆」；第 1 站 IT 多一步建建置角色 | 下一次演練照做 | A-1 | 0.5 天 |

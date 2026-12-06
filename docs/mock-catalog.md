# 五個領域 mock 資料庫目錄：ER 圖與資料品質

> 類型：參考｜讀者：出題、建語意包、做回歸驗收的人與 agent｜結論：五份 mock 合計 84 張表、約 229 萬筆，刻意埋了 71 種陷阱；ERP 考業務口徑過濾，診所考跨系統對帳，工廠考換算與時間歸屬，SaaS 考時區／幣別／去重，產險考中文識別字與時間切片。

- 數字都是 2026-12-06 對實際資料庫用 SQL 查出來的（PostgreSQL 只用 SELECT；SQLite 用唯讀模式開）。原始數字與每項所用的 SQL 存在 scratchpad 的 `catalog/catalog.json`（不在 repo）。
- 「陷阱」來自產生器程式碼、`examples/*/docs` 手冊、語意包的 rules 與 relations。比例的分母寫在括號裡。
- ER 圖的表名用實體表名；實線是語意包宣告的關聯（未宣告基數＝預設 n-1），標「未宣告」的是單頭單身這類隱含關聯；**虛線是跨系統對應，不能在同一段 SQL 裡 JOIN**。
- 每個系統只畫最重要的 6～12 張表、每張表 3～6 個關鍵欄；完整筆數見各節規模表。

## 0. 五領域對照總表

| 領域 | 模擬的業務 | 系統數（Source） | 資料庫 | 表數 | 總筆數 | 識別字語言 | 陷阱數 |
| --- | --- | ---: | --- | ---: | ---: | --- | ---: |
| ERP | 鼎新式 ERP 的銷售到收款（訂單→銷貨→月結應收→收款） | 1 | PostgreSQL `erp_mock` | 13 | 13,640 | 代碼式（鼎新表代號＋欄位流水號，如 `coptc.tc027`） | 9 |
| 診所 | 三院區連鎖診所的門診與健保申報 | 2 | SQLite `his.db`、`nhi.db` | 14 | 175,247 | 代碼式（4 碼大寫縮寫，如 `OPRG.RGST`） | 15 |
| 工廠 | 離散製造的 MES、品質、保養 | 2 | SQLite `mes.db`、`qms.db` | 26 | 33,491 | 混合：拼音縮寫（`gd`、`bg`）＋英文（`product`）＋德文（`STILLSTAND`） | 19 |
| SaaS | B2B 訂閱制軟體的計費、收款與用量 | 1 | PostgreSQL `saas_mock` | 15 | 1,879,587 | 英文（完整單字，如 `subscription_versions`） | 14 |
| 產險 | 車險＋住宅火險的核保與理賠 | 2 | SQLite `policy.db`＋PostgreSQL `insure_claims` | 16 | 184,719 | 中文（保單系統表名、欄名全中文）＋英文縮寫（理賠系統 `clm_hdr`） | 14 |
| 合計 |  | 8 | 3 個 PG 庫＋5 個 SQLite 檔 | 84 | 2,286,684 |  | 71 |

> 表數只算業務表（不含 SQLite 內部表）。工廠的 `mes.xt_dm` 與 `qms.xt_dm` 同名但是兩張表，分開算。

```mermaid
flowchart LR
  subgraph single["單一系統"]
    ERP["ERP<br/>erp_mock"] ~~~ SaaS["SaaS<br/>saas_mock"]
  end
  subgraph multi["兩個系統、跨庫不能 JOIN"]
    HIS["診所 his.db"] -. "RGNO ↔ CDSN" .- NHI["診所 nhi.db"]
    MES["工廠 mes.db"] -. "lot_no／gd_no" .- QMS["工廠 qms.db"]
    POL["產險 policy.db<br/>SQLite"] -. "保單號碼 ↔ pol_no" .- CLM["產險 insure_claims<br/>PostgreSQL"]
  end
```

---

## 1. ERP（鼎新式，`erp_mock`）

**業務**：一家批發商的銷售主軸。客戶（`copma`）下訂單（`coptc`／`coptd`），出貨開銷貨單（`coptg`／`copth`），偶有銷退（`copti`），每月月底依銷貨開應收結帳單（`acrta`／`acrtb`），客戶依收款天數付款（`acrtk`／`acrtl`）。1 個 Source（`erp_pg`），PostgreSQL 唯讀庫 `erp_mock`；識別字是鼎新風格的代碼式（表代號＋欄位流水號，全部小寫），不看語意包無法知道 `tc027` 是確認碼。資料期間 2026-06-01～2026-11-30，「今天」約定為 2026-12-01。產生器 `mock/erp_v2.py`，語意 `semantics/core`。

### 1.1 ER 圖

```mermaid
erDiagram
  %% copma 客戶基本資料、cmsmv 業務員、cmsrg 地區
  %% coptc/coptd 訂單單頭/單身、coptg/copth 銷貨單頭/單身、copti 銷退單
  %% acrta/acrtb 應收結帳單頭/單身、acrtk/acrtl 收款單頭/沖帳明細
  cmsrg {
    string rg001 PK "地區代號"
    string rg002 "地區名"
  }
  cmsmv {
    string mv001 PK "業務員代號"
    string mv002 "姓名"
    string mv004 "組別"
  }
  copma {
    string ma001 PK "客戶代號"
    string ma005 FK "負責業務員"
    string ma017 "客戶類型 1一般 2經銷 3關企"
    string ma018 FK "地區"
    string ma019 "有效碼 Y/N"
    string create_date "建檔日 YYYYMMDD"
  }
  coptc {
    string tc001 PK "單別 220一般 221樣品"
    string tc002 PK "單號"
    string tc003 "訂單日 YYYYMMDD"
    string tc004 FK "客戶"
    string tc027 "確認碼 Y/N/V"
    decimal tc029 "訂單金額未稅"
  }
  coptd {
    string td001 PK, FK "單別"
    string td002 PK, FK "單號"
    string td003 PK "序號"
    decimal td008 "訂單數量"
    decimal td009 "已交數量"
    string td016 "結案碼 N/Y/y"
  }
  coptg {
    string tg001 PK "單別 230一般 231樣品"
    string tg002 PK "單號"
    string tg003 "銷貨日 YYYYMMDD"
    string tg004 FK "客戶"
    string tg023 "確認碼 Y/N"
    decimal tg045 "銷貨金額未稅"
  }
  copth {
    string th001 PK, FK "單別"
    string th002 PK, FK "單號"
    string th003 PK "序號"
    string th014 FK "來源訂單單別"
    string th015 FK "來源訂單單號"
    decimal th012 "金額未稅"
  }
  copti {
    string ti001 PK "單別 240"
    string ti002 PK "單號"
    string ti003 "銷退日"
    string ti006 FK "原銷貨單號"
    string ti019 "確認碼"
    decimal ti010 "銷退金額未稅"
  }
  acrta {
    string ta001 PK "單別 610"
    string ta002 PK "單號"
    string ta003 "結帳日"
    string ta004 FK "客戶"
    decimal ta029 "應收金額含稅"
    decimal ta031 "已沖金額（現值）"
  }
  acrtb {
    string tb001 PK, FK "單別"
    string tb002 PK, FK "單號"
    string tb005 FK "來源銷貨單別"
    string tb006 FK "來源銷貨單號"
    decimal tb009 "金額含稅"
  }
  acrtk {
    string tk001 PK "單別 620"
    string tk002 PK "單號"
    string tk003 "收款日"
    string tk004 FK "客戶"
    string tk020 "確認碼"
    decimal tk019 "收款金額"
  }
  acrtl {
    string tl001 PK, FK "單別"
    string tl002 PK, FK "單號"
    string tl005 FK "沖銷結帳單別"
    string tl006 FK "沖銷結帳單號"
    decimal tl007 "沖銷金額"
  }
  copma }o--|| cmsrg : "customer_region_link n-1"
  copma }o--|| cmsmv : "customer_salesperson_link n-1"
  coptc }o--|| copma : "order_customer_link n-1"
  copth }o--|| coptc : "shipment_order_link n-1"
  acrtb ||--|| coptg : "ar_shipment_link 1-1"
  acrtl }o--|| acrta : "receipt_ar_link n-1"
  coptc ||--|{ coptd : "單頭單身（未宣告）"
  coptg ||--|{ copth : "單頭單身（未宣告）"
  acrta ||--|{ acrtb : "單頭單身（未宣告）"
  acrtk ||--|{ acrtl : "單頭單身（未宣告）"
  copti }o--|| coptg : "ti005/ti006（未宣告）"
  coptg }o--|| copma : "tg004（未宣告）"
  acrta }o--|| copma : "ta004（未宣告）"
```

### 1.2 規模

| 表 | 語意名 | 筆數 | 日期欄 | 日期範圍 |
| --- | --- | ---: | --- | --- |
| `coptd` | 訂單單身 | 3,491 | （同單頭） | — |
| `copth` | 銷貨單身 | 2,771 | （同單頭） | — |
| `coptc` | 訂單單頭 | 1,730 | `tc003` | 20260601 ～ 20261130 |
| `coptg` | 銷貨單頭 | 1,363 | `tg003` | 20260603 ～ 20261130 |
| `acrta` | 應收結帳單頭 | 1,248 | `ta003` | 20260630 ～ 20261130 |
| `acrtb` | 應收結帳單身 | 1,248 | （同單頭） | — |
| `acrtk` | 收款單頭 | 619 | `tk003` | 20260720 ～ 20261130 |
| `acrtl` | 收款沖帳明細 | 619 | （同單頭） | — |
| `copma` | 客戶基本資料 | 400 | `create_date` | 20240104 ～ 20260924 |
| `copti` | 銷退單 | 75 | `ti003` | 20260616 ～ 20261126 |
| `invmb` | 品號資料 | 60 | — | — |
| `cmsmv` | 業務員 | 12 | — | — |
| `cmsrg` | 地區 | 4 | — | — |
| 合計 | 13 張 | 13,640 |  |  |

### 1.3 資料品質

| # | 陷阱 | 在哪張表／欄 | 比例或筆數（實測） | 不處理會錯成什麼 |
| ---: | --- | --- | --- | --- |
| 1 | 樣品單別 | `coptc.tc001='221'`、`coptg.tg001='231'`、樣品單身單價 0 | 樣品訂單 81／1,730（4.7%）；樣品銷貨 60／1,363（4.4%）；單價 0 的單身 176／3,491（5.0%） | 接單筆數、出貨數量、客戶數多算；平均單價被 0 元單身拉低 |
| 2 | 未確認與作廢單據 | `coptc.tc027`、`coptg.tg023`、`acrtk.tk020` | 訂單 N 70＋V 89＝159／1,730（9.2%）；銷貨 N 58／1,363（4.3%）；收款 N 18／619（2.9%） | 接單、營收、收款都多算；作廢單（V）被當成有效訂單 |
| 3 | 關係企業 | `copma.ma017='3'` | 29／400 位客戶（7.3%），佔已確認一般銷貨未稅額 14.3%（21.1M／147.8M） | 營收、接單、客戶數高估約 14%；反過來，若連應收收款也排除則財務數字少算 |
| 4 | 停止往來客戶 | `copma.ma019='N'` | 31／400（7.8%） | 有效客戶數多算 |
| 5 | 指定結案的未交量 | `coptd.td016='y'` | 79／3,491 列（2.3%），未交金額 3.0M，佔已確認未結案單身未交額的 6.7% | 未出貨金額把已手動結案的量算進去，高估約 7% |
| 6 | 含稅與未稅混用 | `acrta.ta029`（含稅）對 `coptg.tg045`（未稅） | 1,248／1,248 張結帳單都是銷貨未稅 ×1.05 | 營收與應收直接相比差 5%；帳齡、收款率用錯基礎 |
| 7 | 已沖金額只有現值 | `acrta.ta031` | 724／1,248 張（58.0%）目前未沖完；歷史時點要依收款日 ≤ 基準日回推 | 「10 月底應收餘額」「帳齡」直接用 `ta031` 會把 11 月才收的款算成 10 月已收 |
| 8 | 未確認收款不回寫應收 | `acrtl` 連到 `acrtk.tk020<>'Y'` | 18／619 列沖帳明細（2.9%） | 用 `acrtl` 加總收款會比 `ta031` 多，兩邊對不起來 |
| 9 | 日期是 `YYYYMMDD` 字串 | 所有日期欄（`char(8)`） | 全部 | 日期函式報錯，或期間寫成 `<= '20261130'` 以外的錯誤比較 |

> 另有一條規則「業務員業績依客戶目前的負責業務員 `copma.ma005`，不依訂單上的 `coptc.tc006`」，但目前資料兩者 0 筆不同（mock 沒埋差異），不計入陷阱數。

**結論**：主要考語意層「把代碼式欄位翻成業務口徑，並在每個指標自動套上單別、確認碼、客戶類型等 3～4 個排除條件」的能力。

---

## 2. 診所（`his.db`＋`nhi.db`）

**業務**：禾安聯合診所三個院區（信義、板橋、竹北）、8 科、25 位醫師、約 2,000 位病人的門診作業（掛號、診斷、處方、批價收費），以及每月向健保送的申報、審查核減與申復。2 個 Source：門診系統 HIS（`his.db`）與健保申報系統（`nhi.db`），都是 SQLite，**兩庫不能在同一段 SQL 裡 JOIN**。識別字是代碼式的 4 碼大寫縮寫（`OPRG.RGST`、`CLDT.CDSN`）。HIS 日期是 7 碼民國年，申報系統是西元。門診 2026-06-01～11-30；申報費用年月 2026-06～10。產生器 `examples/clinic/mock/build_clinic.py`，手冊 `examples/clinic/docs/clinic_sop.md`。

### 2.1 ER 圖

```mermaid
erDiagram
  %% HIS：BRMA 院區、DPMA 科別、DRMA 醫師、PTMA 病人、OPRG 掛號、OPDX 診斷、OPRX 處方、OPFE 收費、ICMA 診斷碼、DGMA 藥品
  %% NHI：CLHD 申報批次、CLDT 申報案件、CLRV 審查結果、PVMA 點值
  BRMA {
    string BRCD PK "院區 01-03"
    string BRNM "院區名"
    string BRNH "醫事機構代碼（健保用）"
    string BROP "開業日 民國"
  }
  DPMA {
    string DPCD PK "院內科別 11-18"
    string DPNM "科別名"
    string DPNH "健保科別碼"
  }
  DRMA {
    string DRID PK "醫師"
    string DPCD FK "科別"
    string BRCD FK "目前主院區（會被覆寫）"
    string DRON "到職日 民國"
    string DRST "A在職 Q離職"
  }
  PTMA {
    string PTNO PK "病歷號"
    string PTKD "身分 1健保 2福保 3自費"
    string PTFG "T=測試病歷"
    string PTRD "建檔日 民國"
    string PTBR FK "建檔院區"
  }
  OPRG {
    string RGNO PK "掛號號（民國日+院區+序）"
    string PTNO FK "病人"
    string BRCD FK "看診院區"
    string DRID FK "醫師"
    string RGDT "看診日 民國"
    string RGST "狀態 0/1/2/C/R"
  }
  OPDX {
    string RGNO PK, FK "掛號"
    int DXSQ PK "序號"
    string ICCD FK "診斷碼"
    string DXPM "主診斷 1/0"
  }
  OPRX {
    string RGNO PK, FK "掛號"
    int RXSQ PK "序號"
    string DGCD FK "藥品"
    real RXQT "數量"
    string RXTP "1健保 2自費"
  }
  OPFE {
    string FENO PK "收費序號"
    string RGNO FK "掛號"
    string FETP "1掛號費 2部分負擔 3自費"
    int FEAM "金額（退費為負）"
    string FEDT "收費日 民國"
  }
  ICMA {
    string ICCD PK "ICD-10"
    string ICNM "名稱"
  }
  DGMA {
    string DGCD PK "藥品"
    string DGNM "名稱"
    real DGNP "健保點數"
    int DGSP "自費單價"
  }
  CLHD {
    string CLID PK "批次"
    string CLBR "醫事機構代碼"
    string CLFM "費用年月 YYYY-MM"
    string CLTP "1一般 2補報"
    string CLSD "送件日 西元"
    string CLST "1已送 2已審 X撤回"
  }
  CLDT {
    string CLID PK, FK "批次"
    int CDSQ PK "案件序"
    string CDPT "病歷號"
    string CDSN "HIS 掛號號"
    string CDDT "就醫日 西元"
    int CDTO "申請點數"
  }
  CLRV {
    string CLID FK "批次"
    int CDSQ FK "案件序"
    string RVTP "1核減 2全刪 3申復補回"
    int RVPT "點數"
    string RVDT "審查日 西元"
  }
  PVMA {
    string PVYM PK "費用年月"
    real PVVL "點值"
  }
  DRMA }o--|| DPMA : "doctor_dept"
  DRMA }o--|| BRMA : "doctor_home_branch"
  PTMA }o--|| BRMA : "patient_reg_branch（PTBR）"
  OPRG }o--|| PTMA : "reg_patient"
  OPRG }o--|| BRMA : "reg_branch"
  OPRG }o--|| DPMA : "reg_dept（DPCD）"
  OPRG }o--|| DRMA : "reg_doctor"
  OPDX }o--|| OPRG : "dx_reg"
  OPDX }o--|| ICMA : "dx_icd"
  OPRX }o--|| OPRG : "rx_reg"
  OPRX }o--|| DGMA : "rx_drug"
  OPFE }o--|| OPRG : "fee_reg"
  CLDT }o--|| CLHD : "line_batch"
  CLRV }o--|| CLDT : "review_line"
  CLHD }o--|| PVMA : "batch_point_value（CLFM）"
  OPRG ||..o{ CLDT : "visit_claim 1-n 跨系統、無法 JOIN"
  BRMA ||..o{ CLHD : "branch_nhi_batch 1-n BRNH→CLBR 跨系統"
  DPMA ||..o{ CLDT : "dept_nhi_dept 1-n DPNH→CDDP 跨系統"
  CLDT }o..|| DRMA : "claim_doctor 跨系統"
  CLDT }o..|| PTMA : "claim_patient 跨系統"
```

### 2.2 規模

| 系統 | 表 | 語意名 | 筆數 | 日期欄 | 日期範圍 |
| --- | --- | --- | ---: | --- | --- |
| his | `OPFE` | 批價收費檔 | 48,652 | `FEDT` | 1150601 ～ 1151201（2026-06-01～2026-12-01） |
| his | `OPRX` | 門診處方檔 | 42,686 | （同掛號） | — |
| his | `OPDX` | 門診診斷檔 | 37,209 | （同掛號） | — |
| his | `OPRG` | 門診掛號檔 | 26,510 | `RGDT` | 1150601 ～ 1151130 |
| his | `PTMA` | 病人主檔 | 2,018 | `PTRD` | 1030605 ～ 1151124（2014-06-05～2026-11-24） |
| his | `ICMA` | 診斷碼主檔 | 42 | — | — |
| his | `DGMA` | 藥品主檔 | 32 | — | — |
| his | `DRMA` | 醫師主檔 | 25 | `DRON` | 0981001 ～ 1120801 |
| his | `DPMA` | 科別主檔 | 8 | — | — |
| his | `BRMA` | 院區主檔 | 3 | — | — |
| nhi | `CLDT` | 健保申報案件 | 17,432 | `CDDT` | 2026-06-01 ～ 2026-10-31 |
| nhi | `CLRV` | 健保審查結果 | 603 | `RVDT` | 2026-08-10 ～ 2027-01-23 |
| nhi | `CLHD` | 健保申報批次 | 17 | `CLSD` | 2026-07-13 ～ 2026-11-15 |
| nhi | `PVMA` | 健保點值表 | 10 | `PVYM` | 2026-01 ～ 2026-10 |
| 合計 | 14 張 |  | 175,247 |  |  |

### 2.3 資料品質

| # | 陷阱 | 在哪張表／欄 | 比例或筆數（實測） | 不處理會錯成什麼 |
| ---: | --- | --- | --- | --- |
| 1 | 民國年與西元混用 | HIS 全部日期欄（`RGDT`、`FEDT`、`PTBD`、`PTRD`…）7 碼民國年；NHI `CDDT`、`CLSD`、`RVDT` 是西元 ISO | HIS 掛號 26,510／26,510 全是 `115MMDD` | 用 `'2026-11'` 篩 HIS 得 0 筆；跨系統比對日期全部對不上 |
| 2 | 測試病歷 | `PTMA.PTFG='T'`（一般病歷是空字串，不是 NULL） | 18／2,018 位病人（0.9%），掛號 625／26,510（2.4%） | 人次、收費、診斷統計多算；測試病歷每人 25～45 次，會扭曲平均回診次數 |
| 3 | 未完成的掛號 | `OPRG.RGST<>'2'` | 3,928／26,510（14.8%）：取消 C 1,633、爽約 0 1,111、退掛 R 743、報到未看 1 441 | 門診人次高估約 17%；初診、回診率分母錯 |
| 4 | 退掛負數收費、跨日跨月 | `OPFE.FEAM<0`、`OPFE.FEDT` 對 `OPRG.RGDT` | 負數收費 743／48,652（1.5%）；其中 119 筆（16.0%）在看診隔天收，3 筆跨月（含 1 筆 2026-12-01）；另有 834 筆 0 元收費（取消掛號） | 依看診日歸月會把退費放錯月；只取正數會高估實收 |
| 5 | 撤回批次重複 | `CLHD.CLST='X'` | 1／17 批（板橋 2026-08），內含 917／17,432 件（5.3%），同一批資料已重送 | 申報件數、點數重複多算約 5% |
| 6 | 補報批次 | `CLHD.CLTP='2'` | 1 批、40 件（0.2%），費用年月 7 月、9 月才送 | 依送件日歸月會錯月；只取 `CLTP='1'` 會漏 |
| 7 | 浮動點值 | `PVMA.PVVL`，依 `CLHD.CLFM` 對 | 10 個月，0.9263 ～ 0.9550 | 用 1 點＝1 元估金額高估 4.7%～8.0%；用錯月份點值也會偏 |
| 8 | 核減、全刪、申復補回 | `CLRV.RVTP` | 共 603 筆：部分核減 403、全刪 65、申復補回 135；81 筆（13.4%）審查日晚於擷取日 2026-11-30 | 核刪率不扣申復會高估；用「審查日 ≤ 今天」篩會漏掉 81 筆 |
| 9 | 尚未審查的批次 | `CLHD.CLST='1'` | 3／17 批（10 月費用年月） | 核刪率分母含未審批次，核刪率被稀釋 |
| 10 | 院區歸屬有三種來源 | `OPRG.BRCD`（看診）、`DRMA.BRCD`（醫師目前主院區）、`PTMA.PTBR`（建檔院區） | 看診院區 ≠ 醫師主院區 1,125／26,510（4.2%），DR0124 有 310／1,456 次在調院前的舊院區；看診院區 ≠ 病人建檔院區 4,208（15.9%） | 用醫師或病人主檔分院區，院區業績搬家 |
| 11 | 院內碼與健保碼不一致 | `DPMA.DPCD` 對 `DPNH`；`BRMA.BRCD`（2 碼）對 `CLHD.CLBR`（10 碼醫事機構代碼） | 科別 8／8 兩套代碼都不同 | 跨系統以科別、院區對帳全部對不上 |
| 12 | 主診斷不一定是第 1 序 | `OPDX.DXPM='1'` 而 `DXSQ<>1` | 2,015／22,582（8.9%） | 用 `DXSQ=1` 當主診斷，疾病排名錯約 9% |
| 13 | 自費身分與自費藥 | `PTMA.PTKD='3'`、`OPRX.RXTP='2'` | 自費病人 82／2,018（4.1%）不申報；自費處方 2,210／42,686（5.2%） | 應申報人次分母、健保藥費混進自費 |
| 14 | 漏報（跨系統） | `OPRG.RGNO` ↔ `CLDT.CDSN` | 6～10 月應申報 16,674 人次中 159 人次（0.95%）不在有效批次 | 以申報件數當人次會少約 1%；這題必須兩庫分開查再比對（跨系統、無法 JOIN） |
| 15 | 醫師調院與離職只留現況 | `DRMA.BRCD`、`DRMA.DRST` | DR0124 9/1 由信義調竹北、DR0125 9/30 離職，主檔只記現在 | 各院區醫師數、醫師所屬院區的歷史數字錯 |

**結論**：主要考語意層「兩個不能 JOIN 的系統之間的對帳」能力——日期格式、院內碼／健保碼、撤回批次去重都要先對齊，再配合狀態碼與收費日的歸期規則。

---

## 3. 工廠（`mes.db`＋`qms.db`）

**業務**：宏鈞精密三條產線（CNC 車削、壓鑄後加工、粉末冶金）的生產與品質。MES 管工單、途程、報工、停機（來自德國設備商的 MDE）、維修保養、出貨；QMS 管檢驗、不良、特採、客訴退貨。2 個 Source（`mes`、`qms`），都是 SQLite，兩庫以 `lot_no`、`gd_no`、`item_no`、`kh_dm` 對應但不能 JOIN。識別字三語混雜：生管自建表用拼音縮寫（`gd` 工單、`bg` 報工、`jy_dan` 檢驗單），新模組用英文（`product`、`std_ct`），MDE 用德文（`STILLSTAND`、`GRUND_CD`、`BEGINN`）。生產日 2026-06-01～11-30，出貨與退貨延伸到 12-04。產生器 `examples/factory/mock/build_factory.py`，手冊 `examples/factory/docs/plant_kpi_manual.md`。

### 3.1 ER 圖

```mermaid
erDiagram
  %% MES：scx_xian 產線、MASCHINE 機台、product 料件、item_ver 產品版本、kehu 客戶、gd 工單、bg 報工單
  %%      STILLSTAND 停機紀錄、STGRUND 停機原因、wx_gd 維修工單、pm_plan 保養計畫、ch_dan 出貨單
  %% QMS：jy_dan 檢驗單、jy_bl 不良明細、bl_dm 不良代碼、tc_dan 特採單、kh_th 客訴退貨、cy_gz 抽樣規則
  scx_xian {
    string xian_dm PK "產線 L1-L3"
    string xian_mc "線名"
    string cj_mc "車間"
  }
  MASCHINE {
    string MASCH_NR PK "機台"
    string XIAN_DM FK "產線"
    int OP_SEQ "工序"
    string ENGPASS "J=瓶頸"
    string STATUS "A運轉 S停用"
  }
  product {
    string item_no PK "料號"
    string xian_dm FK "產線"
    string base_uom "單位"
    real unit_wt_g "單重 g"
    real takt_s "舊欄，勿用"
  }
  item_ver {
    string item_no PK, FK "料號"
    string ver PK "版本"
    string eff_from "生效日"
    string eff_to "失效日"
    string bom_rev "BOM 版次"
  }
  kehu {
    string kh_dm PK "客戶"
    string kh_mc "客戶名"
  }
  gd {
    string gd_no PK "工單"
    string item_no FK "料號"
    string ver "產品版本"
    string gd_lx "MP量產 TR試產 EN工程樣品"
    string zt "REL/CLSD/CANC"
    string kg_rq "開工日"
  }
  bg {
    int bg_id PK "報工"
    string gd_no FK "工單"
    string masch_nr FK "機台"
    string lot_no "入庫批號"
    string bg_start "開始時間"
    string zf "Y=作廢"
  }
  STILLSTAND {
    int STST_NR PK "停機"
    string MASCH_NR FK "機台"
    string BEGINN "開始"
    string ENDE "結束"
    int DAUER_MIN "分鐘"
    string GRUND_CD FK "原因"
  }
  STGRUND {
    string GRUND_CD PK "原因碼"
    string TEXT_DE "德文"
    string TEXT_ZH "中文"
    string KAT "G計畫 U非計畫"
  }
  wx_gd {
    string wx_no PK "維修工單"
    string masch_nr FK "機台"
    string wx_lx "CM/PM"
    int stst_nr FK "停機"
    string wc_sj "完工時間"
    string zt "WC完工 QX取消"
  }
  pm_plan {
    string plan_id PK "保養計畫"
    string masch_nr FK "機台"
    string due_rq "到期日"
    string wx_no FK "執行工單"
  }
  ch_dan {
    string ch_no PK "出貨單"
    string kh_dm FK "客戶"
    string item_no FK "料號"
    string lot_no FK "批號"
    string ch_rq "出貨日"
    string ch_lx "N一般 S樣品"
  }
  jy_dan {
    string jy_no PK "檢驗單"
    string jy_lx "FQC/IPQC"
    string lot_no "批號"
    string gd_no "工單"
    int jy_lc "檢驗輪次"
    string yjy_no FK "原檢驗單"
  }
  jy_bl {
    string jy_no FK "檢驗單"
    string bl_dm FK "不良代碼"
    int bl_qty "不良數"
  }
  bl_dm {
    string bl_dm PK "不良代碼"
    string bl_mc "名稱"
    string sj_dm FK "上階代碼"
    int cj "階層 1-3"
  }
  tc_dan {
    string tc_no PK "特採單"
    string jy_no FK "檢驗單"
    string lot_no "批號"
    string zt "APPR/PEND/REJ"
  }
  kh_th {
    string th_no PK "退貨單"
    string kh_dm "客戶"
    string lot_no "批號"
    int th_qty "數量"
    string th_dw "PCS/BOX"
    string zt "OK/CANC"
  }
  cy_gz {
    int lot_min "批量下限"
    int lot_max "批量上限"
    int cy_qty "抽樣數"
    int ac "允收數"
  }
  MASCHINE }o--|| scx_xian : "rel_machine_line"
  product }o--|| scx_xian : "rel_prod_line"
  item_ver }o--|| product : "rel_iv_item"
  gd }o--|| product : "rel_wo_item"
  gd }o--|| scx_xian : "rel_wo_line"
  gd }o--|| kehu : "rel_wo_customer"
  bg }o--|| gd : "rel_rep_wo"
  bg }o--|| MASCHINE : "rel_rep_machine"
  STILLSTAND }o--|| MASCHINE : "rel_dt_machine"
  STILLSTAND }o--|| STGRUND : "rel_dt_reason"
  wx_gd }o--|| MASCHINE : "rel_mo_machine"
  wx_gd }o--|| STILLSTAND : "rel_mo_stop"
  pm_plan }o--|| MASCHINE : "rel_pm_machine"
  pm_plan }o--|| wx_gd : "rel_pm_mo"
  ch_dan }o--|| kehu : "rel_ship_customer"
  ch_dan }o--|| product : "rel_ship_item"
  ch_dan }o--|| bg : "rel_ship_lot（lot_no）"
  jy_bl }o--|| jy_dan : "rel_idf_insp"
  jy_bl }o--|| bl_dm : "rel_idf_code"
  bl_dm }o--|| bl_dm : "rel_dc_parent"
  jy_dan }o--|| jy_dan : "rel_insp_orig（複檢）"
  tc_dan }o--|| jy_dan : "rel_con_insp"
  kh_th }o--|| bl_dm : "rel_ret_defect"
  jy_dan }o..o{ gd : "rel_insp_wo_xdb n-n 跨系統、無法 JOIN"
  jy_dan }o..o{ bg : "rel_insp_lot_xdb n-n 跨系統"
  tc_dan }o..o{ bg : "rel_con_lot_xdb n-n 跨系統"
  kh_th }o..o{ bg : "rel_ret_lot_xdb n-n 跨系統"
  kh_th }o..o{ ch_dan : "rel_ret_ship_lot_xdb n-n 跨系統"
  kh_th }o..o{ kehu : "rel_ret_customer_xdb n-n 跨系統"
```

### 3.2 規模

| 系統 | 表 | 語意名 | 筆數 | 日期欄 | 日期範圍 |
| --- | --- | --- | ---: | --- | --- |
| mes | `STILLSTAND` | 停機紀錄（MDE） | 15,329 | `BEGINN` | 2026-06-01 08:12 ～ 2026-12-01 07:49 |
| mes | `bg` | 報工單 | 8,846 | `bg_start` | 2026-06-01 08:00 ～ 2026-12-01 02:52 |
| mes | `ch_dan` | 出貨單 | 1,956 | `ch_rq` | 2026-06-02 ～ 2026-12-04 |
| mes | `pb` | 排班表 | 1,098 | `sc_rq` | 2026-06-01 ～ 2026-11-30 |
| mes | `wx_gd` | 維修工單 | 545 | `bx_sj` | 2026-06-01 08:28 ～ 2026-12-01 06:55 |
| mes | `gd` | 工單 | 194 | `kg_rq` | 2026-06-01 ～ 2026-11-30 |
| mes | `pm_plan` | 保養計畫 | 72 | `due_rq` | 2026-06-06 ～ 2026-11-23 |
| mes | `gylx` | 途程 | 50 | — | — |
| mes | `std_ct` | 標準週期 | 41 | `eff_from` | 2024-11-01 ～ 2026-10-19 |
| mes | `bom` | BOM 用料表 | 19 | `eff_from` | 2024-01-01 ～ 2026-10-01 |
| mes | `MASCHINE` | 機台主檔 | 17 | — | — |
| mes | `xt_dm` | MES 系統代碼表 | 14 | — | — |
| mes | `product` | 料件主檔 | 13 | — | — |
| mes | `STGRUND` | 停機原因對照 | 11 | — | — |
| mes | `item_ver` | 產品版本 | 10 | `eff_from` | 2024-11-01 ～ 2026-10-01 |
| mes | `item_pack` | 包裝規格 | 9 | `eff_from` | 2024-01-01 ～ 2026-10-15 |
| mes | `xt_param` | MES 系統參數 | 6 | `eff_from` | 2023-01-01 ～ 2026-09-01 |
| mes | `kehu` | 客戶 | 5 | — | — |
| mes | `scx_xian` | 產線 | 3 | — | — |
| qms | `jy_bl` | 檢驗不良明細 | 2,730 | （同檢驗單） | — |
| qms | `jy_dan` | 檢驗單 | 2,289 | `jy_sj` | 2026-06-01 10:06 ～ 2026-12-02 10:38 |
| qms | `kh_th` | 客訴退貨 | 122 | `th_rq` | 2026-06-09 ～ 2026-12-04 |
| qms | `tc_dan` | 特採單 | 62 | `sq_rq` | 2026-06-06 ～ 2026-11-28 |
| qms | `bl_dm` | 不良代碼 | 27 | — | — |
| qms | `xt_dm` | QMS 系統代碼表 | 15 | — | — |
| qms | `cy_gz` | 抽樣規則 | 8 | — | — |
| 合計 | 26 張 |  | 33,491 |  |  |

### 3.3 資料品質

| # | 陷阱 | 在哪張表／欄 | 比例或筆數（實測） | 不處理會錯成什麼 |
| ---: | --- | --- | --- | --- |
| 1 | 作廢報工 | `bg.zf='Y'`（被同時段更正單取代，數量灌大 5%～40%） | 123／8,846（1.4%），作廢單上的良品 105,616 件 | 產出、投入、報廢、OEE 重複且偏大 |
| 2 | 試產與工程樣品 | `gd.gd_lx IN ('TR','EN')`；QMS `jy_dan.sy_bj='Y'` | 工單 22／194（11.3%），報工 224／8,846（2.5%）；試產檢驗批 50／2,289（2.2%） | 產出、良率、OEE、批合格率被試產拉低 |
| 3 | 生產日 08:00 換日 | `bg.bg_rq` 是登打日（＝結束日）；`STILLSTAND.BEGINN` | 報工的 `bg_rq` ≠ 生產日 4,171／8,846（47.2%）；00:00～08:00 開始的停機 4,630／15,329（30.2%） | 依 `bg_rq` 或日曆日歸日、歸月，夜班後半段落到隔天；月底那班跑到下個月 |
| 4 | 公斤與件混用 | `bg.dw='KG'`（L3 熱處理工序） | 624／8,846（7.1%） | 跨工序加總報廢、投入時公斤與件直接相加 |
| 5 | 返工站重複計 | `bg.op_seq=99`（返工站 NA-1/2/3） | 1,731／8,846（19.6%） | 返工數算兩次；返工站被當成機台算進 OEE |
| 6 | 重疊停機 | 同一 `STILLSTAND.MASCH_NR` 時段重疊（MDE 自動 S01＋人工 S02～S04） | 504／15,329 筆（3.3%）與別筆重疊 | 直接加總 `DAUER_MIN`，停機時間與可用率損失多算 |
| 7 | 微停機門檻依參數生效日 | `STILLSTAND.GRUND_CD='K01'`；`xt_param.KURZSTOPP_MIN` 2025 年 3 分、2026 起 5 分 | K01 12,914／15,329（84.2%），其中 ≥5 分 3,903（30.2%）；S01 但 <5 分 172／588（29.3%） | 停機損失與故障次數錯；用舊門檻或只看原因碼都會錯 |
| 8 | 換模的類別與本廠定義不同 | `STILLSTAND.GRUND_CD='R01'`（`STGRUND.KAT='G'`） | 728／15,329（4.7%） | 用 `KAT='G'` 當計畫停機，換模被從分母扣掉，可用率高估 |
| 9 | 複檢取代原判定 | `jy_dan.jy_lc=2`、`yjy_no` 指向原單 | 120／1,868 張 FQC（6.4%） | 批數重複；判定、不良數用到作廢的第一次結果 |
| 10 | 巡檢混入品質統計 | `jy_dan.jy_lx='IPQC'` | 421／2,289（18.4%） | 出貨批合格率、不良率的批數膨脹 |
| 11 | 特採未核准 | `tc_dan.zt<>'APPR'` | 22／62（35.5%）：簽核中 15、駁回 7 | 不合格批被當成特採合格，合格率高估 |
| 12 | 退貨取消與責任歸屬 | `kh_th.zt='CANC'`、`kh_th.zr_dw='KH'` | 取消 7／122（5.7%）；客戶端責任 32／122（26.2%） | 退貨件數多算；有責退貨 ppm 把客戶自己的責任算進去 |
| 13 | 退貨單位是箱，箱入數依包裝日 | `kh_th.th_dw='BOX'`；`item_pack.eff_from` | 44／122（36.1%）以箱計；P1101 9/1 起 50→40、P3301 10/15 起 200→250 | 箱數當件數，退貨 ppm 少算數十倍；用今天的箱入數換算會錯 |
| 14 | 樣品出貨 | `ch_dan.ch_lx='S'` | 13／1,956（0.7%） | 退貨率分母多算 |
| 15 | 不良代碼層級混用 | `jy_bl.bl_dm` 對到 `bl_dm.cj<3` | 484／2,730（17.7%）只記到中類或大類 | 依細碼統計漏約 18%；不往上歸類，柏拉圖錯 |
| 16 | 停用機台 | `MASCHINE.STATUS='S'`（含試驗壓機 PRS-301T） | 2／17 | OEE 與設備指標平均多出沒有資料的機台 |
| 17 | 重複報修 | `wx_gd.zt='QX'` | 32／545（5.9%） | 故障次數、MTTR 多算 |
| 18 | 版本與生效日 | `gd.ver` 對 `item_ver`；`std_ct` 依版本＋生效日；`product.takt_s` 是舊欄 | 3／194 張工單在切版後仍開舊版；P1101 B 版 CNC 週期 10/19 起 41→38 秒 | 依日期推版本、用 `takt_s`，理想週期與 BOM 用量錯 |
| 19 | 資料超出期間 | `ch_dan.ch_rq`、`kh_th.th_rq` > 2026-11-30 | 出貨 36／1,956（1.8%）；退貨 3／122（2.5%） | 「6～11 月」不加上限時多算 12 月資料 |

**結論**：主要考語意層「表達換算與時間歸屬」的能力——08:00 生產日、公斤換件、重疊停機合併、依工單版本與參數生效日挑標準值，這些都不能寫成單一欄位篩選。

---

## 4. SaaS（`saas_mock`）

**業務**：Lumen Cloud，一家賣席次制訂閱方案加 API 用量計費的 B2B SaaS。帳號有母子階層，訂閱有版本歷程（升降級、暫停、試用），發票、付款、退款、折讓、信用卡爭議都在，另有 177 萬筆用量事件。1 個 Source（`billing`），PostgreSQL 唯讀庫 `saas_mock`；識別字是完整英文單字。時間欄都是 `timestamptz`、以 UTC 存，業務日曆是台北；金額是各幣別最小單位（USD／EUR／TWD ÷100、JPY ÷1）。計費 2025-01-01 上線，用量從 2025-12-01 起，擷取到 2026-11-30。產生器 `examples/saas/mock/build_saas.py`，手冊 `examples/saas/docs/finance_handbook.md`。

### 4.1 ER 圖

```mermaid
erDiagram
  %% accounts 帳號、plans 方案、plan_prices 方案價格、subscriptions 訂閱、subscription_versions 訂閱版本
  %% invoices 發票、invoice_lines 發票明細、payments 付款嘗試、refunds 退款、credit_notes 折讓單、usage_events 用量事件、currencies 幣別
  %% 未畫：fx_rates（以幣別代碼＋日期對，未宣告關聯）、coupons、disputes
  accounts {
    int account_id PK "帳號"
    int parent_account_id FK "母帳號"
    string account_type "customer/partner/internal/sandbox"
    bool is_test "測試（子帳號不一定有標）"
    string status "狀態"
    timestamptz created_at "建立 UTC"
  }
  plans {
    int plan_id PK "方案"
    string plan_code "代碼"
    string product_line "core/addon/metered/service"
    string billing_interval "month/year"
    int interval_count "幾個 interval 一期"
  }
  plan_prices {
    int price_id PK "價格"
    int plan_id FK "方案"
    string currency "幣別"
    bigint unit_amount "最小貨幣單位"
    date valid_from "生效日"
  }
  subscriptions {
    int subscription_id PK "訂閱"
    int account_id FK "帳號"
    int plan_id FK "目前方案"
    string currency FK "幣別"
    string status "狀態"
    numeric mrr "不可信，勿用"
  }
  subscription_versions {
    int version_id PK "版本"
    int subscription_id FK "訂閱"
    int plan_id FK "方案"
    int price_id FK "價格"
    timestamptz valid_from "生效 UTC"
    string state "active/past_due/trialing/paused"
  }
  invoices {
    int invoice_id PK "發票"
    int account_id FK "付款帳號"
    string currency FK "幣別"
    string status "paid/open/void/draft/uncollectible"
    timestamptz created_at "開立 UTC"
    bigint total "含稅，最小單位"
  }
  invoice_lines {
    int line_id PK "明細"
    int invoice_id FK "發票"
    int plan_id FK "方案"
    string line_type "subscription/usage/tax/proration/discount/one_time"
    bigint amount "最小單位"
    date period_start "期間起"
  }
  payments {
    int payment_id PK "付款"
    int invoice_id FK "發票"
    int account_id FK "帳號"
    bigint amount "最小單位"
    string status "succeeded/failed/refunded/disputed"
    timestamptz attempted_at "UTC"
  }
  refunds {
    int refund_id PK "退款"
    int payment_id FK "原付款"
    int credit_note_id FK "折讓單"
    bigint amount "最小單位"
    string status "succeeded/failed"
  }
  credit_notes {
    int credit_note_id PK "折讓單"
    int invoice_id FK "原發票"
    int account_id FK "帳號"
    bigint amount "含稅"
    bigint tax_amount "稅"
    string status "issued/void"
  }
  usage_events {
    bigint event_id PK "事件"
    string idempotency_key "去重鍵"
    int account_id FK "帳號"
    int subscription_id FK "訂閱"
    bigint quantity "數量"
    timestamptz occurred_at "發生 UTC"
  }
  currencies {
    string currency_code PK "幣別"
    int exponent "小數位 JPY=0"
  }
  accounts }o--|| accounts : "account_parent_link"
  subscriptions }o--|| accounts : "subscription_account_link"
  subscriptions }o--|| plans : "subscription_plan_link"
  subscriptions }o--|| currencies : "subscription_currency_link"
  subscription_versions }o--|| subscriptions : "subscription_version_subscription_link"
  subscription_versions }o--|| plans : "subscription_version_plan_link"
  subscription_versions }o--|| plan_prices : "subscription_version_price_link"
  plan_prices }o--|| plans : "plan_price_plan_link"
  invoices }o--|| accounts : "invoice_account_link"
  invoices }o--|| subscriptions : "invoice_subscription_link"
  invoices }o--|| currencies : "invoice_currency_link"
  invoice_lines }o--|| invoices : "invoice_line_invoice_link"
  invoice_lines }o--|| plans : "invoice_line_plan_link"
  payments }o--|| invoices : "payment_invoice_link"
  payments }o--|| accounts : "payment_account_link"
  refunds }o--|| payments : "refund_payment_link"
  refunds }o--|| credit_notes : "refund_credit_note_link"
  credit_notes }o--|| invoices : "credit_note_invoice_link"
  credit_notes }o--|| accounts : "credit_note_account_link"
  usage_events }o--|| accounts : "usage_account_link"
  usage_events }o--|| subscriptions : "usage_subscription_link"
```

### 4.2 規模

時間欄的日期範圍以台北日期表示。

| 表 | 語意名 | 筆數 | 日期欄 | 日期範圍 |
| --- | --- | ---: | --- | --- |
| `usage_events` | 用量事件 | 1,775,213 | `occurred_at` | 2025-12-01 ～ 2026-11-30 |
| `invoice_lines` | 發票明細 | 31,053 | `period_start` | 2025-01-01 ～ 2026-12-03 |
| `payments` | 付款嘗試 | 31,046 | `attempted_at` | 2025-01-01 ～ 2026-11-30 |
| `invoices` | 發票 | 28,362 | `created_at` | 2024-12-31 ～ 2026-11-30 |
| `subscription_versions` | 訂閱版本 | 4,569 | `valid_from` | 2025-01-01 ～ 2026-11-30 |
| `subscriptions` | 訂閱 | 2,999 | `created_at` | 2025-01-01 ～ 2026-11-28 |
| `accounts` | 帳號 | 2,702 | `created_at` | 2021-01-02 ～ 2026-11-26 |
| `fx_rates` | 匯率 | 2,068 | `rate_date` | 2024-12-02 ～ 2026-11-30 |
| `credit_notes` | 折讓單 | 848 | `issued_at` | 2025-01-09 ～ 2026-11-30 |
| `refunds` | 退款 | 432 | `created_at` | 2025-01-12 ～ 2026-11-29 |
| `disputes` | 信用卡爭議 | 179 | `opened_at` | 2025-02-06 ～ 2026-11-27 |
| `plan_prices` | 方案價格 | 92 | `valid_from` | 2024-01-01 ～ 2026-04-01 |
| `plans` | 方案 | 15 | — | — |
| `coupons` | 優惠券 | 5 | — | — |
| `currencies` | 幣別 | 4 | — | — |
| 合計 | 15 張 | 1,879,587 |  |  |

### 4.3 資料品質

| # | 陷阱 | 在哪張表／欄 | 比例或筆數（實測） | 不處理會錯成什麼 |
| ---: | --- | --- | --- | --- |
| 1 | 測試帳號要連子孫一起排除 | `accounts.is_test`，沿 `parent_account_id` 遞迴 | 標記 47／2,702（1.7%），其下另有 6 個子帳號沒標 | 只篩 `is_test=false` 會留下 6 個測試子帳號及其 MRR、用量 |
| 2 | 內部與沙盒帳號 | `accounts.account_type IN ('internal','sandbox')`（`is_test` 都是 false） | 48／2,702（1.8%）；其用量 34,121 筆（1.9%）、數量佔 3.7%（含 Load Testing 壓測） | 客戶數、用量、MRR 高估；壓測當天用量暴增 |
| 3 | 作廢、草稿、呆帳發票 | `invoices.status` | void＋draft 450／28,362（1.6%）；uncollectible 98（0.3%） | 開票、營收、應收多算 |
| 4 | 最小貨幣單位 | 所有金額欄；`currencies.exponent` | JPY 發票 3,903／28,362（13.8%）exponent=0，其餘 ÷100 | 一律 ÷100 會把日圓金額縮小 100 倍；不除則其他幣別放大 100 倍 |
| 5 | 多幣別與兩種匯率 | `invoices.currency`；`fx_rates.rate_type` spot 2,060／budget 8 | 非美元發票 15,739／28,362（55.5%） | 直接加總不同幣別；MRR 用了即期匯率（應用年度預算匯率）或營收用了預算匯率 |
| 6 | UTC 儲存、台北歸日 | 所有 `timestamptz` 欄 | 發票 UTC 日 ≠ 台北日 8,125／28,362（28.6%）；跨月 525（1.9%） | 依 UTC 歸月，月初月底的發票落錯月 |
| 7 | 用量重送與 replay | `usage_events.idempotency_key`、`source='replay'` | 多出的重複列 21,319／1,775,213（1.2%），共 21,298 組 key；replay 1,855 列 | 用量與用量計費高估約 1.2%，replay 當天異常 |
| 8 | 遲到的用量 | `usage_events.received_at` 晚於 `occurred_at` | 台北日期晚一天以上 44,379（2.5%），多為 `batch_import` | 依 `received_at` 歸日，用量往後移 |
| 9 | `subscriptions.mrr` 不可信 | `subscriptions.mrr` | 非月繳訂閱 1,345／2,999（44.8%）沒換算；有特價或折扣的版本 607／4,569（13.3%）被忽略 | 直接加總 `mrr` 欄，季繳、年繳 MRR 放大數倍，企業合約價錯 |
| 10 | 試用與暫停不計 MRR | `subscription_versions.state IN ('trialing','paused')` | 622／4,569（13.6%） | MRR、付費客戶數多算 |
| 11 | 稅不是營收 | `invoice_lines.line_type='tax'`、`invoices.tax_amount`、`credit_notes.tax_amount` | 稅明細 1,380／31,053（4.4%）；有稅的發票 17,289／28,362（61.0%），但只有部分發票把稅列成明細 | 營收含稅；只扣稅明細會漏扣沒列明細的稅 |
| 12 | 付款狀態 | `payments.status` | refunded＋disputed 457 筆曾成功入帳（佔成功入帳 27,589 的 1.7%）；failed 3,457／31,046（11.1%） | 只取 `succeeded` 會漏算收款；失敗率分母錯 |
| 13 | 失敗退款與作廢折讓 | `refunds.status='failed'`、`credit_notes.status='void'` | 退款失敗 16／432（3.7%）；折讓作廢 159／848（18.8%） | 退款、折讓多算 |
| 14 | 母子帳號要彙總到最上層 | `accounts.parent_account_id`（層數不限） | 407／2,702（15.1%）有母帳號 | 客戶數多算；地區、客群用子帳號的值會分錯 |

**結論**：主要考語意層「看起來有欄位可以直接算、其實欄位不能信」時的口徑能力——時區、最小貨幣單位、匯率類型、去重、帳號階層遞迴，而且要在 177 萬筆的規模下仍然算得動。

---

## 5. 產險（`policy.db`＋`insure_claims`）

**業務**：安和產物保險的車險（強制險＋任意險）與住宅火險（含地震附加）。核心保單系統管保單、保單險種、批改（加保、減保、退保、更正）、保費收付、再保合約；理賠系統管理賠案件、未決準備歷程、給付、追償殘值。2 個 Source：保單系統是 SQLite `policy.db`，**表名與欄名全是中文**，日期是 `'YYYY-MM-DD'` 文字；理賠系統是 PostgreSQL `insure_claims`，英文縮寫（`clm_hdr.pol_no`），日期是 `date`。兩邊以保單號碼與險種代碼對應，不能 JOIN。核心系統 2025-01-01 上線，擷取到 2026-11-30。產生器 `examples/insurance/mock/build_insurance.py`，手冊 `examples/insurance/docs/underwriting_claims_handbook.md`，設計紀錄 `.flywheel/state/tasks/T-040-第五領域產險端到端.md`。

### 5.1 ER 圖

Mermaid 的屬性名不能用中文，所以保單系統的欄位在圖上用英文代稱，引號內是實際的中文欄名；表名照實際中文表名。

```mermaid
erDiagram
  %% 保單系統（SQLite）：險種、業務員、被保險人、保單、保單險種、批改、保費收款、再保合約
  %% 理賠系統（PostgreSQL）：clm_hdr 理賠案件、clm_rsv_hist 準備歷程、clm_pay 給付、clm_rcv 追償殘值、ref_cov 險種參照、ref_cause 出險原因、ref_cat 巨災、clm_adj 理賠人員
  "險種" {
    string cov_cd PK "險種代碼"
    string cov_nm "險種名稱"
    string lob "商品別"
    string compulsory "強制險註記"
  }
  "業務員" {
    string agent_id PK "業務員代號（TEST 開頭為測試）"
    string name "姓名"
    string channel "通路"
    string unit "所屬單位"
  }
  "被保險人" {
    string insured_id PK "被保險人編號"
    string kind "身分別"
    string city "縣市"
  }
  "保單" {
    string pol_no PK "保單號碼"
    string agent_id FK "業務員代號"
    string src "建檔來源（UAT測試）"
    string eff_dt "生效日"
    string exp_dt "到期日"
    int co_share "本公司承保比例"
  }
  "保單險種" {
    string pol_no PK, FK "保單號碼"
    string cov_cd PK, FK "險種代碼"
    int sum_insured "保險金額"
    int prem "簽單保費（100% 全額）"
  }
  "批改" {
    string end_no PK "批改單號"
    string pol_no FK "保單號碼"
    string cov_cd PK, FK "險種代碼"
    string end_type "批改類別"
    string end_eff_dt "批改生效日"
    int end_prem "批改保費（可負）"
  }
  "保費收款" {
    string rcpt_no PK "收款單號"
    string pol_no FK "保單號碼"
    string end_no FK "批改單號"
    string pay_dt "收付日"
    int amt "收付金額（可負）"
  }
  "再保合約" {
    int treaty_year PK "合約年度"
    string cov_cd PK, FK "險種代碼"
    int retain_pct "自留比例"
  }
  clm_hdr {
    string clm_no PK "理賠案號"
    string pol_no "保單號碼（跨系統）"
    string cov_cd FK "險種"
    date loss_dt "事故日"
    string clm_sts "OP/CL/WD"
    string dup_of_clm "重複報案指向"
  }
  clm_rsv_hist {
    int rsv_id PK "非時間序"
    string clm_no FK "案號"
    date rsv_dt "異動日"
    int rsv_seq "同日序"
    numeric rsv_amt "調整後餘額"
  }
  clm_pay {
    int pay_id PK "給付"
    string clm_no FK "案號"
    date pay_dt "給付日"
    string pay_typ "LOS賠款 EXP費用"
    numeric pay_amt "金額"
  }
  clm_rcv {
    int rcv_id PK "追償殘值"
    string clm_no FK "案號"
    string rcv_typ "SUB/SAL"
    string rcv_sts "RCV/PND/CXL"
    numeric rcv_amt "金額"
  }
  ref_cov {
    string cov_cd PK "險種"
    string cov_desc "說明"
    string lob_cd "商品別"
  }
  ref_cause {
    string cause_cd PK "出險原因"
    string cause_desc "說明"
  }
  ref_cat {
    string cat_cd PK "巨災事件"
    string cat_nm "名稱"
    date evt_dt "發生日"
  }
  clm_adj {
    string adj_id PK "理賠人員"
    string adj_nm "姓名"
    string team_nm "組別"
  }
  "保單" }o--|| "業務員" : "policy_agent_link"
  "保單" }o--|| "被保險人" : "policy_insured_link"
  "保單險種" }o--|| "保單" : "pcov_policy_link"
  "保單險種" }o--|| "險種" : "pcov_coverage_link"
  "批改" }o--|| "保單" : "end_policy_link"
  "批改" }o--|| "險種" : "end_coverage_link"
  "保費收款" }o--|| "保單" : "cash_policy_link"
  "保費收款" }o--|| "批改" : "cash_endorsement_link"
  "再保合約" }o--|| "險種" : "ri_coverage_link"
  clm_hdr }o--|| ref_cov : "claim_coverage_ref_link"
  clm_hdr }o--|| ref_cause : "claim_cause_link"
  clm_hdr }o--|| ref_cat : "claim_cat_link"
  clm_hdr }o--|| clm_adj : "claim_adjuster_link"
  clm_rsv_hist }o--|| clm_hdr : "reserve_claim_link"
  clm_pay }o--|| clm_hdr : "payment_claim_link"
  clm_rcv }o--|| clm_hdr : "recovery_claim_link"
  clm_hdr }o..|| "保單" : "claim_policy_link pol_no 跨系統、無法 JOIN"
  clm_hdr }o..|| "險種" : "claim_coverage_link cov_cd 跨系統、無法 JOIN"
```

### 5.2 規模

| 系統 | 表 | 語意名 | 筆數 | 日期欄 | 日期範圍 |
| --- | --- | --- | ---: | --- | --- |
| policy | `保單險種` | 保單險種明細 | 76,398 | （同保單） | — |
| policy | `保費收款` | 保費收付紀錄 | 34,251 | `收付日` | 2025-01-01 ～ 2026-11-30 |
| policy | `保單` | 保單主檔 | 32,518 | `簽單日`（`生效日`） | 2025-01-01 ～ 2026-11-30（生效日到 2026-12-30） |
| policy | `被保險人` | 被保險人主檔 | 14,000 | `出生日期` | 1950-01-02 ～ 2003-12-27 |
| policy | `批改` | 批改明細 | 5,906 | `批改簽單日` | 2025-01-20 ～ 2026-11-30 |
| policy | `業務員` | 業務員主檔 | 62 | `到職日` | 2016-11-09 ～ 2024-11-01 |
| policy | `再保合約` | 再保合約自留比例 | 14 | `合約年度` | 2025 ～ 2026 |
| policy | `險種` | 險種主檔 | 7 | — | — |
| insure_claims | `clm_rsv_hist` | 未決賠款準備歷程 | 11,531 | `rsv_dt` | 2025-01-08 ～ 2026-11-30 |
| insure_claims | `clm_pay` | 理賠付款 | 5,368 | `pay_dt` | 2025-02-24 ～ 2026-11-30 |
| insure_claims | `clm_hdr` | 理賠案件主檔 | 4,186 | `rpt_dt`（`loss_dt`） | 2025-01-08 ～ 2026-11-30（事故日 2025-01-07 起） |
| insure_claims | `clm_rcv` | 追償與殘值 | 446 | `rcv_dt` | 2025-05-16 ～ 2026-11-30 |
| insure_claims | `clm_adj` | 理賠人員 | 13 | — | — |
| insure_claims | `ref_cause` | 出險原因參照 | 10 | — | — |
| insure_claims | `ref_cov` | 理賠險種參照 | 7 | — | — |
| insure_claims | `ref_cat` | 巨災事件 | 2 | `evt_dt` | 2025-09-03 ～ 2026-04-03 |
| 合計 | 16 張 |  | 184,719 |  |  |

### 5.3 資料品質

| # | 陷阱 | 在哪張表／欄 | 比例或筆數（實測） | 不處理會錯成什麼 |
| ---: | --- | --- | --- | --- |
| 1 | 測試保單（兩種標記） | `保單.業務員代號 LIKE 'TEST%'`、`保單.建檔來源='UAT測試'` | 557／32,518（1.7%）：TEST 業務員 377、UAT 180，兩者 0 重疊 | 只用一個條件會漏掉另一半；保費、件數、有效保單多算 |
| 2 | 測試理賠案 | `clm_hdr.tst_flg='Y'` | 78／4,186（1.9%），跨系統比對正好是測試保單上的 78 件 | 賠款、件數、損失率多算 |
| 3 | 撤案 | `clm_hdr.clm_sts='WD'` | 223／4,186（5.3%） | 出險件數多算（但報案件數與撤案率要算進去） |
| 4 | 重複報案 | `clm_hdr.dup_of_clm IS NOT NULL` | 157／4,186（3.8%）：153 件以 DUP 結案、4 件仍在處理中 | 只排除 `cls_rsn='DUP'` 會漏 4 件；件數、準備、週期多算 |
| 5 | 批改與退保的負保費 | `批改.批改保費<0`、`保費收款.收付金額<0`、`保單.退保日` | 負批改 4,687／5,906（79.4%，含退保 4,232 列、減保）；負收付 2,138／34,251（6.2%）；退保保單 1,761（5.4%），其中 404 張自始註銷 | 只看 `保單險種.簽單保費` 會高估簽單保費；退保件的已賺保費算錯 |
| 6 | 簽單保費 vs 已賺保費 | `保單.生效日`／`到期日`（按日攤） | 擷取日時仍有效的保單 20,688／32,518（63.6%）；簽了但 12 月才生效 596（1.8%） | 把簽單保費當已賺保費，損失率分母高估；未賺保費算成 0 |
| 7 | 共保只算本公司份額 | `保單.共保註記='Y'`、`本公司承保比例` | 1,379／32,518（4.2%），比例 30%～70% | 保費高估；反過來若對理賠金額也乘比例會重複打折（理賠系統已是本公司部分） |
| 8 | 再保自留依生效年度，手冊過時 | `再保合約.合約年度`＋`險種代碼` | 7 個險種中 3 個 2026 年改比例（CA11 70→60、CA21 70→65、FR01 50→40），手冊第 4 節還是 2025 版；EQ01 自留 0%（保單險種 7,353 列） | 照手冊或依簽單日、事故日挑年度，自留保費與自留賠款錯 |
| 9 | 未決準備是餘額歷程 | `clm_rsv_hist.rsv_amt`、`rsv_dt`＋`rsv_seq` | 3,724／4,186 案（89.0%）有多筆；`rsv_id` 順序與時間順序不一致 7,403／11,531（64.2%）；同案同日多筆 32 組 | 加總歷程會重複；用最大 `rsv_id` 取最後一筆會取錯 |
| 10 | 理賠費用混在給付表 | `clm_pay.pay_typ='EXP'` | 735／5,368 筆（13.7%），金額佔 1.6% | 已付賠款、已發生賠款、損失率多算 |
| 11 | 追償殘值只算已收回 | `clm_rcv.rcv_sts<>'RCV'` | 173／446（38.8%）：進行中 126、取消 47 | 沖減過頭，淨賠款低估 |
| 12 | 事故年 vs 報案年 | `clm_hdr.loss_dt` 對 `rpt_dt` | 跨年 75／4,186（1.8%）；跨月 791（18.9%） | 事故年度損失率與曆年報案數混用，年底案件落錯年 |
| 13 | 強制險 vs 任意險 | `險種代碼='CA01'`、`clm_hdr.cov_cd='CA01'` | 理賠 758／4,186（18.1%）；保單險種 22,952／76,398（30.0%） | 任意車險 KPI 混進強制險，保費成長與損失率失真 |
| 14 | 保單狀態只是現況 | `保單.保單狀態` | 「有效」20,688／32,518（63.6%）是擷取當下的值 | 用狀態欄算「10 月底有效保單」會錯；要用生效日、到期日、退保日判斷 |

**結論**：主要考語意層的「識別字通用性與時間切片」——中文表欄名、SQLite＋PostgreSQL 跨系統、已賺按日攤、準備快照、事故年；陷阱多半寫在欄位上（無語意的基準作答 b1 已 19／20），所以這份 mock 主要證明方法不綁應用類型，而不是證明語意層能多答對幾題。

---

## 附：怎麼重算這些數字

- 連線：PG `postgresql://dev:dev@localhost/<db>`（連不上先 `service postgresql start`）；SQLite 用 `file:<path>?mode=ro` 開。
- 每項陷阱的 SQL 與原始筆數都在 `catalog.json` 的 `domains.<領域>.traps.<key>.sql`；跨系統的四項（診所漏報、工廠退貨批號、產險測試保單理賠、產險保單號碼對應）是兩邊各查一次再在程式裡比對。
- 產生器都是固定種子，重建後數字應完全相同；若不同，先查產生器有沒有被改過。

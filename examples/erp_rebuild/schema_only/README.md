# erp_mock — schema only

一家台灣中小型貿易公司的鼎新 ERP 抄寫庫（虛構 mock）。這個資料夾只有資料庫結構，不說明指標怎麼計算、代碼值代表什麼。

| 來源 | 引擎 | 位置 | DDL |
| --- | --- | --- | --- |
| ERP 抄寫庫 | PostgreSQL | `postgresql://dev:dev@localhost/erp_mock`（只讀） | `erp_mock_schema.sql` |

- 資料期間 2026-06-01 ~ 2026-11-30，擷取於 2026-12-01。日期欄位是 `'YYYYMMDD'` 字串。
- 表名與欄位名是鼎新代號式命名、全小寫（例 `coptc.tc003`）。

| 表 | 一列代表 | 約略筆數 |
| --- | --- | --- |
| `cmsrg` | 地區 | 4 |
| `cmsmv` | 業務員 | 12 |
| `copma` | 客戶 | 400 |
| `invmb` | 品號 | 60 |
| `coptc`、`coptd` | 訂單；訂單 × 序號 | 1.7 k；3.5 k |
| `coptg`、`copth` | 銷貨單；銷貨 × 序號 | 1.4 k；2.8 k |
| `copti` | 銷退單 | 75 |
| `acrta`、`acrtb` | 結帳單；結帳 × 來源單 | 1.2 k；1.2 k |
| `acrtk`、`acrtl` | 收款單；收款 × 沖銷 | 0.6 k；0.6 k |

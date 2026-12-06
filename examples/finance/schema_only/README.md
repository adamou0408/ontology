# 鈞泰精機 — schema only

一家台灣中型製造兼貿易公司（精密軸承、傳動齒輪自製；伺服馬達、控制模組代理轉售）的兩個資料來源。這個資料夾只有資料庫結構，不說明指標怎麼計算。

| 來源 | 引擎 | 位置 | DDL |
| --- | --- | --- | --- |
| A 總帳與財報系統 | PostgreSQL | `postgresql://dev:dev@localhost/fin_gl` | `gl_schema.sql` |
| B 銷售與 CRM 系統 | SQLite | `examples/finance/mock/data/sales.db` | `sales_schema.sql` |

- 產生：`python examples/finance/mock/build_finance.py [ADMIN_DSN] [--out DIR] [--schema-out DIR] [--no-pg]`（固定 seed；會 DROP 並重建 `fin_gl`）。
- 資料期間 2024-01-01 ~ 2026-11-30（35 個月），擷取於 2026-12-01。B 的日期欄是 `'YYYY-MM-DD'` 文字，CRM 表的時間是 `'YYYY-MM-DD HH:MM:SS'`。
- 兩個來源以客戶編號（`客戶.客戶編號` ↔ `je_line.cp_id`）對應；美元匯率在 A 的 `fx_rate`。

## Source A 表格

| 表 | 一列代表 | 約略筆數 |
| --- | --- | --- |
| `fs_item` | 財報項目 | 55 |
| `gl_acct` | 會計科目 | 94 |
| `cf_item` | 現金流量項目 | 25 |
| `gl_open_bal` | 2023-12-31 期初餘額 | 46 |
| `je_hdr` | 傳票 | 4.3 k |
| `je_line` | 傳票分錄 | 30 k |
| `tb_month` | 月 × 科目 試算表 | 2.8 k |
| `fx_rate` | 月 × 幣別 匯率 | 36 |
| `bud_line` | 月 × 科目 預算 | 456 |
| `shr_evt` | 股本／庫藏股異動 | 8 |
| `div_decl` | 年度股利分派 | 2 |
| `stk_px` | 交易日收盤價 | 724 |

## Source B 表格

| 表 | 一列代表 | 約略筆數 |
| --- | --- | --- |
| `業務員` | 業務員 | 18 |
| `客戶` | 客戶 | 766 |
| `產品`、`產品年度價格` | 料號；料號 × 年度 | 36；108 |
| `業務配額`、`配額調整` | 業務員 × 月；調整單 | 576；39 |
| `銷售計畫` | 年 × 月 × 料號 | 845 |
| `crm_campaign` | 行銷活動 | 75 |
| `crm_lead` | 銷售名單 | 12 k |
| `crm_opportunity` | 商機 | 2.4 k |
| `crm_opp_stage_log` | 商機階段異動 | 7.5 k |
| `crm_quote` | 報價 | 2.1 k |
| `訂單`、`訂單明細` | 訂單；訂單 × 料號 | 7.3 k；15 k |
| `出貨單` | 出貨 | 7.0 k |
| `發票`、`發票明細` | 發票；發票 × 料號 | 7.0 k；14.5 k |
| `折讓單` | 退回／折讓 | 0.5 k |

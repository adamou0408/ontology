# 範例世界：鈞泰精機（中型製造兼貿易公司的財務與銷售）

第六個測試世界，用來確認語意層能處理經營分析：財務報表比率（以聯徵中心〈財務比率五十八項〉為準）、銷售 KPI，以及教科書上的管理會計應用題。
總帳在 PostgreSQL（英文縮寫命名），銷售與 CRM 在 SQLite（訂單到收款用中文表名，CRM 模組用英文表名）。

| 路徑 | 內容 |
| --- | --- |
| `mock/build_finance.py` | 決定性產生器（固定 seed），建 PostgreSQL `fin_gl` 與 `mock/data/sales.db` |
| `mock/data/*.db` | 產生出來的資料庫（不進版控） |
| `schema_only/` | 兩個資料庫的 DDL，沒有資料 |
| `docs/accounting_kpi_handbook.md` | 會計政策與 KPI 定義書（公司文件，可能不完整或過時） |
| `docs/reference-jcic-58-ratios.md` | 聯徵中心 58 項財務比率公式（逐字轉錄） |

## 產生資料

```bash
.venv/bin/python examples/finance/mock/build_finance.py                 # 預設 admin DSN postgresql://dev:dev@localhost/postgres
.venv/bin/python examples/finance/mock/build_finance.py --no-pg         # 只建 sales.db
```

只會 DROP／CREATE `fin_gl` 這一個資料庫；其他 mock 庫不受影響。固定 seed，重跑結果相同。

## 兩個資料庫

- **fin_gl**：財報項目 `fs_item`、會計科目 `gl_acct`、現金流量項目 `cf_item`、期初餘額 `gl_open_bal`、傳票 `je_hdr`／`je_line`、
  月試算表 `tb_month`、匯率 `fx_rate`、預算 `bud_line`、股本異動 `shr_evt`、股利 `div_decl`、股價 `stk_px`。
- **sales.db**：`業務員`、`客戶`、`產品`、`產品年度價格`、`業務配額`、`配額調整`、`銷售計畫`、`訂單`、`訂單明細`、`出貨單`、
  `發票`、`發票明細`、`折讓單`；CRM：`crm_campaign`、`crm_lead`、`crm_opportunity`、`crm_opp_stage_log`、`crm_quote`。

兩庫以客戶編號關聯（`je_line.cp_id`）。資料期間 2024-01 ~ 2026-11（35 個月）；2024、2025 已年度結帳，2026 未結帳。

# 安和產物保險 — schema only

一家台灣產物保險公司（車險＋住宅火險）的兩個資料來源。這個資料夾只有資料庫結構，不說明指標怎麼計算。

| 來源 | 引擎 | 位置 | DDL |
| --- | --- | --- | --- |
| A 核心保單系統 | SQLite | `examples/insurance/mock/data/policy.db` | `policy_schema.sql` |
| B 理賠系統 | PostgreSQL | `postgresql://dev:dev@localhost/insure_claims` | `claims_schema.sql` |

- 產生：`python examples/insurance/mock/build_insurance.py [ADMIN_DSN] [--schema-out DIR]`（固定 seed；會 DROP 並重建 `insure_claims`）。
- 核心系統 2025-01-01 上線；資料擷取到 2026-11-30。A 的日期欄是 `'YYYY-MM-DD'` 文字。
- 兩個來源以保單號碼（`保單.保單號碼` ↔ `clm_hdr.pol_no`）與險種代碼（`險種代碼` ↔ `cov_cd`）對應。

## Source A 表格

| 表 | 一列代表 | 約略筆數 |
| --- | --- | --- |
| `險種` | 險種 | 7 |
| `業務員` | 業務員 | 62 |
| `被保險人` | 被保險人 | 14 k |
| `保單` | 保單 | 32.5 k |
| `保單險種` | 保單 × 險種（簽單時） | 76 k |
| `批改` | 批改單 × 險種 | 5.9 k |
| `保費收款` | 收付紀錄 | 34 k |
| `再保合約` | 合約年度 × 險種 | 14 |

## Source B 表格

| 表 | 一列代表 | 約略筆數 |
| --- | --- | --- |
| `ref_cov` | coverage code | 7 |
| `ref_cause` | loss cause code | 10 |
| `ref_cat` | catastrophe event | 2 |
| `clm_adj` | claim adjuster | 13 |
| `clm_hdr` | claim | 4.2 k |
| `clm_rsv_hist` | reserve change | 11.5 k |
| `clm_pay` | payment | 5.4 k |
| `clm_rcv` | recovery (subrogation / salvage) | 0.4 k |

# 範例世界：宏鈞精密（離散製造工廠 MES＋品質＋保養）

第四個測試世界，用來確認語意層伺服器不綁定特定應用類型。資料是 SQLite，命名風格混雜：
生管自建表用拼音縮寫（`gd`、`bg`、`pb`、`gylx`、`jy_dan`…），新系統模組用英文（`product`、`std_ct`、`bom`…），
停機紀錄來自德國設備商的 MDE 系統（`STILLSTAND`、`STGRUND`、`MASCHINE`）。

| 路徑 | 內容 |
| --- | --- |
| `mock/build_factory.py` | 決定性產生器（固定 seed），輸出 `mock/data/mes.db`、`mock/data/qms.db` |
| `mock/data/*.db` | 產生出來的資料庫（不進版控） |
| `schema_only/schema.sql` | 兩個資料庫的 DDL，沒有資料 |
| `docs/plant_kpi_manual.md` | 廠內 KPI 計算手冊（廠方文件，可能不完整或過時） |

## 產生資料

```bash
python3 examples/factory/mock/build_factory.py          # 預設輸出到 examples/factory/mock/data/
```

## 兩個資料庫

- **mes.db**：產線 `scx_xian`、機台 `MASCHINE`、料號 `product`／版本 `item_ver`／途程 `gylx`／理想週期 `std_ct`／
  BOM `bom`／包裝規格 `item_pack`、客戶 `kehu`、工單 `gd`、排班 `pb`、報工 `bg`、停機 `STILLSTAND`＋原因 `STGRUND`、
  維修工單 `wx_gd`、保養計畫 `pm_plan`、出貨 `ch_dan`、代碼 `xt_dm`、系統參數 `xt_param`。
- **qms.db**：檢驗單 `jy_dan`、不良明細 `jy_bl`、不良代碼 `bl_dm`、抽樣規則 `cy_gz`、特採 `tc_dan`、
  客訴退貨 `kh_th`、代碼 `xt_dm`。

兩庫以批號 `lot_no`、料號 `item_no`、工單號 `gd_no` 關聯；客戶名稱在 mes.db 的 `kehu`。

資料期間：生產日 2026-06-01 ~ 2026-11-30；出貨與退貨資料延伸到 2026-12-04。

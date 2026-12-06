# 範例世界：ERP 由分析師從空白重建（T-077）

用來量「照 analyst 流程從空白建語意包」能做到什麼程度。資料就是核心語意（`semantics/core`）用的同一個鼎新 ERP mock：共用 PostgreSQL 庫 `erp_mock`，**只讀**，不重建、不寫入。
這裡的語意包 `erp_rebuild` 從空白開始，由建置者只透過 MCP 提案、由領域專家核可；不參考 `semantics/core`。

| 路徑 | 內容 |
| --- | --- |
| `docs/erp_business_handbook.md` | 營業與帳務作業手冊（公司文件，可能不完整或過時） |
| `schema_only/` | `erp_mock` 的 DDL 與表格說明，沒有資料與計算規則 |
| `semantics/erp_rebuild/package.yaml` | 空白語意包（`approvers: [expert, expert2]`） |
| `semantics/erp_rebuild/sources/erp_mock.yaml` | Source 骨架（draft，待專家核可） |

## 資料庫

- `erp_mock` 由 `mock/erp_v2.py` 產生（固定 seed 20261201，每次相同）。這個範例不跑產生器；庫不存在時由 `tools/dev-setup.sh` 補建。
- 連線：`postgresql+psycopg://dev:dev@localhost/erp_mock`（語意層連線一律唯讀）。
- 資料期間 2026-06-01 ~ 2026-11-30；「今天」＝ 2026-12-01（`SEMANTIC_TODAY=2026-12-01`）。

## 檢查空白語意包

```bash
SEMANTIC_ALLOW_DEV_URL=1 SEMANTIC_ALLOW_SUPERUSER=1 SEMANTIC_TODAY=2026-12-01 \
  .venv/bin/python -m semantic_mcp check --semantics examples/erp_rebuild/semantics --eval <驗收題檔>
```

這個語意根目錄不加入 `fly check`。

# 部署與掛載

> 類型：操作說明｜讀者：數據部門維護者｜結論：一台公司伺服器跑 MCP server，連線只用唯讀帳號，連線字串只放在伺服器環境變數。

## 1. 正式資料庫帳號（一定要做）

T-003 驗收發現：唯讀交易擋得住寫入，但擋不住「讀」。超級使用者可以經 SELECT 讀伺服器檔案（`pg_read_file`）。MCP 已在語法層封鎖這類函式，但帳號本身仍要最小權限：

```sql
CREATE ROLE semantic_mcp LOGIN PASSWORD '***' NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE semantic_mcp SET default_transaction_read_only = on;
ALTER ROLE semantic_mcp SET statement_timeout = '30s';
GRANT CONNECT ON DATABASE erp TO semantic_mcp;
GRANT USAGE ON SCHEMA public TO semantic_mcp;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO semantic_mcp;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO semantic_mcp;
-- 不要授予 pg_read_server_files、pg_execute_server_program 等內建角色
```

## 2. 環境變數

| 變數 | 用途 | 正式環境 |
| --- | --- | --- |
| 各 Source 的 `url_env` | 連線字串；變數名稱寫在語意包的 Source 裡（本 repo 的範例是 `ERP_PG_URL`，Source `erp_pg`） | 必填，用上面的唯讀帳號 |
| `SEMANTIC_ALLOW_DEV_URL` | `0` 時不使用語意檔裡的 dev_url | **設 0**（語意檔人人可提案修改，連線不能由它決定） |
| `SEMANTIC_ROOT` | 語意檔根目錄 | repo 裡的 `semantics` |
| `SEMANTIC_PACKAGE` | 這個 server 以哪個語意包為主 | 只有一個語意包時可不設；有多個時必填，沒設會啟動失敗並列出可選的（各部門可各開一個） |
| `SEMANTIC_TODAY` | 固定「今天」（只給驗收與 mock 用） | 不設，用系統日期 |
| `SEMANTIC_STATEMENT_TIMEOUT_MS` | 每段查詢逾時 | 預設 30000 |
| `SEMANTIC_USER` | 寫入語意時的身分（T-006；之後換公司登入） | 每人一個 |

程式碼不綁行業、不綁系統（T-007）：換一套資料庫與語意包，只改語意內容與上面這些環境變數。
沒指定 Source 時，語意包看得到的 Source 只有一個就用它；有多個時工具回錯誤並列出可選的。
驗收題檔最上層可寫 `package`、`source`；沒寫就用 `SEMANTIC_PACKAGE`（或唯一的語意包）與唯一的 Source。
從空白開始：建一個只有 `package.yaml` 的語意包資料夾即可啟動，再用 `propose` 建第一個 Source，`profile`、`gaps` 引導補齊。

## 3. 掛到 agent 上

Claude Code（在專案目錄）：

```bash
claude mcp add semantic -e ERP_PG_URL=postgresql+psycopg://semantic_mcp:***@erp-db/erp \
  -e SEMANTIC_ALLOW_DEV_URL=0 -e SEMANTIC_ROOT=/srv/ontology/semantics \
  -- /srv/ontology/.venv/bin/python -m semantic_mcp serve
```

Claude Desktop 或其他支援 MCP 的用戶端：在 MCP 設定加入同樣的 command、args、env。

沒有掛 MCP 的 agent 或手動測試：`python tools/mcp_call.py --list`、`python tools/mcp_call.py context '{"question": "11 月營收"}'`。

## 4. 上線前檢查

- [ ] `python3 .flywheel/bin/flywheel.py check` 綠燈
- [ ] 用正式帳號跑 `query("SELECT pg_read_file('/etc/hostname')")` 應被拒絕；直接用 psql 以該帳號執行也應因權限失敗
- [ ] 驗收題在正式結構上重跑（第 3 週前提供結構匯出，OQ-032）

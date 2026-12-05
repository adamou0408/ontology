# 部署與掛載

> 類型：操作說明｜讀者：數據部門維護者｜結論：一台公司伺服器跑 MCP server（streamable-HTTP），使用者以個人 token 連線；DB 密碼只放在伺服器環境變數，身分與每包權限來自 token，每個工具呼叫都留稽核紀錄。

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
-- 不要授予 pg_read_server_files、pg_execute_server_program、pg_read_all_data、pg_monitor 等內建角色
```

server 第一次連線（啟動時與每個 Source 第一次查詢前）會檢查帳號：是 superuser，或屬於
`pg_read_server_files`／`pg_write_server_files`／`pg_execute_server_program`，就拒絕連線、拒絕啟動（T-010c R-06）。
T-015 起也拒絕 `pg_read_all_data`／`pg_write_all_data`（會繞過 1.1 節的欄位 REVOKE）以及
`pg_monitor`／`pg_read_all_settings`／`pg_read_all_stats`（看得到伺服器路徑設定與別人的 SQL）。
監控請用另一個帳號，不要授予 server 用的角色。
只有開發環境（mock 帳號是 superuser）可以設 `SEMANTIC_ALLOW_SUPERUSER=1` 放行。

### 1.1 機密與個資欄位：在資料庫擋（R-03、R-19）

語意層會把 `sensitivity: confidential`／`pii` 欄位在 query、fanout、profile 的結果裡遮罩成 `***`（D-034），
但那是應用層的縱深防禦，擋不住所有繞法（例如 WHERE 條件逐步試值、以唯一鍵 GROUP BY 再 SUM）。
真正的防線是資料庫權限：**每個部門一個角色、一個 server 行程**，對該部門不該看的欄位不授權。

```sql
-- 每個部門一個登入角色（以業務部為例），繼承共用的唯讀設定
CREATE ROLE semantic_sales LOGIN PASSWORD '***' NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE semantic_sales SET default_transaction_read_only = on;
ALTER ROLE semantic_sales SET statement_timeout = '30s';
GRANT CONNECT ON DATABASE erp TO semantic_sales;
GRANT USAGE ON SCHEMA public TO semantic_sales;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO semantic_sales;
-- 機密欄位（例：訂單單身 coptd.td011 單價）：表層級 SELECT 要先收回，再只授權可看的欄位
REVOKE SELECT ON coptd FROM semantic_sales;
GRANT SELECT (td001, td002, td003, td004, td008, td009) ON coptd TO semantic_sales;   -- 不含 td011
-- 之後新增的表要記得檢查；用 information_schema.column_privileges 核對
```

- 各部門 server 的 Source `url_env` 指向各自角色的連線字串（`SEMANTIC_PACKAGE` 不同、port 不同）。
- 不要所有人共用同一個角色：共用角色看得到彼此正在跑的 SQL（`pg_stat_activity`）。語意層已拒絕查
  `pg_stat_activity`、`pg_shadow`、`pg_authid` 等系統檢視，但資料庫層的分開角色才是根本。
- 每次查詢的 `application_name` 是 `semantic_mcp:<使用者>`（HTTP 來自 token），DBA 在 `pg_stat_activity` 看得到誰在查。
- 上線前把所有成本、價格、個資欄位在語意裡標上 `sensitivity`（目前只標了少數）。
- **啟動時檢查（T-019）**：正式模式（`SEMANTIC_ALLOW_DEV_URL` 不是 1）啟動時，對每個已核可 Source，用
  `has_column_privilege` 檢查連線角色對語意裡標成 `confidential`／`pii` 的欄位有沒有 SELECT 權（表層級 GRANT 也算）。
  讀得到就**拒絕啟動**（結束碼 2）並列出 `表.欄（欄位全名）`。表名不分大小寫、可帶 schema（`public.coptd`）；
  資料庫裡找不到語意寫的表或欄（大小寫、schema 對不上）時**無法確認**，同樣拒絕啟動（T-021）。確定要放行（例如過渡期）設 `SEMANTIC_ALLOW_SENSITIVE_READ=1`，
  會在 stderr 警告。SQLite 沒有欄位權限，只警告（SQLite 只給開發用）；資料庫暫時連不上也只警告。

## 2. 環境變數

| 變數 | 用途 | 正式環境 |
| --- | --- | --- |
| 各 Source 的 `url_env` | 連線字串；變數名稱寫在語意包的 Source 裡（本 repo 的範例是 `ERP_PG_URL`，Source `erp_pg`） | 必填，用上面的唯讀帳號 |
| `SEMANTIC_ALLOW_DEV_URL` | `1` 時才使用語意檔裡的 dev_url；**預設 0**（T-010c R-04）。正式環境已核可 Source 的 `url_env` 沒設就拒絕啟動 | 不設（語意檔人人可提案修改，連線不能由它決定）；開發與測試設 1 |
| `SEMANTIC_ALLOW_SENSITIVE_READ` | `1` 時資料庫帳號讀得到機密／個資欄位也照樣啟動（stderr 警告；1.1 節，T-019） | **不設**；REVOKE 做完之前的過渡期才用 |
| `SEMANTIC_ALLOW_SUPERUSER` | `1` 時允許 superuser／能讀寫伺服器檔案的資料庫帳號（只記警告） | **不設**；只給開發環境的 mock |
| `SEMANTIC_CONNECT_TIMEOUT_S` | 連線逾時（秒） | 預設 5 |
| `SEMANTIC_POOL_SIZE` | 每個 server 行程的連線池大小（另可再多開 3 條） | 預設 2；估算 PostgreSQL `max_connections` ≥ 行程數 × 5，人多時改用 pgbouncer |
| `SEMANTIC_MAX_QUERY_ROWS` | query 的 limit 上限 | 預設 2000 |
| `SEMANTIC_MAX_RESPONSE_BYTES` | query 結果超過這個大小只回前 50 列＋總列數，提示改寫成彙總 | 預設 200000 |
| `SEMANTIC_FANOUT_MAX_ROWS` | fanout 每個函式最多幾列（max_rows 參數會被夾在這以內） | 預設 200000 |
| `SEMANTIC_FANOUT_DEADLINE_S` | fanout 整次展開的時限（含前處理）；超過回部分結果並提示縮小範圍 | 預設 45 |
| `SEMANTIC_FANOUT_MAX_INPUTS` | fanout 起點輸入值的總個數上限；超過直接回錯誤（T-015） | 預設 200000 |
| `SEMANTIC_MAX_RESULT_BYTES` | 一次查詢最多從資料庫取回的位元組（伺服器端游標分次取）；超過就停止並回錯誤，提示改寫成彙總（T-015）。SQLite 也用它限制單一字串／blob 的大小（T-019） | 預設 20971520（20 MB） |
| `SEMANTIC_ROOT` | 語意檔根目錄 | repo 裡的 `semantics` |
| `SEMANTIC_PACKAGE` | 這個 server 以哪個語意包為主 | 只有一個語意包時可不設；有多個時必填，沒設會啟動失敗並列出可選的（各部門可各開一個） |
| `SEMANTIC_TODAY` | 固定「今天」（只給驗收與 mock 用）；也是 SQL 裡 `:as_of` 綁定的基準日（T-012） | 不設，用系統日期（每次呼叫取當天，長駐 server 過午夜也會跟著換）；跑 mock 驗收設 `2026-12-01` |
| `SEMANTIC_STATEMENT_TIMEOUT_MS` | 每段查詢逾時（PostgreSQL 用 statement_timeout；SQLite 用 progress_handler 中斷，T-015） | 預設 30000 |
| `SEMANTIC_AUTH_FILE` | HTTP 模式的使用者、token 雜湊與每包權限（第 3 節） | **HTTP 必填**；沒設拒絕啟動 |
| `SEMANTIC_AUDIT_LOG` | 稽核紀錄檔（JSON lines，第 4 節） | 預設 `<語意目錄上一層>/.audit/audit.jsonl`；放到有備份的位置 |
| `SEMANTIC_USER` | stdio 模式寫入語意時的身分 | HTTP 模式**不使用**（身分來自 token） |
| `SEMANTIC_GIT_COMMIT` | `1` 時每次生效的核可（與直接生效的刪除、還原）自動 git commit 語意包與 `.history`（R-18 備份） | **建議設 1**；預設關 |
| `SEMANTIC_MAX_PAYLOAD_BYTES` | propose／update 的 data／patch 大小上限（R-22） | 預設 65536 |
| `SEMANTIC_EVAL` | 驗收題檔路徑（approve、evaluate 用） | 預設 `<語意目錄上一層>/eval/questions.yaml` |
| `SEMANTIC_EVAL_MAX_ROWS` | 驗收題比對時一段 SQL 最多取幾列 | 預設 100000 |
| `SEMANTIC_CATALOG_MAX` | context 的「指標與業務用語目錄」超過這麼多個時只列名稱（T-014） | 預設 150 |
| `SEMANTIC_FEEDBACK_MAX_LINES` | 未命中問句紀錄 `<語意目錄>/.feedback/unmatched.jsonl` 超過這麼多行就輪替成 `unmatched.jsonl.1`（只留一份舊檔） | 預設 5000 |

未命中問句紀錄（T-009／T-014）存的是使用者問句**原文**，可能含人名、客戶名等個資：`.feedback/` 權限只給 server 帳號與資料部門；
保存期限依公司個資規範（建議不超過 90 天），由排程刪除 `unmatched.jsonl.1`；`gaps()` 只讀檔尾最近 20 筆。不進 git（D-035）。

程式碼不綁行業、不綁系統（T-007）：換一套資料庫與語意包，只改語意內容與上面這些環境變數。
沒指定 Source 時，語意包看得到的 Source 只有一個就用它；有多個時工具回錯誤並列出可選的。
驗收題檔最上層可寫 `package`、`source`；沒寫就用 `SEMANTIC_PACKAGE`（或唯一的語意包）與唯一的 Source。
從空白開始：建一個只有 `package.yaml` 的語意包資料夾即可啟動，再用 `propose` 建第一個 Source、**核可它**（草稿 Source 不能連線查詢，R-04），再用 `profile`、`gaps` 引導補齊。

## 3. 正式部署：streamable-HTTP + token（D-029）

一台伺服器、每個部門語意包一個 server 行程（`SEMANTIC_PACKAGE` 不同、port 不同）。DB 連線字串只在伺服器上。

```bash
ERP_PG_URL=postgresql+psycopg://semantic_mcp:***@erp-db/erp SEMANTIC_ALLOW_DEV_URL=0 \
SEMANTIC_ROOT=/srv/ontology/semantics SEMANTIC_PACKAGE=core \
SEMANTIC_AUTH_FILE=/srv/ontology/auth.yaml SEMANTIC_AUDIT_LOG=/var/log/semantic-mcp/core.jsonl \
/srv/ontology/.venv/bin/python -m semantic_mcp serve --http --host 0.0.0.0 --port 8000
```

- 端點是 `http://<伺服器>:8000/mcp`。這個 server 本身只講 HTTP：對外要放在 TLS 反向代理（nginx、公司閘道）後面，token 才不會明文傳輸。
- 每個請求都要帶 `Authorization: Bearer <token>`；沒帶或不認得一律 401。同一個 MCP session 只能用開啟它的 token 繼續。
- `--host` 預設 `127.0.0.1`（只接受本機；SDK 會擋非本機的 Host 標頭，回 421）；給反向代理用時見下面的 nginx 範例。

同機 nginx 反向代理（TLS 在 nginx 終止；一個部門一個 location，路徑改寫成 server 的 `/mcp`）：

```nginx
server {
    listen 443 ssl;
    server_name mcp.example.internal;
    # ssl_certificate …; ssl_certificate_key …;

    location /core/ {                       # https://mcp.example.internal/core/mcp → http://127.0.0.1:8000/mcp
        proxy_pass http://127.0.0.1:8000/;  # 結尾的 / 讓 /core/ 前綴被拿掉
        proxy_set_header Host 127.0.0.1:8000;   # 不要用 $host：server 綁 127.0.0.1 時會回 421（DNS rebinding 防護）
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_http_version 1.1;
        proxy_buffering off;                # streamable-HTTP 會用 SSE 串流回應
        proxy_read_timeout 120s;
    }
    location /sales/ { proxy_pass http://127.0.0.1:8001/; proxy_set_header Host 127.0.0.1:8001;
                       proxy_http_version 1.1; proxy_buffering off; }
}
```

稽核紀錄裡 401 的來源 IP 在代理後面會是 127.0.0.1；要看真正的用戶端，對照 nginx 的 access log。

### 3.1 發 token 與授權設定檔

```bash
python -m semantic_mcp token alice      # 印出 token（只顯示一次，交給本人）與要貼進設定檔的段落
```

`SEMANTIC_AUTH_FILE`（YAML；只存 sha256，不存 token 明文）。檔案改了會自動重新載入（看修改時間，不用重啟）；
新檔案格式有錯時沿用上一版，在 stderr 警告並寫一筆稽核（`status: config_error`），改好存檔就生效。
檔案被刪除、改名或讀不到（權限）時 **fail closed**：所有 token 都無效（401），檔案放回來就恢復。
改成 `users: []`（想一次撤銷所有人）也是全部停用，並寫稽核 `config_error`（T-021）。
撤銷某人後，確認 stderr／稽核沒有「沿用上一版」，否則撤銷沒有生效：

```yaml
users:
  - name: alice                 # 資料部門：維護語意
    token_sha256: 2c56c18f…（64 個十六進位字）
    role: steward
    read: [core]                # 能用讀取工具的語意包；server 的主語意包要在這裡，否則任何工具都拒絕
    propose: [core]             # propose／update／deprecate／delete
    approve: [core]             # approve／revert
  - name: bob                   # 分析師：可寫自由 SQL
    token_sha256: …
    role: analyst
    read: ["*"]                 # "*" = 全部語意包
  - name: sales_amy             # 業務：只用語意、compute 與有 target 的 fanout
    token_sha256: …
    role: business
    read: [core]
    expires: 2027-06-30         # 過了這天 token 失效（401）；可寫到時間 2027-06-30T18:00:00+08:00
                                # 只寫日期或時間沒帶時區時，依 server 的本地時區（容器多半是 UTC）解讀；要準確請帶 +08:00
  - name: report_bot            # 自動報表：只開它要的工具
    token_sha256: …
    tools: [context, compute]   # 有寫 tools 就只能用這些（優先於 role）
    read: [core]
```

角色（D-038）：工具白名單與每包權限**兩者都要通過**。

| 角色 | 可用工具 | 建議給誰 |
| --- | --- | --- |
| `business` | 讀語意（search、get、context、describe_source、list_functions…）、compute、有 `target` 的 fanout；**不含** query（自由 SQL）、profile、evaluate（跑全部 gold SQL）、治理寫入工具 | 業務、主管等一般使用者（預設就給這個） |
| `analyst` | 全部讀取工具，含 query、profile、evaluate、collect；不含寫入 | 資料分析師；能寫自由 SQL，所以機密欄位要在資料庫擋（第 1.1 節） |
| `steward` | 全部工具；寫入仍看 `propose`／`approve` 的語意包清單 | 資料部門的語意維護者 |
| （沒寫 role 也沒寫 tools） | 全部工具（相容 T-010b 的舊設定檔） | 不建議；請補上 role |

- 為什麼業務不開 query：自由 SQL 存在時，應用層遮罩可以被繞過，模型也比較容易寫錯口徑；compute 表達不了的問題記到 gaps，由資料部門補指標。
- 名稱不分大小寫、去頭尾空白與零寬等看不見的格式字元；正規化後重複（例如 `alice` 與 `Alice `）會拒絕載入。

- 身分（歷史紀錄的 by、核可人）來自 token 的 name，不是 `SEMANTIC_USER`。core 要兩人核可 → 需要兩個不同 token 的人各核可一次；同一 token 兩次無效。
- **作者不可核可自己的提案**（不論 `approvals_required`）：上次生效以來寫過這份變更（propose／update／deprecate／delete／revert）的人都不能核可它。
- 語意包的 `package.yaml` 可以列 `approvers: [alice, bob]`（只有名單上的人能核可）與 `require_eval: true`（沒有驗收題用到的指標不得核可）。
- propose 檢查 `package` 參數的語意包；update／deprecate／delete／approve／revert 檢查物件所在的語意包（在語意包的鎖內、重新載入後再檢查一次）；讀取工具指向物件的參數（`id`、`doc_id`，compute／list_dimensions 的 `metric`、`ratio_to`，fanout 的 `fn`、`target`，list_functions 的 `input_type`，describe_source／profile 的 `table`、`source`）指到別的語意包時，也要有那個語意包的讀取權限（`table` 的前綴不是語意包時當成實體表名，例如 `public.coptd`）。describe_source 列表時不列出讀不到的語意包定義的表。
  **主語意包的讀取權限不代表可讀它 imports 的語意包**（例如 server 掛 sales、sales imports core）：要直接用 core 的指標或函式，`read` 要列 core。
  sales 自己的指標內部用到 core 的表、欄位、分組維度不受此限；search／context 的簡報仍會列出 imports 裡相關物件的摘要（回答 sales 問題需要）。
- 換 token：產生新的、替換那一行的 `token_sha256`、存檔；舊 token 立即失效（不用重啟）。離職就刪掉那一筆，或寫 `expires`。
- 之後換公司 SSO（OQ-037）：只要把 token 驗證換掉，權限表與稽核不變。

### 3.2 用戶端設定

Claude Code：

```bash
claude mcp add --transport http semantic https://mcp.example.internal/core/mcp \
  --header "Authorization: Bearer <你的 token>"
```

Claude Desktop 或其他支援 streamable-HTTP 的 MCP 用戶端：填 URL 與同樣的 Authorization 標頭。用戶端不需要也不應該有 DB 連線字串。

### 3.3 stdio（只給單人開發）

```bash
claude mcp add semantic -e ERP_PG_URL=… -e SEMANTIC_ROOT=… -e SEMANTIC_USER=alice \
  -- /srv/ontology/.venv/bin/python -m semantic_mcp serve
```

stdio 不檢查權限、身分照 `SEMANTIC_USER`（可自填），所以不可給多人共用；稽核紀錄照寫。

沒有掛 MCP 的 agent 或手動測試：`python tools/mcp_call.py --list`、`python tools/mcp_call.py context '{"question": "11 月營收"}'`。

### 3.4 啟動檢查

兩種模式啟動前都會檢查，不通過就印出原因並以結束碼 2 結束（systemd 等會看到啟動失敗）：

- `SEMANTIC_PACKAGE` 不存在，或有多個語意包卻沒指定；
- 語意有錯誤（同 `python -m semantic_mcp check`）；
- 稽核紀錄寫不進去；
- 正式環境（`SEMANTIC_ALLOW_DEV_URL` 不是 1）已核可 Source 的 `url_env` 沒設；
- 資料庫帳號是 superuser 或能讀寫伺服器檔案（`SEMANTIC_ALLOW_SUPERUSER=1` 才放行；資料庫暫時連不上只警告，第一次查詢時再檢查）；
- 正式環境資料庫帳號讀得到 `confidential`／`pii` 欄位（1.1 節；`SEMANTIC_ALLOW_SENSITIVE_READ=1` 才放行；SQLite 只警告）；
- HTTP 模式沒有 `SEMANTIC_AUTH_FILE`，或設定檔格式不對（缺 name、雜湊不是 64 字、名稱或 token 重複）。

### 3.5 安裝與版本

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.lock && .venv/bin/pip install --no-deps -e .
```

`requirements.lock` 是測過的版本；`pyproject.toml` 限定 `mcp>=2.3,<3`（程式用到 SDK 2.x 的 `MCPServer`）。

## 4. 稽核紀錄

每個工具呼叫（含被拒絕的）寫一行 JSON 到 `SEMANTIC_AUDIT_LOG`：

```json
{"ts": "2026-12-05T10:31:02.114+08:00", "user": "alice", "tool": "query", "args": {"sql": "SELECT …", "limit": 1000, "source": null},
 "status": "ok", "rows": 12, "ms": 84.3}
```

- `status`：`ok`、`error`（工具回錯誤或 `ok: false`，`error` 欄有前 500 字）、`denied`（沒權限或沒身分）、`exception`（程式例外）、
  `unauthenticated`（HTTP 401：沒帶、帶錯、已撤銷或過期的 token；`tool` 是 `(http)`，`args` 記來源 IP、方法、路徑，不記 token）、
  `config_error`（授權設定檔有錯而沿用上一版，或檔案不見／讀不到而全部停權；`tool` 是 `(auth)`）。
- `args` 裡的字串（SQL、提案內容）超過 2000 字截斷。
- 只增不改；用 logrotate（`copytruncate`）輪替並納入備份。寫入失敗不擋查詢，但會把該筆印到 stderr。

## 5. 上線前檢查

- [ ] `python3 .flywheel/bin/flywheel.py check` 綠燈
- [ ] 用正式帳號跑 `query("SELECT pg_read_file('/etc/hostname')")` 應被拒絕；直接用 psql 以該帳號執行也應因權限失敗
- [ ] 各部門角色對機密欄位 `SELECT` 應因權限失敗（第 1.1 節）；`query("SELECT <機密欄位> …")` 回 `***`
- [ ] 沒設 `SEMANTIC_ALLOW_DEV_URL`、`SEMANTIC_ALLOW_SUPERUSER`
- [ ] 驗收題在正式結構上重跑（第 3 週前提供結構匯出，OQ-032）
- [ ] 以 `--http` 啟動；不帶 token 呼叫應得 401；唯讀 token 呼叫 propose 應被拒（`denied`）
- [ ] 稽核紀錄檔有內容、在備份範圍內
- [ ] `SEMANTIC_GIT_COMMIT=1`（核可自動提交，語意與 `.history` 有版本備份）
- [ ] 授權設定檔每個人都有 `role`；業務 token 用 `business`（呼叫 query 應得 `denied`）
- [ ] 每個語意包的 `package.yaml` 設好 `approvers`（必要時 `require_eval: true`）
- [ ] 對外只經 TLS 反向代理

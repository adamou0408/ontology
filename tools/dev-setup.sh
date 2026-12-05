#!/usr/bin/env bash
# 開發環境：Python 虛擬環境＋本機 PostgreSQL 與 mock v2 資料。可重複執行。
set -euo pipefail
cd "$(dirname "$0")/.."
command -v uv >/dev/null && uv venv -q --allow-existing .venv && uv pip install -q --python .venv/bin/python -e ".[dev]" \
  || { python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev]"; }
pg_ctlcluster 16 main start 2>/dev/null || true
su postgres -c "psql -tAc \"SELECT 1 FROM pg_roles WHERE rolname='dev'\"" | grep -q 1 \
  || su postgres -c "psql -qc \"CREATE ROLE dev LOGIN SUPERUSER PASSWORD 'dev'\""
su postgres -c "psql -tAc \"SELECT 1 FROM pg_database WHERE datname='erp_mock'\"" | grep -q 1 \
  || su postgres -c "psql -qc 'CREATE DATABASE erp_mock OWNER dev'"
# 只在資料庫還沒有 mock 資料時建立；已有資料就不動（重建會 DROP TABLE，會打斷正在查詢的人）
if ! PGPASSWORD=dev psql -h localhost -U dev erp_mock -tAc "SELECT 1 FROM coptg LIMIT 1" 2>/dev/null | grep -q 1; then
  timeout 120 .venv/bin/python mock/erp_v2.py postgresql postgresql+psycopg://dev:dev@localhost/erp_mock >/dev/null
fi
echo "dev-setup 完成"
# 開發環境要明確打開這兩個（正式環境預設關閉，T-010c）：用語意檔裡的 dev_url、允許 mock 的 superuser 帳號
echo "開發時請先：export SEMANTIC_ALLOW_DEV_URL=1 SEMANTIC_ALLOW_SUPERUSER=1（或用 tools/mcp_call.py --dev）"

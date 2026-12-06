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
# examples 的 mock（D-095：每個新容器都沒有，依產生器重建；固定 seed，結果相同）。只在缺少時建立，失敗只警告
PY=.venv/bin/python
[ -f examples/clinic/mock/data/his.db ] && [ -f examples/clinic/mock/data/nhi.db ] \
  || timeout 300 $PY examples/clinic/mock/build_clinic.py examples/clinic/mock/data >/dev/null || echo "警告：clinic mock 建立失敗"
[ -f examples/factory/mock/data/mes.db ] && [ -f examples/factory/mock/data/qms.db ] \
  || timeout 300 $PY examples/factory/mock/build_factory.py >/dev/null || echo "警告：factory mock 建立失敗"
PGPASSWORD=dev psql -h localhost -U dev saas_mock -tAc "SELECT 1 FROM accounts LIMIT 1" 2>/dev/null | grep -q 1 \
  || timeout 900 $PY examples/saas/mock/build_saas.py >/dev/null || echo "警告：saas mock 建立失敗"
if [ ! -f examples/insurance/mock/data/policy.db ] \
   || ! PGPASSWORD=dev psql -h localhost -U dev insure_claims -tAc "SELECT 1" 2>/dev/null | grep -q 1; then
  timeout 600 $PY examples/insurance/mock/build_insurance.py >/dev/null || echo "警告：insurance mock 建立失敗"
fi
if [ ! -f examples/finance/mock/data/sales.db ] \
   || ! PGPASSWORD=dev psql -h localhost -U dev fin_gl -tAc "SELECT 1 FROM tb_month LIMIT 1" 2>/dev/null | grep -q 1; then
  timeout 600 $PY examples/finance/mock/build_finance.py >/dev/null || echo "警告：finance mock 建立失敗"
fi
echo "dev-setup 完成"
# 開發環境要明確打開這兩個（正式環境預設關閉，T-010c）：用語意檔裡的 dev_url、允許 mock 的 superuser 帳號
echo "開發時請先：export SEMANTIC_ALLOW_DEV_URL=1 SEMANTIC_ALLOW_SUPERUSER=1（或用 tools/mcp_call.py --dev）"

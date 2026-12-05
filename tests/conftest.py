"""測試一律是開發環境：用語意檔裡的 dev_url，允許 mock 的 superuser 帳號（T-010 R-04／R-06：兩者正式環境預設關閉）。
在匯入時設定，子行程（MCP stdio server）也會繼承。要測正式環境行為的測試用 monkeypatch 改回 0。"""
import os

os.environ.setdefault("SEMANTIC_ALLOW_DEV_URL", "1")
os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")

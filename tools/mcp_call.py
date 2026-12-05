"""用 MCP stdio client 呼叫語意層 server 的一個工具（給沒有掛 MCP 的 agent 或手動測試用）。

  python tools/mcp_call.py --list                 列出 server 說明與工具
  python tools/mcp_call.py --dev context '{…}'     開發環境：設 SEMANTIC_ALLOW_DEV_URL=1、SEMANTIC_ALLOW_SUPERUSER=1
                                                  （用語意檔裡的 dev_url 與 mock 的 superuser 帳號；正式環境兩者預設關閉）
  python tools/mcp_call.py context '{"question": "上個月的總金額"}'

server 由 `python -m semantic_mcp serve` 啟動，環境變數照傳（SEMANTIC_ROOT、SEMANTIC_TODAY…）。
這條路徑和真正的 MCP 用戶端完全相同：只看得到 server 暴露的工具。
"""
from __future__ import annotations

import json
import os
import sys

import anyio
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def _go(tool: str | None, args: dict):
    params = StdioServerParameters(command=sys.executable, args=["-m", "semantic_mcp", "serve"], env=dict(os.environ))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        init = await s.initialize()
        if tool is None:
            tools = await s.list_tools()
            return {"instructions": init.instructions,
                    "tools": [{"name": t.name, "description": t.description, "input": t.input_schema} for t in tools.tools]}
        res = await s.call_tool(tool, args)
        if res.structured_content is not None:
            out = res.structured_content
            return out.get("result", out) if isinstance(out, dict) and set(out) == {"result"} else out
        texts = [getattr(c, "text", str(c)) for c in res.content]
        if len(texts) == 1:
            try:
                return json.loads(texts[0])
            except ValueError:
                pass
        return {"is_error": res.is_error, "content": texts}


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "--dev":
        os.environ.setdefault("SEMANTIC_ALLOW_DEV_URL", "1")
        os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")
        argv = argv[1:]
        if not argv:
            print(__doc__)
            return 0
    tool = None if argv[0] == "--list" else argv[0]
    args = json.loads(argv[1]) if len(argv) > 1 else {}
    out = anyio.run(_go, tool, args)
    key = next((k for k in ("markdown", "brief") if isinstance(out, dict) and isinstance(out.get(k), str)), None)
    if key:
        print(out.pop(key))
        if out:
            print("\n---\n" + json.dumps(out, ensure_ascii=False, indent=1, default=str))
    else:
        print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

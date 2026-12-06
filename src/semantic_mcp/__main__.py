"""命令列入口。

  python -m semantic_mcp check [--semantics 目錄] [--eval 檔案]
  python -m semantic_mcp gaps
  python -m semantic_mcp perf-report [--semantics 目錄] [--min-rows N] [--loop-min-rows N]
                                   （依執行計畫列建議索引，Markdown；只讀計畫、不建任何物件；T-067）
  python -m semantic_mcp score <answers.json>
  python -m semantic_mcp fanout <函式> <參數>=<v1,v2> [--target 函式] [--max-depth 5] [--max-rows 100000]
  python -m semantic_mcp serve     （MCP server，stdio；設定只讀環境變數 SEMANTIC_ROOT／SEMANTIC_PACKAGE／SEMANTIC_TODAY）
  python -m semantic_mcp serve --http [--host 127.0.0.1] [--port 8000]
                                   （streamable-HTTP，Bearer token，SEMANTIC_AUTH_FILE；見 docs/deploy.md）
  python -m semantic_mcp token <名稱>   （發新 token：印出 token 與要貼進授權設定檔的 token_sha256）
"""
import argparse
import sys
from pathlib import Path

ROOT = Path.cwd()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="semantic_mcp")
    ap.add_argument("cmd", choices=["check", "gaps", "perf-report", "score", "export", "fanout", "serve", "token"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--target")
    ap.add_argument("--max-depth", type=int, default=5)
    ap.add_argument("--max-rows", type=int, default=100_000)
    ap.add_argument("--batch", type=int, default=5_000)
    ap.add_argument("--semantics", default=str(ROOT / "semantics"))
    ap.add_argument("--eval", default=str(ROOT / "eval" / "questions.yaml"))
    ap.add_argument("--with-semantics", action="store_true")
    ap.add_argument("--min-rows", type=int)
    ap.add_argument("--loop-min-rows", type=int)
    ap.add_argument("--http", action="store_true")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        from .deploy import serve
        return serve(http=a.http, host=a.host, port=a.port)
    if a.cmd == "token":
        return _token(a.arg)
    if a.cmd == "check":
        from .check import main as check
        return check(Path(a.semantics), Path(a.eval))
    from .store import Store
    store = Store(a.semantics)
    if a.cmd == "gaps":
        for g in store.gaps():
            print("○", g)
        print(f"空格 {len(store.gaps())} 個")
        return 0
    if a.cmd == "fanout":
        return _fanout(store, a)
    if a.cmd == "perf-report":
        from .check import perf_report
        print(perf_report(store, min_rows=a.min_rows, loop_min_rows=a.loop_min_rows), end="")
        return 0
    from . import evaluation
    if a.cmd == "score":
        return evaluation.score(store, Path(a.eval), Path(a.arg))
    if a.cmd == "export":
        return evaluation.export(store, Path(a.eval), Path(a.arg), a.with_semantics)
    return 2


def _token(name: str | None) -> int:
    if not name:
        print("用法：token <使用者名稱>", file=sys.stderr)
        return 2
    from .auth import new_token
    tok, sha = new_token()
    print(f"token（只顯示這一次，交給 {name} 本人，放在他的 MCP 用戶端 Authorization: Bearer 標頭）：")
    print(tok)
    print("\n貼進 SEMANTIC_AUTH_FILE 的 users：")
    # 預設 business（T-022 N-8）：沒寫 role 會變成全部工具；分析師、語意維護者再改成 analyst／steward
    print(f"  - name: {name}\n    token_sha256: {sha}\n    role: business          # business／analyst／steward"
          "\n    read: []\n    propose: []\n    approve: []")
    return 0


def _fanout(store, a) -> int:
    from .fanout import fanout
    inputs = {}
    for kv in a.rest:
        if "=" not in kv:
            print(f"參數要寫成 名稱=值1,值2：{kv}", file=sys.stderr)
            return 2
        k, v = kv.split("=", 1)
        inputs[k] = [x for x in v.split(",") if x != ""]
    if not a.arg:
        print("用法：fanout <函式> <參數>=<v1,v2> …", file=sys.stderr)
        return 2
    try:
        r = fanout(store, a.arg, inputs, target=a.target, max_depth=a.max_depth, max_rows=a.max_rows, batch=a.batch)
    except (KeyError, ValueError) as e:
        print(f"錯誤：{e.args[0] if e.args else e}", file=sys.stderr)
        return 2
    for s in r.steps:
        ins = "、".join(f"{k}={n}" for k, n in s["inputs"].items())
        rows = "-" if s["rows"] is None else s["rows"]
        print(f"[{s['depth']}] {s['fn']:<32} {s['status']:<8} 輸入 {ins or '-'}  輸出 {rows} 列  {s['reason']}")
    for n in r.notes:
        print("註：", n)
    for fn, df in r.frames.items():
        print(f"\n== {fn}（{len(df)} 列）")
        print(df.head(5).to_string(index=False))
    return 0 if all(s["status"] == "ok" for s in r.steps) else 1


if __name__ == "__main__":
    sys.exit(main())

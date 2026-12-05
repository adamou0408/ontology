"""命令列入口。

  python -m semantic_mcp check [--semantics 目錄] [--eval 檔案]
  python -m semantic_mcp gaps
  python -m semantic_mcp score <answers.json>
  python -m semantic_mcp serve     （MCP server，stdio；設定只讀環境變數 SEMANTIC_ROOT／SEMANTIC_PACKAGE／SEMANTIC_TODAY）
"""
import argparse
import sys
from pathlib import Path

ROOT = Path.cwd()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="semantic_mcp")
    ap.add_argument("cmd", choices=["check", "gaps", "score", "export", "serve"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--semantics", default=str(ROOT / "semantics"))
    ap.add_argument("--eval", default=str(ROOT / "eval" / "questions.yaml"))
    ap.add_argument("--with-semantics", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        from .server import main as serve
        return serve()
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
    from . import evaluation
    if a.cmd == "score":
        return evaluation.score(store, Path(a.eval), Path(a.arg))
    if a.cmd == "export":
        return evaluation.export(store, Path(a.eval), Path(a.arg), a.with_semantics)
    return 2


if __name__ == "__main__":
    sys.exit(main())

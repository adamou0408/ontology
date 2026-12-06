"""稽核紀錄（T-010b；上線審查 R-10；D-029）。

每個工具呼叫寫一行 JSON 到 SEMANTIC_AUDIT_LOG（預設 <專案根>/.audit/audit.jsonl，專案根＝語意目錄的上一層；
不放在語意目錄裡，因為語意目錄的指紋一變就會重新載入）。只增不改；欄位：
  ts（ISO 時間）、user、tool、args（字串超過 2000 字截斷）、status（ok／error／denied／exception）、
  rows（回傳列數，有的話）、ms（耗時毫秒）、error（錯誤訊息前 500 字，有的話）、cache（compute 命中快取時為 hit，T-066）。
"""
from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_ARG = 2000
MAX_ERR = 500


def clip(v: Any, n: int = MAX_ARG) -> Any:
    """參數裡的字串（SQL、payload）截到 n 字；巢狀的 dict／list 一起處理。"""
    if isinstance(v, str):
        return v if len(v) <= n else v[:n] + f"…（截斷，原長 {len(v)}）"
    if isinstance(v, dict):
        return {str(k): clip(x, n) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clip(x, n) for x in v]
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    return clip(str(v), n)


def default_path(semantics_root: Path | str) -> Path:
    env = os.environ.get("SEMANTIC_AUDIT_LOG")
    if env:
        return Path(env)
    return Path(semantics_root).resolve().parent / ".audit" / "audit.jsonl"


def row_count(out: Any) -> int | None:
    if not isinstance(out, dict):
        return None
    if isinstance(out.get("row_count"), int):
        return out["row_count"]
    if isinstance(out.get("rows"), list):
        return len(out["rows"])
    return None


class AuditLog:
    """append-only JSON lines；多執行緒共用一把鎖，每行寫完就 flush。"""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._lock = threading.Lock()

    def check_writable(self):
        """啟動時確認寫得進去（寫不進去就不要上線）。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8"):
            pass

    def write(self, *, user: str | None, tool: str, args: dict, status: str, rows: int | None, ms: float,
              error: str | None = None, cache: str | None = None):
        rec = {"ts": datetime.now().astimezone().isoformat(timespec="milliseconds"), "user": user, "tool": tool,
               "args": clip(args), "status": status, "rows": rows, "ms": round(ms, 1)}
        if error:
            rec["error"] = str(error)[:MAX_ERR]
        if cache:
            rec["cache"] = cache        # T-066：compute 命中快取時為 "hit"
        line = json.dumps(rec, ensure_ascii=False, default=str) + "\n"
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
        except OSError as e:   # 稽核寫不進去不擋查詢，但一定要在 stderr 留下痕跡
            print(f"稽核紀錄寫入失敗（{self.path}）：{e}；紀錄：{line}", file=sys.stderr, end="")

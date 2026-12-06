"""guard 差分工具共用：哨兵自我檢查（T-089）。

背景：T-071 起 guard() 轉給分析工作程序，工作程序只載得到新版，用 guard() 比新舊版會變成新版對新版，
差分恆為 0。所以差分一律直接呼叫 _guard_local，並在開跑前用哨兵句確認兩版確實不同，否則失敗退出。

哨兵＝一句「舊版放行、新版拒絕」的句子。內建：
  t087：23 位整數 450 項長串（T-087 起拒；對 511fa46 的舊版放行）
  t082：欄位 x 450 項長串（T-082 起拒；對 536e651 的舊版放行）
換別的版本對時，用環境變數 GUARD_DIFF_SENTINEL 指定內建名稱，或直接給整句 SQL（mysql、sql_mode 空字串）。
"""
import os

SENTINELS = {
    "t087": "SELECT " + "+".join(["12345678901234567890123"] * 450),
    "t082": "SELECT " + "+".join(["x"] * 450) + " FROM t",
}
DEFAULT_SENTINEL = "t087"


def sentinel_sql(spec=None):
    spec = spec or os.environ.get("GUARD_DIFF_SENTINEL") or DEFAULT_SENTINEL
    return SENTINELS.get(spec, spec)


def local_guard(mod):
    """在本行程直接判定的 guard。T-071 之前的版本沒有 _guard_local，那時 guard() 本來就是本地的。"""
    return getattr(mod, "_guard_local", None) or mod.guard


def _verdict(mod, sql):
    try:
        local_guard(mod)(sql, "mysql", "")
        return "PASS"
    except mod.RejectedSQL:
        return "REJ"


def selfcheck(old, new, spec=None):
    """哨兵：舊版必須放行、新版必須拒絕；否則 RuntimeError（工具不能產出假的 0 變動）。"""
    sql = sentinel_sql(spec)
    o, w = _verdict(old, sql), _verdict(new, sql)
    if (o, w) != ("PASS", "REJ"):
        raise RuntimeError(f"差分工具自我檢查失敗：哨兵句舊版={o}、新版={w}，應為 PASS／REJ。"
                           "兩版可能載到同一份程式，或哨兵不適用這組版本（GUARD_DIFF_SENTINEL）")
    return o, w

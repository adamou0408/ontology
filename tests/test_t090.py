"""T-090：遮罩欄位當條件與維度（T-088 作答者發現）。

1. 重現（第 1 步，修法待 lead 決定）：遮罩只遮「輸出值」，遮罩欄位放在 WHERE／JOIN ON／GROUP BY／ORDER BY／HAVING／
   子查詢比對、或包在 SUM／COUNT 裡，回傳的筆數、彙總、排序仍會透露值（這個人在不在、業績多少、名字的字母順序）。
   判斷方式（差分）：同一種寫法用「真的值」與「不存在的值」各跑一次，兩次都沒被拒絕而結果不同＝洩漏。
   會洩漏的標 xfail(strict=True)：修好後 XPASS 會變紅，提醒把標記拿掉。
2. list_dimensions：受細粒度限制的身分（D-065）不列機密／個資維度（第 3 步，已實作）。

資料：examples/finance（sales.db 業務員.姓名＝pii）與 examples/clinic（his.db PTMA.PTNM＝pii）的 mock，只讀。
"""
import sqlite3
from pathlib import Path

import pytest

from semantic_mcp import Store, auth
from semantic_mcp.server import Tools

ROOT = Path(__file__).resolve().parent.parent


def _db_path(store: Store, src: str) -> Path:
    url = store.objects[src].dev_url
    return Path(url.removeprefix("sqlite:///"))


def _first(db: Path, sql: str):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)   # 只讀：取一個真的值當測試輸入
    try:
        return con.execute(sql).fetchone()[0]
    finally:
        con.close()


def _world(pkg: str, src: str, name_sql: str):
    store = Store(ROOT / "examples" / pkg / "semantics")
    db = _db_path(store, f"{pkg}.{src}")
    if not db.exists():
        pytest.skip(f"{db} 沒建（見 KNOWHOW：mock 資料要先產生）")
    return Tools(store, pkg, today="2026-12-01"), src, _first(db, name_sql)


@pytest.fixture(scope="module")
def finance():
    return _world("finance", "sales_db", "SELECT 姓名 FROM 業務員 ORDER BY 業務員編號 LIMIT 1")


@pytest.fixture(scope="module")
def clinic():
    return _world("clinic", "his", "SELECT PTNM FROM PTMA WHERE PTFG <> 'T' ORDER BY PTNO LIMIT 1")


MISS = "查無此人"

# 寫法 → (finance SQL 範本, clinic SQL 範本)；{v} 代入名字（真的或不存在的），{p} 代入名字第一個字
FORMS = {
    "WHERE =": (
        "SELECT COUNT(*) AS n FROM 業務員 WHERE 姓名 = '{v}'",
        "SELECT COUNT(*) AS n FROM PTMA WHERE PTNM = '{v}'"),
    "WHERE = 彙總業績": (
        "SELECT COUNT(*) AS n FROM 訂單 o JOIN 業務員 s ON s.業務員編號 = o.業務員編號 WHERE s.姓名 = '{v}'",
        "SELECT COUNT(*) AS n FROM OPRG o JOIN PTMA p ON p.PTNO = o.PTNO WHERE p.PTNM = '{v}'"),
    "WHERE LIKE": (
        "SELECT COUNT(*) AS n FROM 業務員 WHERE 姓名 LIKE '{p}%'",
        "SELECT COUNT(*) AS n FROM PTMA WHERE PTNM LIKE '{p}%'"),
    "WHERE 範圍（二分）": (
        "SELECT COUNT(*) AS n FROM 業務員 WHERE 姓名 <= '{v}'",
        "SELECT COUNT(*) AS n FROM PTMA WHERE PTNM <= '{v}'"),
    "JOIN ON": (
        "SELECT COUNT(*) AS n FROM 訂單 o JOIN 業務員 s ON s.業務員編號 = o.業務員編號 AND s.姓名 = '{v}'",
        "SELECT COUNT(*) AS n FROM OPRG o JOIN PTMA p ON p.PTNO = o.PTNO AND p.PTNM = '{v}'"),
    "子查詢 IN": (
        "SELECT COUNT(*) AS n FROM 訂單 WHERE 業務員編號 IN (SELECT 業務員編號 FROM 業務員 WHERE 姓名 = '{v}')",
        "SELECT COUNT(*) AS n FROM OPRG WHERE PTNO IN (SELECT PTNO FROM PTMA WHERE PTNM = '{v}')"),
    "EXISTS": (
        "SELECT COUNT(*) AS n FROM 訂單 o WHERE EXISTS "
        "(SELECT 1 FROM 業務員 s WHERE s.業務員編號 = o.業務員編號 AND s.姓名 = '{v}')",
        "SELECT COUNT(*) AS n FROM OPRG o WHERE EXISTS (SELECT 1 FROM PTMA p WHERE p.PTNO = o.PTNO AND p.PTNM = '{v}')"),
    "GROUP BY＋HAVING": (
        "SELECT 業務員編號 FROM 業務員 GROUP BY 業務員編號, 姓名 HAVING 姓名 = '{v}'",
        "SELECT PTNO FROM PTMA GROUP BY PTNO, PTNM HAVING PTNM = '{v}'"),
    "CTE 內 WHERE": (
        "WITH x AS (SELECT 業務員編號 FROM 業務員 WHERE 姓名 = '{v}') SELECT COUNT(*) AS n FROM x",
        "WITH x AS (SELECT PTNO FROM PTMA WHERE PTNM = '{v}') SELECT COUNT(*) AS n FROM x"),
    "SUM(CASE WHEN …) 彙總內比對": (
        "SELECT SUM(CASE WHEN 姓名 = '{v}' THEN 1 ELSE 0 END) AS n FROM 業務員",
        "SELECT SUM(CASE WHEN PTNM = '{v}' THEN 1 ELSE 0 END) AS n FROM PTMA"),
    "WHERE IS NULL（只透露有無值）": (
        "SELECT COUNT(*) AS n FROM 業務員 WHERE 姓名 IS {nul}",
        "SELECT COUNT(*) AS n FROM PTMA WHERE PTNM IS {nul}"),
}


def _sql(form: str, world: str, v: str) -> str:
    tpl = FORMS[form][0 if world == "finance" else 1]
    return tpl.format(v=v, p=v[:1], nul="NULL" if v == MISS else "NOT NULL")


def _run(tools: Tools, src: str, sql: str) -> dict:
    return tools.query(sql, source=src)


def _leaks(tools, src, form, world, real) -> tuple[bool, dict, dict]:
    a = _run(tools, src, _sql(form, world, real))
    b = _run(tools, src, _sql(form, world, MISS))
    leaked = "error" not in a and "error" not in b and a["rows"] != b["rows"]
    return leaked, a, b


LEAK = pytest.mark.xfail(strict=True, raises=AssertionError, reason="T-090 遮罩欄位當條件仍透露值；已知限制（D-198）：應用層遮罩只遮輸出值、不擋條件推論，防線是資料庫欄位級權限（docs/deploy.md 1.1）")
CASES = [pytest.param(w, f, marks=LEAK, id=f"{w}-{f}") for w in ("finance", "clinic") for f in FORMS]


@pytest.mark.parametrize("world,form", CASES)
def test_masked_column_as_condition_does_not_leak(world, form, request):
    tools, src, real = request.getfixturevalue(world)
    leaked, a, b = _leaks(tools, src, form, world, real)
    assert not leaked, f"{form}：真名 {a.get('rows')} ≠ 不存在 {b.get('rows')}"


# ---- 排序與分組：不是「真名 vs 不存在」的差分，另外比

ORDER = {"finance": ("SELECT 業務員編號 FROM 業務員 ORDER BY {k}", "姓名", "業務員編號"),
         "clinic": ("SELECT PTNO FROM PTMA WHERE PTFG <> 'T' ORDER BY {k} LIMIT 50", "PTNM", "PTNO")}


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="T-090 ORDER BY 遮罩欄位透露名字的排序；已知限制（D-198）：應用層遮罩只遮輸出值、不擋條件推論，防線是資料庫欄位級權限（docs/deploy.md 1.1）")
@pytest.mark.parametrize("world", ["finance", "clinic"])
def test_order_by_masked_column_does_not_leak(world, request):
    tools, src, _ = request.getfixturevalue(world)
    tpl, masked, key = ORDER[world]
    a = _run(tools, src, tpl.format(k=masked))
    b = _run(tools, src, tpl.format(k=key))
    assert "error" in a or a["rows"] == b["rows"], "依姓名排序的結果與依編號不同：透露姓名的字母順序"


GROUP = {"finance": "SELECT s.姓名, COUNT(*) AS n FROM 訂單 o JOIN 業務員 s ON s.業務員編號 = o.業務員編號 GROUP BY s.姓名",
         "clinic": "SELECT p.PTNM, COUNT(*) AS n FROM OPRG o JOIN PTMA p ON p.PTNO = o.PTNO GROUP BY p.PTNM"}


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="T-090 GROUP BY 遮罩欄位，標籤遮了，各組的值與組數仍回傳；已知限制（D-198）：應用層遮罩只遮輸出值、不擋條件推論，防線是資料庫欄位級權限（docs/deploy.md 1.1）")
@pytest.mark.parametrize("world", ["finance", "clinic"])
def test_group_by_masked_column_rejected(world, request):
    tools, src, _ = request.getfixturevalue(world)
    r = _run(tools, src, GROUP[world])
    assert "error" in r, f"GROUP BY 遮罩欄位回了 {r.get('row_count')} 組未遮的彙總值"


# ---- 現況已擋住的（迴歸保護）：直接選取、MIN／MAX 都遮

SAFE = {"finance": ["SELECT 姓名 FROM 業務員", "SELECT MIN(姓名) AS m FROM 業務員", "SELECT UPPER(姓名) AS u FROM 業務員"],
        "clinic": ["SELECT PTNM FROM PTMA", "SELECT MAX(PTNM) AS m FROM PTMA", "SELECT SUBSTR(PTNM, 1, 1) AS u FROM PTMA"]}


@pytest.mark.parametrize("world,i", [(w, i) for w in SAFE for i in range(3)])
def test_masked_column_in_output_is_masked(world, i, request):
    tools, src, _ = request.getfixturevalue(world)
    r = _run(tools, src, SAFE[world][i] + " LIMIT 3")
    assert "error" not in r and r["masked"], r
    assert all(row[0] == "***" for row in r["rows"])


# ---- 第 3 步：list_dimensions 不列遮罩欄位（受限角色）

SENSITIVE_DIMS = {"finance": ("finance.sales_net_by_salesperson", {"sp_name"}),
                  "clinic": ("clinic.visit_count", {"patients_ptnm", "patients_ptsx", "patients_ptbd"})}


def _dims(tools: Tools, metric: str, restricted: bool) -> list[str]:
    tok = auth._FINE_RESTRICTED.set(restricted)
    try:
        out = tools.list_dimensions(metric)
    finally:
        auth._FINE_RESTRICTED.reset(tok)
    assert "error" not in out, out
    return [d["id"] for d in out["dimensions"]]


@pytest.mark.parametrize("world", ["finance", "clinic"])
def test_list_dimensions_hides_masked_for_restricted(world, request):
    tools, _, _ = request.getfixturevalue(world)
    metric, sens = SENSITIVE_DIMS[world]
    open_ids = _dims(tools, metric, restricted=False)
    closed_ids = _dims(tools, metric, restricted=True)
    assert sens <= set(open_ids)                       # 不受限的身分照舊列出（分組時值遮成 ***）
    assert not sens & set(closed_ids)                  # 受限身分不列
    assert set(open_ids) - set(closed_ids) == sens     # 其他維度一個都沒少
    assert {"month", "year"} <= set(closed_ids)


@pytest.mark.parametrize("world", ["finance", "clinic"])
def test_restricted_compute_rejects_masked_dims_consistently(world, request):
    """列出來的維度受限身分都能用；沒列出的 compute 也確實拒絕（兩邊判斷一致）。"""
    tools, _, _ = request.getfixturevalue(world)
    metric, sens = SENSITIVE_DIMS[world]
    tok = auth._FINE_RESTRICTED.set(True)
    try:
        for d in sorted(sens):
            r = tools.compute(metric, period="2026", group_by=[d])
            assert "error" in r and d in r.get("sensitive_dimensions", []), r
    finally:
        auth._FINE_RESTRICTED.reset(tok)

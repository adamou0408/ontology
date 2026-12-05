"""T-012 獨立驗收（verifier，非實作者）：基準日 :as_of、比率核可比較、角色分流、核可人與作者不可自核、
token 到期與授權檔重載、跨語意包讀取、401 稽核、每題 Source、空白起步、文件雜湊。

所有寫入都在 tmp_path（SQLite 小語意）；PostgreSQL erp_mock 只讀（連不上就 skip）。
strict xfail＝已確認、尚未修的問題（編號對應驗收報告 T12V-xx）。"""
import json
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import anyio
import httpx2
import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.auth import AuthTable, ToolHook, hash_token
from semantic_mcp.check import date_literal_warnings
from semantic_mcp.documents import sha256
from semantic_mcp.governance import Governance
from semantic_mcp.server import Tools
from semantic_mcp.sources import run, url_for
from test_governance import NEW_CONCEPT, QUESTIONS, gov, setup
from test_http_auth import free_port
from test_store import write

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def root(tmp_path):
    return setup(tmp_path)


def _auth(path: Path, users: list[dict]) -> Path:
    path.write_text(yaml.safe_dump({"users": users}, allow_unicode=True), encoding="utf-8")
    st = path.stat()                         # 保證 mtime 改變（同一個 tick 內連寫兩次也看得出來）
    os.utime(path, ns=(st.st_atime_ns, time.time_ns() + int(1e9 * len(users)) + _auth.n))
    _auth.n += 1_000_000
    return path


_auth.n = 0


# ---------------------------------------------------------------- 基準日 :as_of

def test_as_of_bound_in_fanout_and_evaluate_gold(root, tmp_path, monkeypatch):
    """fanout 與驗收題 gold 也走 sources.run，同樣自動綁 :as_of。"""
    monkeypatch.setenv("SEMANTIC_TODAY", "2026-11-06")
    write(root, "core/functions/orders_before_today.yaml", {
        "name": "今天以前的訂單", "source": "db", "params": [{"name": "custs", "type": "cust_id"}],
        "outputs": [{"column": "no", "type": None}], "status": "approved",
        "sql": "SELECT no FROM orders WHERE cust IN :custs AND d < replace(:as_of, '-', '')"})
    t = Tools(Store(root), "core", today="2026-11-06")
    r = t.fanout("orders_before_today", {"custs": ["C1"]}, max_depth=0)
    assert "error" not in r, r
    assert r["frames"]["core.orders_before_today"]["rows"] == [["001"]]       # 002 是 11/06，不早於基準日
    qs = {**QUESTIONS, "questions": [{**QUESTIONS["questions"][0],
                                      "gold": "SELECT SUM(amt) FROM orders WHERE ok = 'Y' AND d < replace(:as_of, '-', '')"},
                                     QUESTIONS["questions"][1]]}
    write(tmp_path, "eval/questions.yaml", qs)
    ev = gov(root).evaluate()
    assert ev["gold_ok"], ev


def test_check_cli_warns_but_does_not_fail_on_date_literal(root, tmp_path, capsys):
    from semantic_mcp.check import main
    write(root, "core/concepts/late.yaml", {"name": "逾期單", "source": "db", "definition": "x", "status": "draft",
                                            "sql": "SELECT doc FROM orders WHERE d < '2026-12-01'::date"})
    main(root, None)
    out = capsys.readouterr().out
    assert "core.late" in out and ":as_of" in out


@pytest.mark.xfail(strict=True, reason="T12V-01：check 的寫死日期警告只認 DATE '…'／'…'::date，"
                   "抓不到 ERP 慣用的 'YYYYMMDD' 字串、CAST、to_date；core.active_customer 仍寫死 90 天窗到 2026-12-01")
def test_check_catches_yyyymmdd_string_dates_like_active_customer():
    s = Store(ROOT / "semantics")
    ws = date_literal_warnings(s)
    assert any("core.active_customer" in w for w in ws), ws


@pytest.mark.xfail(strict=True, reason="T12V-01：CAST／to_date 形式的寫死日期沒有警告")
@pytest.mark.parametrize("expr", ["CAST('2026-12-01' AS DATE)", "to_date('20261201', 'YYYYMMDD')"])
def test_check_catches_cast_and_to_date_literals(root, expr):
    write(root, "core/concepts/late.yaml", {"name": "逾期單", "source": "db", "definition": "x",
                                            "sql": f"SELECT doc FROM orders WHERE {expr} > d"})
    assert any("core.late" in w for w in date_literal_warnings(Store(root)))


@pytest.mark.xfail(strict=True, reason="T12V-02：Tools.today 在啟動時凍結；沒設 SEMANTIC_TODAY 的長駐 server 過午夜後，"
                   "query／compute 的 :as_of 仍是啟動那天，而 evaluate／approve／fanout（sources.run）用當天，兩邊不一致")
def test_tools_today_follows_calendar_when_semantic_today_unset(root, monkeypatch):
    import semantic_mcp.server as srv
    import semantic_mcp.sources as src
    monkeypatch.delenv("SEMANTIC_TODAY", raising=False)
    t = Tools(Store(root), "core", None)          # 等同 from_env 沒設 SEMANTIC_TODAY

    class Tomorrow(date):
        @classmethod
        def today(cls):
            return date(2031, 1, 2)
    monkeypatch.setattr(srv, "date", Tomorrow)
    monkeypatch.setattr(src, "date", Tomorrow)
    via_run = run(url_for(Store(root).objects["core.db"], root.parent), "SELECT :as_of")[1][0][0]
    via_query = t.query("SELECT :as_of AS d")["rows"][0][0]
    assert via_run == "2031-01-02"
    assert via_query == via_run


# ---------------------------------------------------------------- PostgreSQL（唯讀）：比率、G13、snapshot

@pytest.fixture(scope="module")
def pg():
    os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")
    os.environ.setdefault("SEMANTIC_ALLOW_DEV_URL", "1")
    s = Store(ROOT / "semantics")
    url = url_for(s.objects["core.erp_pg"], s.root.parent)
    try:
        run(url, "SELECT 1")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"erp_mock 連不上：{e}")
    return s, url


def test_ratio_sql_value_is_sum_over_sum_on_pg(pg):
    s, url = pg
    v = Governance._sql_value(s, "core.ar_collection_rate")
    want = float(run(url, "SELECT SUM(ta031) * 1.0 / SUM(ta029) FROM acrta WHERE ta020 = 'Y'")[1][0][0])
    wrong = float(run(url, "SELECT SUM(ta031) FROM acrta WHERE ta020 = 'Y'")[1][0][0])
    assert v == pytest.approx(want, rel=1e-9) and v != pytest.approx(wrong)


@pytest.mark.parametrize("period,region,code", [("202611", "南區", "S"), ("202610", None, None), ("202609", "北區", "N")])
def test_compute_ratio_to_matches_sum_over_sum(pg, monkeypatch, period, region, code):
    s, url = pg
    monkeypatch.setenv("SEMANTIC_TODAY", "2026-12-01")
    t = Tools(s, "core", today="2026-12-01")
    r = t.compute(metric="ar_settled_amount", ratio_to="ar_billed_amount", period=period,
                  filters={"customer_region": region} if region else None)
    assert "error" not in r, r
    d = dict(zip(r["columns"], r["rows"][0]))
    where = f"AND c.ma018 = '{code}'" if code else ""
    gold = run(url, "SELECT SUM(a.ta031) * 1.0 / SUM(a.ta029) FROM acrta a JOIN copma c ON c.ma001 = a.ta004 "
                    f"WHERE a.ta020 = 'Y' {where} AND a.ta003 LIKE '{period}%'")[1][0][0]
    assert float(d["value"]) == pytest.approx(float(gold), abs=1e-9)


def test_g13_gold_from_holdout2_equals_compute(pg):
    s, url = pg
    q = next(q for q in yaml.safe_load((ROOT / "eval/holdout2.yaml").read_text(encoding="utf-8"))["questions"]
             if q["id"] == "G13")
    gold = float(run(url, q["gold"])[1][0][0])
    r = Tools(s, "core", today="2026-12-01").compute(metric="ar_settled_amount", ratio_to="ar_billed_amount",
                                                     period="202611", filters={"customer_region": "南區"})
    assert float(dict(zip(r["columns"], r["rows"][0]))["value"]) == pytest.approx(gold, abs=1e-9)


def test_snapshot_metrics_refuse_time_grouping_and_compare(pg):
    s, _ = pg
    t = Tools(s, "core", today="2026-12-01")
    for m in ("ar_balance", "overdue_ar"):
        assert s.objects[f"core.{m}"].additivity == "snapshot"
        assert "error" in t.compute(metric=m, group_by=["month"])
        assert "error" in t.compute(metric=m, period="202611", compare="202610")
    r = t.compute(metric="overdue_ar")
    assert "error" not in r and any("2026-12-01" in a for a in r.get("applied", [])), r


def test_overdue_depends_on_as_of_not_literal(pg):
    s, url = pg
    sql = s.objects["core.overdue_ar"].sql
    a = run(url, f"SELECT SUM(value) FROM ({sql}) q", {"as_of": date(2026, 12, 1)})[1][0][0]
    b = run(url, f"SELECT SUM(value) FROM ({sql}) q", {"as_of": date(2026, 10, 1)})[1][0][0]
    assert a != b


def test_revenue_outputs_doc_date_and_sums_both_branches(pg):
    s, url = pg
    m = s.objects["core.revenue"]
    cols, _ = run(url, f"SELECT * FROM ({m.sql}) q WHERE 1 = 0", limit=0)
    assert [c.lower() for c in cols] == ["doc_date", "customer_id", "value"]
    neg = run(url, f"SELECT COUNT(*) FROM ({m.sql}) q WHERE value < 0 AND doc_date LIKE '2026%'")[1][0][0]
    assert neg > 0                                            # 銷退段（負值）也用 doc_date 歸屬


# ---------------------------------------------------------------- 角色分流（真的 HTTP）

TOK = {"biz": "tok-biz-111", "ana": "tok-ana-222", "stw": "tok-stw-333", "lim": "tok-lim-444", "rev": "tok-rev-555"}


@pytest.fixture
def role_server(tmp_path, monkeypatch):
    import uvicorn

    from semantic_mcp.deploy import build_http_app, prepare
    root = setup(tmp_path)
    users = [
        {"name": "biz", "token_sha256": hash_token(TOK["biz"]), "role": "business", "read": ["*"], "propose": ["*"],
         "approve": ["*"]},
        {"name": "ana", "token_sha256": hash_token(TOK["ana"]), "role": "analyst", "read": ["*"], "propose": ["*"],
         "approve": ["*"]},
        {"name": "stw", "token_sha256": hash_token(TOK["stw"]), "role": "steward", "read": ["*"], "propose": ["*"]},
        {"name": "lim", "token_sha256": hash_token(TOK["lim"]), "tools": ["search"], "read": ["*"]},
        {"name": "rev", "token_sha256": hash_token(TOK["rev"]), "role": "steward", "read": ["*"], "approve": ["*"]},
    ]
    auth = _auth(tmp_path / "auth.yaml", users)
    monkeypatch.setenv("SEMANTIC_ROOT", str(root))
    monkeypatch.setenv("SEMANTIC_PACKAGE", "core")
    monkeypatch.setenv("SEMANTIC_AUTH_FILE", str(auth))
    monkeypatch.setenv("SEMANTIC_AUDIT_LOG", str(tmp_path / "audit" / "audit.jsonl"))
    monkeypatch.delenv("SEMANTIC_EVAL", raising=False)
    tools, g, audit, table = prepare(http=True)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(build_http_app(tools, g, audit, table), host="127.0.0.1", port=port,
                                           log_level="warning", lifespan="on"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield {"url": f"http://127.0.0.1:{port}/mcp", "root": root, "auth": auth, "users": users,
           "audit": tmp_path / "audit" / "audit.jsonl"}
    server.should_exit = True
    th.join(10)


def hcall(url: str, token: str, name: str, args: dict) -> dict:
    from mcp.client.client import Client
    from mcp.client.streamable_http import streamable_http_client

    async def go():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60) as hc:
            async with Client(streamable_http_client(url, http_client=hc)) as c:
                res = await c.call_tool(name, args)
                return json.loads(res.content[0].text)
    return anyio.run(go)


BIZ_DENIED = [
    ("query", {"sql": "SELECT 1"}),
    ("profile", {"table": "orders"}),
    ("propose", {"kind": "concept", "id": "vip", "data": NEW_CONCEPT}),
    ("update", {"id": "intake", "patch": {"description": "x"}}),
    ("deprecate", {"id": "big_order", "replaced_by": "intake"}),
    ("delete", {"id": "big_order"}),
    ("approve", {"id": "intake"}),
    ("revert", {"id": "intake", "version": 1}),
    ("fanout", {"fn": "orders_by_cust", "inputs": {"custs": ["C1"]}}),
]


def test_business_role_cannot_use_sql_profile_or_writes_over_http(role_server):
    url, root = role_server["url"], role_server["root"]
    before = {p: p.read_text(encoding="utf-8") for p in root.rglob("*.yaml")}
    for tool, args in BIZ_DENIED:
        out = hcall(url, TOK["biz"], tool, args)
        assert out.get("denied") is True, (tool, out)
    assert {p: p.read_text(encoding="utf-8") for p in root.rglob("*.yaml")} == before
    assert not (root / "core/concepts/vip.yaml").exists()
    assert "rows" in hcall(url, TOK["biz"], "compute", {"metric": "intake"})
    assert "candidates" in hcall(url, TOK["biz"], "search", {"text": "接單"})
    out = hcall(url, TOK["biz"], "fanout", {"fn": "all_orders", "inputs": {"dates": ["20261105"]},
                                            "target": "orders_by_cust"})
    assert not out.get("denied"), out
    # 稽核：被擋的都記 denied
    lines = [json.loads(x) for x in role_server["audit"].read_text(encoding="utf-8").splitlines() if x.strip()]
    biz = [r for r in lines if r.get("user") == "biz" and r["tool"] in {t for t, _ in BIZ_DENIED}
           and not (r["args"] or {}).get("target")]
    assert biz and all(r["status"] == "denied" for r in biz)


def test_analyst_and_tools_allowlist_over_http(role_server):
    url = role_server["url"]
    assert "rows" in hcall(url, TOK["ana"], "query", {"sql": "SELECT 1 AS x"})
    for tool, args in BIZ_DENIED[2:8]:
        assert hcall(url, TOK["ana"], tool, args).get("denied") is True, tool
    assert hcall(url, TOK["lim"], "get", {"id": "intake"}).get("denied") is True
    assert "candidates" in hcall(url, TOK["lim"], "search", {"text": "接單"})


def test_author_cannot_self_approve_over_http_and_steward_reviewer_can(role_server):
    url, root = role_server["url"], role_server["root"]
    write(root, "core/package.yaml", {"approvals_required": 1})
    assert hcall(url, TOK["stw"], "update", {"id": "intake", "patch": {"description": "stw 改"}})["ok"]
    # stw 沒有 approve 權限 → denied；rev 有
    assert hcall(url, TOK["stw"], "approve", {"id": "intake"}).get("denied") is True
    r = hcall(url, TOK["rev"], "approve", {"id": "intake"})
    assert r.get("effective"), r


# ---------------------------------------------------------------- token 到期、重載（HTTP 即時）

def test_mid_session_expiry_and_revocation_take_effect_without_restart(role_server):
    from mcp.client.client import Client
    from mcp.client.streamable_http import streamable_http_client
    url, auth, users = role_server["url"], role_server["auth"], role_server["users"]

    async def go():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOK['ana']}"}, timeout=60) as hc:
            async with Client(streamable_http_client(url, http_client=hc)) as c:
                first = json.loads((await c.call_tool("search", {"text": "接單"})).content[0].text)
                past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
                _auth(auth, [{**u, "expires": past} if u["name"] == "ana" else u for u in users])
                try:
                    res = await c.call_tool("search", {"text": "接單"})
                    second = json.loads(res.content[0].text)
                except Exception as e:  # noqa: BLE001  401 讓用戶端丟例外也算擋下
                    second = {"denied": True, "exc": repr(e)}
                return first, second
    first, second = anyio.run(go)
    assert "candidates" in first
    assert second.get("denied") is True or "error" in second, second
    # 新連線也是 401，且 401 的稽核行不含 token
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
    h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
         "Authorization": f"Bearer {TOK['ana']}"}
    assert httpx2.post(url + f"?access_token={TOK['ana']}", json=body, headers=h, timeout=30).status_code == 401
    text = role_server["audit"].read_text(encoding="utf-8")
    assert '"unauthenticated"' in text
    for t in TOK.values():
        assert t not in text and hash_token(t) not in text


def test_expires_forms(tmp_path):
    now = datetime.now().astimezone()
    p = _auth(tmp_path / "a.yaml", [
        {"name": "aware_past", "token_sha256": hash_token("t1"), "read": ["core"],
         "expires": (now - timedelta(seconds=5)).isoformat()},
        {"name": "aware_future", "token_sha256": hash_token("t2"), "read": ["core"],
         "expires": (now + timedelta(hours=1)).isoformat()},
        {"name": "yaml_date", "token_sha256": hash_token("t3"), "read": ["core"]},
    ])
    raw = p.read_text(encoding="utf-8") + f"  # \n"
    raw = raw.replace("name: yaml_date", f"name: yaml_date\n  expires: {date.today().isoformat()}")   # YAML 原生日期
    p.write_text(raw, encoding="utf-8")
    t = AuthTable.load(p)
    assert t.verify("t1") is None and t.verify("t2").name == "aware_future" and t.verify("t3").name == "yaml_date"
    u = t.lookup("yaml_date")
    assert not u.expired(datetime.combine(date.today(), datetime.max.time()).astimezone())
    assert u.expired(datetime.combine(date.today() + timedelta(days=1), datetime.min.time()).astimezone())


def test_broken_auth_file_keeps_previous_table_documented_fail_open(tmp_path, capsys):
    """D-044 的取捨（fail-open）：記下目前行為。撤銷某人時若同時打錯字，被撤銷的 token 仍有效，只有 stderr 警告。"""
    p = _auth(tmp_path / "a.yaml", [{"name": "mallory", "token_sha256": hash_token("t-m"), "read": ["core"]},
                                     {"name": "ok", "token_sha256": hash_token("t-ok"), "read": ["core"]}])
    t = AuthTable.load(p)
    p.write_text("users:\n  - name: ok\n    token_sha256: " + hash_token("t-ok") + "\n    read: [core\n", encoding="utf-8")
    os.utime(p, ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
    assert t.verify("t-m").name == "mallory"            # 想撤銷 mallory，但新檔壞了 → mallory 仍可用
    assert "沿用上一版" in capsys.readouterr().err


@pytest.mark.xfail(strict=True, reason="T12V-03：授權檔被刪除（或改名、權限變成讀不到）時沿用上一版，所有 token 繼續有效；"
                   "刪檔是最直覺的「全部停權」操作，應 fail closed")
def test_deleted_auth_file_rejects_everyone(tmp_path):
    p = _auth(tmp_path / "a.yaml", [{"name": "a", "token_sha256": hash_token("t-a"), "read": ["core"]}])
    t = AuthTable.load(p)
    assert t.verify("t-a").name == "a"
    p.unlink()
    assert t.verify("t-a") is None


def test_reload_detects_same_size_token_rotation(tmp_path):
    """換 token（雜湊長度相同、檔案大小相同）也要重載：依 mtime_ns。"""
    p = _auth(tmp_path / "a.yaml", [{"name": "a", "token_sha256": hash_token("old"), "read": ["core"]}])
    t = AuthTable.load(p)
    size = p.stat().st_size
    _auth(p, [{"name": "a", "token_sha256": hash_token("new"), "read": ["core"]}])
    assert p.stat().st_size == size
    assert t.verify("old") is None and t.verify("new").name == "a"


# ---------------------------------------------------------------- 核可人、作者、require_eval

@pytest.mark.parametrize("variant", ["ALICE", "  alice\t", "ａｌｉｃｅ", "Ａｌｉｃｅ "])
def test_author_name_variants_cannot_self_approve(root, variant):
    write(root, "core/package.yaml", {"approvals_required": 1})
    assert gov(root, "alice").propose("concept", "vip", NEW_CONCEPT)["ok"]
    r = gov(root, variant).approve("vip")
    assert r["ok"] is False and r.get("denied"), r
    assert (root / "core/concepts/vip.yaml").exists() and "draft" in (root / "core/concepts/vip.yaml").read_text("utf-8")


def test_zero_width_variant_is_a_different_identity_in_stdio(root):
    """資訊：U+200B 不被 NFKC 去掉，stdio 模式可用 'alice\\u200b' 自核。HTTP 模式身分來自授權檔，不受影響。"""
    write(root, "core/package.yaml", {"approvals_required": 1})
    assert gov(root, "alice").propose("concept", "vip", NEW_CONCEPT)["ok"]
    assert gov(root, "alice​").approve("vip").get("effective") is True


def test_every_co_author_blocked_after_multi_author_edits_and_reset_after_effective(root):
    write(root, "core/package.yaml", {"approvals_required": 2})
    gov(root, "alice").update("intake", {"description": "a"})
    gov(root, "carol").update("intake", {"description": "c"})
    for who in ("alice", "carol", "Carol "):
        r = gov(root, who).approve("intake")
        assert r["ok"] is False and r.get("denied"), (who, r)
    assert gov(root, "bob").approve("intake")["approvals"] == "1/2"
    # 作者不能當第二人
    assert gov(root, "alice").approve("intake")["ok"] is False
    assert gov(root, "erin").approve("intake")["effective"]
    # 生效後：alice 的舊作者身分清掉，可以核可別人的新變更
    gov(root, "bob").update("intake", {"description": "b"})
    assert gov(root, "alice").approve("intake")["approvals"] == "1/2"


def test_revert_author_cannot_approve_revert(root):
    write(root, "core/package.yaml", {"approvals_required": 1})
    gov(root, "carol").update("intake", {"description": "v-new"})
    assert gov(root, "bob").approve("intake")["effective"]
    r = gov(root, "bob").revert("intake", 1)                              # 第 1 版＝baseline
    assert r.get("ok"), r
    assert gov(root, "bob").approve("intake")["ok"] is False
    assert gov(root, "carol").approve("intake")["effective"]


def test_approvers_normalized_and_non_listed_denied(root):
    write(root, "core/package.yaml", {"approvals_required": 1, "approvers": [" ＢＯＢ ", "Erin"]})
    gov(root, "carol").update("intake", {"description": "x"})
    assert gov(root, "alice").approve("intake").get("denied")
    assert gov(root, "erin").approve("intake")["effective"]
    write(root, "core/package.yaml", {"approvals_required": 1, "approvers": []})       # 空名單＝沒人能核可
    gov(root, "carol").update("intake", {"description": "y"})
    assert gov(root, "bob").approve("intake").get("denied")


def test_approver_who_is_author_still_blocked(root):
    write(root, "core/package.yaml", {"approvals_required": 1, "approvers": ["bob"]})
    gov(root, "bob").update("intake", {"description": "bob 自己改"})
    r = gov(root, "bob").approve("intake")
    assert r["ok"] is False and r.get("denied")


def test_require_eval_concept_and_deprecate_paths(root):
    write(root, "core/package.yaml", {"approvals_required": 1, "require_eval": True})
    m = {"name": "全部訂單金額", "source": "db", "definition": "含未確認", "not_": ["營收"], "aggregate": "sum",
         "sql": "SELECT d, amt AS value FROM orders", "examples": [{"question": "q", "correct": "c"}]}
    assert gov(root, "carol").propose("metric", "all_amt", m)["ok"]
    assert gov(root, "bob").approve("all_amt").get("untested")
    assert gov(root, "bob").approve("all_amt")["ok"] is False
    # require_eval: "yes"（字串）不當成 true
    write(root, "core/package.yaml", {"approvals_required": 1, "require_eval": "yes"})
    assert Store(root).packages["core"].require_eval is False


def test_ratio_compare_reports_change_when_only_denominator_changes(root):
    write(root, "core/package.yaml", {"approvals_required": 1})
    gov(root, "carol").update("intake", {"aggregate": "ratio",
                                         "sql": "SELECT d, amt AS value, amt AS denominator FROM orders WHERE ok = 'Y'"})
    assert gov(root, "bob").approve("intake", accept_change=True)["effective"]
    gov(root, "carol").update("intake", {"sql": "SELECT d, amt AS value, amt * 10 AS denominator FROM orders WHERE ok = 'Y'"})
    r = gov(root, "bob").approve("intake")
    assert r.get("needs_ack"), r
    assert r["evaluation"]["result_change"]["before"] == pytest.approx(1.0)
    assert r["evaluation"]["result_change"]["after"] == pytest.approx(0.1)
    gov(root, "carol").update("intake", {"sql": "SELECT d, amt AS value FROM orders WHERE ok = 'Y'"})
    r = gov(root, "bob").approve("intake")                                  # 沒有分母欄：明確報錯，不是悄悄 SUM
    assert r["ok"] is False


# ---------------------------------------------------------------- 跨語意包讀取（imports）

def _sales_server_hook(root: Path, tmp_path: Path):
    from semantic_mcp.governance import Governance as G
    p = _auth(tmp_path / "auth.yaml", [{"name": "sam", "token_sha256": hash_token("t-sam"), "read": ["sales"]}])
    g = G(root, "sales", user=None, eval_file=root.parent / "eval" / "questions.yaml")
    return ToolHook("sales", None, AuthTable.load(p), g)


def test_imported_package_by_id_is_denied(root, tmp_path):
    hook = _sales_server_hook(root, tmp_path)
    for tool, args in [("get", {"id": "core.intake"}), ("get", {"id": "intake"}), ("history", {"id": "intake"}),
                       ("get", {"id": "core.ctype=3"})]:
        out = hook.check(tool, args, "sam")
        assert out and out["denied"], (tool, args)


@pytest.mark.xfail(strict=True, reason="T12V-04：只有 id／doc_id 參數會檢查所屬語意包；compute／list_dimensions 的 metric、"
                   "ratio_to，fanout 的 fn／target 指到沒有讀取權限的 imports 語意包時照樣放行（get 同一物件會被擋）")
@pytest.mark.parametrize("tool,args", [("compute", {"metric": "core.intake"}), ("compute", {"metric": "intake"}),
                                       ("list_dimensions", {"metric": "intake"}),
                                       ("fanout", {"fn": "core.all_orders", "inputs": {}, "target": "orders_by_cust"})])
def test_imported_package_via_metric_or_fn_args_is_denied(root, tmp_path, tool, args):
    hook = _sales_server_hook(root, tmp_path)
    out = hook.check(tool, args, "sam")
    assert out and out["denied"]


# ---------------------------------------------------------------- 驗收題每題 Source；空白起步；文件雜湊

def test_question_with_unknown_source_fails_only_itself_and_approve_names_it(root, tmp_path):
    qs = {**QUESTIONS, "questions": [QUESTIONS["questions"][0], {**QUESTIONS["questions"][1], "source": "nosuch"}]}
    write(tmp_path, "eval/questions.yaml", qs)
    ev = gov(root).evaluate()
    assert ev["passed"] == 1 and any(p.startswith("T02") for p in ev["gold_problems"]), ev
    gov(root, "carol").update("intake", {"description": "x"})
    r = gov(root, "bob").approve("intake")
    assert r["ok"] is False and "T02" in r["error"]


def test_broken_eval_file_does_not_unlock_structural_approval(root, tmp_path):
    write(root, "core/package.yaml", {"approvals_required": 1})
    (tmp_path / "eval/questions.yaml").write_text("questions: [", encoding="utf-8")
    db = Store(root).objects["core.db"].dev_url
    assert gov(root, "carol").propose("source", "crm", {"name": "CRM", "type": "database", "dialect": "sqlite",
                                                        "dev_url": db})["ok"]
    assert gov(root, "bob").approve("crm")["ok"] is False


@pytest.mark.xfail(strict=True, reason="T12V-05：題目檔不存在（例如 SEMANTIC_EVAL 路徑打錯）時，已生效 Source 的修改"
                   "（換 dev_url）也能不跑任何驗收直接核可；空白起步的放寬應只限新物件或真的還沒有題目的語意包")
def test_missing_eval_file_does_not_unlock_update_of_live_source(root, tmp_path):
    write(root, "core/package.yaml", {"approvals_required": 1})
    (tmp_path / "eval/questions.yaml").unlink()
    other = tmp_path / "other.db"
    import sqlite3
    sqlite3.connect(other).close()
    assert gov(root, "carol").update("db", {"dev_url": f"sqlite:///{other}"})["ok"]
    r = gov(root, "bob").approve("db")
    assert r["ok"] is False, r


def test_document_hash_autofill_and_drift_not_silently_rebaselined(root):
    d = root / "core/docs/sop.md"
    d.parent.mkdir(parents=True, exist_ok=True)
    d.write_text("# SOP\n\n## §1\n\nv1\n", encoding="utf-8")
    write(root, "core/package.yaml", {"approvals_required": 1})
    g = gov(root, "carol")
    assert g.propose("document", "sop", {"name": "SOP", "path": "docs/sop.md", "sha256": ""})["ok"]
    h1 = Store(root).objects["core.sop"].sha256
    assert h1 == sha256(d)
    d.write_text("# SOP\n\n## §1\n\nv2 改過\n", encoding="utf-8")
    assert g.update("sop", {"name": "SOP 改名"})["ok"]
    assert Store(root).objects["core.sop"].sha256 == h1                 # 不換 path：保留舊雜湊，改版仍偵測得到
    outside = root / "core/secret.md"
    outside.write_text("x", encoding="utf-8")
    link = root / "core/docs/link.md"
    link.symlink_to(outside)
    assert g.update("sop", {"path": "docs/link.md"}).get("ok") in (True, False)
    assert Store(root).objects["core.sop"].sha256 != sha256(outside)    # docs/ 外的 symlink 目標不讀


def test_structural_untested_flag_on_blank_start(tmp_path):
    root = setup(tmp_path)
    write(tmp_path, "eval/questions.yaml", {"questions": []})
    write(root, "core/package.yaml", {"approvals_required": 1})
    assert gov(root, "carol").propose("codeset", "region", {"name": "地區", "values": [{"code": "N", "label": "北"}]})["ok"]
    r = gov(root, "bob").approve("region")
    assert r.get("effective") and r.get("untested") is True
    assert gov(root, "carol").propose("rule", "r1", {"name": "規則", "statement": "x", "applies_to": ["orders"]})["ok"]
    assert gov(root, "bob").approve("r1")["ok"] is False

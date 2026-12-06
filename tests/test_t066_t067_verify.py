"""T-066（compute 結果快取）／T-067（核可時 EXPLAIN 健檢）獨立驗收（2026-12-06）。

報告：eval/runs/2026-12-06-t066-t067-verify.md。xfail(strict) 的是發現的問題（T66V-n／T67V-n），修好後會變 XPASS 紅燈。
PostgreSQL 的例子用自己建的庫與角色（t6667v_*），做完 DROP；連不上就 skip。
"""
import json
import os
import shutil
import threading
import time
import tracemalloc
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, text

from semantic_mcp import Store, compute_cache
from semantic_mcp.auth import ToolHook
from semantic_mcp.compute import Computer
from semantic_mcp.compute_cache import ComputeCache
from semantic_mcp.sources import RejectedSQL, engine, explain_plan
from test_t012_verify import _auth
from test_t066 import TODAY, USERS, Env

PG_ADMIN = os.environ.get("T067_PG_ADMIN", "postgresql+psycopg://dev:dev@localhost/postgres")


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")
    monkeypatch.delenv("SEMANTIC_COMPUTE_CACHE_TTL_S", raising=False)
    monkeypatch.delenv("SEMANTIC_COMPUTE_CACHE_MAX", raising=False)
    monkeypatch.setenv("SEMANTIC_RATE_LIMIT_PER_MIN", "0")


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def _truth(store: Store, restricted: bool, **kw) -> dict:
    return Computer(store, "s", TODAY, restricted=restricted).compute("amount", **kw)


def _race_swap(env: Env, new_store: Store) -> None:
    """在 compute 已取得 store、還沒讀快取世代的那一刻，另一個執行緒完成核可（governance.reload → Tools.store 換掉）。"""
    orig = env.tools.compute_cache.key
    fired = []

    def key(*a, **k):
        if not fired:
            fired.append(1)
            env.tools.store = new_store
        return orig(*a, **k)
    env.tools.compute_cache.key = key


# ====================================================================== T66V-1 換 Store 與讀世代之間的競態

@pytest.mark.xfail(strict=True, reason="T66V-1：compute 先取 store、get_or_compute 才讀世代；中間換 Store 時舊定義的結果寫進新世代")
def test_t66v1_store_swap_race_serves_old_definition(env, tmp_path):
    new_root = tmp_path / "sem_new"
    shutil.copytree(env.root, new_root)
    p = new_root / "s/metrics/amount.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("l.qty * l.price AS value", "l.qty AS value"), encoding="utf-8")
    new = Store(new_root)
    _race_swap(env, new)
    env.call("ana")                                        # 這次用舊 Store 算（可以接受：開始時還是舊定義）
    out = env.call("ana")                                  # 核可之後的呼叫：應該用新定義
    assert out["rows"] == _truth(new, False)["rows"] == [[7.0]], out


@pytest.mark.xfail(strict=True, reason="T66V-1：核可把欄位改成機密後，business 仍可在 TTL 內拿到未遮罩的舊結果")
def test_t66v1_race_after_marking_confidential_serves_unmasked(env, tmp_path):
    old_root = tmp_path / "sem_old"
    shutil.copytree(env.root, old_root)
    p = old_root / "s/fields/ln_price.yaml"
    p.write_text("\n".join(x for x in p.read_text(encoding="utf-8").splitlines() if "sensitivity" not in x) + "\n",
                 encoding="utf-8")
    old = Store(old_root)
    env.tools.store = old                                  # 核可前：price 不是機密
    new = Store(env.root)                                  # 核可後：price 機密 → business 受最小分組遮罩（D-070）
    before = _truth(old, True, group_by=["cat"])
    after = _truth(new, True, group_by=["cat"])
    assert before != after and after.get("small_groups_masked")
    _race_swap(env, new)
    env.call("biz", group_by=["cat"])
    out = env.call("biz", group_by=["cat"])
    assert out == after, out


# ====================================================================== 身分、權限：check 在快取之前

def _users_with(name: str, **change) -> list[dict]:
    out = []
    for u in USERS:
        if u["name"] == name:
            if change.get("remove"):
                continue
            u = {**u, **{k: v for k, v in change.items() if k != "remove"}}
        out.append(u)
    return out


@pytest.mark.parametrize("change", [
    {"expires": "2020-01-01"},                             # token 到期
    {"remove": True},                                      # 撤銷（從授權檔拿掉）
    {"read": ["other"]},                                   # 讀取權限收回
    {"tools": ["search"]},                                 # tools 白名單拿掉 compute
], ids=["expired", "revoked", "read_removed", "tool_removed"])
def test_access_change_denied_even_if_cached(env, change):
    first = env.call("ana", group_by=["cat"])
    assert "error" not in first
    _auth(env.auth, _users_with("ana", **change))
    out = env.call("ana", group_by=["cat"])
    assert out.get("denied") and "rows" not in out, out
    assert env.tools.compute_cache.hits == 0
    assert env.audit_rows()[-1]["status"] == "denied" and "cache" not in env.audit_rows()[-1]


def test_role_downgrade_same_name_gets_restricted_result(env):
    a = env.call("ana", group_by=["cat"])
    _auth(env.auth, _users_with("ana", role="business"))
    b = env.call("ana", group_by=["cat"])
    assert env.tools.compute_cache.hits == 0
    assert b == _truth(env.tools.store, True, group_by=["cat"]) and b != a


def test_stdio_and_http_summaries_differ(env):
    http = env.hook._cache_caller("ana")
    stdio = ToolHook("s", None, None, env.gov)._cache_caller("ana")
    assert http != stdio and stdio[0] == "stdio" and http[0] == "http"


def test_key_separates_package_today_args_env(env, monkeypatch):
    c = ComputeCache()
    tok = compute_cache.set_caller(("http", "ana", ("x",)))
    try:
        base = c.key("s", TODAY, {"metric": "amount", "period": "2026"})
        assert base != c.key("t", TODAY, {"metric": "amount", "period": "2026"})          # 不同語意包同名指標
        assert base != c.key("s", "2026-12-02", {"metric": "amount", "period": "2026"})   # as_of 跨日
        assert base != c.key("s", TODAY, {"metric": "amount", "period": ["2026"]})        # 等價寫法：不共用（寧可不命中）
        monkeypatch.setenv("SEMANTIC_TODAY", "2026-12-02")
        assert base != c.key("s", TODAY, {"metric": "amount", "period": "2026"})          # 環境變數改了
        assert c.key("s", TODAY, {"metric": object()}) is None                             # 不能 JSON 化：不快取
    finally:
        compute_cache.reset_caller(tok)


# ====================================================================== 稽核

def test_audit_hit_record_has_same_fields_as_miss(env):
    env.call("biz", group_by=["cat"])
    env.call("biz", group_by=["cat"])
    miss, hit = env.audit_rows()
    assert hit.get("cache") == "hit" and "cache" not in miss
    for k in miss:
        if k not in ("ms", "ts", "time", "at"):
            assert hit[k] == miss[k], k
    assert set(hit) - set(miss) == {"cache"}


def test_waiter_on_inflight_is_audited_as_hit(env, monkeypatch):
    orig = Computer.compute

    def slow(self, *a, **k):
        time.sleep(0.4)
        return orig(self, *a, **k)
    monkeypatch.setattr(Computer, "compute", slow)
    outs = []
    env.who = "ana"
    ts = [threading.Thread(target=lambda: outs.append(env.compute_fn("amount"))) for _ in range(3)]
    for t in ts:
        t.start()
        time.sleep(0.05)
    for t in ts:
        t.join(10)
    assert len(outs) == 3 and all(o == outs[0] for o in outs)
    caches = sorted(str(r.get("cache")) for r in env.audit_rows())
    assert caches == ["None", "hit", "hit"], caches


# ====================================================================== T66V-2 資料來源權限收回：TTL 內仍回舊結果（行為釘住）

def test_t66v2_source_access_lost_cached_until_ttl(env, monkeypatch):
    a = env.call("ana", group_by=["cat"])
    env.db.rename(env.db.with_suffix(".gone"))            # 資料來源讀不到（等同權限收回）
    engine.cache_clear()
    assert env.call("ana", group_by=["cat"]) == a          # 命中：仍回舊結果（直到 TTL）
    monkeypatch.setenv("SEMANTIC_COMPUTE_CACHE_TTL_S", "0")
    assert "error" in env.call("ana", group_by=["cat"])    # 關快取：照常回錯誤


@pytest.fixture
def pg_role_db():
    name = f"t6667v_{uuid.uuid4().hex[:8]}"
    role, pw = name + "_r", "pw" + uuid.uuid4().hex[:8]
    try:
        admin = create_engine(PG_ADMIN, isolation_level="AUTOCOMMIT")
        with admin.connect() as con:
            con.execute(text(f"CREATE DATABASE {name}"))
            con.execute(text(f"CREATE ROLE {role} LOGIN PASSWORD '{pw}'"))
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    url = PG_ADMIN.rsplit("/", 1)[0] + "/" + name
    owner = create_engine(url, isolation_level="AUTOCOMMIT")
    with owner.connect() as con:
        con.execute(text("CREATE TABLE ln(ono text, lno text, qty real, price real, cat text)"))
        con.execute(text("INSERT INTO ln VALUES ('O1','1',2,10,'A'),('O1','2',1,10,'B'),('O2','1',4,10,'A')"))
        con.execute(text("CREATE TABLE hdr(ono text, region text)"))
        con.execute(text(f"GRANT CONNECT ON DATABASE {name} TO {role}"))
        con.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
        con.execute(text(f"GRANT SELECT ON ln, hdr TO {role}"))
    role_url = url.replace("dev:dev@", f"{role}:{pw}@")
    try:
        yield role_url, owner, role
    finally:
        engine.cache_clear()
        owner.dispose()
        with admin.connect() as con:
            con.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
            con.execute(text(f"DROP ROLE IF EXISTS {role}"))
        admin.dispose()


def test_t66v2_pg_confidential_column_revoked_cached_until_ttl(tmp_path, pg_role_db, monkeypatch):
    role_url, owner, role = pg_role_db
    env = Env(tmp_path)
    p = env.root / "s/sources/db.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("dialect: sqlite", "dialect: postgresql")
                 .replace(f"sqlite:///{tmp_path / 'r.db'}", role_url), encoding="utf-8")
    env.gov.refresh()
    assert "postgresql" in env.tools.store.objects["s.db"].dev_url
    a = env.call("ana", group_by=["cat"])
    assert a["rows"] == [["A", 60.0], ["B", 10.0]], a
    with owner.connect() as con:                           # DBA 收回機密欄 price 的讀取權
        con.execute(text(f"REVOKE SELECT ON ln FROM {role}"))
        con.execute(text(f"GRANT SELECT (ono, lno, qty, cat) ON ln TO {role}"))
    assert env.call("ana", group_by=["cat"]) == a          # TTL 內：仍回舊結果（命中）
    assert env.audit_rows()[-1].get("cache") == "hit"
    monkeypatch.setenv("SEMANTIC_COMPUTE_CACHE_TTL_S", "0")
    out = env.call("ana", group_by=["cat"])
    assert "error" in out and "rows" not in out, out       # 不走快取：權限不足


# ====================================================================== T66V-3 記憶體上限只算筆數

def _big(i: int) -> dict:
    return {"columns": ["cust", "month", "value"],
            "rows": [[f"C{j:05d}", f"2026-{j % 12 + 1:02d}", float(j + i)] for j in range(10_000)],
            "applied": [], "warnings": []}


@pytest.mark.xfail(strict=True, reason="T66V-3：上限只算筆數（預設 1000），一筆可達 1 萬列（約 2 MB），最壞約 2 GB")
def test_t66v3_cache_memory_bounded_by_bytes():
    c = ComputeCache()
    tok = compute_cache.set_caller(("http", "biz", ("x",)))
    tracemalloc.start()
    try:
        for i in range(20):
            out = c.get_or_compute(c.key("core", TODAY, {"metric": "m", "limit": 10_000, "top": i}),
                                   lambda i=i: _big(i))
            del out
        cur, _ = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        compute_cache.reset_caller(tok)
    assert len(c) == 20
    assert cur < 16e6, f"20 筆就佔 {cur / 1e6:.1f} MB"


# ====================================================================== T-067 EXPLAIN：不執行、不寫、經 guard、不洩漏常數

@pytest.fixture
def pg_db():
    name = f"t6667v_{uuid.uuid4().hex[:8]}"
    try:
        admin = create_engine(PG_ADMIN, isolation_level="AUTOCOMMIT")
        with admin.connect() as con:
            con.execute(text(f"CREATE DATABASE {name}"))
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 連不上：{e}")
    url = PG_ADMIN.rsplit("/", 1)[0] + "/" + name
    owner = create_engine(url, isolation_level="AUTOCOMMIT")
    with owner.connect() as con:
        con.execute(text("CREATE TABLE t(x int, s text)"))
        con.execute(text("INSERT INTO t SELECT g, 'v' || g FROM generate_series(1, 2000) g"))
        con.execute(text("CREATE TABLE wlog(n int)"))
        con.execute(text("CREATE FUNCTION f_write() RETURNS int LANGUAGE plpgsql IMMUTABLE AS "
                         "$$ BEGIN INSERT INTO wlog VALUES (1); RETURN 1; END $$"))
        con.execute(text("CREATE FUNCTION f_raise_imm() RETURNS int LANGUAGE plpgsql IMMUTABLE AS "
                         "$$ BEGIN RAISE EXCEPTION 'planner-called'; END $$"))
        con.execute(text("CREATE FUNCTION f_raise_vol() RETURNS int LANGUAGE plpgsql VOLATILE AS "
                         "$$ BEGIN RAISE EXCEPTION 'executed'; END $$"))
        con.execute(text("ANALYZE"))
    os.environ.setdefault("SEMANTIC_ALLOW_SUPERUSER", "1")
    try:
        yield url, owner
    finally:
        engine.cache_clear()
        owner.dispose()
        with admin.connect() as con:
            con.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        admin.dispose()


def _capture(url: str) -> list[str]:
    sent: list[str] = []
    event.listen(engine(url), "before_cursor_execute", lambda c, cur, st, *a: sent.append(st))
    return sent


def test_t67_volatile_and_division_not_executed(pg_db):
    url, _ = pg_db
    sent = _capture(url)
    assert explain_plan(url, "SELECT x FROM t WHERE x = f_raise_vol()") is not None     # 執行就會丟 'executed'
    assert explain_plan(url, "SELECT x / 0 FROM t WHERE s = 'a'") is not None
    ex = [s for s in sent if "EXPLAIN" in s]
    assert ex and all(s.startswith("EXPLAIN (FORMAT JSON)\n") and "ANALYZE" not in s.split("\n", 1)[0] for s in ex)
    assert all(sent[i - 1].strip() == "SET TRANSACTION READ ONLY" for i, s in enumerate(sent) if "EXPLAIN" in s)


def test_t67v1_immutable_function_evaluated_at_plan_time_but_cannot_write(pg_db):
    """T67V-1（資訊）：PG 規劃時會先算 IMMUTABLE 函式（常數摺疊），EXPLAIN 不是「完全不執行」；寫入被唯讀交易擋下。"""
    url, owner = pg_db
    with pytest.raises(Exception) as e:
        explain_plan(url, "SELECT x FROM t WHERE x = f_raise_imm()")
    assert "planner-called" in str(e.value)
    with pytest.raises(Exception) as e2:
        explain_plan(url, "SELECT x FROM t WHERE x = f_write()")
    assert "f_write" in str(e2.value)                       # PG 本身禁止非 VOLATILE 函式寫入；唯讀交易是第二道
    with owner.connect() as con:
        assert con.execute(text("SELECT count(*) FROM wlog")).scalar() == 0


@pytest.mark.parametrize("sql", [
    "WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d",
    "SELECT 1; EXPLAIN ANALYZE DELETE FROM t",
    "EXPLAIN ANALYZE SELECT * FROM t",
    "SELECT pg_sleep(3)",
    "SELECT pg_read_file('/etc/passwd')",
    "SELECT * FROM t /* */; DELETE FROM t",
])
def test_t67_guard_rejects_before_any_explain(pg_db, sql):
    url, owner = pg_db
    sent = _capture(url)
    with pytest.raises(RejectedSQL):
        explain_plan(url, sql)
    assert not any("EXPLAIN" in s for s in sent)
    with owner.connect() as con:
        assert con.execute(text("SELECT count(*) FROM t")).scalar() == 2000


def test_t67_pg_for_update_passes_guard_but_explain_takes_no_lock(pg_db):
    """PG 的 FOR UPDATE 依設計交給唯讀交易擋（guard 只擋其他方言）；EXPLAIN 只出計畫，不拿列鎖。"""
    url, owner = pg_db
    assert explain_plan(url, "SELECT * FROM t FOR UPDATE") is not None
    with owner.connect() as con:
        assert con.execute(text("SELECT count(*) FROM pg_locks WHERE locktype = 'tuple'")).scalar() == 0


def test_t67_materialized_cte_plan_only(pg_db):
    url, owner = pg_db
    out = explain_plan(url, "WITH a AS MATERIALIZED (SELECT x FROM t WHERE x = f_raise_vol()) SELECT * FROM a")
    assert out is not None


def test_t67_plan_does_not_carry_constants_or_params(pg_db):
    url, _ = pg_db
    sql = "SELECT x FROM t WHERE s = 'S3CRETLIT' AND x > :p AND s <> :q"
    out = explain_plan(url, sql, {"p": 424242, "q": "S3CRETPARAM"})
    blob = json.dumps(out, ensure_ascii=False)
    assert "S3CRET" not in blob and "424242" not in blob, blob
    from semantic_mcp.perf import analyze, describe
    found = analyze(url, sql, {"p": 424242, "q": "S3CRETPARAM"}, dialect="postgresql", min_rows_=1)
    text_ = json.dumps(found, ensure_ascii=False) + "".join(describe(f) for f in found)
    assert "S3CRET" not in text_ and "424242" not in text_, text_


# ====================================================================== T-067 不影響核可結果

def test_t67_perf_crash_does_not_change_approve(tmp_path, monkeypatch):
    from test_governance import as_user, gov, setup
    import semantic_mcp.governance as G
    res = {}
    for flag in ("ok", "boom"):
        (tmp_path / flag).mkdir()
        root = setup(tmp_path / flag)
        if flag == "boom":
            def boom(*a, **k):
                raise RuntimeError("explain exploded")
            monkeypatch.setattr(G, "perf_warnings", boom)
        else:
            monkeypatch.setattr(G, "perf_warnings", lambda *a, **k: [])
        gov(root, "carol").update("orders_by_cust", {"description": "新說明"})
        r1 = gov(root, "alice").approve("orders_by_cust")
        r2 = as_user(gov(root, "alice"), "bob").approve("orders_by_cust")
        res[flag] = (r1, r2)
    for a, b in zip(res["ok"], res["boom"]):
        assert {k: v for k, v in b.items() if k != "perf_warnings"} == a
    assert res["boom"][1]["ok"] and res["boom"][1]["effective"]
    assert res["boom"][1]["perf_warnings"] and "效能健檢沒跑完" in res["boom"][1]["perf_warnings"][0]


@pytest.mark.xfail(strict=True, reason="T67V-2：健檢放在「磁碟沒被改過」檢查之後、寫入之前；健檢期間（最長約 35 秒）的手動修改被默默丟掉")
def test_t67v2_draft_edited_during_perf_is_not_lost(tmp_path, monkeypatch):
    from test_governance import as_user, gov, setup
    import semantic_mcp.governance as G
    root = setup(tmp_path)
    gov(root, "carol").update("orders_by_cust", {"description": "新說明"})
    assert gov(root, "alice").approve("orders_by_cust")["ok"]
    g = as_user(gov(root, "alice"), "bob")
    draft = g._draft_path("core.orders_by_cust")
    assert draft.exists()

    def edit(*a, **k):                                     # 健檢（EXPLAIN）期間，有人沒走鎖直接改了草稿
        draft.write_text(draft.read_text(encoding="utf-8").replace("新說明", "又改過的說明"), encoding="utf-8")
        return []
    monkeypatch.setattr(G, "perf_warnings", edit)
    out = g.approve("orders_by_cust")
    assert out.get("stale") and not out.get("ok"), out

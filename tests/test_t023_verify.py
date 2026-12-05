"""T-023 獨立驗收（verifier，非實作者）：D-069 核可／evaluate 走 compute 連線、D-070 最小分組、D-071 規則覆蓋範圍、
fly check 納入 examples。真問題以 xfail(strict=True, reason="T23V-n ...") 標記；其餘是通過的對抗測試。

報告：eval/runs/2026-12-05-t023-verify.md。PostgreSQL erp_mock 只讀（連不上就 skip）。
"""
import json
import shutil
from pathlib import Path

import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp import evaluation
from semantic_mcp.auth import User
from semantic_mcp.compute import MASK, Computer
from semantic_mcp.meta import iter_executables
from semantic_mcp.sources import run
from test_store import write
from test_t023 import AMOUNT_SQL, META, OK, _db, _g, _gov_store, _k_store, rows

ROOT = Path(__file__).resolve().parent.parent
NOV, OCT = "2026-11", "2026-10"
PG = "postgresql+psycopg://dev:dev@localhost/erp_mock"


@pytest.fixture
def dev(monkeypatch):
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "1")


def _pg_ok() -> bool:
    try:
        run(PG, "SELECT 1")
        return True
    except Exception:  # noqa: BLE001
        return False


def C(s, restricted=True):
    return Computer(s, "s", today="2026-12-01", restricted=restricted)


# ====================================================================== D-070 對抗：各路徑都不能拿到小組值

def test_ratio_sensitive_numerator_masks(tmp_path, dev):
    """分子讀機密（amount ÷ qty）：B 組 1 列 → 分子、分母、值全遮。"""
    out = C(_k_store(tmp_path)).compute("amount", period=NOV, group_by=["cat"], ratio_to="qty")
    got = {r[0]: r[1:] for r in rows(out)}
    assert got["B"] == [MASK, MASK, MASK]
    assert got["A"] == [30.0, 3.0, 10.0]
    assert not any(c.startswith("__rows_") for c in out["columns"])


def test_ratio_plus_compare_masks_all_value_columns(tmp_path, dev):
    out = C(_k_store(tmp_path)).compute("qty", period=NOV, compare=OCT, group_by=["cat"], ratio_to="amount")
    assert out["columns"] == ["cat", "numerator", "denominator", "value", "compare_value", "diff", "growth"]
    got = {r[0]: r[1:] for r in rows(out)}
    assert got["B"] == [MASK] * 6
    assert got["C"] == [None, None, None, MASK, None, None]      # 本期沒資料（空值無可洩漏），比較期 1 列 → 遮
    assert MASK not in got["A"]


def test_compare_fill_zero_masks_group_small_only_in_compare_period(tmp_path, dev):
    out = C(_k_store(tmp_path)).compute("amount", period=NOV, compare=OCT, group_by=["cat"], fill_zero=True)
    got = {r[0]: r[1:] for r in rows(out)}
    assert got["C"] == [MASK] * 4            # 本期 0 列、比較期 1 列（O8 70）：compare_value 不能露
    assert got["B"] == [MASK] * 4


def test_top_asc_and_compare_masks(tmp_path, dev):
    out = C(_k_store(tmp_path)).compute("amount", period=NOV, compare=OCT, group_by=["cat"], top=3, order="asc")
    for r in rows(out):
        if r[0] in ("B", "C"):
            assert r[1:5] == [MASK] * 4, r


def test_order_by_value_masks(tmp_path, dev):
    out = C(_k_store(tmp_path)).compute("amount", period=NOV, group_by=["cat"], order="desc")
    assert {r[0]: r[1] for r in rows(out)}["B"] == MASK


def test_time_split_masks_small_days(tmp_path, dev):
    """依日分組：每天只有 1 列 → 全遮（期間切細不能繞過）。"""
    out = C(_k_store(tmp_path)).compute("amount", period=NOV, group_by=["day"])
    assert rows(out) and all(r[1] == MASK for r in rows(out))


def test_group_by_combo_masks(tmp_path, dev):
    out = C(_k_store(tmp_path)).compute("amount", period=OCT, group_by=["cat", "month"])
    got = {r[0]: r[2] for r in rows(out)}
    assert got["C"] == MASK and got["A"] == 60.0 and got["B"] == 90.0


def test_filter_in_list_narrowing(tmp_path, dev):
    out = C(_k_store(tmp_path)).compute("amount", period=OCT, filters={"cat": ["C"]})
    assert rows(out) == [[MASK]]


def test_each_metric_uses_its_own_source_threshold(tmp_path, dev):
    """同一資料庫兩個 Source（門檻 3 與 4）：分母 Source 的門檻較嚴 → A 組（3 列）因分母不足 4 遮。"""
    s = _k_store(tmp_path)
    r = s.root
    db = s.objects["s.db"].dev_url
    write(r, "s/sources/db2.yaml", {"name": "db2", "type": "database", "dialect": "sqlite", "dev_url": db,
                                    "min_group_rows": 4, **OK})
    write(r, "s/tables/ln2.yaml", {"name": "單身2", "source": "db2", "physical": "ln", "grain": "一行",
                                   "keys": ["ono", "lno"], **OK})
    write(r, "s/fields/ln2_d.yaml", {"name": "日期2", "table": "ln2", "column": "d", "meaning": "m",
                                     "semantic_type": "ymd", **OK})
    write(r, "s/fields/ln2_price.yaml", {"name": "單價2", "table": "ln2", "column": "price", "meaning": "m",
                                         "sensitivity": "confidential", **OK})
    write(r, "s/metrics/amount2.yaml", {
        "name": "金額2", "source": "db2", "uses": ["ln2"], "time_field": "ln2_d",
        "sql": "SELECT l.ono, l.d, l.cat, l.qty * l.price AS value FROM ln l",
        "outputs": [{"column": "ono", "type": "oid"}, {"column": "d", "type": "ymd"}, {"column": "cat"},
                    {"column": "value"}], **META})
    s = Store(r)
    assert s.errors() == [], s.errors()
    got = {x[0]: x[1:] for x in rows(C(s).compute("amount", period=NOV, group_by=["cat"], ratio_to="amount2"))}
    assert got["A"] == [MASK] * 3


def test_unrestricted_never_masked_on_any_path(tmp_path, dev):
    c = C(_k_store(tmp_path), restricted=False)
    for kw in ({"ratio_to": "qty"}, {"compare": OCT}, {"compare": OCT, "fill_zero": True}, {"top": 2},
               {"filters": {"cat": "B"}}):
        out = c.compute("amount", period=NOV, group_by=["cat"], **kw)
        assert MASK not in json.dumps(rows(out), ensure_ascii=False), kw
        assert "__rows_" not in out["sql"] and "warnings" not in out


def test_non_sensitive_metrics_never_masked(tmp_path, dev):
    c = C(_k_store(tmp_path))
    out = c.compute("qty", period=NOV, compare=OCT, group_by=["cat"], fill_zero=True)
    assert MASK not in json.dumps(rows(out)) and "__rows_" not in out["sql"]


def test_rank_order_of_masked_groups_still_reveals_ordering(tmp_path, dev):
    """D-073 不採納 B4（→ T-024）：目前小組仍參與排名，rank 洩漏大小順序。記錄現況，不計入本次問題。"""
    out = C(_k_store(tmp_path)).compute("amount", period=NOV, group_by=["cat"], top=5)
    assert {r[0]: r[2] for r in rows(out)} == {"B": 1, "A": 2}      # B（50，被遮）排在 A（30）前


def test_complement_differencing_is_residual_risk(tmp_path, dev):
    """D-072 接受的殘餘風險：整體（4 列）－ A 組（3 列）＝ 被遮的 B 組。記錄，不計入。"""
    c = C(_k_store(tmp_path))
    total = rows(c.compute("amount", period=NOV))[0][0]
    a = {r[0]: r[1] for r in rows(c.compute("amount", period=NOV, group_by=["cat"]))}["A"]
    assert total - a == 50.0


LINES_ONE_ENTITY = """
    create table ln(ono text, lno text, d text, qty real, price real, cat text);
    insert into ln values
      ('O1','1','2026-11-03',1,11,'A'),('O1','2','2026-11-04',1,12,'A'),('O1','3','2026-11-05',1,13,'A'),
      ('O2','1','2026-11-03',1,10,'B'),('O3','1','2026-11-04',1,10,'B'),('O4','1','2026-11-05',1,10,'B');
"""


def test_threshold_counts_rows_not_entities(tmp_path, dev):
    """T23V-4（設計缺口，記錄現況）：門檻數的是明細列，不是實體。A 組 3 列全屬同一張單 O1 → 不遮，
    值＝O1 的單據金額。D-072 說 T22V-1（客戶名稱等一對一屬性）由 D-070 處理，只在該客戶明細少於門檻時成立。"""
    s = _k_store(tmp_path)
    con_path = Path(s.objects["s.db"].dev_url[len("sqlite:///"):])
    con_path.unlink()
    _db(con_path, LINES_ONE_ENTITY)
    got = {r[0]: r[1] for r in rows(C(s).compute("amount", period=NOV, group_by=["cat"]))}
    assert got["A"] == 36.0          # 單一實體（O1）的金額照樣回傳


@pytest.mark.skipif(not _pg_ok(), reason="PostgreSQL mock 沒有啟動")
def test_pg_compare_and_ratio_masking(tmp_path, dev):
    """erp_mock 只讀：依 td016 分組＋門檻 100，'y'（79 列）在 compare／fill_zero 下都遮。"""
    from test_t023 import _pg_store
    s = _pg_store(tmp_path, 100)
    out = Computer(s, "s", today="2026-12-01", restricted=True).compute("line_amount", group_by=["closed"],
                                                                        order="asc")
    got = {r[0]: r[1] for r in rows(out)}
    assert got["y"] == MASK and got["N"] != MASK


# ====================================================================== D-069 對抗

def test_business_cannot_call_evaluate_or_approve():
    u = User(name="b", token_sha256="0" * 64, read=("*",), approve=("*",), role="business")
    assert not u.allows("evaluate") and not u.allows("approve") and not u.allows("profile")


def test_check_sql_function_still_uses_restricted_connection():
    """B1：函式 SQL 仍走受限連線（只有 metric／concept 走 compute）。"""
    from semantic_mcp.check import COMPUTE_KINDS
    assert set(COMPUTE_KINDS) == {"metric", "concept"}


def test_approve_fails_closed_when_compute_unreachable(tmp_path, dev, monkeypatch):
    """compute 連線連不上 → 核可拒絕（不退回受限連線，也不跳過驗收）。"""
    r = _gov_store(tmp_path, monkeypatch)
    assert _g(r, "alice").update("amount", {"definition": "改"})["ok"]
    monkeypatch.setenv("T23_COMPUTE_URL", f"sqlite:///{tmp_path}/nodir/x.db")
    out = _g(r, "bob").approve("amount")
    assert out["ok"] is False and "連不上" in out["error"], out


def test_approve_regression_blocked_when_new_sql_fails_on_compute(tmp_path, dev, monkeypatch):
    """草稿 SQL 在 compute 連線上執行失敗 → 草稿存不進去（驗證沒過），自然也核可不了。"""
    r = _gov_store(tmp_path, monkeypatch)
    res = _g(r, "alice").update("amount", {"sql": AMOUNT_SQL.replace("l.price", "l.pricex")})
    assert res.get("ok") is False and res.get("errors"), res


def test_history_exposes_compute_result_change_to_business(tmp_path, dev, monkeypatch):
    """T23V-3（低，記錄現況）：核可時 result_change 的前後值（compute 連線算的整體彙總）寫進 history；
    business 角色可以呼叫 history。草稿 SQL 即使從未生效（2 人核可只核了 1 人），值也留在 history。"""
    r = _gov_store(tmp_path, monkeypatch)
    pkg = yaml.safe_load((r / "s/package.yaml").read_text(encoding="utf-8"))
    write(r, "s/package.yaml", {**pkg, "approvals_required": 2})
    sql = AMOUNT_SQL + " WHERE l.ono = 'O2'"               # 只看一張單
    assert _g(r, "alice").update("amount", {"sql": sql})["ok"]
    out = _g(r, "bob").approve("amount", accept_change=True)
    assert out["ok"] is True and out["effective"] is False, out
    h = _g(r, "carol").history("amount")
    changes = [e["evaluation"]["result_change"] for e in h["entries"] if "result_change" in e.get("evaluation", {})]
    assert changes and changes[-1]["after"] == 40          # O2 單的金額（compute 連線讀 price 算出）
    assert User(name="b", token_sha256="0" * 64, read=("*",), role="business").allows("history")


@pytest.mark.xfail(strict=True, reason="T23V-1 export 的 connection.txt／schema.sql 改用 compute 連線（D-069 改 _url 的副作用）")
def test_export_does_not_hand_out_compute_connection(tmp_path, dev, monkeypatch):
    """T23V-1：D-069 把 evaluation._url 改成 compute_url_for，export 的 connection.txt 與 schema.sql 因此
    改用 compute（讀得到機密欄位）的連線字串——作答 agent 拿到高權限帳密。"""
    r = _gov_store(tmp_path, monkeypatch)
    import os
    out = tmp_path / "exp"
    evaluation.export(Store(r), tmp_path / "eval/questions.yaml", out, with_semantics=False)
    assert (out / "connection.txt").read_text().strip() != os.environ["T23_COMPUTE_URL"]


@pytest.mark.xfail(strict=True, reason="T23V-1 score 把作答 agent 的 SQL 跑在 compute 連線（D-069 改 question_url 的副作用）")
def test_score_runs_answers_on_restricted_connection(tmp_path, dev, monkeypatch, capsys):
    """T23V-1：score（評作答 agent 的 SQL）改走 compute 連線：作答 SQL 讀得到受限角色讀不到的 price。"""
    r = _gov_store(tmp_path, monkeypatch)
    ans = tmp_path / "ans.json"
    ans.write_text(json.dumps({"Q1": "SELECT SUM(qty * price) AS v FROM ln"}), encoding="utf-8")
    evaluation.score(Store(r), tmp_path / "eval/questions.yaml", ans)
    assert "答對 0/1" in capsys.readouterr().out     # 受限連線沒有 price 欄 → 應該答錯（SQL 錯誤）


@pytest.mark.skipif(not _pg_ok(), reason="PostgreSQL mock 沒有啟動")
@pytest.mark.xfail(strict=True, reason="T23V-2 check_questions 的 gold／naive 錯誤不經 safe_error，compute 連線帶出機密值")
def test_evaluate_gold_error_goes_through_safe_error(tmp_path, dev):
    """T23V-2：check_questions 的 gold／naive 錯誤用 str(e) 第一行（不經 safe_error），
    D-069 後跑在 compute 連線 → 錯誤訊息可帶出機密值（例：轉型失敗時的欄位值）。evaluate 給 analyst 看得到。"""
    from semantic_mcp.governance import Governance
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/erp.yaml", {"name": "erp", "type": "database", "dialect": "postgresql", "dev_url": PG, **OK})
    write(r, "s/tables/copma.yaml", {"name": "客戶", "source": "erp", "physical": "copma", "grain": "一個客戶",
                                     "keys": ["ma001"], **OK})
    write(tmp_path, "eval/questions.yaml", {"questions": [{
        "id": "Q1", "question": "q", "uses": ["copma"],
        "gold": "SELECT CAST(ma002 AS integer) AS v FROM copma", "naive": "SELECT 1 AS v"}]})
    ev = Governance(r, "s", user="ann", eval_file=tmp_path / "eval/questions.yaml").evaluate()
    text = json.dumps(ev, ensure_ascii=False)
    assert "客戶0" not in text, text


# ====================================================================== D-071 對抗

def _rule_store(tmp_path: Path, own_sql: str, physical: str = "ch_dan", applies_to=("ship",),
                uses=("ret", "ship")) -> Store:
    r = tmp_path / "sem"
    write(r, "s/package.yaml", {"description": "x"})
    write(r, "s/sources/a.yaml", {"name": "a", "type": "database", "dialect": "sqlite", "dev_url": "sqlite://", **OK})
    write(r, "s/tables/ship.yaml", {"name": "出貨", "source": "a", "physical": physical, "grain": "一張", **OK})
    write(r, "s/tables/ret.yaml", {"name": "退貨", "source": "a", "physical": "kh_th", "grain": "一張", **OK})
    write(r, "s/fields/ship_lx.yaml", {"name": "類別", "table": "ship", "column": "ch_lx", "meaning": "m", **OK})
    write(r, "s/rules/no_sample.yaml", {"name": "不含樣品", "statement": "s", "applies_to": list(applies_to),
                                        "sql_any": ["ch_lx = 'N'"], **OK})
    write(r, "s/concepts/c.yaml", {"name": "概念", "source": "a", "uses": list(uses), "sql": own_sql,
                                   "definition": "d", "not_": ["x"], "examples": [{"question": "q", "correct": "c"}],
                                   **OK})
    return Store(r)


def _flagged(s: Store) -> bool:
    return any("c.yaml" in str(e) and "no_sample" in str(e) for e in s.errors())


@pytest.mark.parametrize("sql", [
    "SELECT * FROM CH_DAN",
    'SELECT * FROM "ch_dan" x',
    "SELECT * FROM main.ch_dan",
    "SELECT * FROM [ch_dan]",
    "WITH x AS (SELECT * FROM ch_dan) SELECT * FROM x",
    "SELECT * FROM kh_th WHERE lot IN (SELECT lot FROM ch_dan)",
    "SELECT * FROM kh_th k, ch_dan",
    "SELECT * FROM kh_th k JOIN (SELECT * FROM ch_dan) s ON 1=1",
])
def test_direct_reads_in_any_form_still_flagged(tmp_path, sql):
    assert _flagged(_rule_store(tmp_path, sql))


def test_quoted_schema_physical_name(tmp_path):
    assert _flagged(_rule_store(tmp_path, 'SELECT * FROM "erp"."ch_dan"', physical='"erp"."ch_dan"'))


def test_rule_on_field_targets_its_table(tmp_path):
    """規則掛在欄位上：約束的表＝欄位所在表。（物件要 uses 那個欄位才在規則範圍內——T-023 前就是如此。）"""
    kw = {"applies_to": ("ship_lx",), "uses": ("ret", "ship_lx")}
    assert _flagged(_rule_store(tmp_path / "a", "SELECT * FROM ch_dan", **kw))
    assert not _flagged(_rule_store(tmp_path / "b", "SELECT * FROM kh_th", **kw))


def test_name_only_in_comment_or_prefix_not_flagged(tmp_path):
    assert not _flagged(_rule_store(tmp_path / "a", "-- ch_dan\nSELECT * FROM kh_th /* ch_dan */"))
    assert not _flagged(_rule_store(tmp_path / "b", "SELECT * FROM ch_dan_hist"))


def test_db_view_over_constrained_table_escapes(tmp_path):
    """記錄現況（低，D-071 定義內）：物件 uses 宣告了 ship，但 SQL 讀的是資料庫 view（v_ch_dan）→ 不再要求條件
    （D-071 前會要求）。啟發式只認實體表名；view／synonym／表值函式都看不到。"""
    assert not _flagged(_rule_store(tmp_path, "SELECT * FROM v_ship_all"))


def _mutate(src_root: Path, tmp: Path, rel: str, old: str, new: str) -> Store:
    dst = tmp / "copy"
    shutil.copytree(src_root, dst)
    p = dst / rel
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert old in data["sql"], (rel, old)
    data["sql"] = data["sql"].replace(old, new)
    p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return Store(dst)


@pytest.mark.parametrize("root,rel,old,obj,rule", [
    ("semantics", "core/metrics/order_count.yaml", "o.tc001 = '220'", "order_count", "exclude_samples"),
    ("examples/clinic/semantics", "clinic/metrics/copay_revenue.yaml", "COALESCE(p.PTFG,'') <> 'T'", "copay_revenue",
     "exclude_test_patients"),
    ("examples/factory/semantics", "factory/concepts/final_inspection.yaml", "jy_lx = 'FQC'", "final_inspection",
     "fqc_only"),
    ("examples/saas/semantics", "saas/metrics/card_first_attempts.yaml", "'succeeded', 'refunded', 'disputed'",
     "card_first_attempts", "successful_payment_statuses"),
])
def test_packages_still_flag_real_omission(tmp_path, root, rel, old, obj, rule):
    """各語意包：直接讀約束表、但不在 applies_to 的物件，拿掉條件後仍報錯（D-071 沒有放掉真的遺漏）。"""
    assert Store(ROOT / root).errors() == []
    s = _mutate(ROOT / root, tmp_path, rel, old, "1 = 1" if "=" in old else "xxx")
    errs = [str(e) for e in s.errors()]
    assert any(obj in e and rule in e for e in errs), errs


def test_d071_only_drops_factory_ppm_across_packages():
    """所有語意包中，D-071 放掉的（物件, 規則）配對只有工廠的 kpi_return_ppm × sample_shipment_excluded。"""
    dropped = []
    for root in ["semantics", "examples/clinic/semantics", "examples/factory/semantics", "examples/saas/semantics"]:
        s = Store(ROOT / root)
        for full, o in s.objects.items():
            if not getattr(o, "accepts_rules", False) or o.status == "deprecated":
                continue
            if not list(iter_executables(o)):
                continue
            for r in s.rules_for(full):
                if s.objects[r].sql_any and not s.rule_binds_sql(full, r):
                    dropped.append((full, r))
    assert dropped == [("factory.kpi_return_ppm", "factory.sample_shipment_excluded")]


def test_fly_check_runs_all_example_packages():
    cmd = json.loads((ROOT / ".flywheel/project.json").read_text(encoding="utf-8"))["commands"]["check"]
    parts = cmd.split("&&")
    assert len([p for p in parts if "semantic_mcp check" in p]) == 4
    for d in ("clinic", "factory", "saas"):
        assert any(f"--semantics examples/{d}/semantics --eval examples/{d}/eval/expert.yaml" in p for p in parts)
    assert "pytest" in parts[-1]

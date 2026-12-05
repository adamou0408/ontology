"""T-002 獨立驗收找到的漏洞：每一條都寫成會失敗的測試，修好後保持綠燈，防止回歸。"""
import sqlite3

import pytest
import yaml

from semantic_mcp import Store
from semantic_mcp.sources import RejectedSQL, guard, run

from test_store import base, msgs, write


# ---- 1. 唯讀：語法層與連線層

@pytest.mark.parametrize("sql", [
    "select 1; drop table t", "pragma query_only = off", "commit", "vacuum into 'x.db'", "attach 'x.db' as y",
    "delete from t", "select 1; commit; delete from t", "insert into t select 1", "select * into x from t",
    "create table pwned(x int)", "set transaction read write", "update t set a = 1",
])
def test_guard_rejects_anything_but_one_select(sql):
    with pytest.raises(RejectedSQL):
        guard(sql)


@pytest.mark.parametrize("sql", ["with a as (select 1) select * from a;", "select 1 union all select 2",
                                 "select * from t where a in :ids -- 註解"])
def test_guard_allows_single_read(sql):
    guard(sql)


def test_sqlite_is_opened_read_only_even_if_guard_were_bypassed(tmp_path):
    db = tmp_path / "t.db"
    con = sqlite3.connect(db)
    con.execute("create table t(a)")
    con.commit()
    con.close()
    from semantic_mcp.sources import engine
    from sqlalchemy import text
    with engine(f"sqlite:///{db}").connect() as c, pytest.raises(Exception):
        c.execute(text("drop table t"))
    assert sqlite3.connect(db).execute("select name from sqlite_master").fetchall() == [("t",)]


def test_limit_zero_fetches_nothing(tmp_path):
    db = tmp_path / "t.db"
    con = sqlite3.connect(db)
    con.execute("create table t(a)")
    con.executemany("insert into t values (?)", [(i,) for i in range(50)])
    con.commit()
    assert run(f"sqlite:///{db}", "select a from t", limit=0)[1] == []


def test_check_reports_write_as_rejected(tmp_path):
    db = tmp_path / "t.db"
    sqlite3.connect(db).execute("create table t(a)")
    write(tmp_path / "sem", "core/sources/db.yaml", {"name": "DB", "type": "database", "dialect": "sqlite", "dev_url": f"sqlite:///{db}"})
    write(tmp_path / "sem", "core/types/x.yaml", {"name": "X", "examples": ["1"]})
    write(tmp_path / "sem", "core/functions/bad.yaml", {"name": "壞", "source": "db", "params": [{"name": "p", "type": "x"}],
                                                       "sql": "drop table t"})
    from semantic_mcp.check import check_sql
    probs = [str(p) for p in check_sql(Store(tmp_path / "sem"))]
    assert any("被拒絕" in p for p in probs)
    assert sqlite3.connect(db).execute("select name from sqlite_master").fetchall() == [("t",)]


# ---- 2. 共通規則展開

def test_rules_expand_through_two_levels_but_not_through_rules(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/rules/dates.yaml", {"name": "日期字串", "statement": "x", "applies_to": ["orders"], "status": "approved"})
    write(tmp_path, "core/concepts/c.yaml", {"name": "概念", "uses": ["intake"]})
    s = Store(tmp_path)
    assert set(s.rules_for("core.c")) == {"core.confirmed", "core.dates"}
    write(tmp_path, "core/metrics/other.yaml", {"name": "別的", "source": "db", "uses": ["confirmed"]})
    s = Store(tmp_path)
    assert s.rules_for("core.other") == ["core.confirmed"]          # 直接寫在 uses 的規則一定套用
    assert "core.intake" not in s.closure("core.other")             # 不經由規則的 applies_to 擴散


def test_draft_rules_and_rule_itself_are_not_applied(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/rules/d.yaml", {"name": "草稿規則", "statement": "x", "applies_to": ["orders"]})
    s = Store(tmp_path)
    assert "core.d" not in s.rules_for("core.intake")
    assert s.rules_for("core.confirmed") == []
    with pytest.raises(KeyError):
        s.rules_for("core.nope")


def test_rule_text_and_sql_cannot_diverge(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/rules/confirmed.yaml", {"name": "只算已確認", "statement": "確認碼 Y", "applies_to": ["orders"],
                                                  "status": "approved", "sql_any": ["tc027 = 'Y'"]})
    write(tmp_path, "core/metrics/intake.yaml", {"name": "接單金額", "source": "db", "uses": ["orders"], "sql": "SELECT tc029 AS value FROM coptc"})
    assert "SQL 裡沒有它要求的條件" in msgs(Store(tmp_path))
    write(tmp_path, "core/metrics/intake.yaml", {"name": "接單金額", "source": "db", "uses": ["orders"],
                                                 "sql": "SELECT o.tc029 AS value FROM coptc o WHERE o.TC027 =  'Y'"})
    assert "SQL 裡沒有" not in msgs(Store(tmp_path))


# ---- 3. 參照可見範圍、replaced_by

def test_full_name_reference_must_be_visible(tmp_path):
    base(tmp_path)
    write(tmp_path, "hr/package.yaml", {"imports": []})
    write(tmp_path, "hr/metrics/x.yaml", {"name": "X", "source": "core.db"})
    assert "不在這個語意包引用的範圍內" in msgs(Store(tmp_path))


@pytest.mark.parametrize("data,expect", [
    ({"name": "A", "source": "db", "status": "deprecated", "replaced_by": "a"}, "不能指向自己"),
    ({"name": "A", "source": "db", "status": "deprecated", "replaced_by": "db"}, "必須是同一種物件"),
])
def test_replaced_by_self_or_wrong_kind(tmp_path, data, expect):
    base(tmp_path)
    write(tmp_path, "core/metrics/a.yaml", data)
    assert expect in msgs(Store(tmp_path))


def test_replaced_by_cycle(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/metrics/a.yaml", {"name": "A", "source": "db", "status": "deprecated", "replaced_by": "b"})
    write(tmp_path, "core/metrics/b.yaml", {"name": "B", "source": "db", "status": "deprecated", "replaced_by": "a"})
    assert "形成循環" in msgs(Store(tmp_path))


# ---- 4. 名稱正規化、空格、代碼表

@pytest.mark.parametrize("a,b", [("Net  Sales", "Net Sales"), ("ＧＭＶ", "GMV"), ("營​收", "營收"), (" 營收 ", "營收")])
def test_alias_variants_collide(tmp_path, a, b):
    base(tmp_path)
    write(tmp_path, "core/metrics/m1.yaml", {"name": a, "source": "db"})
    write(tmp_path, "core/metrics/m2.yaml", {"name": b, "source": "db"})
    assert "同時是" in msgs(Store(tmp_path))


def test_no_self_collision(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/metrics/m.yaml", {"name": "GMV", "aliases": ["gmv", "GMV"], "source": "db"})
    assert Store(tmp_path).errors() == []


@pytest.mark.parametrize("field,value", [("definition", "   "), ("not_", [""]), ("examples", [{"question": "", "correct": ""}])])
def test_blank_values_count_as_gaps(tmp_path, field, value):
    base(tmp_path)
    good = {"name": "M", "source": "db", "status": "approved", "definition": "d", "not_": ["x"], "sql": "SELECT 1 AS value",
            "examples": [{"question": "q", "correct": "c"}]}
    good[field] = value
    write(tmp_path, "core/metrics/m.yaml", good)
    assert "已核可但" in msgs(Store(tmp_path))


def test_approved_metric_needs_sql(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/metrics/m.yaml", {"name": "M", "source": "db", "status": "approved", "definition": "d",
                                            "not_": ["x"], "examples": [{"question": "q", "correct": "c"}]})
    assert "「SQL」" in msgs(Store(tmp_path))


def test_codeset_duplicate_code_and_label_vs_metric(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/codesets/k.yaml", {"name": "類型", "values": [{"code": "2", "label": "企業"}, {"code": "2", "label": "個人"}]})
    assert "代碼 2 重複" in msgs(Store(tmp_path))
    write(tmp_path, "core/codesets/k.yaml", {"name": "類型", "values": [{"code": "1", "label": "接單"}]})
    assert "「接單」同時是" in msgs(Store(tmp_path))


def test_approved_using_draft_is_warned(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/metrics/m.yaml", {"name": "M", "source": "db", "status": "approved", "definition": "d", "not_": ["x"],
                                            "sql": "SELECT 1 AS value", "examples": [{"question": "q", "correct": "c"}]})
    assert any("是 draft" in str(w) for w in Store(tmp_path).warnings())


# ---- 5. 結構不正確時不能當掉

@pytest.mark.parametrize("content", ["- a\n- b\n", "just a string\n"])
def test_non_mapping_yaml_is_reported_not_crash(tmp_path, content):
    base(tmp_path)
    (tmp_path / "core/package.yaml").write_text(content)
    (tmp_path / "core/metrics/bad.yaml").write_text(content)
    assert "最外層必須是鍵值對" in msgs(Store(tmp_path))


def test_imports_must_be_list_and_acyclic(tmp_path):
    base(tmp_path)
    write(tmp_path, "c/package.yaml", {"imports": []})
    write(tmp_path, "sales/package.yaml", {"imports": "core"})
    assert "imports 必須是語意包名稱的清單" in msgs(Store(tmp_path))
    write(tmp_path, "sales/package.yaml", {"imports": ["fin"]})
    write(tmp_path, "fin/package.yaml", {"imports": ["sales"]})
    assert "循環引用" in msgs(Store(tmp_path))


def test_dot_in_id_and_yml_extension(tmp_path):
    base(tmp_path)
    write(tmp_path, "core/metrics/sales.m.yaml", {"name": "點", "source": "db"})
    (tmp_path / "core/metrics/x.yml").write_text(yaml.safe_dump({"name": "Y", "source": "db"}))
    m = msgs(Store(tmp_path))
    assert "不得含「.」" in m and ".yml 不會被載入" in m


# ---- 6. 刪除

def test_cannot_delete_when_referenced(tmp_path):
    base(tmp_path)
    s = Store(tmp_path)
    ok, users = s.can_delete("core.orders")
    assert not ok and {u for u, _ in users} == {"core.order_date", "core.confirmed", "core.intake"}
    assert s.can_delete("core.intake")[0]
    assert ("core.intake", "間接（經 core.order_date）") in s.impact("core.orders", transitive=True) or \
        any(u == "core.intake" for u, _ in s.impact("core.orders", transitive=True))


# ---- T-003 驗收：危險函式、字串裡的冒號

@pytest.mark.parametrize("sql", ["select pg_read_file('/etc/hostname')", "select pg_sleep(5)", "select lo_import('/etc/passwd')",
                                 "select set_config('default_transaction_read_only','off',false)", "select * from dblink('x','y') as t(a int)",
                                 "select a from t where a = (select pg_ls_dir('.') limit 1)", "SELECT PG_READ_FILE('x')",
                                 "select load_extension('x')"])
def test_guard_rejects_dangerous_functions(sql):
    with pytest.raises(RejectedSQL):
        guard(sql)


def test_harmless_functions_still_allowed():
    guard("select upper(a), count(*), coalesce(b, 0), to_date(c, 'YYYYMMDD'), pg_typeof(a) from t group by 1, 3, 4, 5")


def test_colon_word_inside_string_literal_is_not_a_param(tmp_path):
    db = tmp_path / "t.db"
    con = sqlite3.connect(db)
    con.execute("create table t(a)")
    con.execute("insert into t values ('x')")
    con.commit()
    assert run(f"sqlite:///{db}", "select 'note :abc' as n, 'it''s :x' as m from t where a in :ids", {"ids": ["x"]})[1] == [("note :abc", "it's :x")]


def test_production_mode_refuses_dev_url(tmp_path, monkeypatch):
    from semantic_mcp.entities import Source
    from semantic_mcp.sources import url_for
    src = Source(id="db", name="DB", type="database", url_env="X_DB_URL", dev_url="sqlite:///x.db")
    monkeypatch.setenv("SEMANTIC_ALLOW_DEV_URL", "0")
    monkeypatch.delenv("X_DB_URL", raising=False)
    with pytest.raises(RuntimeError):
        url_for(src, tmp_path)
    monkeypatch.setenv("X_DB_URL", "postgresql://u@h/d")
    assert url_for(src, tmp_path) == "postgresql://u@h/d"


def test_score_tolerance_is_relative_not_absolute():
    from semantic_mcp.evaluation import same
    assert not same(0.0705, 0.0636)          # 比例題不能被 0.01 的絕對誤差放水
    assert same(12345.67, 12345.674)
    assert same(0.14302, 0.14355)            # 0.5% 以內
    assert same(0, 0.0)


def test_norm_sql_ignores_operator_spacing_and_aliases():
    from semantic_mcp.store import norm_sql
    frag = norm_sql("tg023 = 'Y'")
    for s in ["WHERE g2.tg023='Y'", "where G.TG023   =  'Y'", 'where "g"."tg023"=\'Y\'']:
        assert frag in norm_sql(s), s
    assert norm_sql("ma017 <> '3'") in norm_sql("c.ma017!='3'")

#!/usr/bin/env python3
"""產生「安和產物保險」測試世界（車險＋住宅火險）的兩個資料來源（決定性，固定 seed）。

  Source A 核心保單系統：SQLite  mock/data/policy.db（中文表名、中文欄名，日期為 'YYYY-MM-DD' 文字）
  Source B 理賠系統    ：PostgreSQL 資料庫 insure_claims（英文縮寫表名與欄名）

兩邊以保單號碼（A 的 保單.保單號碼 = B 的 clm_hdr.pol_no）與險種代碼（險種代碼 = cov_cd）關聯。
資料期間 2025-01-01 ~ 2026-11-30；資料擷取於 2026-12-01 凌晨。

用法：
  python build_insurance.py [ADMIN_DSN] [--out DIR] [--schema-out DIR] [--no-pg]
  ADMIN_DSN 預設 postgresql://dev:dev@localhost/postgres；只會 DROP／CREATE insure_claims 這一個資料庫。
"""
from __future__ import annotations

import math
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

SEED = 20261201
START = date(2025, 1, 1)
END = date(2026, 11, 30)
TODAY = date(2026, 12, 1)
HERE = Path(__file__).parent
PG_DB = "insure_claims"

R = random.Random(SEED)


def d2s(d):
    return None if d is None else d.isoformat()


def days(a: date, b: date) -> int:
    return (b - a).days


def add_year(d: date) -> date:
    try:
        return d.replace(year=d.year + 1)
    except ValueError:
        return d.replace(year=d.year + 1, day=28)


def poisson(lam: float) -> int:
    if lam <= 0:
        return 0
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= R.random()
        if p < L:
            return k
        k += 1


def lognorm(median: float, sigma: float) -> float:
    return median * math.exp(R.gauss(0, sigma))


# ---------------------------------------------------------------- 主檔
# 險種代碼, 險種名稱, 商品別, 強制險註記, 附加險註記
COVS = [
    ("CA01", "強制汽車責任保險", "車險", "Y", "N"),
    ("CA11", "車體損失保險甲式", "車險", "N", "N"),
    ("CA12", "車體損失保險乙式", "車險", "N", "N"),
    ("CA21", "第三人責任保險", "車險", "N", "N"),
    ("CA31", "汽車竊盜損失保險", "車險", "N", "N"),
    ("FR01", "住宅火災保險", "住火", "N", "N"),
    ("EQ01", "住宅地震基本保險", "住火", "N", "Y"),
]
COV_EN = {
    "CA01": ("Compulsory auto liability", "MV"), "CA11": ("Own damage type A", "MV"),
    "CA12": ("Own damage type B", "MV"), "CA21": ("Third party liability", "MV"),
    "CA31": ("Auto theft", "MV"), "FR01": ("Residential fire", "FR"),
    "EQ01": ("Residential earthquake basic", "FR"),
}
# 再保合約：合約年度依「保單生效日」年度；EQ01 全數分予住宅地震保險基金
TREATY = {
    2025: {"CA01": 100, "CA11": 70, "CA12": 80, "CA21": 70, "CA31": 100, "FR01": 50, "EQ01": 0},
    2026: {"CA01": 100, "CA11": 60, "CA12": 80, "CA21": 65, "CA31": 100, "FR01": 40, "EQ01": 0},
}
TREATY_TYPE = {"EQ01": "地震基金全額分出", "CA01": "全額自留"}

SURN = "陳林黃張李王吳劉蔡楊許鄭謝洪郭邱曾廖賴徐周葉蘇莊呂江何蕭羅高潘簡朱鍾彭游詹胡施沈余盧梁趙顏柯翁魏孫戴"
GIVN = "志明俊傑淑芬雅婷家豪怡君建宏美玲宗翰佳穎冠宇欣怡承恩思妤柏翰宜蓁品妍子軒詠晴文彥慧敏國華秀英信宏郁婷振宇"
CITIES = ["臺北市", "新北市", "桃園市", "臺中市", "臺南市", "高雄市", "新竹縣", "彰化縣", "屏東縣", "宜蘭縣", "花蓮縣", "基隆市"]
CITY_W = [14, 18, 10, 13, 8, 12, 4, 6, 4, 3, 3, 5]


def pname():
    return R.choice(SURN) + R.choice(GIVN) + R.choice(GIVN)


def build_agents():
    ags = []
    n = 0
    for ch, pre, cnt, unit in (("直營", "A", 20, ["台北一處", "台北二處", "台中處", "高雄處"]),
                               ("經代", "B", 25, ["經代一部", "經代二部"]),
                               ("銀行保代", "C", 15, ["銀保通路部"])):
        for i in range(1, cnt + 1):
            n += 1
            hired = START - timedelta(days=R.randint(100, 3000))
            left = None
            if R.random() < 0.06:
                left = date(2026, R.randint(3, 10), R.randint(1, 28))
            ags.append(dict(code=f"{pre}{i:03d}", name=pname(), ch=ch, unit=R.choice(unit), hired=hired, left=left,
                            w=lognorm(1.0, 0.75)))
    ags.append(dict(code="TEST01", name="測試帳號一", ch="直營", unit="資訊處", hired=date(2024, 11, 1), left=None, w=0))
    ags.append(dict(code="TEST02", name="測試經代", ch="經代", unit="資訊處", hired=date(2024, 11, 1), left=None, w=0))
    return ags


AGENTS = build_agents()
REAL = [a for a in AGENTS if a["w"] > 0]


def pick_agent(d):
    cand = [a for a in REAL if a["hired"] <= d and (a["left"] is None or a["left"] > d)]
    tot = sum(a["w"] for a in cand)
    x = R.random() * tot
    for a in cand:
        x -= a["w"]
        if x <= 0:
            return a
    return cand[-1]


INSUREDS = []
for i in range(1, 14001):
    corp = R.random() < 0.06
    INSUREDS.append(dict(id=f"I{i:06d}", name=(pname() + R.choice(["有限公司", "股份有限公司", "社區管理委員會", "租賃公司"])) if corp else pname(),
                         typ="法人" if corp else "個人", city=R.choices(CITIES, CITY_W)[0],
                         sex=None if corp else R.choice("男女"),
                         birth=None if corp else date(R.randint(1950, 2003), R.randint(1, 12), R.randint(1, 28))))
PERS = [x for x in INSUREDS if x["typ"] == "個人"]
CORP = [x for x in INSUREDS if x["typ"] == "法人"]

# ---------------------------------------------------------------- 保單
POLS = []  # dict
ENDOS = []  # dict


def car_covs(fleet):
    k = 20 if fleet else 1
    cv = {}
    val = int(round(R.uniform(400_000, 1_600_000), -4)) * (k if fleet else 1)
    only_cali = (not fleet) and R.random() < 0.22
    if fleet or R.random() < 0.92:
        cv["CA01"] = dict(si=2_200_000 * k, p=R.choice([1750, 2108, 2360, 2903]) * k)
    if not only_cali or "CA01" not in cv:
        if R.random() < 0.9 or not cv:
            cv["CA21"] = dict(si=R.choice([1_000_000, 2_000_000, 3_000_000, 5_000_000]) * k, p=int(lognorm(4200, 0.3)) * k)
        r = R.random()
        if r < 0.38:
            cv["CA11"] = dict(si=val, p=int(val * R.uniform(0.022, 0.036)))
        elif r < 0.72:
            cv["CA12"] = dict(si=val, p=int(val * R.uniform(0.010, 0.017)))
        if R.random() < 0.3:
            cv["CA31"] = dict(si=val, p=int(val * R.uniform(0.002, 0.004)))
    return cv


def fire_covs(big):
    k = R.randint(20, 60) if big else 1
    si = int(round(R.uniform(1_500_000, 8_000_000), -5)) * k
    cv = {"FR01": dict(si=si, p=int(si * R.uniform(0.0006, 0.0011)))}
    if R.random() < 0.96:
        cv["EQ01"] = dict(si=1_500_000 * k, p=1350 * k)
    return cv


def new_policy(prod, sign, eff, agent, src, insured, share, covs, prev=None, test=False):
    p = dict(prod=prod, sign=sign, eff=eff, exp=add_year(eff), agent=agent, src=src, ins=insured, share=share,
             covs=covs, prev=prev, test=test, cancel=None, cancel_rec=False, endo=[], gen=len(POLS),
             plate=None, city=insured["city"])
    if prod == "車險":
        p["plate"] = f"{R.choice('ABCDEFGHKLMNPRTUVWXYZ')}{R.choice('ABCDEFGHKLMNPRTUVWXYZ')}{R.choice('ABCDEFGHKLMNPRTUVWXYZ')}-{R.randint(1000, 9999)}"
    p["cur"] = {c: v["p"] for c, v in covs.items()}  # 目前年保費（全額）
    p["cstart"] = {c: eff for c in covs}  # 承保起日（加保時更新）
    p["cend"] = {c: None for c in covs}  # 減保刪除日
    POLS.append(p)
    return p


def add_endo(p, typ, cov, eff, sign, amt, note):
    e = dict(pol=p, typ=typ, cov=cov, eff=eff, sign=sign, amt=amt, note=note)
    p["endo"].append(e)
    ENDOS.append(e)


def gen_endorsements(p):
    N = days(p["eff"], p["exp"])
    car = p["prod"] == "車險"
    # 加保／減保（在退保之前）
    r = R.random()
    if r < (0.05 if car else 0.025):
        off = R.randint(10, N - 30)
        eff = p["eff"] + timedelta(days=off)
        sign = eff + timedelta(days=R.randint(0, 6))
        rem = days(eff, p["exp"])
        if sign <= END:
            if car:
                options = [c for c in ("CA31", "CA21") if c not in p["covs"]]
                if options:
                    c = options[0]
                    k = 20 if p["share"] < 100 else 1
                    ann = int(lognorm(2600, 0.3)) * k if c == "CA31" else int(lognorm(4200, 0.3)) * k
                    p["covs"][c] = dict(si=1_000_000 * k, p=0)
                    p["cur"][c] = ann
                    p["cstart"][c] = eff
                    p["cend"][c] = None
                    note = "加保" + c
                else:
                    c = "CA21"
                    ann = int(p["cur"][c] * R.uniform(0.2, 0.5))
                    p["cur"][c] += ann
                    note = "提高保額"
            else:
                c = "FR01"
                ann = int(p["cur"][c] * R.uniform(0.15, 0.4))
                p["cur"][c] += ann
                note = "提高保額（裝潢）"
            add_endo(p, "加保", c, eff, sign, round(ann * rem / N), note)
    elif r < (0.08 if car else 0.04):
        opt = [c for c in p["covs"] if c not in ("CA01", "EQ01") and p["cur"][c] > 0]
        if opt:
            c = R.choice(opt)
            off = R.randint(10, N - 30)
            eff = p["eff"] + timedelta(days=off)
            sign = eff + timedelta(days=R.randint(0, 10))
            rem = days(eff, p["exp"])
            if c == "CA31" or (c == "CA21" and len(opt) > 1 and R.random() < 0.4):
                frac = 1.0
                note = "取消" + c
            else:
                frac = R.uniform(0.25, 0.5)
                note = "降低保額"
            red = p["cur"][c] * frac
            if sign <= END:
                add_endo(p, "減保", c, eff, sign, -round(red * rem / N), note)
                p["cur"][c] -= red
                if frac == 1.0:
                    p["cend"][c] = eff
    if R.random() < 0.01:
        c = next(iter(p["covs"]))
        sign = p["sign"] + timedelta(days=R.randint(1, 60))
        if sign <= END:
            add_endo(p, "更正", c, sign if p["eff"] <= sign < p["exp"] else p["eff"], sign, 0, "更正車牌／地址")
    # 退保
    if R.random() < (0.09 if car else 0.045):
        if R.random() < 0.15:
            off = 0  # 自始註銷
        else:
            off = R.randint(15, N - 5)
        ceff = p["eff"] + timedelta(days=off)
        last_e = max([e["eff"] for e in p["endo"]], default=p["eff"])
        if ceff < last_e:
            ceff = last_e + timedelta(days=1)
        if ceff >= p["exp"]:
            return
        p["cancel"] = ceff
        sign = ceff + timedelta(days=R.choice([0, 0, 1, 2, 3, 5, 8, 12, 20, 35]))
        if sign <= END:
            p["cancel_rec"] = True
            rem = days(ceff, p["exp"])
            for c in list(p["covs"]):
                if p["cur"][c] > 0 and p["cend"][c] is None:
                    add_endo(p, "退保", c, ceff, sign, -round(p["cur"][c] * rem / N), "要保人申請退保" if off else "自始註銷")


def gen_policies():
    d = START
    while d <= END:
        t = days(START, d) / 700
        lam_c = 24 * (1 + 0.3 * t) * (1 + 0.15 * math.sin(2 * math.pi * (d.month - 2) / 12))
        lam_f = 7.5 * (1 + 0.2 * t)
        for prod, lam in (("車險", lam_c), ("住火", lam_f)):
            for _ in range(poisson(lam)):
                eff = d + timedelta(days=R.choice([0, 0, 1, 1, 2, 3, 5, 7, 10, 14, 20, 28]))
                rr = R.random()
                test = False
                if rr < 0.015:
                    agent = AGENTS[-2] if R.random() < 0.6 else AGENTS[-1]
                    src = "臨櫃"
                    test = True
                elif rr < 0.022:
                    agent = pick_agent(d)
                    src = "UAT測試"
                    test = True
                else:
                    agent = pick_agent(d)
                    src = R.choices(["臨櫃", "網路投保", "經代系統", "行動投保"],
                                    [3, 2, 4 if agent["ch"] == "經代" else 0, 2])[0]
                big = R.random() < (0.035 if prod == "車險" else 0.06)
                ins = R.choice(CORP) if big else R.choice(PERS)
                share = R.choice([40, 50, 60] if prod == "車險" else [30, 50, 70]) if big else 100
                covs = car_covs(big) if prod == "車險" else fire_covs(big)
                if test and R.random() < 0.08:
                    covs[next(iter(covs))]["p"] = 999_999
                p = new_policy(prod, d, eff, agent, src, ins, share, covs, test=test)
                gen_endorsements(p)
        d += timedelta(days=1)
    # 續保
    for p in list(POLS):
        if p["test"] or p["cancel"] is not None or p["prev"] is not None:
            continue
        if R.random() > (0.72 if p["prod"] == "車險" else 0.8):
            continue
        eff = p["exp"]
        sign = eff - timedelta(days=R.randint(3, 30))
        if sign > END:
            continue
        ag = p["agent"]
        if ag["left"] and ag["left"] <= sign:
            ag = pick_agent(sign)
        covs = {c: dict(si=v["si"], p=int(p["cur"][c] * R.uniform(0.95, 1.08)))
                for c, v in p["covs"].items() if p["cur"][c] > 0 and p["cend"][c] is None}
        if not covs:
            continue
        q = new_policy(p["prod"], sign, eff, ag, R.choice(["臨櫃", "網路投保", "行動投保"]), p["ins"], p["share"], covs,
                       prev=p)
        gen_endorsements(q)


gen_policies()
POLS.sort(key=lambda p: (p["sign"], p["gen"]))
_seq = {}
for p in POLS:
    k = ("MV" if p["prod"] == "車險" else "FR", p["sign"].year)
    _seq[k] = _seq.get(k, 0) + 1
    p["no"] = f"{k[0]}{k[1]}{_seq[k]:06d}"
for i, e in enumerate(sorted(ENDOS, key=lambda e: (e["sign"], e["pol"]["no"], e["eff"])), 1):
    e["no"] = f"E{e['sign'].year}{i:06d}"

# ---------------------------------------------------------------- 理賠
FREQ = {"CA01": 0.055, "CA11": 0.28, "CA12": 0.18, "CA21": 0.08, "CA31": 0.012, "FR01": 0.03, "EQ01": 0.0}
CAUSES = [("C01", "碰撞"), ("C02", "擦撞"), ("C03", "竊盜"), ("C04", "颱風洪水"), ("C05", "火災"),
          ("C06", "地震"), ("C07", "人身傷害"), ("C08", "死亡"), ("C09", "漏電短路"), ("C10", "其他")]
CATS = [("TY2509", "颱風 柏樺", date(2025, 9, 3)), ("EQ2604", "花蓮外海地震", date(2026, 4, 3))]
ADJS = [(f"ADJ{i:02d}", pname(), "車險理賠科" if i <= 9 else "財產理賠科") for i in range(1, 14)]

CLAIMS = []


def severity(cov, p):
    si = p["covs"][cov]["si"]
    k = 20 if (p["share"] < 100 and p["prod"] == "車險") else 1
    if cov == "CA01":
        v = 2_000_000 if R.random() < 0.004 else lognorm(24_000, 0.9)
        cause = "C08" if v >= 2_000_000 else "C07"
    elif cov == "CA11":
        if R.random() < 0.03:
            v = si / k * 0.9
        else:
            v = lognorm(36_000, 0.8)
        cause = R.choice(["C01", "C01", "C02", "C10"])
    elif cov == "CA12":
        v = lognorm(21_000, 0.7)
        cause = R.choice(["C01", "C02", "C02"])
    elif cov == "CA21":
        v = lognorm(80_000, 1.0)
        cause = R.choice(["C07", "C01"])
    elif cov == "CA31":
        v = si / k * 0.8
        cause = "C03"
    elif cov == "FR01":
        v = lognorm(85_000, 1.1)
        cause = R.choice(["C05", "C05", "C09", "C10"])
    else:
        v = 200_000
        cause = "C06"
    return min(v, si), cause


def lag(cov):
    if cov in ("CA01", "CA21"):
        return R.randint(30, 300) if R.random() < 0.1 else int(R.expovariate(1 / 9))
    if cov == "FR01":
        return R.randint(20, 120) if R.random() < 0.05 else int(R.expovariate(1 / 5))
    return R.randint(25, 110) if R.random() < 0.03 else int(R.expovariate(1 / 3))


def cov_window(p, c):
    s = p["cstart"][c]
    e = p["exp"]
    if p["cend"][c]:
        e = min(e, p["cend"][c])
    if p["cancel"]:
        e = min(e, p["cancel"])
    e = min(e, END + timedelta(days=1))
    return s, e


def make_claim(p, c, loss, cause=None, cat=None, sev=None):
    rpt = loss + timedelta(days=lag(c) if cat is None else R.randint(0, 25))
    if rpt > END:
        return None
    v, cs = severity(c, p)
    if sev is not None:
        v = min(sev, p["covs"][c]["si"])
    cl = dict(pol=p, cov=c, loss=loss, rpt=rpt, cause=cause or cs, cat=cat, ult=v * p["share"] / 100,
              test=p["test"], dup=None)
    CLAIMS.append(cl)
    return cl


def gen_claims():
    for p in POLS:
        for c in list(p["covs"]):
            s, e = cov_window(p, c)
            n = days(s, e)
            if n <= 0:
                continue
            for _ in range(poisson(FREQ[c] * n / 365)):
                make_claim(p, c, s + timedelta(days=R.randrange(n)))
    # 巨災事件
    for code, _, dt in CATS:
        for p in POLS:
            for c in p["covs"]:
                s, e = cov_window(p, c)
                if not (s <= dt < e):
                    continue
                if code == "TY2509":
                    pr = {"CA11": 0.035, "CA12": 0.01, "FR01": 0.025}.get(c, 0)
                    if R.random() < pr:
                        make_claim(p, c, dt + timedelta(days=R.randint(0, 1)), "C04", code,
                                   lognorm(60_000 if c != "FR01" else 50_000, 0.7))
                else:
                    if c == "EQ01" and R.random() < 0.012:
                        k = p["covs"][c]["si"] / 1_500_000
                        make_claim(p, c, dt, "C06", code, (1_500_000 if R.random() < 0.12 else 200_000) * k)
                    elif c == "FR01" and R.random() < 0.006:
                        make_claim(p, c, dt, "C06", code, lognorm(70_000, 0.8))
    # 重複報案
    for cl in list(CLAIMS):
        if R.random() < 0.035:
            d = dict(cl)
            d["rpt"] = cl["rpt"] + timedelta(days=R.randint(0, 4))
            if d["rpt"] > END:
                continue
            d["dup"] = cl
            CLAIMS.append(d)


gen_claims()
CLAIMS.sort(key=lambda c: (c["rpt"], c["pol"]["no"], c["cov"], c["loss"], c["dup"] is not None))
_cseq = {}
for cl in CLAIMS:
    k = ("M" if cl["pol"]["prod"] == "車險" else "F", cl["rpt"].year % 100)
    _cseq[k] = _cseq.get(k, 0) + 1
    cl["no"] = f"C{k[1]:02d}{k[0]}{_cseq[k]:06d}"

RSV, PAY, RCV = [], [], []

DUR = {"CA01": (30, 400), "CA11": (10, 90), "CA12": (7, 60), "CA21": (30, 420), "CA31": (30, 120),
       "FR01": (20, 160), "EQ01": (30, 150)}


def r100(x):
    return int(round(x / 100.0)) * 100


def gen_lifecycle(cl):
    rows = []  # (date, amt, rsn)
    est = r100(cl["ult"] * math.exp(R.gauss(0, 0.45)))
    est = max(est, 3000)
    rows.append([cl["rpt"], est, "初估"])
    cl["sts"], cl["cls"], cl["rsn"] = "OP", None, None
    if cl["dup"] is not None:
        cd = cl["rpt"] + timedelta(days=R.randint(1, 12))
        if cd <= END:
            rows.append([cd, 0, "重複報案註銷"])
            cl["sts"], cl["cls"], cl["rsn"] = "CL", cd, "DUP"
        return rows
    if R.random() < 0.055:  # 撤案
        cd = cl["rpt"] + timedelta(days=R.randint(5, 70))
        if R.random() < 0.3:
            md = cl["rpt"] + timedelta(days=R.randint(1, max(1, days(cl["rpt"], cd) - 1)))
            if md <= END:
                rows.append([md, r100(est * R.uniform(0.6, 1.4)), "調整估損"])
        if cd <= END:
            rows.append([cd, 0, "撤案"])
            cl["sts"], cl["cls"], cl["rsn"] = "WD", cd, "WD"
        return rows
    lo, hi = DUR[cl["cov"]]
    cd = cl["rpt"] + timedelta(days=R.randint(lo, hi))
    nil = R.random() < 0.06
    ult = 0 if nil else r100(cl["ult"])
    # 中途調整
    span = days(cl["rpt"], cd)
    paid = 0
    npay = 1 if span < 40 else R.choice([1, 2, 2, 3])
    pdates = sorted(cl["rpt"] + timedelta(days=R.randint(max(1, span // 3), span)) for _ in range(npay - 1)) + [cd]
    if span > 20 and R.random() < 0.6:
        md = cl["rpt"] + timedelta(days=R.randint(3, max(4, span // 3)))
        if md <= END and md < pdates[0]:
            rows.append([md, r100(est + (ult - est) * R.uniform(0.4, 1.0)), "調整估損"])
    for i, pd in enumerate(pdates):
        if pd > END:
            break
        last = i == len(pdates) - 1
        amt = ult - paid if last else r100((ult - paid) * R.uniform(0.3, 0.6))
        if amt > 0:
            PAY.append(dict(cl=cl, dt=pd, typ="LOS", amt=amt))
            paid += amt
        if last:
            rows.append([pd, 0, "結案"])
            cl["sts"], cl["cls"], cl["rsn"] = "CL", pd, "NIL" if ult == 0 else "PAID"
            if R.random() < 0.3 and ult > 0:
                ed = pd + timedelta(days=R.randint(0, 20))
                if ed <= END:
                    PAY.append(dict(cl=cl, dt=ed, typ="EXP", amt=r100(max(3000, ult * R.uniform(0.02, 0.08)))))
        else:
            rows.append([pd, r100(max(1000, (ult - paid) * R.uniform(0.9, 1.25))), "部分給付"])
    # 已結案 → 追償與殘值
    if cl["sts"] == "CL" and ult > 0:
        typ = None
        if cl["cov"] in ("CA11", "CA12") and cl["cause"] in ("C01", "C02") and R.random() < 0.3:
            typ, frac = "SUB", R.uniform(0.3, 1.0)
        elif cl["cov"] == "CA31" and R.random() < 0.25:
            typ, frac = "SAL", R.uniform(0.3, 0.6)
        elif cl["cov"] == "CA11" and ult > 300_000 * cl["pol"]["share"] / 100:
            typ, frac = "SAL", R.uniform(0.08, 0.2)
        if typ:
            amt = r100(ult * frac)
            rd = cl["cls"] + timedelta(days=R.randint(20, 260))
            agree = cl["cls"] + timedelta(days=R.randint(5, 20))
            if R.random() < 0.1 and agree <= END:
                RCV.append(dict(cl=cl, typ=typ, sts="CXL", dt=agree, amt=amt))
            elif rd <= END:
                RCV.append(dict(cl=cl, typ=typ, sts="RCV", dt=rd, amt=amt))
            elif agree <= END:
                RCV.append(dict(cl=cl, typ=typ, sts="PND", dt=agree, amt=amt))
    return rows


for cl in CLAIMS:
    rows = [r for r in gen_lifecycle(cl) if r[0] <= END]
    seqd = {}
    for r in sorted(rows, key=lambda r: r[0]):
        seqd[r[0]] = seqd.get(r[0], 0) + 1
        RSV.append(dict(cl=cl, dt=r[0], seq=seqd[r[0]], amt=r[1], rsn=r[2]))
    cl["adj"] = R.choice([a for a in ADJS if (a[2] == "車險理賠科") == (cl["pol"]["prod"] == "車險")])[0]

# ---------------------------------------------------------------- Source A 寫出
DDL_A = """
CREATE TABLE 險種 (
  險種代碼 TEXT PRIMARY KEY,
  險種名稱 TEXT NOT NULL,
  商品別 TEXT NOT NULL,
  強制險註記 TEXT NOT NULL,
  附加險註記 TEXT NOT NULL
);
CREATE TABLE 業務員 (
  業務員代號 TEXT PRIMARY KEY,
  姓名 TEXT NOT NULL,
  通路 TEXT NOT NULL,
  所屬單位 TEXT,
  到職日 TEXT,
  離職日 TEXT
);
CREATE TABLE 被保險人 (
  被保險人編號 TEXT PRIMARY KEY,
  姓名 TEXT NOT NULL,
  身分別 TEXT NOT NULL,
  性別 TEXT,
  出生日期 TEXT,
  縣市 TEXT
);
CREATE TABLE 保單 (
  保單號碼 TEXT PRIMARY KEY,
  商品別 TEXT NOT NULL,
  被保險人編號 TEXT NOT NULL REFERENCES 被保險人,
  業務員代號 TEXT NOT NULL REFERENCES 業務員,
  建檔來源 TEXT NOT NULL,
  簽單日 TEXT NOT NULL,
  生效日 TEXT NOT NULL,
  到期日 TEXT NOT NULL,
  保單狀態 TEXT NOT NULL,
  退保日 TEXT,
  共保註記 TEXT NOT NULL,
  本公司承保比例 INTEGER NOT NULL,
  總保費 INTEGER NOT NULL,
  前保單號碼 TEXT,
  車牌號碼 TEXT,
  標的縣市 TEXT
);
CREATE TABLE 保單險種 (
  保單號碼 TEXT NOT NULL REFERENCES 保單,
  險種代碼 TEXT NOT NULL REFERENCES 險種,
  保險金額 INTEGER NOT NULL,
  簽單保費 INTEGER NOT NULL,
  PRIMARY KEY (保單號碼, 險種代碼)
);
CREATE TABLE 批改 (
  批改單號 TEXT PRIMARY KEY,
  保單號碼 TEXT NOT NULL REFERENCES 保單,
  批改類別 TEXT NOT NULL,
  險種代碼 TEXT NOT NULL REFERENCES 險種,
  批改生效日 TEXT NOT NULL,
  批改簽單日 TEXT NOT NULL,
  批改保費 INTEGER NOT NULL,
  批改說明 TEXT
);
CREATE TABLE 保費收款 (
  收款單號 TEXT PRIMARY KEY,
  保單號碼 TEXT NOT NULL REFERENCES 保單,
  批改單號 TEXT,
  收付日 TEXT NOT NULL,
  收付金額 INTEGER NOT NULL,
  收付方式 TEXT
);
CREATE TABLE 再保合約 (
  合約年度 INTEGER NOT NULL,
  險種代碼 TEXT NOT NULL REFERENCES 險種,
  自留比例 INTEGER NOT NULL,
  分出方式 TEXT NOT NULL,
  PRIMARY KEY (合約年度, 險種代碼)
);
CREATE INDEX ix_保單_簽單日 ON 保單(簽單日);
CREATE INDEX ix_批改_保單 ON 批改(保單號碼);
"""


def write_sqlite(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    f = out / "policy.db"
    if f.exists():
        f.unlink()
    con = sqlite3.connect(f)
    con.executescript(DDL_A)
    con.executemany("INSERT INTO 險種 VALUES (?,?,?,?,?)", COVS)
    con.executemany("INSERT INTO 業務員 VALUES (?,?,?,?,?,?)",
                    [(a["code"], a["name"], a["ch"], a["unit"], d2s(a["hired"]), d2s(a["left"])) for a in AGENTS])
    con.executemany("INSERT INTO 被保險人 VALUES (?,?,?,?,?,?)",
                    [(x["id"], x["name"], x["typ"], x["sex"], d2s(x["birth"]), x["city"]) for x in INSUREDS])
    prow, crow = [], []
    for p in POLS:
        if p["cancel_rec"]:
            st = "退保"
        elif p["exp"] <= END:
            st = "滿期"
        else:
            st = "有效"
        prow.append((p["no"], p["prod"], p["ins"]["id"], p["agent"]["code"], p["src"], d2s(p["sign"]), d2s(p["eff"]),
                     d2s(p["exp"]), st, d2s(p["cancel"]) if p["cancel_rec"] else None,
                     "Y" if p["share"] < 100 else "N", p["share"], sum(v["p"] for c, v in p["covs"].items() if v["p"] > 0),
                     p["prev"]["no"] if p["prev"] else None, p["plate"], p["city"] if p["prod"] == "住火" else None))
        for c, v in p["covs"].items():
            if v["p"] > 0:
                crow.append((p["no"], c, v["si"], v["p"]))
    con.executemany("INSERT INTO 保單 VALUES (" + ",".join("?" * 16) + ")", prow)
    con.executemany("INSERT INTO 保單險種 VALUES (?,?,?,?)", crow)
    erow = sorted(((e["no"], e["pol"]["no"], e["typ"], e["cov"], d2s(e["eff"]), d2s(e["sign"]), e["amt"], e["note"])
                   for e in ENDOS), key=lambda r: r[0])
    con.executemany("INSERT INTO 批改 VALUES (?,?,?,?,?,?,?,?)", erow)
    # 保費收款（全額；退保為負）
    pay = []
    for p in POLS:
        tot = sum(v["p"] for v in p["covs"].values() if v["p"] > 0)
        d = p["sign"] + timedelta(days=R.randint(0, 45))
        if d <= END:
            pay.append([p["no"], None, d, tot, R.choice(["轉帳", "信用卡", "現金", "代收"])])
    by_e = {}
    for e in ENDOS:
        by_e.setdefault((e["pol"]["no"], e["no"][:5], e["sign"], e["typ"]), []).append(e)
    for k, es in sorted(by_e.items(), key=lambda kv: (kv[0][2], kv[0][0], kv[0][3])):
        amt = sum(e["amt"] for e in es)
        if amt == 0:
            continue
        d = k[2] + timedelta(days=R.randint(0, 30))
        if d <= END:
            pay.append([k[0], min(e["no"] for e in es), d, amt, "轉帳"])
    pay.sort(key=lambda r: (r[2], r[0]))
    con.executemany("INSERT INTO 保費收款 VALUES (?,?,?,?,?,?)",
                    [(f"R{i:07d}", r[0], r[1], d2s(r[2]), r[3], r[4]) for i, r in enumerate(pay, 1)])
    con.executemany("INSERT INTO 再保合約 VALUES (?,?,?,?)",
                    [(y, c, v, TREATY_TYPE.get(c, "比例再保")) for y, m in TREATY.items() for c, v in m.items()])
    con.commit()
    out_counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                  for t in ("險種", "業務員", "被保險人", "保單", "保單險種", "批改", "保費收款", "再保合約")}
    con.execute("VACUUM")
    con.close()
    return out_counts


# ---------------------------------------------------------------- Source B 寫出
DDL_B = """
CREATE TABLE ref_cov (
  cov_cd   varchar(4) PRIMARY KEY,
  cov_desc text NOT NULL,
  lob_cd   char(2) NOT NULL
);
CREATE TABLE ref_cause (
  cause_cd   varchar(3) PRIMARY KEY,
  cause_desc text NOT NULL
);
CREATE TABLE ref_cat (
  cat_cd  varchar(8) PRIMARY KEY,
  cat_nm  text NOT NULL,
  evt_dt  date NOT NULL
);
CREATE TABLE clm_adj (
  adj_id  varchar(6) PRIMARY KEY,
  adj_nm  text NOT NULL,
  team_nm text NOT NULL
);
CREATE TABLE clm_hdr (
  clm_no     varchar(12) PRIMARY KEY,
  pol_no     varchar(14) NOT NULL,
  cov_cd     varchar(4) NOT NULL REFERENCES ref_cov,
  lob_cd     char(2) NOT NULL,
  loss_dt    date NOT NULL,
  rpt_dt     date NOT NULL,
  cls_dt     date,
  clm_sts    varchar(2) NOT NULL,
  cls_rsn    varchar(4),
  dup_of_clm varchar(12),
  cause_cd   varchar(3) REFERENCES ref_cause,
  cat_cd     varchar(8) REFERENCES ref_cat,
  loss_city  text,
  adj_id     varchar(6) REFERENCES clm_adj,
  tst_flg    char(1) NOT NULL DEFAULT 'N'
);
CREATE TABLE clm_rsv_hist (
  rsv_id  integer PRIMARY KEY,
  clm_no  varchar(12) NOT NULL REFERENCES clm_hdr,
  rsv_dt  date NOT NULL,
  rsv_seq smallint NOT NULL,
  rsv_amt numeric(14,0) NOT NULL,
  chg_rsn text
);
CREATE TABLE clm_pay (
  pay_id  integer PRIMARY KEY,
  clm_no  varchar(12) NOT NULL REFERENCES clm_hdr,
  pay_dt  date NOT NULL,
  pay_typ varchar(3) NOT NULL,
  pay_amt numeric(14,0) NOT NULL
);
CREATE TABLE clm_rcv (
  rcv_id  integer PRIMARY KEY,
  clm_no  varchar(12) NOT NULL REFERENCES clm_hdr,
  rcv_typ varchar(3) NOT NULL,
  rcv_sts varchar(3) NOT NULL,
  rcv_dt  date NOT NULL,
  rcv_amt numeric(14,0) NOT NULL
);
"""
POST_B = """
CREATE INDEX ix_hdr_pol ON clm_hdr(pol_no);
CREATE INDEX ix_rsv_clm ON clm_rsv_hist(clm_no, rsv_dt, rsv_seq);
CREATE INDEX ix_pay_clm ON clm_pay(clm_no);
CREATE INDEX ix_rcv_clm ON clm_rcv(clm_no);
"""


def nv(x):
    return "\\N" if x is None else str(x)


def write_pg(admin: str):
    try:
        import psycopg
    except ImportError:  # 系統 python 沒有 psycopg 時借用 repo 的 .venv（同版本 python）
        sys.path.insert(0, str(HERE.parents[2] / ".venv" / "lib" / ("python%d.%d" % sys.version_info[:2]) / "site-packages"))
        import psycopg
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='{PG_DB}' AND pid<>pg_backend_pid()")
        c.execute(f"DROP DATABASE IF EXISTS {PG_DB}")
        c.execute(f"CREATE DATABASE {PG_DB}")
    dsn = admin.rsplit("/", 1)[0] + "/" + PG_DB
    rnd = random.Random(SEED + 1)
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        cur.execute(DDL_B)

        def copy(table, cols, rows):
            with cur.copy(f"COPY {table} ({cols}) FROM STDIN") as cp:
                cp.write("\n".join("\t".join(nv(x) for x in r) for r in rows) + "\n")

        copy("ref_cov", "cov_cd,cov_desc,lob_cd", [(c, *COV_EN[c]) for c, *_ in COVS])
        copy("ref_cause", "cause_cd,cause_desc", CAUSES)
        copy("ref_cat", "cat_cd,cat_nm,evt_dt", CATS)
        copy("clm_adj", "adj_id,adj_nm,team_nm", ADJS)
        copy("clm_hdr", "clm_no,pol_no,cov_cd,lob_cd,loss_dt,rpt_dt,cls_dt,clm_sts,cls_rsn,dup_of_clm,cause_cd,cat_cd,loss_city,adj_id,tst_flg",
             [(cl["no"], cl["pol"]["no"], cl["cov"], COV_EN[cl["cov"]][1], cl["loss"], cl["rpt"], cl["cls"], cl["sts"],
               cl["rsn"], cl["dup"]["no"] if cl["dup"] else None, cl["cause"], cl["cat"], cl["pol"]["city"], cl["adj"],
               "Y" if cl["test"] else "N") for cl in CLAIMS])
        rs = sorted(RSV, key=lambda r: (r["dt"], r["cl"]["no"], r["seq"]))
        # rsv_id 依「系統匯入批次」編號，與時間順序無關
        ids = list(range(1, len(rs) + 1))
        rnd.shuffle(ids)
        copy("clm_rsv_hist", "rsv_id,clm_no,rsv_dt,rsv_seq,rsv_amt,chg_rsn",
             sorted(((ids[i], r["cl"]["no"], r["dt"], r["seq"], r["amt"], r["rsn"]) for i, r in enumerate(rs)), key=lambda x: x[0]))
        ps = sorted(PAY, key=lambda r: (r["dt"], r["cl"]["no"], r["typ"]))
        copy("clm_pay", "pay_id,clm_no,pay_dt,pay_typ,pay_amt",
             [(i, r["cl"]["no"], r["dt"], r["typ"], r["amt"]) for i, r in enumerate(ps, 1)])
        rc = sorted(RCV, key=lambda r: (r["dt"], r["cl"]["no"]))
        copy("clm_rcv", "rcv_id,clm_no,rcv_typ,rcv_sts,rcv_dt,rcv_amt",
             [(i, r["cl"]["no"], r["typ"], r["sts"], r["dt"], r["amt"]) for i, r in enumerate(rc, 1)])
        cur.execute(POST_B)
        conn.commit()
        cur.execute("ANALYZE")
        return {t: cur.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("ref_cov", "ref_cause", "ref_cat", "clm_adj", "clm_hdr", "clm_rsv_hist", "clm_pay", "clm_rcv")}


def write_schema(d: Path):
    d.mkdir(parents=True, exist_ok=True)
    (d / "policy_schema.sql").write_text("-- Source A 核心保單系統（SQLite: policy.db）DDL only\n" + DDL_A.strip() + "\n",
                                         encoding="utf-8")
    (d / "claims_schema.sql").write_text("-- Source B 理賠系統（PostgreSQL: insure_claims）DDL only\n" + DDL_B.strip() + "\n"
                                         + POST_B.strip() + "\n", encoding="utf-8")


def main():
    args = sys.argv[1:]
    admin = "postgresql://dev:dev@localhost/postgres"
    out = HERE / "data"
    schema_out = None
    no_pg = False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--out":
            out = Path(args[i + 1]); i += 2; continue
        if a == "--schema-out":
            schema_out = Path(args[i + 1]); i += 2; continue
        if a == "--no-pg":
            no_pg = True; i += 1; continue
        admin = a
        i += 1
    if schema_out:
        write_schema(schema_out)
    ca = write_sqlite(out)
    for k, v in ca.items():
        print(f"policy.{k}", v)
    if not no_pg:
        cb = write_pg(admin)
        for k, v in cb.items():
            print(f"{PG_DB}.{k}", v)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""產生「鈞泰精機」測試世界（中型製造兼貿易公司）的兩個資料來源（決定性，固定 seed）。

  Source A 總帳與財報系統：PostgreSQL 資料庫 fin_gl（英文縮寫表名與欄名，金額為新台幣元）
  Source B 銷售與 CRM 系統：SQLite  mock/data/sales.db（訂單到收款用中文表名，CRM 模組用英文表名）

兩邊以客戶編號（sales.db 客戶.客戶編號 = fin_gl je_line.cp_id）關聯；外幣匯率在 fin_gl.fx_rate。
資料期間 2024-01-01 ~ 2026-11-30（35 個月）；資料擷取於 2026-12-01 凌晨。2024、2025 已年度結帳，2026 未結帳。

用法：
  python build_finance.py [ADMIN_DSN] [--out DIR] [--schema-out DIR] [--no-pg]
  ADMIN_DSN 預設 postgresql://dev:dev@localhost/postgres；只會 DROP／CREATE fin_gl 這一個資料庫。
"""
from __future__ import annotations

import math
import random
import sqlite3
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

SEED = 20261207
START = date(2024, 1, 1)
END = date(2026, 11, 30)
TODAY = date(2026, 12, 1)
HERE = Path(__file__).parent
PG_DB = "fin_gl"

R = random.Random(SEED)


def d2s(d):
    return None if d is None else d.isoformat()


def lognorm(median: float, sigma: float) -> float:
    return median * math.exp(R.gauss(0, sigma))


def poisson(lam: float) -> int:
    if lam <= 0:
        return 0
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= R.random()
        if p < L:
            return k
        k += 1


def mlast(y, m):
    return date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)


def bday(d):
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def bday_back(d):
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def rand_bday(y, m):
    while True:
        d = date(y, m, R.randint(1, mlast(y, m).day))
        if d.weekday() < 5:
            return d


def prd(d):
    return f"{d.year}{d.month:02d}"


MONTHS = []
_y, _m = 2024, 1
while (_y, _m) <= (2026, 11):
    MONTHS.append((_y, _m))
    _m += 1
    if _m == 13:
        _y, _m = _y + 1, 1

# ---------------------------------------------------------------- 匯率（USD/TWD）
FX = {(2023, 12): (30.95, 30.71)}
_r = 30.71
for ym in MONTHS:
    s0 = _r
    _r = min(33.4, max(29.6, _r + R.gauss(0.03, 0.30)))
    FX[ym] = (round((s0 + _r) / 2 + R.gauss(0, 0.05), 4), round(_r, 4))


def avg_rate(d):
    return FX[(d.year, d.month)][0]


# ---------------------------------------------------------------- 產品
LINES = [
    ("BRG", "精密軸承", "自製", "個", ["深溝滾珠軸承", "角接觸滾珠軸承", "圓錐滾子軸承", "滾針軸承", "調心滾子軸承"], (500, 3500), (0.55, 0.63), 10),
    ("GER", "傳動齒輪", "自製", "組", ["正齒輪", "斜齒輪", "蝸輪蝸桿組", "行星齒輪組", "精密齒條"], (1200, 8000), (0.52, 0.62), 9),
    ("MTR", "伺服馬達", "外購", "台", ["交流伺服馬達", "步進馬達", "減速馬達", "直線馬達"], (9000, 42000), (0.70, 0.79), 9),
    ("CTL", "控制模組", "外購", "台", ["伺服驅動器", "運動控制卡", "PLC 擴充模組", "觸控人機介面"], (6000, 28000), (0.66, 0.76), 8),
]
PRODS = []
for code, lname, src, unit, bases, (plo, phi), (clo, chi), n in LINES:
    for i in range(n):
        p24 = round(math.exp(R.uniform(math.log(plo), math.log(phi))), -1)
        cr = R.uniform(clo, chi)
        pr = {2024: p24}
        pr[2025] = round(p24 * (1 + R.uniform(.02, .05)), -1)
        pr[2026] = round(pr[2025] * (1 + R.uniform(0, .03)), -1)
        co = {2024: round(p24 * cr)}
        co[2025] = round(co[2024] * (1 + R.uniform(.01, .05)))
        co[2026] = round(co[2025] * (1 + R.uniform(0, .04)))
        model = f"{code[0]}{R.randint(100, 999)}-{R.choice('ABCSX')}"
        PRODS.append(dict(sku=f"{code}-{i + 1:03d}", name=f"{bases[i % len(bases)]} {model}", line=lname, lcode=code,
                          src=src, unit=unit, price=pr, cost=co, pop=lognorm(1, 1.0),
                          launch=date(R.randint(2012, 2023), R.randint(1, 12), 1)))
PROD = {p["sku"]: p for p in PRODS}

# ---------------------------------------------------------------- 業務員
SURN = "陳林黃張李王吳劉蔡楊許鄭謝洪郭邱曾廖賴徐周葉蘇莊呂江何蕭羅高潘簡朱鍾彭游詹胡施沈余盧梁趙顏柯翁魏孫戴"
GIVN = "志明俊傑淑芬雅婷家豪怡君建宏美玲宗翰佳穎冠宇欣怡承恩思妤柏翰宜蓁品妍子軒詠晴文彥慧敏國華秀英信宏郁婷振宇"


def pname():
    return R.choice(SURN) + R.choice(GIVN) + R.choice(GIVN)


REPS = []
for i, reg in enumerate(["北區"] * 6 + ["中區"] * 3 + ["南區"] * 3 + ["海外"] * 4, 1):
    REPS.append(dict(code=f"S{i:02d}", name=pname(), region=reg, title="資深業務" if R.random() < .4 else "業務專員",
                     hire=date(R.randint(2013, 2022), R.randint(1, 12), 1), leave=None))
REP = {r["code"]: r for r in REPS}
REP["S07"]["leave"] = date(2025, 6, 30)
REP["S12"]["leave"] = date(2026, 3, 31)
REPS.append(dict(code="S17", name=pname(), region="中區", title="業務專員", hire=date(2025, 7, 1), leave=None))
REPS.append(dict(code="S18", name=pname(), region="南區", title="業務專員", hire=date(2026, 4, 1), leave=None))
REP = {r["code"]: r for r in REPS}
SUCCESSOR = {"S07": "S17", "S12": "S18"}


def rep_active(r, d):
    return r["hire"] <= d and (r["leave"] is None or d <= r["leave"])


def pick_rep(region, d):
    return R.choice([r for r in REPS if r["region"] == region and rep_active(r, d)])["code"]


# ---------------------------------------------------------------- 客戶
REGION_CITIES = {"北區": ["臺北市", "新北市", "桃園市", "新竹市", "新竹縣", "基隆市"],
                 "中區": ["臺中市", "彰化縣", "苗栗縣", "南投縣"], "南區": ["臺南市", "高雄市", "嘉義縣", "屏東縣"]}
EXPORT = [("美國", "Inc."), ("越南", "JSC"), ("德國", "GmbH"), ("日本", "Co., Ltd."), ("泰國", "Co., Ltd."),
          ("墨西哥", "S.A. de C.V."), ("印度", "Pvt. Ltd.")]
NM = "永昇大成宏泰鼎益東聯協和全興嘉華新順隆富信達立群佳運久盛天祥建豐冠勝銘傑祐崇德正光茂源"
IND = ["機械", "工業", "精密", "科技", "企業", "實業", "自動化", "電機", "五金", "動力", "機電", "工程", "傳動", "機器"]
EN1 = ["Apex", "Nordic", "Pacific", "Summit", "Vertex", "Orion", "Delta", "Crest", "Harbor", "Pioneer", "Atlas",
       "Zenith", "Lumen", "Keystone", "Bright", "Meridian", "Northstar", "Granite"]
EN2 = ["Motion", "Automation", "Machinery", "Industrial", "Drives", "Robotics", "Systems", "Engineering", "Components"]
_names = set()


def cname(export, country_suffix=None, unique=True):
    while True:
        if export:
            n = f"{R.choice(EN1)} {R.choice(EN2)} {country_suffix}"
        else:
            n = R.choice(NM) + R.choice(NM) + R.choice(IND) + R.choice(["股份有限公司", "有限公司", "股份有限公司"])
        if not unique:
            return n
        if n not in _names:
            _names.add(n)
            return n


CUSTS = []


def new_customer(created, region, kind="一般", test=False, lead=None, owner=None):
    export = region == "海外"
    c = dict(id=None, created=created, region=region, kind=kind, test=test, lead=lead)
    if export:
        country, suf = R.choice(EXPORT)
        c.update(name=cname(True, suf), country=country, city=None, cur="USD", terms=R.choice([60, 60, 90]),
                 method="電匯")
    else:
        c.update(name=cname(False), country="台灣", city=R.choice(REGION_CITIES[region]), cur="TWD",
                 terms=R.choices([30, 60, 90], [3, 5, 2])[0], method="票據" if R.random() < .35 else "電匯")
    if kind == "關係企業":
        c["method"] = "電匯"
    c["taxid"] = "00000000" if test else (None if export else f"{R.randint(10000000, 99999999)}")
    c["owner_hist"] = [(created, owner or pick_rep(region, max(created, START) if created < START else created))]
    c["lam"] = lognorm(0.40, 0.6) * (1.6 if kind == "經銷商" else 1.0)
    c["size"] = lognorm(1.0, 0.55) * (1.5 if kind in ("經銷商", "關係企業") else 1.0)
    w = [R.random() ** 2 for _ in LINES]
    c["pref"] = w
    c["start"] = None  # 開始下單日
    c["end"] = None  # 停止往來日
    c["first_inv"] = None
    CUSTS.append(c)
    return c


def owner_at(c, d):
    o = c["owner_hist"][0][1]
    for f, r in c["owner_hist"]:
        if f <= d:
            o = r
    return o


# 既有客戶（2024 年以前建檔）
for i in range(330):
    reg = R.choices(["北區", "中區", "南區", "海外"], [42, 26, 18, 14])[0]
    kind = "一般"
    if reg != "海外" and R.random() < .16:
        kind = "經銷商"
    c = new_customer(date(R.randint(2010, 2023), R.randint(1, 12), R.randint(1, 28)), reg, kind)
    c["owner_hist"] = [(c["created"], pick_rep(reg, START))]
    c["start"] = START
    if R.random() < .26:
        c["end"] = date(2024, 3, 1) + timedelta(days=R.randint(0, 960))
# 關係企業 12 家（國內，月結）
for i in range(12):
    reg = R.choice(["北區", "中區", "南區"])
    c = new_customer(date(R.randint(2008, 2020), R.randint(1, 12), R.randint(1, 28)), reg, "關係企業")
    c["owner_hist"] = [(c["created"], pick_rep(reg, START))]
    c["start"] = START
    c["lam"] = lognorm(0.9, 0.3)
# 測試客戶（資訊部驗收用，統一編號 00000000，名稱看不出來）
for dt in (date(2024, 2, 5), date(2024, 2, 5), date(2024, 9, 16), date(2025, 3, 10), date(2025, 3, 10), date(2026, 1, 12)):
    reg = R.choice(["北區", "中區", "南區"])
    c = new_customer(dt, reg, "一般", test=True)
    c["start"] = dt + timedelta(days=3)
    c["lam"] = 0.75
    c["size"] = 2.6

# ---------------------------------------------------------------- 行銷活動、名單、商機
STAGES = ["探詢", "需求確認", "報價", "議價"]
PROB = {"探詢": 10, "需求確認": 25, "報價": 50, "議價": 75, "贏單": 100, "輸單": 0}
LOSE_P = {"探詢": .28, "需求確認": .24, "報價": .25, "議價": .30}
LOSS_RSN = ["價格", "交期", "競品", "客戶預算凍結", "規格不符"]
CAMPS, LEADS, OPPS, QUOTES = [], [], [], []
ORDERS = []
CONV = {"展覽": .08, "線上廣告": .05, "技術研討會": .12, "EDM": .04, "官網詢價": .10, "客戶轉介": .22, "電話開發": .06}


def lead_region():
    return R.choices(["北區", "中區", "南區", "海外"], [40, 26, 18, 16])[0]


def ts(d):
    return f"{d.isoformat()} {R.randint(8, 18):02d}:{R.randint(0, 59):02d}:{R.randint(0, 59):02d}"


def build_order_lines(c, d, target_twd):
    y = d.year
    k = R.choices([1, 2, 3, 4], [3, 4, 2, 1])[0]
    lines = []
    parts = [R.random() + .3 for _ in range(k)]
    tot = sum(parts)
    used = set()
    for pt in parts:
        lw = c["pref"]
        cands = [p for p in PRODS if p["sku"] not in used and p["launch"] <= d]
        ws = [p["pop"] * (lw[[l[0] for l in LINES].index(p["lcode"])] + .05) for p in cands]
        p = R.choices(cands, ws)[0]
        used.add(p["sku"])
        disc = round(R.uniform(.06, .15) if c["kind"] == "經銷商" else R.choice([0, 0, .02, .03, .05, .08]), 2)
        unit = p["price"][y] if c["cur"] == "TWD" else round(p["price"][y] / 31.0, 2)
        unit_twd = p["price"][y]
        qty = max(1, round(target_twd * pt / tot / (unit_twd * (1 - disc))))
        lines.append([p["sku"], qty, unit, disc])
    return lines


def make_order(c, d, target_twd, opp=None):
    if d > END:
        return None
    o = dict(cust=c, d=d, rep=owner_at(c, d), opp=opp, cur=c["cur"],
             lines=build_order_lines(c, d, target_twd))
    ORDERS.append(o)
    return o


def stage_log(o, d, frm, to):
    o["log"].append((d, frm, to))


def sim_opp(created, kind, owner, cust, lead, amount, cur, region):
    o = dict(created=created, kind=kind, owner=owner, cust=cust, lead=lead, amount=amount, cur=cur, region=region,
             stage="探詢", closed=None, loss=None, merged=None, log=[], quote_dt=None,
             exp_close=created + timedelta(days=R.randint(45, 120)))
    o["prob"] = PROB["探詢"]
    stage_log(o, created, None, "探詢")
    OPPS.append(o)
    d = created
    for st in STAGES:
        if R.random() < .07:  # 停滯：不再更新
            break
        d = d + timedelta(days=max(2, round(lognorm(13, .6))))
        if d > END:
            break
        if R.random() < LOSE_P[st]:
            stage_log(o, d, st, "輸單")
            o.update(stage="輸單", closed=d, loss=R.choice(LOSS_RSN), prob=0)
            break
        nxt = STAGES[STAGES.index(st) + 1] if st != "議價" else "贏單"
        stage_log(o, d, st, nxt)
        o["stage"] = nxt
        o["prob"] = max(5, min(95, PROB[nxt] + R.choice([0, 0, 0, -5, 5, 10, -10]))) if nxt != "贏單" else 100
        if nxt == "報價":
            o["quote_dt"] = d
            if o["kind"] == "新客戶" and o["cust"] is None:
                c = new_customer(d, region, "經銷商" if R.random() < .08 and region != "海外" else "一般",
                                 lead=lead, owner=owner)
                o["cust"] = c
        if nxt == "贏單":
            o["closed"] = d
            break
    return o


for (y, m) in MONTHS:
    for _ in range(R.choice([1, 2, 2, 3])):
        ch = R.choices(["展覽", "線上廣告", "技術研討會", "EDM"], [2, 4, 2, 2])[0]
        sd = rand_bday(y, m)
        ed = sd + timedelta(days=R.randint(2, 4) if ch == "展覽" else R.randint(7, 45))
        cost = {"展覽": (1.2e6, 3.5e6), "線上廣告": (3e5, 1.2e6), "技術研討會": (2e5, 6e5), "EDM": (3e4, 1.2e5)}[ch]
        cost = round(R.uniform(*cost), -3)
        nl = {"展覽": (120, 300), "線上廣告": (80, 250), "技術研討會": (40, 100), "EDM": (30, 150)}[ch]
        cp = dict(id=f"CP{y % 100:02d}{m:02d}{len(CAMPS) % 100:02d}", name=f"{y}年{m}月{ch}"
                  + R.choice(["－自動化展", "－新品發表", "－產業應用", "－春季", "－秋季", "－客戶回訪", ""]),
                  ch=ch, sd=sd, ed=ed, cost=cost, budget=round(cost * R.uniform(.9, 1.2), -4))
        CAMPS.append(cp)
        for _ in range(R.randint(*nl)):
            ld = sd + timedelta(days=R.randint(0, (ed - sd).days + 10))
            if ld <= END:
                LEADS.append(dict(d=ld, camp=cp, src=ch, region=lead_region()))
    for _ in range(R.randint(40, 70)):
        LEADS.append(dict(d=rand_bday(y, m), camp=None, src=R.choices(["官網詢價", "客戶轉介", "電話開發"], [5, 2, 3])[0],
                          region=lead_region()))
LEADS.sort(key=lambda x: x["d"])
for i, ld in enumerate(LEADS, 1):
    ld["id"] = f"LD{i:06d}"
    ld["company"] = cname(ld["region"] == "海外", R.choice(EXPORT)[1], unique=False)
    ld["opp"] = None
    age = (END - ld["d"]).days
    if R.random() < CONV[ld["src"]]:
        od = bday(ld["d"] + timedelta(days=R.randint(3, 25)))
        if od <= END:
            cur = "USD" if ld["region"] == "海外" else "TWD"
            amt = round(lognorm(450_000, .6), -3)
            if cur == "USD":
                amt = round(amt / 31.0, -2)
            owner = pick_rep(ld["region"], od)
            ld["opp"] = sim_opp(od, "新客戶", owner, None, ld, amt, cur, ld["region"])
    if ld["opp"]:
        ld["status"] = "已轉商機"
    elif age > 45:
        ld["status"] = R.choice(["不合格", "不合格", "未回應"])
    else:
        ld["status"] = R.choice(["新", "聯繫中"])

# 既有客戶擴展商機（每月 30~50 件）
for (y, m) in MONTHS:
    for _ in range(R.randint(30, 50)):
        d = rand_bday(y, m)
        act = [c for c in CUSTS if not c["test"] and c["start"] and c["start"] <= d and (c["end"] is None or c["end"] > d)]
        if not act:
            continue
        c = R.choice(act)
        amt = round(lognorm(1_200_000, .7) * c["size"], -3)
        if c["cur"] == "USD":
            amt = round(amt / 31.0, -2)
        sim_opp(d, "既有客戶擴展", owner_at(c, d), c, None, amt, c["cur"], c["region"])

# 重複建立的商機（5%）
for o in list(OPPS):
    if R.random() < .05:
        d = o["created"] + timedelta(days=R.randint(1, 7))
        if d > END:
            continue
        dup = dict(o, created=d, log=[], stage="探詢", prob=PROB["探詢"], closed=None, loss=None, merged=o, quote_dt=None,
                   owner=o["owner"] if R.random() < .6 else pick_rep(o["region"], d))
        stage_log(dup, d, None, "探詢")
        if R.random() < .4:
            cd = d + timedelta(days=R.randint(10, 40))
            if cd <= END:
                stage_log(dup, cd, "探詢", "輸單")
                dup.update(stage="輸單", closed=cd, loss="重複建立", prob=0)
        OPPS.append(dup)

OPPS.sort(key=lambda o: o["created"])
for i, o in enumerate(OPPS, 1):
    o["id"] = f"OP{i:06d}"

# 贏單 → 訂單；新客戶開始往來
for o in OPPS:
    if o["stage"] != "贏單" or o["merged"] is not None:
        continue
    c = o["cust"]
    od = bday(o["closed"] + timedelta(days=R.randint(1, 10)))
    twd = o["amount"] * (31.0 if o["cur"] == "USD" else 1)
    if make_order(c, od, twd, o) and o["kind"] == "新客戶":
        c["start"] = od + timedelta(days=20)
        if R.random() < .3:
            c["end"] = c["start"] + timedelta(days=R.randint(120, 900))

# 經常性訂單
SEAS = {1: .95, 2: .75, 3: 1.05, 4: 1.0, 5: 1.0, 6: 1.02, 7: .98, 8: .97, 9: 1.05, 10: 1.08, 11: 1.1, 12: 1.12}
TREND = {2024: 1.0, 2025: 1.07, 2026: 1.03}
for c in CUSTS:
    if not c["start"]:
        continue
    for (y, m) in MONTHS:
        if date(y, m, 1) < c["start"].replace(day=1):
            continue
        for _ in range(poisson(c["lam"] * SEAS[m] * TREND[y])):
            d = rand_bday(y, m)
            if d < c["start"] or (c["end"] and d >= c["end"]):
                continue
            make_order(c, d, lognorm(520_000, .5) * c["size"])

# 業務員離職：客戶移轉給接手者
for c in CUSTS:
    o = c["owner_hist"][-1][1]
    if o in SUCCESSOR:
        c["owner_hist"].append((REP[o]["leave"] + timedelta(days=1), SUCCESSOR[o]))
for o in ORDERS:
    o["rep"] = owner_at(o["cust"], o["d"])

# 客戶編號（依建檔日）
CUSTS.sort(key=lambda c: (c["created"], c["name"]))
for i, c in enumerate(CUSTS, 1):
    c["id"] = f"C{i:05d}"

# ---------------------------------------------------------------- 出貨、發票、折讓
ORDERS.sort(key=lambda o: (o["d"], o["cust"]["id"]))
SHIPS, INVS, MEMOS = [], [], []
_seq = defaultdict(int)


def seqno(prefix, d):
    k = (prefix, d.year, d.month)
    _seq[k] += 1
    return f"{prefix}{d.year % 100:02d}{d.month:02d}{_seq[k]:04d}"


_inv_no = {"AB": 41_000_000, "EX": 10_000}
for o in ORDERS:
    o["no"] = seqno("SO", o["d"])
    if o["opp"] is None and R.random() < .04:
        o["status"] = "已取消"
        continue
    sd = bday(o["d"] + timedelta(days=R.randint(2, 18)))
    if sd > END:
        o["status"] = "已確認"
        continue
    o["status"] = "已結案"
    sh = dict(no=seqno("DN", sd), order=o, d=sd, wh=R.choice(["台中總倉", "台中總倉", "桃園發貨中心"]))
    SHIPS.append(sh)
    pre = "AB" if o["cur"] == "TWD" else "EX"
    _inv_no[pre] += R.randint(1, 3)
    lines = []
    for j, (sku, q, u, disc) in enumerate(o["lines"], 1):
        net_u = round(u * (1 - disc), 2) if o["cur"] == "USD" else round(u * (1 - disc))
        amt = round(q * net_u, 2) if o["cur"] == "USD" else q * net_u
        lines.append(dict(j=j, sku=sku, q=q, u=net_u, amt=amt))
    untaxed = round(sum(x["amt"] for x in lines), 2)
    inv = dict(no=f"{pre}{_inv_no[pre]:08d}", ship=sh, cust=o["cust"], d=sd, cur=o["cur"], amt=untaxed,
               tax=round(untaxed * .05) if o["cur"] == "TWD" else 0, lines=lines, order=o)
    INVS.append(inv)
    r = R.random()
    if r < .02:
        ln = R.choice(lines)
        q = R.randint(1, ln["q"])
        md = bday(sd + timedelta(days=R.randint(5, 45)))
        if md <= END:
            MEMOS.append(dict(inv=inv, cust=o["cust"], d=md, typ="退回", sku=ln["sku"], q=q,
                              amt=round(q * ln["u"], 2) if o["cur"] == "USD" else q * ln["u"], cur=o["cur"],
                              rsn=R.choice(["品質不良", "規格不符", "運送損壞"])))
    elif r < .055:
        md = bday(sd + timedelta(days=R.randint(5, 40)))
        if md <= END:
            a = untaxed * R.uniform(.02, .08)
            MEMOS.append(dict(inv=inv, cust=o["cust"], d=md, typ="折讓", sku=None, q=None,
                              amt=round(a, 2) if o["cur"] == "USD" else round(a), cur=o["cur"],
                              rsn=R.choice(["價格調整", "數量折扣", "延遲交貨"])))
# 經銷商年度銷售折讓（隔年 1 月開立，歸屬前一年度銷售）
for yr in (2024, 2025):
    for c in CUSTS:
        if c["kind"] != "經銷商" or c["test"]:
            continue
        tot = sum(i["amt"] for i in INVS if i["cust"] is c and i["d"].year == yr)
        if tot > 0:
            MEMOS.append(dict(inv=None, cust=c, d=bday(date(yr + 1, 1, R.randint(14, 24))), typ="年度折讓", sku=None,
                              q=None, amt=round(tot * .015), cur=c["cur"], rsn=f"{yr} 年度銷售折讓"))
MEMOS.sort(key=lambda x: (x["d"], x["cust"]["id"]))
for mm in MEMOS:
    mm["no"] = seqno("CM", mm["d"])
for inv in INVS:
    c = inv["cust"]
    if c["first_inv"] is None:
        c["first_inv"] = inv["d"]


def inv_twd(amount, cur, d):
    return round(amount * avg_rate(d)) if cur == "USD" else round(amount)


# ---------------------------------------------------------------- 股價
TRADE_DAYS = []
_d = date(2024, 1, 2)
HOL = {date(2024, 2, 8), date(2024, 2, 9), date(2024, 2, 12), date(2024, 2, 13), date(2024, 2, 14), date(2024, 4, 4),
       date(2024, 4, 5), date(2024, 5, 1), date(2024, 6, 10), date(2024, 9, 17), date(2024, 10, 10),
       date(2025, 1, 1), date(2025, 1, 27), date(2025, 1, 28), date(2025, 1, 29), date(2025, 1, 30), date(2025, 1, 31),
       date(2025, 2, 28), date(2025, 4, 3), date(2025, 4, 4), date(2025, 5, 1), date(2025, 5, 30), date(2025, 10, 6),
       date(2025, 10, 10), date(2026, 1, 1), date(2026, 2, 16), date(2026, 2, 17), date(2026, 2, 18),
       date(2026, 2, 19), date(2026, 2, 20), date(2026, 4, 3), date(2026, 4, 6), date(2026, 5, 1), date(2026, 6, 19),
       date(2026, 9, 25), date(2026, 10, 9)}
while _d <= END:
    if _d.weekday() < 5 and _d not in HOL:
        TRADE_DAYS.append(_d)
    _d += timedelta(days=1)
PX = {}
_p = 41.5
for d in TRADE_DAYS:
    if d == date(2025, 7, 15):
        _p = (_p - 3.0) / 1.05  # 除權息
    if d == date(2026, 7, 14):
        _p = _p - 4.0
    _p = max(20, _p * math.exp(R.gauss(0.0005, 0.016)))
    PX[d] = round(_p, 2 if _p < 50 else 1) if _p < 100 else round(_p, 1)


def px_on(d):
    while d not in PX:
        d -= timedelta(days=1)
    return PX[d]


# ---------------------------------------------------------------- 會計科目
# (科目代號, 名稱, 報表項目, 正常餘額)
ACCTS = [
    ("110101", "現金及約當現金－台幣存款", "1100", "D"),
    ("110102", "現金及約當現金－外幣存款", "1100", "D"),
    ("111001", "透過損益按公允價值衡量之金融資產－貨幣市場基金", "1110", "D"),
    ("115001", "應收票據", "1150", "D"),
    ("117001", "應收帳款", "1170", "D"),
    ("117901", "備抵損失－應收帳款", "1170", "C"),
    ("118001", "應收帳款－關係人", "1180", "D"),
    ("120001", "其他應收款", "1200", "D"),
    ("130101", "原料", "130X", "D"),
    ("130501", "製成品及商品", "130X", "D"),
    ("130901", "備抵存貨跌價損失", "130X", "C"),
    ("141001", "預付款項", "1410", "D"),
    ("147001", "其他流動資產－暫付款", "1470", "D"),
    ("147601", "其他金融資產－流動（三個月以上定期存款）", "1476", "D"),
    ("151701", "透過其他綜合損益按公允價值衡量之金融資產－非流動", "1517", "D"),
    ("155001", "採用權益法之投資", "1550", "D"),
    ("160101", "土地", "1600", "D"),
    ("161001", "房屋及建築", "1600", "D"),
    ("162001", "機器設備", "1600", "D"),
    ("169001", "累計折舊－房屋及建築", "1600", "C"),
    ("169002", "累計折舊－機器設備", "1600", "C"),
    ("175501", "使用權資產－建築物", "1755", "D"),
    ("175601", "累計折舊－使用權資產", "1755", "C"),
    ("176001", "投資性不動產", "1760", "D"),
    ("178001", "電腦軟體", "1780", "D"),
    ("178101", "累計攤銷－電腦軟體", "1780", "C"),
    ("192001", "存出保證金", "1920", "D"),
    ("199501", "預付設備款", "1990", "D"),
    ("210001", "短期借款－銀行", "2100", "C"),
    ("211001", "應付短期票券", "2110", "C"),
    ("215001", "應付票據", "2150", "C"),
    ("217001", "應付帳款", "2170", "C"),
    ("218001", "應付帳款－關係人", "2180", "C"),
    ("220001", "應付薪資及獎金", "2200", "C"),
    ("220002", "應付費用", "2200", "C"),
    ("220003", "應付利息", "2200", "C"),
    ("221601", "應付股利", "2216", "C"),
    ("223001", "本期所得稅負債", "2230", "C"),
    ("228001", "租賃負債－流動", "2280", "C"),
    ("232001", "一年內到期長期借款", "2320", "C"),
    ("253001", "應付公司債", "2530", "C"),
    ("254001", "長期借款－銀行", "2540", "C"),
    ("257001", "遞延所得稅負債", "2570", "C"),
    ("258001", "租賃負債－非流動", "2580", "C"),
    ("263001", "長期應付款－關係人", "2630", "C"),
    ("263501", "特別股負債－非流動", "2635", "C"),
    ("264001", "淨確定福利負債－非流動", "2640", "C"),
    ("264501", "存入保證金", "2645", "C"),
    ("311001", "普通股股本", "3110", "C"),
    ("314001", "待分配股票股利", "3140", "C"),
    ("320001", "資本公積－普通股股票溢價", "3200", "C"),
    ("331001", "法定盈餘公積", "3310", "C"),
    ("335001", "未分配盈餘", "3350", "C"),
    ("340001", "透過其他綜合損益按公允價值衡量之金融資產未實現評價損益", "3400", "C"),
    ("350001", "庫藏股票", "3500", "D"),
    ("410001", "銷貨收入", "4000", "C"),
    ("417001", "銷貨退回", "4000", "D"),
    ("419001", "銷貨折讓", "4000", "D"),
    ("461001", "工程收入", "4000", "C"),
    ("511001", "銷貨成本", "5000", "D"),
    ("512001", "存貨跌價損失（回升利益）", "5000", "D"),
    ("513001", "進銷貨運費", "5000", "D"),
    ("561001", "營建工程成本", "5000", "D"),
    ("611001", "推銷費用－薪資", "6100", "D"),
    ("611501", "推銷費用－佣金", "6100", "D"),
    ("612001", "推銷費用－廣告費", "6100", "D"),
    ("613001", "推銷費用－運費", "6100", "D"),
    ("621001", "管理費用－薪資", "6200", "D"),
    ("622001", "管理費用－租金", "6200", "D"),
    ("623001", "管理費用－折舊", "6200", "D"),
    ("623601", "管理費用－攤銷", "6200", "D"),
    ("624001", "管理費用－保險費", "6200", "D"),
    ("625001", "管理費用－獎金", "6200", "D"),
    ("629001", "管理費用－其他", "6200", "D"),
    ("631001", "研究發展費用", "6300", "D"),
    ("645001", "預期信用減損損失（利益）", "6450", "D"),
    ("710001", "利息收入", "7100", "C"),
    ("701001", "租金收入", "7010", "C"),
    ("701301", "股利收入", "7010", "C"),
    ("701901", "其他收入－保險理賠", "7010", "C"),
    ("702101", "處分不動產、廠房及設備利益", "7020", "C"),
    ("702301", "外幣兌換利益（損失）", "7020", "C"),
    ("702351", "透過損益按公允價值衡量之金融資產評價利益", "7020", "C"),
    ("702401", "投資性不動產公允價值調整利益（損失）", "7020", "C"),
    ("702901", "災害損失", "7020", "D"),
    ("705101", "利息費用－銀行借款", "7050", "D"),
    ("705102", "利息費用－應付短期票券", "7050", "D"),
    ("705103", "利息費用－應付公司債", "7050", "D"),
    ("705104", "利息費用－租賃負債", "7050", "D"),
    ("705105", "利息費用－特別股負債", "7050", "D"),
    ("705106", "利息費用－關係人借款", "7050", "D"),
    ("706001", "採用權益法認列之關聯企業損益份額", "7060", "C"),
    ("795001", "所得稅費用－當期", "7950", "D"),
    ("795002", "所得稅費用－遞延", "7950", "D"),
]
ACCT = {a[0]: a for a in ACCTS}
FS_ITEMS = [  # 報表項目代碼, 名稱, 報表, 區段, 排序
    ("1100", "現金及約當現金", "BS", "流動資產"), ("1110", "透過損益按公允價值衡量之金融資產－流動", "BS", "流動資產"),
    ("1150", "應收票據淨額", "BS", "流動資產"), ("1170", "應收帳款淨額", "BS", "流動資產"),
    ("1180", "應收帳款－關係人淨額", "BS", "流動資產"), ("1200", "其他應收款", "BS", "流動資產"),
    ("130X", "存貨", "BS", "流動資產"), ("1410", "預付款項", "BS", "流動資產"), ("1470", "其他流動資產", "BS", "流動資產"),
    ("1476", "其他金融資產－流動", "BS", "流動資產"),
    ("1517", "透過其他綜合損益按公允價值衡量之金融資產－非流動", "BS", "非流動資產"),
    ("1550", "採用權益法之投資", "BS", "非流動資產"), ("1600", "不動產、廠房及設備", "BS", "非流動資產"),
    ("1755", "使用權資產", "BS", "非流動資產"), ("1760", "投資性不動產淨額", "BS", "非流動資產"),
    ("1780", "無形資產", "BS", "非流動資產"), ("1920", "存出保證金", "BS", "非流動資產"),
    ("1990", "其他非流動資產－其他", "BS", "非流動資產"),
    ("2100", "短期借款", "BS", "流動負債"), ("2110", "應付短期票券", "BS", "流動負債"), ("2150", "應付票據", "BS", "流動負債"),
    ("2170", "應付帳款", "BS", "流動負債"), ("2180", "應付帳款－關係人", "BS", "流動負債"),
    ("2200", "其他應付款", "BS", "流動負債"), ("2216", "應付股利", "BS", "流動負債"),
    ("2230", "本期所得稅負債", "BS", "流動負債"), ("2280", "租賃負債－流動", "BS", "流動負債"),
    ("2320", "一年或一營業週期內到期長期負債", "BS", "流動負債"),
    ("2530", "應付公司債", "BS", "非流動負債"), ("2540", "長期借款", "BS", "非流動負債"),
    ("2570", "遞延所得稅負債", "BS", "非流動負債"), ("2580", "租賃負債－非流動", "BS", "非流動負債"),
    ("2630", "長期應付票據及款項－關係人", "BS", "非流動負債"), ("2635", "特別股負債－非流動", "BS", "非流動負債"),
    ("2640", "淨確定福利負債－非流動", "BS", "非流動負債"), ("2645", "存入保證金", "BS", "非流動負債"),
    ("3110", "普通股股本", "BS", "權益"), ("3140", "待分配股票股利", "BS", "權益"), ("3200", "資本公積", "BS", "權益"),
    ("3310", "法定盈餘公積", "BS", "權益"), ("3350", "未分配盈餘", "BS", "權益"), ("3400", "其他權益", "BS", "權益"),
    ("3500", "庫藏股票", "BS", "權益"),
    ("4000", "營業收入", "IS", "營業收入"), ("5000", "營業成本", "IS", "營業成本"),
    ("6100", "推銷費用", "IS", "營業費用"), ("6200", "管理費用", "IS", "營業費用"), ("6300", "研究發展費用", "IS", "營業費用"),
    ("6450", "預期信用減損損失（利益）", "IS", "營業費用"),
    ("7100", "利息收入", "IS", "營業外收入及支出"), ("7010", "其他收入", "IS", "營業外收入及支出"),
    ("7020", "其他利益及損失", "IS", "營業外收入及支出"), ("7050", "財務成本", "IS", "營業外收入及支出"),
    ("7060", "採用權益法認列之關聯企業及合資損益之份額", "IS", "營業外收入及支出"),
    ("7950", "所得稅費用（利益）", "IS", "所得稅"),
]
FS_SECT = {f[0]: f[3] for f in FS_ITEMS}
PL_ACCTS = [a[0] for a in ACCTS if FS_SECT[a[2]] in ("營業收入", "營業成本", "營業費用", "營業外收入及支出", "所得稅")]
PRETAX_ACCTS = [a for a in PL_ACCTS if not a.startswith("795")]
CF_ITEMS = [  # 代碼, 名稱, 活動
    ("A110", "收取客戶款項", "營業"), ("A120", "支付供應商及員工款項", "營業"), ("A130", "收取之利息", "營業"),
    ("A140", "支付之利息", "營業"), ("A150", "支付之所得稅", "營業"), ("A160", "收取之租金", "營業"),
    ("B010", "購置不動產、廠房及設備", "投資"), ("B020", "處分不動產、廠房及設備價款", "投資"),
    ("B030", "購置投資性不動產", "投資"), ("B040", "取得無形資產", "投資"),
    ("B050", "取得（處分）透過損益按公允價值衡量之金融資產", "投資"), ("B060", "其他金融資產（定期存款）增減", "投資"),
    ("B070", "收取之股利", "投資"), ("B080", "預付設備款增加", "投資"),
    ("C010", "短期借款增減", "籌資"), ("C020", "應付短期票券增減", "籌資"), ("C030", "舉借長期借款", "籌資"),
    ("C040", "償還長期借款", "籌資"), ("C050", "發行公司債", "籌資"), ("C060", "租賃本金償還", "籌資"),
    ("C070", "發放現金股利", "籌資"), ("C080", "現金增資", "籌資"), ("C090", "庫藏股票買回成本", "籌資"),
    ("D010", "匯率變動對現金之影響", "匯率影響"), ("Z010", "現金帳戶間移轉", "內部移轉"),
]
CASH = {"110101", "110102"}

OPEN = {  # 2023-12-31 已審定資產負債表（借正貸負）
    "110101": 68_000_000, "110102": round(400_000 * 30.71), "111001": 0, "115001": 18_000_000,
    "117001": 115_080_000 + round(1_300_000 * 30.71), "117901": -2_150_000, "118001": 12_000_000,
    "120001": 1_200_000, "130101": 48_000_000, "130501": 150_000_000, "130901": -5_400_000, "141001": 0,
    "147001": 3_200_000, "147601": 0, "151701": 22_000_000, "155001": 64_000_000, "160101": 180_000_000,
    "161001": 260_000_000, "162001": 420_000_000, "169001": -98_000_000, "169002": -212_000_000,
    "176001": 85_000_000, "178001": 9_600_000, "178101": -5_760_000, "192001": 6_000_000,
    "210001": -40_000_000, "215001": -22_000_000, "217001": -95_000_000, "218001": -18_000_000,
    "220001": -7_800_000, "220002": -2_100_000, "220003": -300_000, "223001": -28_000_000,
    "232001": -48_000_000, "254001": -168_000_000, "257001": -9_500_000, "263001": -20_000_000,
    "263501": -30_000_000, "264001": -18_000_000, "264501": -1_500_000,
    "311001": -500_000_000, "320001": -120_000_000, "331001": -60_000_000, "340001": -2_400_000,
}
# 租賃：2023-01 起 5 年、月付 75 萬、年利率 2.4%
LEASE_PMT, LEASE_R = 750_000, 0.024 / 12
LEASE_PV = round(LEASE_PMT * (1 - (1 + LEASE_R) ** -60) / LEASE_R)
_lb = LEASE_PV
for _ in range(12):
    _lb = _lb - (LEASE_PMT - round(_lb * LEASE_R))
LEASE_OPEN = _lb
OPEN["175501"] = LEASE_PV
OPEN["175601"] = -round(LEASE_PV / 60 * 12)


def lease_next12(bal):
    p = 0
    b = bal
    for _ in range(12):
        if b <= 0:
            break
        pr = min(b, LEASE_PMT - round(b * LEASE_R))
        p += pr
        b -= pr
    return p


_ln12 = lease_next12(LEASE_OPEN)
OPEN["228001"] = -_ln12
OPEN["258001"] = -(LEASE_OPEN - _ln12)
OPEN["335001"] = -sum(OPEN.values())  # 未分配盈餘為平衡數
SHARES_OPEN = 50_000_000


# ---------------------------------------------------------------- 總帳
class Ledger:
    def __init__(self):
        self.jes = []
        self.bal = defaultdict(int)
        for a, v in OPEN.items():
            self.bal[a] += v
        self.n = 0

    def je(self, d, typ, src, lines, memo, rev_of=None, sts="P", usr=None):
        ls = []
        for ln in lines:
            a, amt = ln[0], ln[1]
            kw = ln[2] if len(ln) > 2 else {}
            if amt == 0 and not kw.get("keep"):
                continue
            assert a in ACCT, a
            if a in CASH:
                assert kw.get("cf"), (a, memo)
            ls.append(dict(a=a, dr=amt if amt > 0 else 0, cr=-amt if amt < 0 else 0, cur=kw.get("cur", "TWD"),
                           fx=kw.get("fx"), cp=kw.get("cp"), cf=kw.get("cf") if a in CASH else None,
                           m=kw.get("m")))
        if not ls:
            return None
        assert sum(x["dr"] for x in ls) == sum(x["cr"] for x in ls), (memo, ls)
        self.n += 1
        j = dict(d=d, typ=typ, src=src, lines=ls, memo=memo, rev_of=rev_of, sts=sts, seq=self.n,
                 usr=usr or {"AR": "ARBATCH", "INV": "INVBATCH", "AP": "APBATCH", "CSH": "TRBATCH"}.get(src, "GL01"))
        if sts == "P":
            for x in ls:
                self.bal[x["a"]] += x["dr"] - x["cr"]
        self.jes.append(j)
        return j

    def reverse(self, j, d, memo):
        lines = [(x["a"], x["cr"] - x["dr"], dict(cur=x["cur"], fx=-x["fx"] if x["fx"] else None, cp=x["cp"],
                                                   cf=x["cf"])) for x in j["lines"]]
        return self.je(d, "REV", j["src"], lines, memo, rev_of=j)


def build_gl():
    G = Ledger()
    st = dict(usd_ar=round(1_300_000 * 100), usd_ar_book=round(1_300_000 * 30.71), usd_bank=40_000_000,
              loanA=216_000_000, loanB=0, lease=LEASE_OPEN, shares=SHARES_OPEN, tsy=0, cp=0, bond=0)
    # 期初 2023-12-31 重分類（長期借款一年內到期、租賃負債流動部分）於 2024-01-01 迴轉
    G.je(date(2024, 1, 1), "REV", "MAN", [("232001", 48_000_000), ("254001", -48_000_000),
                                          ("228001", _ln12), ("258001", -_ln12)],
         "迴轉 2023/12/31 長期負債一年內到期重分類（前系統傳票）")
    G.je(date(2024, 1, 1), "REV", "MAN", [("220001", 7_800_000), ("625001", -7_800_000)],
         "迴轉 2023/12 應付獎金估列（前系統傳票）")
    # ---- 收款事件
    coll = defaultdict(list)  # date -> list of (kind, cust, acct, twd or None, usd_cents)
    bad = []
    rebate_credit = defaultdict(int)
    memos_by_inv = defaultdict(list)
    for mm in MEMOS:
        if mm["inv"] is not None:
            memos_by_inv[mm["inv"]["no"]].append(mm)
    rebates = defaultdict(list)
    for mm in MEMOS:
        if mm["typ"] == "年度折讓" and not mm["cust"]["test"]:
            rebates[mm["cust"]["id"]].append(mm)
    for inv in INVS:
        c = inv["cust"]
        if c["test"]:
            continue
        acct = "118001" if c["kind"] == "關係企業" else "117001"
        net = inv["amt"] - sum(m["amt"] for m in memos_by_inv[inv["no"]])
        last_m = max([m["d"] for m in memos_by_inv[inv["no"]]], default=inv["d"])
        due = inv["d"] + timedelta(days=c["terms"])
        delay = max(-10, min(60, round(R.gauss(5, 12))))
        if R.random() < .03:
            delay += R.randint(60, 150)
        cd = bday(max(due + timedelta(days=delay), last_m + timedelta(days=1)))
        if c["cur"] == "TWD":
            for rb in rebates.get(c["id"], []):
                if rb["d"] < cd and rb.get("left", rb["amt"]) > 0:
                    use = min(rb.get("left", rb["amt"]), net)
                    rb["left"] = rb.get("left", rb["amt"]) - use
                    net -= use
        if net <= 0:
            continue
        if c["cur"] == "TWD" and c["kind"] != "關係企業" and R.random() < .004:
            bad.append(dict(cust=c, acct=acct, amt=net, due=due, wo=due + timedelta(days=365)))
            continue
        if c["cur"] == "USD":
            coll[cd].append(("cash_usd", c, acct, None, round(net * 100)))
        elif c["method"] == "票據":
            coll[cd].append(("note_in", c, acct, net, 0))
            coll[bday(cd + timedelta(days=R.choice([30, 60, 60, 90])))].append(("note_mat", c, "115001", net, 0))
        else:
            coll[cd].append(("cash", c, acct, net, 0))
    # 期初應收收款
    for i in range(30):
        d = bday(date(2024, 1, 5) + timedelta(days=i * 2))
        coll[d].append(("cash", None, "117001", 115_080_000 // 30 + (115_080_000 % 30 if i == 0 else 0), 0))
        coll[d].append(("cash_usd", None, "117001", None, 1_300_000 * 100 // 30 + (1_300_000 * 100 % 30 if i == 0 else 0)))
    for i in range(6):
        coll[bday(date(2024, 1, 10) + timedelta(days=i * 7))].append(("cash", None, "118001", 2_000_000, 0))
        coll[bday(date(2024, 1, 8) + timedelta(days=i * 8))].append(("note_mat", None, "115001", 3_000_000, 0))
    # 應付款項排程
    pay = defaultdict(list)  # date -> list of (acct, amt, kind)
    for i in range(5):
        pay[bday(date(2024, 1, 10) + timedelta(days=i * 10))].append(("217001", 19_000_000, "wire"))
    for i in range(3):
        pay[bday(date(2024, 1, 20) + timedelta(days=i * 20))].append(("218001", 6_000_000, "wire"))
    for i in range(2):
        pay[bday(date(2024, 1, 15) + timedelta(days=i * 25))].append(("215001", 11_000_000, "note_pay"))
    inv_by_day = defaultdict(list)
    for inv in INVS:
        if not inv["cust"]["test"]:
            inv_by_day[inv["d"]].append(inv)
    memo_by_day = defaultdict(list)
    for mm in MEMOS:
        if not mm["cust"]["test"]:
            memo_by_day[mm["d"]].append(mm)
    # 不動產、廠房及設備
    machines = [(date(2016, 1, 1), 420_000_000, 120)]  # (取得, 成本, 月數) 期初機器以直線 3.5M/月
    capex = {date(2024, 5, 20): ("162001", 60_000_000), date(2025, 4, 18): ("162001", 120_000_000),
             date(2026, 2, 11): ("162001", 45_000_000), date(2026, 6, 23): ("161001", 25_000_000),
             date(2025, 10, 28): ("161001", 260_000_000)}
    buildings = [(date(2000, 1, 1), 260_000_000, 480)]
    bld_dep = 260_000_000 // 480
    prev_bonus_acc = None
    prev_rcl = None
    bonus_unpaid = 0
    q_bonus = defaultdict(int)
    prev_comm = 2_100_000
    tax_year = defaultdict(int)
    tax_paid_prov = defaultdict(int)
    ni_year = {}
    adv = 3_200_000
    fvtpl = 0
    pref_acc = 0
    bond_acc = 0
    rel_acc = 0
    pj = []  # 工程
    for (y, m) in MONTHS:
        d1 = date(y, m, 1)
        dl = mlast(y, m)
        dle = bday_back(dl)
        pl_start = sum(G.bal[a] for a in PRETAX_ACCTS)
        # ---- 月初迴轉
        if prev_bonus_acc:
            G.reverse(prev_bonus_acc, d1, f"迴轉 {prev_bonus_acc['d'].isoformat()[:7]} 應付獎金估列")
        if prev_rcl:
            for j in prev_rcl:
                G.reverse(j, d1, f"迴轉 {j['d'].isoformat()[:7]} 長期負債一年內到期重分類")
            prev_rcl = None
        rev_m = 0
        cogs_m = 0
        trade_cogs = 0
        # ---- 銷貨、銷貨成本、退回折讓
        for day in sorted(k for k in inv_by_day if k.year == y and k.month == m):
            lines, tot, cost, tcost = [], 0, 0, 0
            for inv in inv_by_day[day]:
                c = inv["cust"]
                twd = inv_twd(inv["amt"], inv["cur"], day)
                inv["twd"] = twd
                acct = "118001" if c["kind"] == "關係企業" else "117001"
                kw = dict(cp=c["id"], m=inv["no"])
                if inv["cur"] == "USD":
                    kw.update(cur="USD", fx=inv["amt"])
                    st["usd_ar"] += round(inv["amt"] * 100)
                    st["usd_ar_book"] += twd
                lines.append((acct, twd, kw))
                tot += twd
                for ln in inv["lines"]:
                    cc = ln["q"] * PROD[ln["sku"]]["cost"][day.year]
                    cost += cc
                    if PROD[ln["sku"]]["src"] == "外購":
                        tcost += cc
            lines.append(("410001", -tot, dict(m="銷貨收入彙總")))
            G.je(day, "GEN", "AR", lines, f"{day.isoformat()} 銷貨發票拋轉")
            G.je(day, "GEN", "INV", [("511001", cost), ("130501", -cost)], f"{day.isoformat()} 出貨成本結轉")
            rev_m += tot
            cogs_m += cost
            trade_cogs += tcost
        for day in sorted(k for k in memo_by_day if k.year == y and k.month == m):
            lines, rcost = [], 0
            for mm in memo_by_day[day]:
                c = mm["cust"]
                twd = inv_twd(mm["amt"], mm["cur"], day)
                mm["twd"] = twd
                acct = "118001" if c["kind"] == "關係企業" else "117001"
                kw = dict(cp=c["id"], m=mm["no"])
                if mm["cur"] == "USD":
                    kw.update(cur="USD", fx=-mm["amt"])
                    st["usd_ar"] -= round(mm["amt"] * 100)
                    st["usd_ar_book"] -= twd
                lines.append(("417001" if mm["typ"] == "退回" else "419001", twd, dict(cp=c["id"], m=mm["no"])))
                lines.append((acct, -twd, kw))
                if mm["typ"] == "退回":
                    rcost += mm["q"] * PROD[mm["sku"]]["cost"][mm["inv"]["d"].year]
                rev_m -= twd
            G.je(day, "GEN", "AR", lines, f"{day.isoformat()} 銷貨退回及折讓")
            if rcost:
                G.je(day, "GEN", "INV", [("130501", rcost), ("511001", -rcost)], f"{day.isoformat()} 退貨入庫成本沖回")
                cogs_m -= rcost
        # ---- 收款
        for day in sorted(k for k in coll if k.year == y and k.month == m):
            lines = []
            for kind, c, acct, amt, usdc in coll[day]:
                cp = c["id"] if c else None
                if kind == "cash":
                    lines += [("110101", amt, dict(cf="A110", cp=cp)), (acct, -amt, dict(cp=cp))]
                elif kind == "cash_usd":
                    twd = round(usdc / 100 * avg_rate(day))
                    st["usd_ar"] -= usdc
                    st["usd_ar_book"] -= twd
                    st["usd_bank"] += usdc
                    lines += [("110102", twd, dict(cf="A110", cp=cp, cur="USD", fx=usdc / 100)),
                              (acct, -twd, dict(cp=cp, cur="USD", fx=-usdc / 100))]
                elif kind == "note_in":
                    lines += [("115001", amt, dict(cp=cp)), (acct, -amt, dict(cp=cp))]
                elif kind == "note_mat":
                    lines += [("110101", amt, dict(cf="A110", cp=cp)), ("115001", -amt, dict(cp=cp))]
            G.je(day, "GEN", "AR", lines, f"{day.isoformat()} 收款沖帳")
        for b in bad:
            if b["wo"].year == y and b["wo"].month == m and b["wo"] <= END:
                G.je(bday(b["wo"]), "GEN", "AR", [("117901", b["amt"]), (b["acct"], -b["amt"], dict(cp=b["cust"]["id"]))],
                     f"呆帳沖銷 {b['cust']['id']}")
        # ---- 外幣存款轉台幣
        if st["usd_bank"] > 0:
            conv = st["usd_bank"] * 85 // 100
            twd = round(conv / 100 * avg_rate(d1))
            G.je(bday(date(y, m, 20)), "GEN", "CSH", [("110101", twd, dict(cf="Z010")),
                                                      ("110102", -twd, dict(cf="Z010", cur="USD", fx=-conv / 100))],
                 "外幣存款結售")
            st["usd_bank"] -= conv
        # ---- 工程收入（自動化設備安裝，完工比例法）
        prj_rev = round(R.uniform(3.5e6, 6.5e6) * (1.1 if y >= 2025 else 1.0), -3)
        prj_cost = round(prj_rev * R.uniform(.78, .86))
        pcp = f"PJ{R.randint(1, 14):03d}"
        G.je(dle, "GEN", "MAN", [("117001", prj_rev, dict(cp=pcp)), ("461001", -prj_rev)], f"{y}/{m:02d} 安裝工程估驗計價")
        G.je(dle, "GEN", "AP", [("561001", prj_cost), ("217001", -prj_cost)], f"{y}/{m:02d} 安裝工程分包成本")
        coll[bday(dle + timedelta(days=60))].append(("cash", None, "117001", prj_rev, 0))
        pay[bday(dle + timedelta(days=60))].append(("217001", prj_cost, "wire"))
        # ---- 付款
        for day in sorted(k for k in pay if k.year == y and k.month == m):
            for acct, amt, kind in pay[day]:
                if kind == "note":  # 開立應付票據
                    G.je(day, "GEN", "AP", [(acct, amt), ("215001", -amt)], "開立票據支付貨款")
                    pay[bday(day + timedelta(days=60))].append(("215001", amt, "note_pay"))
                else:
                    G.je(day, "GEN", "AP", [(acct, amt), ("110101", -amt, dict(cf="A120"))],
                         "應付票據兌現" if kind == "note_pay" else "電匯支付貨款")
        # ---- 採購與生產
        fg = G.bal["130501"]
        nxt_cogs = cogs_m * 1.03
        target_fg = 1.45 * nxt_cogs
        inflow = max(0.3 * cogs_m, target_fg - fg)
        tshare = trade_cogs / cogs_m if cogs_m else .4
        trade_buy = round(inflow * tshare)
        mfg = inflow - trade_buy
        mat = round(mfg * .60)
        labor = round(mfg * .17)
        mach_dep = 0
        for (ad, cost_, n_) in machines:
            mach_dep += cost_ // n_
        fdep_bld = round(bld_dep * .6)
        ovh = max(0, round(mfg * .23) - mach_dep - fdep_bld)
        rm = G.bal["130101"]
        rm_buy = max(0, round(mat + 1.1 * mat - rm))
        for half, dd in ((0, bday(date(y, m, 14))), (1, dle)):
            tb = trade_buy // 2 + (trade_buy % 2 if half else 0)
            rb = rm_buy // 2 + (rm_buy % 2 if half else 0)
            rel = round((tb + rb) * .15)
            G.je(dd, "GEN", "AP", [("130501", tb), ("130101", rb), ("217001", -(tb + rb - rel)), ("218001", -rel)],
                 "進貨（商品及原料）")
            pay[bday(dd + timedelta(days=90))].append(("218001", rel, "wire"))
            amt = tb + rb - rel
            nt = round(amt * .25)
            pay[bday(dd + timedelta(days=60))].append(("217001", amt - nt, "wire"))
            pay[bday(dd + timedelta(days=60))].append(("217001", nt, "note"))
        G.je(dle, "GEN", "INV", [("130501", mat + labor + ovh), ("130101", -mat), ("110101", -(labor + ovh), dict(cf="A120"))],
             "生產完工入庫（直接材料、人工、製造費用）")
        # ---- 營業費用（現金）
        g = {2024: 1.0, 2025: 1.03, 2026: 1.06}[y]
        nrep = sum(1 for r in REPS if rep_active(r, dl))
        sal_s = round(nrep * 92_000 * g + 520_000 * g)
        sal_a = round(3_150_000 * g)
        G.je(dle, "GEN", "MAN", [("611001", sal_s), ("621001", sal_a), ("110101", -(sal_s + sal_a), dict(cf="A120"))],
             "發放薪資")
        rnd_ = round(1_400_000 * g * R.uniform(.9, 1.1), -3)
        oth = round(R.uniform(6e5, 1.2e6), -3)
        G.je(dle, "GEN", "MAN", [("631001", rnd_), ("629001", oth), ("110101", -(rnd_ + oth), dict(cf="A120"))],
             "研發及雜項費用")
        G.je(bday(date(y, m, 5)), "GEN", "MAN", [("622001", 120_000), ("110101", -120_000, dict(cf="A120"))], "短期倉儲租金")
        freight = round(rev_m * .011)
        fa = "613001" if (y, m) < (2025, 7) else "513001"
        G.je(dle, "GEN", "MAN", [(fa, freight), ("110101", -freight, dict(cf="A120"))], "出貨運費")
        camp_cost = sum(cp["cost"] for cp in CAMPS if cp["sd"].year == y and cp["sd"].month == m)
        brand = round(R.uniform(1.5e5, 2.2e5), -3)
        G.je(dle, "GEN", "MAN", [("612001", camp_cost + brand), ("110101", -(camp_cost + brand), dict(cf="A120"))],
             "行銷活動及品牌廣告")
        # 暫付款：上月暫付轉費用、本月新暫付
        new_adv = round(R.uniform(2.6e6, 5.2e6), -3)
        G.je(bday(date(y, m, 8)), "GEN", "MAN", [("629001", adv), ("147001", -adv)], "暫付款核銷轉費用")
        G.je(bday(date(y, m, 8)), "GEN", "MAN", [("147001", new_adv), ("110101", -new_adv, dict(cf="A120"))], "暫付款")
        adv = new_adv
        # 佣金：上月應付佣金於 10 日支付、本月佣金入應付
        G.je(bday(date(y, m, 10)), "GEN", "MAN", [("220002", prev_comm), ("110101", -prev_comm, dict(cf="A120"))], "支付業務佣金")
        comm = round(rev_m * .02)
        G.je(dle, "GEN", "MAN", [("611501", comm), ("220002", -comm)], "本月業務佣金")
        prev_comm = comm
        # 保險費（年繳，預付後按月攤）
        if m == 1:
            prem = {2024: 3_600_000, 2025: 3_900_000, 2026: 4_200_000}[y]
            G.je(bday(date(y, 1, 12)), "GEN", "MAN", [("141001", prem), ("110101", -prem, dict(cf="A120"))], "年度產物保險費")
            st["prem"] = prem
        # 獎金：上一季已賺獎金於季後首月 15 日發放
        if m in (1, 4, 7, 10):
            paid = 7_800_000 if (y, m) == (2024, 1) else q_bonus[(y, m)]
            G.je(bday(date(y, m, 15)), "GEN", "MAN", [("625001", paid), ("110101", -paid, dict(cf="A120"))], "發放季獎金")
            bonus_unpaid = 0
        earned = round(rev_m * .009)
        bonus_unpaid += earned
        nq = (y + (m >= 10), (m - 1) // 3 * 3 + 4 if m < 10 else 1)
        q_bonus[nq] += earned
        # 退休金提撥（淨確定福利負債）
        G.je(dle, "GEN", "MAN", [("264001", 80_000), ("110101", -80_000, dict(cf="A120"))], "退休金提撥")
        # 投資性不動產租金
        rent_in = 320_000 + (120_000 if (y, m) > (2025, 11) else 0)
        G.je(bday(date(y, m, 5)), "GEN", "MAN", [("110101", rent_in, dict(cf="A160")), ("701001", -rent_in)], "出租辦公室租金收入")
        # 租賃（使用權資產）付款
        li = round(st["lease"] * LEASE_R)
        lp = LEASE_PMT - li
        st["lease"] -= lp
        G.je(bday(date(y, m, 3)), "GEN", "MAN", [("705104", li), ("258001", lp),
                                                ("110101", -li, dict(cf="A140")), ("110101", -lp, dict(cf="C060"))],
             "支付倉庫租賃款")
        # 利息：銀行借款（含短借）按月付息
        bank_int = round((st["loanA"] + st["loanB"]) * .024 / 12 + (-G.bal["210001"]) * .026 / 12)
        G.je(bday(date(y, m, 25)), "GEN", "MAN", [("705101", bank_int), ("110101", -bank_int, dict(cf="A140"))], "支付銀行借款利息")
        # 長期借款還本
        if st["loanA"] > 0:
            G.je(bday(date(y, m, 25)), "GEN", "MAN", [("254001", 4_000_000), ("110101", -4_000_000, dict(cf="C040"))],
                 "償還長期借款（甲）")
            st["loanA"] -= 4_000_000
        if (y, m) >= (2026, 4):
            G.je(bday(date(y, m, 25)), "GEN", "MAN", [("254001", 2_500_000), ("110101", -2_500_000, dict(cf="C040"))],
                 "償還長期借款（乙）")
            st["loanB"] -= 2_500_000
        # 利息收入
        ii = round(max(0, G.bal["110101"]) * .004 / 12 + G.bal["147601"] * .013 / 12)
        G.je(bday(date(y, m, 21)), "GEN", "MAN", [("110101", ii, dict(cf="A130")), ("710001", -ii)], "存款利息收入")
        # 特別股股息、公司債利息、關係人借款利息（估列）
        pa = round(30_000_000 * .04 / 12)
        ba = round(st["bond"] * .016 / 12)
        ra = round(20_000_000 * .01 / 12)
        G.je(dl, "ADJ", "MAN", [("705105", pa), ("705103", ba), ("705106", ra), ("220003", -(pa + ba + ra))],
             "估列特別股股息、公司債及關係人借款利息")
        pref_acc += pa
        bond_acc += ba
        rel_acc += ra
        if m == 7:
            G.je(bday(date(y, 7, 10)), "GEN", "MAN", [("220003", pref_acc), ("110101", -pref_acc, dict(cf="A140"))],
                 "發放特別股股息")
            pref_acc = 0
        if m == 5 and st["bond"] > 0 and y == 2026:
            G.je(date(2026, 5, 20), "GEN", "MAN", [("220003", bond_acc), ("110101", -bond_acc, dict(cf="A140"))],
                 "支付公司債利息")
            bond_acc = 0
        if m == 12:
            G.je(bday(date(y, 12, 20)), "GEN", "MAN", [("220003", rel_acc), ("110101", -rel_acc, dict(cf="A140"))],
                 "支付關係人借款利息")
            rel_acc = 0
        # ---- 特殊事件
        for cd_, (acct, amt) in capex.items():
            if cd_.year == y and cd_.month == m:
                G.je(cd_, "GEN", "FA", [(acct, amt), ("110101", -amt, dict(cf="B010"))], "購置不動產、廠房及設備")
                if acct == "162001":
                    machines.append((cd_, amt, 120))
                else:
                    buildings.append((cd_, amt, 360 if amt < 100_000_000 else 480))
        if (y, m) == (2025, 3):
            G.je(date(2025, 3, 18), "GEN", "FA", [("110101", 8_200_000, dict(cf="B020")), ("169002", 27_000_000),
                                                  ("162001", -30_000_000), ("702101", -5_200_000)], "處分舊沖床設備")
            machines.append((date(2025, 3, 18), -30_000_000, 10**9))  # 標記
            st["disposed"] = True
        if (y, m) == (2025, 8):
            G.je(date(2025, 8, 29), "GEN", "MAN", [("702901", 85_000_000), ("130501", -85_000_000)], "颱風淹水存貨毀損")
        if (y, m) == (2025, 12):
            G.je(date(2025, 12, 15), "GEN", "MAN", [("120001", 30_000_000), ("701901", -30_000_000)], "颱風損失保險理賠核定")
        if (y, m) == (2026, 2):
            G.je(date(2026, 2, 10), "GEN", "MAN", [("110101", 30_000_000, dict(cf="A110")), ("120001", -30_000_000)],
                 "收到保險理賠款")
        if (y, m) == (2025, 11):
            G.je(date(2025, 11, 12), "GEN", "FA", [("176001", 38_000_000), ("110101", -38_000_000, dict(cf="B030"))],
                 "購置投資性不動產（出租辦公室）")
        pp = {(2024, 11): 16_000_000, (2025, 11): 18_000_000, (2026, 10): 17_000_000}
        if (y, m) in pp:
            G.je(bday(date(y, m, 20)), "GEN", "AP", [("141001", pp[(y, m)]), ("110101", -pp[(y, m)], dict(cf="A120"))],
                 "預付進口馬達貨款")
        if m == 2 and (y - 1, 11) in pp:
            G.je(bday(date(y, 2, 12)), "GEN", "AP", [("130501", pp[(y - 1, 11)]), ("141001", -pp[(y - 1, 11)])],
                 "預付貨款轉進貨")
        if (y, m) == (2025, 9):
            G.je(date(2025, 9, 9), "GEN", "FA", [("178001", 12_000_000), ("110101", -12_000_000, dict(cf="B040"))], "取得 ERP 軟體")
        if (y, m) == (2026, 9):
            G.je(date(2026, 9, 15), "GEN", "FA", [("199501", 15_000_000), ("110101", -15_000_000, dict(cf="B080"))],
                 "預付 2027 年新產線設備款")
        if (y, m) == (2024, 6):
            G.je(date(2024, 6, 14), "GEN", "MAN", [("111001", 30_000_000), ("110101", -30_000_000, dict(cf="B050"))],
                 "申購貨幣市場基金")
            fvtpl = 30_000_000
        if (y, m) == (2026, 5):
            G.je(date(2026, 5, 13), "GEN", "MAN", [("110101", G.bal["111001"], dict(cf="B050")), ("111001", -G.bal["111001"])],
                 "贖回貨幣市場基金")
        if (y, m) == (2025, 3):
            G.je(date(2025, 3, 3), "GEN", "MAN", [("147601", 40_000_000), ("110101", -40_000_000, dict(cf="B060"))], "存入六個月定存")
        if (y, m) == (2025, 9):
            G.je(date(2025, 9, 3), "GEN", "MAN", [("110101", 40_000_000, dict(cf="B060")), ("147601", -40_000_000)], "定存到期")
            G.je(date(2025, 9, 3), "GEN", "MAN", [("147601", 25_000_000), ("110101", -25_000_000, dict(cf="B060"))], "續存定存")
        if (y, m) == (2026, 3):
            G.je(date(2026, 3, 3), "GEN", "MAN", [("110101", 25_000_000, dict(cf="B060")), ("147601", -25_000_000)], "定存到期")
        if m == 7:
            G.je(bday(date(y, 7, 22)), "GEN", "MAN", [("110101", 3_000_000, dict(cf="B070")), ("155001", -3_000_000)],
                 "收到關聯企業現金股利")
        if m == 8:
            dv = {2024: 900_000, 2025: 1_050_000, 2026: 1_100_000}[y]
            G.je(bday(date(y, 8, 18)), "GEN", "MAN", [("110101", dv, dict(cf="B070")), ("701301", -dv)], "收到股票投資現金股利")
        if (y, m) == (2025, 4):
            G.je(date(2025, 4, 10), "GEN", "MAN", [("110101", 100_000_000, dict(cf="C030")), ("254001", -100_000_000)],
                 "舉借長期借款（乙）")
            st["loanB"] = 100_000_000
        if (y, m) == (2025, 5):
            G.je(date(2025, 5, 20), "GEN", "MAN", [("110101", 200_000_000, dict(cf="C050")), ("253001", -200_000_000)],
                 "發行五年期無擔保公司債")
            st["bond"] = 200_000_000
        # 應付短期票券：2025-02 發行 5,000 萬，每 90 天續發，2026-06 到期不再續發
        if (y, m) == (2025, 2):
            G.je(date(2025, 2, 10), "GEN", "MAN", [("110101", 50_000_000, dict(cf="C020")), ("211001", -50_000_000)], "發行商業本票")
            st["cp_dt"] = date(2025, 2, 10)
        if st.get("cp_dt") and st["cp"] is not None:
            nd = st["cp_dt"] + timedelta(days=90)
            if nd.year == y and nd.month == m:
                ci = round(50_000_000 * .018 * 90 / 365)
                G.je(bday(nd), "GEN", "MAN", [("705102", ci), ("110101", -ci, dict(cf="A140"))], "商業本票利息")
                if nd < date(2026, 6, 1):
                    G.je(bday(nd), "GEN", "MAN", [("211001", 50_000_000), ("110101", -50_000_000, dict(cf="C020")),
                                                  ("110101", 50_000_000, dict(cf="C020")), ("211001", -50_000_000)],
                         "商業本票到期續發")
                    st["cp_dt"] = nd
                else:
                    G.je(bday(nd), "GEN", "MAN", [("211001", 50_000_000), ("110101", -50_000_000, dict(cf="C020"))],
                         "商業本票到期償還")
                    st["cp"] = None
        # 股利、增資、庫藏股
        if (y, m) == (2025, 6):
            ni = ni_year[2024]
            lr = round(ni * .1)
            cash_div = round(3.0 * st["shares"])
            stk = round(0.5 * st["shares"] / 10) * 10
            G.je(date(2025, 6, 12), "GEN", "MAN", [("335001", lr + cash_div + stk), ("331001", -lr), ("221601", -cash_div),
                                                  ("314001", -stk)], "113 年度盈餘分配（股東常會決議）")
            st["div24"] = (cash_div, stk)
        if (y, m) == (2025, 8):
            cash_div, stk = st["div24"]
            G.je(date(2025, 8, 8), "GEN", "MAN", [("221601", cash_div), ("110101", -cash_div, dict(cf="C070"))], "發放現金股利")
            G.je(date(2025, 8, 20), "GEN", "MAN", [("314001", stk), ("311001", -stk)], "盈餘轉增資股票發放")
            st["shares"] += stk // 10
        if (y, m) == (2025, 10):
            G.je(date(2025, 10, 15), "GEN", "MAN", [("110101", 190_000_000, dict(cf="C080")), ("311001", -50_000_000),
                                                   ("320001", -140_000_000)], "現金增資 5,000 張（每股 38 元）")
            st["shares"] += 5_000_000
        if (y, m) in ((2026, 3), (2026, 4)):
            for dd, n_ in TSY_BUYS:
                if dd.year == y and dd.month == m:
                    amt = round(n_ * px_on(dd))
                    G.je(dd, "GEN", "MAN", [("350001", amt), ("110101", -amt, dict(cf="C090"))], f"買回庫藏股 {n_:,} 股")
                    st["tsy"] += n_
        if (y, m) == (2026, 6):
            ni = ni_year[2025]
            lr = round(ni * .1)
            cash_div = round(4.0 * (st["shares"] - st["tsy"]))
            G.je(date(2026, 6, 10), "GEN", "MAN", [("335001", lr + cash_div), ("331001", -lr), ("221601", -cash_div)],
                 "114 年度盈餘分配（股東常會決議）")
            st["div25"] = cash_div
        if (y, m) == (2026, 8):
            G.je(date(2026, 8, 7), "GEN", "MAN", [("221601", st["div25"]), ("110101", -st["div25"], dict(cf="C070"))], "發放現金股利")
        # 所得稅：5 月繳上年度結算、9 月暫繳
        if m == 5:
            due = 28_000_000 if y == 2024 else tax_year[y - 1] - tax_paid_prov[y - 1]
            G.je(date(y, 5, 29), "GEN", "MAN", [("223001", due), ("110101", -due, dict(cf="A150"))], f"繳納 {y - 1} 年度營利事業所得稅")
        if m == 9:
            prov = round((tax_year[y - 1] if y > 2024 else 28_000_000) / 2)
            G.je(date(y, 9, 26), "GEN", "MAN", [("223001", prov), ("110101", -prov, dict(cf="A150"))], f"{y} 年度暫繳稅款")
            tax_paid_prov[y] = prov
        # ---- 月底調整（ADJ）
        dep_m = 0
        for (ad, cost_, n_) in machines:
            if n_ > 10**8:
                continue
            if ad <= dl and (y, m) != (ad.year, ad.month):
                dep_m += cost_ // n_
        if st.get("disposed"):
            dep_m -= 30_000_000 // 120
        bdep = sum(c_ // n_ for (ad, c_, n_) in buildings if ad <= dl and (y, m) != (ad.year, ad.month))
        G.je(dl, "ADJ", "FA", [("130501", dep_m + round(bdep * .6)), ("623001", bdep - round(bdep * .6)),
                               ("169002", -dep_m), ("169001", -bdep)], "提列折舊－不動產、廠房及設備")
        G.je(dl, "ADJ", "FA", [("623001", LEASE_PV // 60), ("175601", -(LEASE_PV // 60))], "提列折舊－使用權資產")
        amort = 9_600_000 // 60 + (12_000_000 // 60 if (y, m) > (2025, 9) else 0)
        G.je(dl, "ADJ", "FA", [("623601", amort), ("178101", -amort)], "無形資產攤銷")
        G.je(dl, "ADJ", "MAN", [("624001", st["prem"] // 12), ("141001", -(st["prem"] // 12))], "預付保險費攤銷")
        bacc = G.je(dl, "ADJ", "MAN", [("625001", bonus_unpaid), ("220001", -bonus_unpaid)], "估列應付獎金")
        prev_bonus_acc = bacc
        # 權益法、FVTPL 評價
        eq = round(R.uniform(4e5, 8e5), -3)
        G.je(dl, "ADJ", "MAN", [("155001", eq), ("706001", -eq)], "認列關聯企業損益份額")
        if G.bal["111001"] > 0:
            fv = round(G.bal["111001"] * R.uniform(.0006, .0012))
            G.je(dl, "ADJ", "MAN", [("111001", fv), ("702351", -fv)], "貨幣市場基金評價")
        # 外幣評價
        cr_ = FX[(y, m)][1]
        tgt = round(st["usd_ar"] / 100 * cr_)
        diff = tgt - st["usd_ar_book"]
        st["usd_ar_book"] = tgt
        tgtb = round(st["usd_bank"] / 100 * cr_)
        diffb = tgtb - G.bal["110102"]
        G.je(dl, "ADJ", "MAN", [("117001", diff, dict(cur="USD", fx=0)), ("110102", diffb, dict(cf="D010", cur="USD", fx=0)),
                                ("702301", -(diff + diffb))], "外幣貨幣性項目月底評價")
        # 季底：預期信用減損、存貨跌價
        if m in (3, 6, 9, 12):
            ar = G.bal["117001"] + G.bal["118001"] + G.bal["115001"]
            spec = sum(b["amt"] for b in bad if b["due"] + timedelta(days=180) <= dl and b["wo"] > dl)
            tgt_a = round(ar * .011) + spec
            G.je(dl, "ADJ", "MAN", [("645001", tgt_a + G.bal["117901"]), ("117901", -(tgt_a + G.bal["117901"]))],
                 "提列預期信用減損損失")
            tgt_i = round(G.bal["130501"] * R.uniform(.025, .045))
            G.je(dl, "ADJ", "INV", [("512001", tgt_i + G.bal["130901"]), ("130901", -(tgt_i + G.bal["130901"]))],
                 "提列存貨跌價損失（回升利益）")
        # 年底：投資性不動產、FVOCI 公允價值、遞延所得稅、確定福利
        if m == 12:
            ipv = {2024: 2_100_000, 2025: -800_000}[y]
            G.je(dl, "ADJ", "MAN", [("176001", ipv), ("702401", -ipv)], "投資性不動產公允價值調整")
            oc = {2024: 1_300_000, 2025: -2_100_000}[y]
            G.je(dl, "ADJ", "MAN", [("151701", oc), ("340001", -oc)], "股票投資公允價值評價（其他綜合損益）")
            G.je(dl, "ADJ", "MAN", [("621001", 1_200_000), ("264001", -1_200_000)], "認列確定福利計畫費用")
        # ---- 資金調度（月底現金低於 4,000 萬借短期借款，高於 1.5 億還款）
        cash = G.bal["110101"]
        stb = -G.bal["210001"]
        if cash < 40_000_000:
            b = math.ceil((50_000_000 - cash) / 5_000_000) * 5_000_000
            G.je(dle, "GEN", "CSH", [("110101", b, dict(cf="C010")), ("210001", -b)], "動用短期借款額度")
        elif cash > 150_000_000 and stb > 0:
            b = min(stb, (cash - 100_000_000) // 5_000_000 * 5_000_000)
            G.je(dle, "GEN", "CSH", [("210001", b), ("110101", -b, dict(cf="C010"))], "償還短期借款")
        # ---- 所得稅（當期，按月估列 20%）
        pretax = -(sum(G.bal[a] for a in PRETAX_ACCTS) - pl_start)
        tx = round(pretax * .20)
        G.je(dl, "ADJ", "MAN", [("795001", tx), ("223001", -tx)], "估列當期所得稅")
        tax_year[y] += tx
        if m == 12:
            dt_ = {2024: 600_000, 2025: 450_000}[y]
            G.je(dl, "ADJ", "MAN", [("795002", dt_), ("257001", -dt_)], "認列遞延所得稅費用")
        # ---- 季底重分類：一年內到期長期借款、租賃負債流動部分
        if m in (3, 6, 9, 12):
            n12 = (48_000_000 if st["loanA"] >= 48_000_000 else st["loanA"])
            if st["loanB"]:
                left = [2_500_000 if (yy, mm) >= (2026, 4) else 0 for (yy, mm) in
                        [((y * 12 + m - 1 + k) // 12, (y * 12 + m - 1 + k) % 12 + 1) for k in range(1, 13)]]
                n12 += min(st["loanB"], sum(left))
            j1 = G.je(dl, "RCL", "MAN", [("254001", n12), ("232001", -n12)], "長期借款一年內到期部分重分類")
            ln12 = lease_next12(st["lease"])
            j2 = G.je(dl, "RCL", "MAN", [("258001", ln12), ("228001", -ln12)], "租賃負債流動部分重分類")
            prev_rcl = [j for j in (j1, j2) if j]
        # ---- 科目重分類：運費改列營業成本（2025-07 起；上半年已入帳運費一併轉列）
        if (y, m) == (2025, 7):
            h1 = sum(x["dr"] - x["cr"] for j in G.jes if j["d"].year == 2025 and j["sts"] == "P"
                     for x in j["lines"] if x["a"] == "613001")
            G.je(date(2025, 7, 1), "RCL", "MAN", [("513001", h1), ("613001", -h1)],
                 "會計政策變更：2025 上半年出貨運費自推銷費用轉列營業成本")
        # ---- 年度結帳
        if m == 12:
            ni = -sum(G.bal[a] for a in PL_ACCTS)
            ni_year[y] = ni
            lines = [(a, -G.bal[a]) for a in PL_ACCTS if G.bal[a] != 0]
            lines.append(("335001", -ni))
            G.je(dl, "CLS", "MAN", lines, f"{y} 年度損益結轉未分配盈餘")
    # ---- 2026-11 尚未過帳的草稿傳票
    G.je(date(2026, 11, 27), "ADJ", "MAN", [("629001", 3_250_000), ("220002", -3_250_000)], "估列顧問費（待主管核准）", sts="U")
    G.je(date(2026, 11, 30), "ADJ", "MAN", [("625001", 4_800_000), ("220001", -4_800_000)], "年終獎金預估（草稿）", sts="U")
    G.je(date(2026, 11, 30), "GEN", "MAN", [("612001", 1_150_000), ("220002", -1_150_000)], "12 月展覽訂金（草稿）", sts="U")
    return G, st, ni_year


TSY_BUYS = [(date(2026, 3, 10), 300_000), (date(2026, 3, 17), 250_000), (date(2026, 3, 26), 250_000),
            (date(2026, 4, 9), 200_000), (date(2026, 4, 21), 200_000)]


def number_jes(G):
    jes = sorted(G.jes, key=lambda j: (j["d"], j["seq"]))
    cnt = defaultdict(int)
    for j in jes:
        k = prd(j["d"])
        cnt[k] += 1
        j["no"] = f"JV{k[2:]}-{cnt[k]:05d}"
    return jes


def tb_rows(jes):
    act = defaultdict(lambda: [0, 0])
    for j in jes:
        if j["sts"] != "P":
            continue
        for x in j["lines"]:
            a = act[(prd(j["d"]), x["a"])]
            a[0] += x["dr"]
            a[1] += x["cr"]
    rows = []
    bal = defaultdict(int, OPEN)
    for (y, m) in MONTHS:
        p = f"{y}{m:02d}"
        for a, *_ in ACCTS:
            dr, cr = act.get((p, a), (0, 0))
            beg = bal[a]
            end = beg + dr - cr
            bal[a] = end
            if beg or dr or cr or end:
                rows.append((p, a, beg, dr, cr, end))
    return rows


# ---------------------------------------------------------------- 配額、銷售計畫、預算
def rep_month_rev():
    out = defaultdict(int)
    for inv in INVS:
        if inv["cust"]["test"]:
            continue
        out[(inv["order"]["rep"], inv["d"].year, inv["d"].month)] += inv_twd(inv["amt"], inv["cur"], inv["d"])
    return out


def build_quota():
    rr = rep_month_rev()
    Q, ADJ = [], []
    rq = random.Random(SEED + 7)
    for r in REPS:
        for y in (2024, 2025, 2026):
            ms = [(y, m) for m in range(1, 13) if (y, m) <= (2026, 12)]
            act = [rr.get((r["code"], y, m), 0) for (_, m) in ms if (y, m) <= (2026, 11)]
            base = (sum(act) / max(1, len([a for a in act if a]))) if any(act) else 6_000_000
            k = rq.uniform(.88, 1.22)
            for (yy, m) in ms:
                d = date(yy, m, 15)
                if not rep_active(r, d):
                    continue
                ramp = 1.0
                mon = (yy - r["hire"].year) * 12 + m - r["hire"].month
                if mon < 3:
                    ramp = (.5, .7, .9)[mon]
                Q.append((r["code"], f"{yy}-{m:02d}", round(base * k * SEAS[m] * ramp, -4)))
    qd = {(a, b): c for a, b, c in Q}
    # 調整：離職交接、區域重劃、跨期核准
    n = 0

    def adj(rep, ym, amt, rsn, appr):
        nonlocal n
        n += 1
        ADJ.append((f"QA{n:04d}", rep, ym, amt, rsn, d2s(appr)))
    for mth in range(7, 13):
        adj("S17", f"2025-{mth:02d}", -round(qd[("S17", f"2025-{mth:02d}")] * .3, -4), "新進人員到職首半年配額減成",
            date(2025, 9, 5) if mth < 9 else date(2025, mth, 3))
    for mth in range(7, 13):
        adj("S08", f"2025-{mth:02d}", round(qd[("S08", f"2025-{mth:02d}")] * .25, -4), "承接離職同仁 S07 部分客戶",
            date(2025, 9, 5) if mth < 9 else date(2025, mth, 3))
    adj("S10", "2026-03", round(qd[("S10", "2026-03")] * .2, -4), "暫代南區離職同仁客戶", date(2026, 4, 14))
    for ym, rep, pct, appr in [("2024-11", "S03", -.35, date(2025, 1, 8)), ("2024-12", "S03", -.35, date(2025, 1, 8)),
                               ("2025-11", "S14", -.30, date(2026, 1, 9)), ("2025-12", "S14", -.40, date(2026, 1, 9)),
                               ("2025-12", "S05", .30, date(2026, 2, 3)), ("2025-10", "S11", -.25, date(2025, 12, 2)),
                               ("2025-12", "S11", -.30, date(2026, 1, 20)), ("2025-12", "S09", .25, date(2026, 1, 20))]:
        adj(rep, ym, round(qd[(rep, ym)] * pct, -4), "年底配額重新核定（跨期核准）", appr)
    for _ in range(18):
        r = rq.choice([x for x in REPS if x["code"] not in ("S17", "S18")])
        ym = rq.choice([k[1] for k in qd if k[0] == r["code"] and "2024-03" <= k[1] <= "2026-09"])
        y, m = int(ym[:4]), int(ym[5:])
        appr = date(y, m, 1) + timedelta(days=rq.randint(20, 80))
        if appr > END:
            continue
        adj(r["code"], ym, round(qd[(r["code"], ym)] * rq.choice([-.2, -.15, -.1, .1, .15, .2]), -4),
            rq.choice(["大客戶移轉", "產品線調整", "市場因素下修", "專案加碼"]), appr)
    return Q, ADJ


def build_plan_budget(G):
    rp = random.Random(SEED + 9)
    qty = defaultdict(int)
    revs = defaultdict(int)
    for inv in INVS:
        if inv["cust"]["test"]:
            continue
        for ln in inv["lines"]:
            k = (ln["sku"], inv["d"].year, inv["d"].month)
            qty[k] += ln["q"]
            revs[k] += round(ln["amt"] * (avg_rate(inv["d"]) if inv["cur"] == "USD" else 1))
    plan = []
    for y in (2025, 2026):
        for p in PRODS:
            q_prev = sum(qty[(p["sku"], y - 1, m)] for m in range(1, 13))
            r_prev = sum(revs[(p["sku"], y - 1, m)] for m in range(1, 13))
            up = round(r_prev / q_prev * 1.03) if q_prev else p["price"][y]
            for m in range(1, 13):
                pq = round(qty[(p["sku"], y - 1, m)] * rp.uniform(1.04, 1.16))
                if pq:
                    plan.append((y, m, p["sku"], pq, up))
    # 總帳預算：營收＝銷售計畫＋工程，成本＝計畫量×標準成本，費用＝上年同月×成長
    act = defaultdict(int)
    for j in G.jes:
        if j["sts"] != "P" or j["typ"] == "CLS":
            continue
        for x in j["lines"]:
            if x["a"] in PRETAX_ACCTS:
                act[(x["a"], j["d"].year, j["d"].month)] += x["dr"] - x["cr"]
    bud = []
    for y in (2025, 2026):
        for m in range(1, 13):
            pr_ = f"{y}{m:02d}"
            rv = sum(q * u for (yy, mm, s, q, u) in plan if yy == y and mm == m)
            cg = sum(q * PROD[s]["cost"][y] for (yy, mm, s, q, u) in plan if yy == y and mm == m)
            bud.append((y, pr_, "410001", rv))
            bud.append((y, pr_, "417001", round(rv * .006, -3)))
            bud.append((y, pr_, "419001", round(rv * .008, -3)))
            bud.append((y, pr_, "461001", 5_000_000))
            bud.append((y, pr_, "511001", cg))
            bud.append((y, pr_, "561001", 4_100_000))
            for a in ("611001", "611501", "612001", "621001", "622001", "623001", "623601", "624001", "625001",
                      "629001", "631001", "705101"):
                v = act[(a, y - 1, m)]
                bud.append((y, pr_, a, round(abs(v) * rp.uniform(1.02, 1.08), -3)))
            fr = round(rv * .011, -3)
            bud.append((y, pr_, "613001" if y == 2025 else "513001", fr))
    return plan, bud


# ---------------------------------------------------------------- SQLite（sales.db）
DDL_B = """
CREATE TABLE 業務員 (
  業務員編號 TEXT PRIMARY KEY,
  姓名       TEXT NOT NULL,
  區域       TEXT NOT NULL,
  職稱       TEXT,
  到職日     TEXT NOT NULL,
  離職日     TEXT
);
CREATE TABLE 客戶 (
  客戶編號   TEXT PRIMARY KEY,
  客戶名稱   TEXT NOT NULL,
  統一編號   TEXT,
  客戶類別   TEXT NOT NULL,
  國別       TEXT NOT NULL,
  縣市       TEXT,
  交易幣別   TEXT NOT NULL,
  付款天數   INTEGER NOT NULL,
  收款方式   TEXT NOT NULL,
  負責業務   TEXT REFERENCES 業務員(業務員編號),
  建檔日期   TEXT NOT NULL,
  來源名單   TEXT,
  狀態       TEXT NOT NULL
);
CREATE TABLE 產品 (
  料號       TEXT PRIMARY KEY,
  品名       TEXT NOT NULL,
  產品線     TEXT NOT NULL,
  來源類別   TEXT NOT NULL,
  單位       TEXT NOT NULL,
  上市日期   TEXT
);
CREATE TABLE 產品年度價格 (
  料號       TEXT NOT NULL REFERENCES 產品(料號),
  年度       INTEGER NOT NULL,
  牌價       INTEGER NOT NULL,
  標準成本   INTEGER NOT NULL,
  PRIMARY KEY (料號, 年度)
);
CREATE TABLE 業務配額 (
  業務員編號 TEXT NOT NULL REFERENCES 業務員(業務員編號),
  年月       TEXT NOT NULL,
  配額金額   INTEGER NOT NULL,
  PRIMARY KEY (業務員編號, 年月)
);
CREATE TABLE 配額調整 (
  調整單號   TEXT PRIMARY KEY,
  業務員編號 TEXT NOT NULL REFERENCES 業務員(業務員編號),
  適用年月   TEXT NOT NULL,
  調整金額   INTEGER NOT NULL,
  調整原因   TEXT,
  核准日期   TEXT NOT NULL
);
CREATE TABLE 銷售計畫 (
  年度       INTEGER NOT NULL,
  月份       INTEGER NOT NULL,
  料號       TEXT NOT NULL REFERENCES 產品(料號),
  計畫數量   INTEGER NOT NULL,
  計畫單價   INTEGER NOT NULL,
  PRIMARY KEY (年度, 月份, 料號)
);
CREATE TABLE crm_campaign (
  campaign_id   TEXT PRIMARY KEY,
  campaign_name TEXT NOT NULL,
  channel       TEXT NOT NULL,
  start_date    TEXT NOT NULL,
  end_date      TEXT NOT NULL,
  budget        INTEGER,
  actual_cost   INTEGER
);
CREATE TABLE crm_lead (
  lead_id          TEXT PRIMARY KEY,
  created_at       TEXT NOT NULL,
  campaign_id      TEXT REFERENCES crm_campaign(campaign_id),
  lead_source      TEXT NOT NULL,
  company_name     TEXT NOT NULL,
  region           TEXT,
  status           TEXT NOT NULL,
  converted_opp_id TEXT
);
CREATE TABLE crm_opportunity (
  opp_id         TEXT PRIMARY KEY,
  opp_name       TEXT NOT NULL,
  opp_type       TEXT NOT NULL,
  account_id     TEXT REFERENCES 客戶(客戶編號),
  lead_id        TEXT REFERENCES crm_lead(lead_id),
  owner_id       TEXT NOT NULL REFERENCES 業務員(業務員編號),
  created_at     TEXT NOT NULL,
  stage          TEXT NOT NULL,
  probability    INTEGER NOT NULL,
  amount         REAL NOT NULL,
  currency       TEXT NOT NULL,
  expected_close TEXT,
  closed_at      TEXT,
  loss_reason    TEXT,
  merged_into    TEXT
);
CREATE TABLE crm_opp_stage_log (
  log_id     INTEGER PRIMARY KEY,
  opp_id     TEXT NOT NULL REFERENCES crm_opportunity(opp_id),
  changed_at TEXT NOT NULL,
  from_stage TEXT,
  to_stage   TEXT NOT NULL
);
CREATE TABLE crm_quote (
  quote_id    TEXT PRIMARY KEY,
  opp_id      TEXT NOT NULL REFERENCES crm_opportunity(opp_id),
  quote_date  TEXT NOT NULL,
  amount      REAL NOT NULL,
  currency    TEXT NOT NULL,
  status      TEXT NOT NULL,
  valid_until TEXT
);
CREATE TABLE 訂單 (
  訂單號碼   TEXT PRIMARY KEY,
  客戶編號   TEXT NOT NULL REFERENCES 客戶(客戶編號),
  業務員編號 TEXT NOT NULL REFERENCES 業務員(業務員編號),
  商機編號   TEXT,
  訂單日期   TEXT NOT NULL,
  幣別       TEXT NOT NULL,
  狀態       TEXT NOT NULL
);
CREATE TABLE 訂單明細 (
  訂單號碼   TEXT NOT NULL REFERENCES 訂單(訂單號碼),
  項次       INTEGER NOT NULL,
  料號       TEXT NOT NULL REFERENCES 產品(料號),
  數量       INTEGER NOT NULL,
  單價       REAL NOT NULL,
  折扣率     REAL NOT NULL,
  PRIMARY KEY (訂單號碼, 項次)
);
CREATE TABLE 出貨單 (
  出貨單號   TEXT PRIMARY KEY,
  訂單號碼   TEXT NOT NULL REFERENCES 訂單(訂單號碼),
  出貨日期   TEXT NOT NULL,
  出貨倉     TEXT
);
CREATE TABLE 發票 (
  發票號碼   TEXT PRIMARY KEY,
  出貨單號   TEXT NOT NULL REFERENCES 出貨單(出貨單號),
  客戶編號   TEXT NOT NULL REFERENCES 客戶(客戶編號),
  發票日期   TEXT NOT NULL,
  幣別       TEXT NOT NULL,
  未稅金額   REAL NOT NULL,
  稅額       REAL NOT NULL
);
CREATE TABLE 發票明細 (
  發票號碼   TEXT NOT NULL REFERENCES 發票(發票號碼),
  項次       INTEGER NOT NULL,
  料號       TEXT NOT NULL REFERENCES 產品(料號),
  數量       INTEGER NOT NULL,
  單價       REAL NOT NULL,
  金額       REAL NOT NULL,
  PRIMARY KEY (發票號碼, 項次)
);
CREATE TABLE 折讓單 (
  折讓單號   TEXT PRIMARY KEY,
  發票號碼   TEXT REFERENCES 發票(發票號碼),
  客戶編號   TEXT NOT NULL REFERENCES 客戶(客戶編號),
  折讓日期   TEXT NOT NULL,
  類型       TEXT NOT NULL,
  料號       TEXT,
  數量       INTEGER,
  未稅金額   REAL NOT NULL,
  原因       TEXT
);
"""
POST_B = """
CREATE INDEX ix_inv_date ON 發票(發票日期);
CREATE INDEX ix_inv_cust ON 發票(客戶編號);
CREATE INDEX ix_ship_order ON 出貨單(訂單號碼);
CREATE INDEX ix_opp_owner ON crm_opportunity(owner_id);
"""


def write_sqlite(out: Path, Q, QADJ, plan):
    out.mkdir(parents=True, exist_ok=True)
    f = out / "sales.db"
    if f.exists():
        f.unlink()
    con = sqlite3.connect(f)
    con.executescript(DDL_B)
    con.executemany("INSERT INTO 業務員 VALUES (?,?,?,?,?,?)",
                    [(r["code"], r["name"], r["region"], r["title"], d2s(r["hire"]), d2s(r["leave"])) for r in REPS])
    rows = []
    for c in CUSTS:
        if c["first_inv"] is None and not any(o["cust"] is c for o in ORDERS):
            sts = "潛在客戶"
        elif c["end"] and c["end"] <= END:
            sts = "停止往來"
        else:
            sts = "往來中"
        rows.append((c["id"], c["name"], c["taxid"], c["kind"], c["country"], c["city"], c["cur"], c["terms"], c["method"],
                     owner_at(c, END), d2s(c["created"]), c["lead"]["id"] if c["lead"] else None, sts))
    con.executemany("INSERT INTO 客戶 VALUES (" + ",".join("?" * 13) + ")", rows)
    con.executemany("INSERT INTO 產品 VALUES (?,?,?,?,?,?)",
                    [(p["sku"], p["name"], p["line"], p["src"], p["unit"], d2s(p["launch"])) for p in PRODS])
    con.executemany("INSERT INTO 產品年度價格 VALUES (?,?,?,?)",
                    [(p["sku"], y, int(p["price"][y]), p["cost"][y]) for p in PRODS for y in (2024, 2025, 2026)])
    con.executemany("INSERT INTO 業務配額 VALUES (?,?,?)", Q)
    con.executemany("INSERT INTO 配額調整 VALUES (?,?,?,?,?,?)", QADJ)
    con.executemany("INSERT INTO 銷售計畫 VALUES (?,?,?,?,?)", plan)
    con.executemany("INSERT INTO crm_campaign VALUES (?,?,?,?,?,?,?)",
                    [(c["id"], c["name"], c["ch"], d2s(c["sd"]), d2s(c["ed"]), int(c["budget"]), int(c["cost"])) for c in CAMPS])
    con.executemany("INSERT INTO crm_lead VALUES (?,?,?,?,?,?,?,?)",
                    [(l["id"], ts(l["d"]), l["camp"]["id"] if l["camp"] else None, l["src"], l["company"],
                      l["region"], l["status"], l["opp"]["id"] if l["opp"] else None) for l in LEADS])
    orows, lrows, qrows = [], [], []
    li = 0
    rq = random.Random(SEED + 3)
    for o in OPPS:
        nm = (o["cust"]["name"] if o["cust"] else o["lead"]["company"]) + "－" + rq.choice(
            ["產線自動化", "設備更新", "年度採購", "新廠建置", "替代料評估", "擴產專案"])
        orows.append((o["id"], nm, o["kind"], o["cust"]["id"] if o["cust"] else None, o["lead"]["id"] if o["lead"] else None,
                      o["owner"], ts(o["created"]), o["stage"], o["prob"], o["amount"], o["cur"], d2s(o["exp_close"]),
                      d2s(o["closed"]), o["loss"], o["merged"]["id"] if o["merged"] else None))
        for (d, f_, t_) in o["log"]:
            li += 1
            lrows.append((li, o["id"], ts(d), f_, t_))
        if o["quote_dt"] and o["merged"] is None:
            nq = rq.randint(1, 3)
            end_ = o["closed"] or END
            for k in range(nq):
                qd = o["quote_dt"] + timedelta(days=round(((end_ - o["quote_dt"]).days) * k / nq))
                last = k == nq - 1
                if last:
                    s = {"贏單": "已接受", "輸單": "已拒絕"}.get(o["stage"], "已送出")
                    if s == "已送出" and qd + timedelta(days=30) < END:
                        s = "過期"
                else:
                    s = "已取代"
                qrows.append((f"QT{len(qrows) + 1:06d}", o["id"], d2s(qd), round(o["amount"] * rq.uniform(.9, 1.05), 2),
                              o["cur"], s, d2s(qd + timedelta(days=30))))
    con.executemany("INSERT INTO crm_opportunity VALUES (" + ",".join("?" * 15) + ")", orows)
    con.executemany("INSERT INTO crm_opp_stage_log VALUES (?,?,?,?,?)", lrows)
    con.executemany("INSERT INTO crm_quote VALUES (?,?,?,?,?,?,?)", qrows)
    con.executemany("INSERT INTO 訂單 VALUES (?,?,?,?,?,?,?)",
                    [(o["no"], o["cust"]["id"], o["rep"], o["opp"]["id"] if o["opp"] else None, d2s(o["d"]), o["cur"],
                      o["status"]) for o in ORDERS])
    con.executemany("INSERT INTO 訂單明細 VALUES (?,?,?,?,?,?)",
                    [(o["no"], j, s, q, u, dsc) for o in ORDERS for j, (s, q, u, dsc) in enumerate(o["lines"], 1)])
    con.executemany("INSERT INTO 出貨單 VALUES (?,?,?,?)", [(s["no"], s["order"]["no"], d2s(s["d"]), s["wh"]) for s in SHIPS])
    con.executemany("INSERT INTO 發票 VALUES (?,?,?,?,?,?,?)",
                    [(i["no"], i["ship"]["no"], i["cust"]["id"], d2s(i["d"]), i["cur"], i["amt"], i["tax"]) for i in INVS])
    con.executemany("INSERT INTO 發票明細 VALUES (?,?,?,?,?,?)",
                    [(i["no"], x["j"], x["sku"], x["q"], x["u"], x["amt"]) for i in INVS for x in i["lines"]])
    con.executemany("INSERT INTO 折讓單 VALUES (?,?,?,?,?,?,?,?,?)",
                    [(m["no"], m["inv"]["no"] if m["inv"] else None, m["cust"]["id"], d2s(m["d"]), m["typ"], m["sku"], m["q"],
                      m["amt"], m["rsn"]) for m in MEMOS])
    con.executescript(POST_B)
    con.commit()
    out_cnt = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in
               ("業務員", "客戶", "產品", "業務配額", "配額調整", "銷售計畫", "crm_campaign", "crm_lead", "crm_opportunity",
                "crm_opp_stage_log", "crm_quote", "訂單", "訂單明細", "出貨單", "發票", "發票明細", "折讓單")}
    con.close()
    return out_cnt


# ---------------------------------------------------------------- PostgreSQL（fin_gl）
DDL_A = """
CREATE TABLE fs_item (
  fs_cd    varchar(4) PRIMARY KEY,
  fs_nm    text NOT NULL,
  stmt     char(2) NOT NULL,
  sect     text NOT NULL
);
CREATE TABLE gl_acct (
  acct_no   varchar(6) PRIMARY KEY,
  acct_nm   text NOT NULL,
  fs_cd     varchar(4) NOT NULL REFERENCES fs_item,
  nrml_bal  char(1) NOT NULL,
  actv_flg  char(1) NOT NULL DEFAULT 'Y',
  inactv_dt date
);
CREATE TABLE cf_item (
  cf_cd   varchar(4) PRIMARY KEY,
  cf_nm   text NOT NULL,
  cf_act  text NOT NULL
);
CREATE TABLE gl_open_bal (
  acct_no  varchar(6) PRIMARY KEY REFERENCES gl_acct,
  bal_dt   date NOT NULL,
  bal_amt  numeric(15,0) NOT NULL
);
CREATE TABLE je_hdr (
  je_no     varchar(12) PRIMARY KEY,
  je_dt     date NOT NULL,
  prd       char(6) NOT NULL,
  je_typ    varchar(3) NOT NULL,
  src_mod   varchar(3) NOT NULL,
  rev_je_no varchar(12),
  post_sts  char(1) NOT NULL,
  memo      text,
  crt_usr   varchar(8)
);
CREATE TABLE je_line (
  je_no    varchar(12) NOT NULL REFERENCES je_hdr,
  ln_no    integer NOT NULL,
  acct_no  varchar(6) NOT NULL REFERENCES gl_acct,
  dr_amt   numeric(15,0) NOT NULL DEFAULT 0,
  cr_amt   numeric(15,0) NOT NULL DEFAULT 0,
  cur      char(3) NOT NULL DEFAULT 'TWD',
  fx_amt   numeric(15,2),
  cp_id    varchar(10),
  cf_cd    varchar(4) REFERENCES cf_item,
  ln_memo  text,
  PRIMARY KEY (je_no, ln_no)
);
CREATE TABLE tb_month (
  prd      char(6) NOT NULL,
  acct_no  varchar(6) NOT NULL REFERENCES gl_acct,
  beg_bal  numeric(15,0) NOT NULL,
  dr_amt   numeric(15,0) NOT NULL,
  cr_amt   numeric(15,0) NOT NULL,
  end_bal  numeric(15,0) NOT NULL,
  PRIMARY KEY (prd, acct_no)
);
CREATE TABLE fx_rate (
  rate_mon char(6) NOT NULL,
  cur      char(3) NOT NULL,
  avg_rate numeric(8,4) NOT NULL,
  cls_rate numeric(8,4) NOT NULL,
  PRIMARY KEY (rate_mon, cur)
);
CREATE TABLE bud_line (
  fy       smallint NOT NULL,
  prd      char(6) NOT NULL,
  acct_no  varchar(6) NOT NULL REFERENCES gl_acct,
  bud_amt  numeric(15,0) NOT NULL,
  PRIMARY KEY (prd, acct_no)
);
CREATE TABLE shr_evt (
  evt_id   integer PRIMARY KEY,
  evt_dt   date NOT NULL,
  evt_typ  varchar(10) NOT NULL,
  iss_chg  bigint NOT NULL,
  tsy_chg  bigint NOT NULL,
  px       numeric(8,2),
  memo     text
);
CREATE TABLE div_decl (
  div_yr   smallint PRIMARY KEY,
  agm_dt   date NOT NULL,
  ex_dt    date NOT NULL,
  pay_dt   date NOT NULL,
  cash_ps  numeric(6,3) NOT NULL,
  stk_ps   numeric(6,3) NOT NULL
);
CREATE TABLE stk_px (
  trd_dt   date PRIMARY KEY,
  cls_px   numeric(8,2) NOT NULL,
  vol      bigint NOT NULL
);
"""
POST_A = """
CREATE INDEX ix_jl_acct ON je_line(acct_no);
CREATE INDEX ix_jh_dt ON je_hdr(je_dt);
"""


def nv(x):
    return "\\N" if x is None else str(x)


def write_pg(admin: str, G, jes, tb, bud):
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
    rv = random.Random(SEED + 5)
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        cur.execute(DDL_A)

        def copy(table, cols, rows):
            with cur.copy(f"COPY {table} ({cols}) FROM STDIN") as cp:
                cp.write("\n".join("\t".join(nv(x) for x in r) for r in rows) + "\n")

        copy("fs_item", "fs_cd,fs_nm,stmt,sect", FS_ITEMS)
        copy("gl_acct", "acct_no,acct_nm,fs_cd,nrml_bal,actv_flg,inactv_dt",
             [(a, n, f, b, "N" if a == "613001" else "Y", "2025-07-01" if a == "613001" else None) for a, n, f, b in ACCTS])
        copy("cf_item", "cf_cd,cf_nm,cf_act", CF_ITEMS)
        copy("gl_open_bal", "acct_no,bal_dt,bal_amt", [(a, "2023-12-31", v) for a, v in OPEN.items() if v])
        copy("je_hdr", "je_no,je_dt,prd,je_typ,src_mod,rev_je_no,post_sts,memo,crt_usr",
             [(j["no"], j["d"], prd(j["d"]), j["typ"], j["src"], j["rev_of"]["no"] if j["rev_of"] else None, j["sts"],
               j["memo"], j["usr"]) for j in jes])
        copy("je_line", "je_no,ln_no,acct_no,dr_amt,cr_amt,cur,fx_amt,cp_id,cf_cd,ln_memo",
             [(j["no"], k, x["a"], x["dr"], x["cr"], x["cur"], None if x["fx"] is None else f"{x['fx']:.2f}", x["cp"],
               x["cf"], x["m"]) for j in jes for k, x in enumerate(j["lines"], 1)])
        copy("tb_month", "prd,acct_no,beg_bal,dr_amt,cr_amt,end_bal", tb)
        copy("fx_rate", "rate_mon,cur,avg_rate,cls_rate",
             [(f"{y}{m:02d}", "USD", f"{a:.4f}", f"{c_:.4f}") for (y, m), (a, c_) in sorted(FX.items())])
        copy("bud_line", "fy,prd,acct_no,bud_amt", bud)
        ev = [(1, "2023-12-31", "OPEN", SHARES_OPEN, 0, None, "期初已發行普通股（面額 10 元）"),
              (2, "2025-08-20", "STK_DIV", 2_500_000, 0, 10, "113 年度盈餘轉增資（每股配 0.5 元股票股利）"),
              (3, "2025-10-15", "CASH_INC", 5_000_000, 0, 38, "現金增資")]
        for k, (dd, n_) in enumerate(TSY_BUYS, 4):
            ev.append((k, d2s(dd), "TSY_BUY", 0, n_, f"{px_on(dd):.2f}", "買回庫藏股（轉讓員工）"))
        copy("shr_evt", "evt_id,evt_dt,evt_typ,iss_chg,tsy_chg,px,memo", ev)
        copy("div_decl", "div_yr,agm_dt,ex_dt,pay_dt,cash_ps,stk_ps",
             [(2024, "2025-06-12", "2025-07-15", "2025-08-08", "3.000", "0.500"),
              (2025, "2026-06-10", "2026-07-14", "2026-08-07", "4.000", "0.000")])
        copy("stk_px", "trd_dt,cls_px,vol", [(d, f"{p:.2f}", rv.randint(300, 4000) * 1000) for d, p in PX.items()])
        cur.execute(POST_A)
        conn.commit()
        cur.execute("ANALYZE")
        return {t: cur.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("fs_item", "gl_acct", "cf_item", "gl_open_bal", "je_hdr", "je_line", "tb_month", "fx_rate",
                          "bud_line", "shr_evt", "div_decl", "stk_px")}


def write_schema(d: Path):
    d.mkdir(parents=True, exist_ok=True)
    (d / "gl_schema.sql").write_text("-- Source A 總帳與財報系統（PostgreSQL: fin_gl）DDL only\n" + DDL_A.strip() + "\n"
                                     + POST_A.strip() + "\n", encoding="utf-8")
    (d / "sales_schema.sql").write_text("-- Source B 銷售與 CRM 系統（SQLite: sales.db）DDL only\n" + DDL_B.strip() + "\n"
                                        + POST_B.strip() + "\n", encoding="utf-8")


def self_check(G, jes, tb):
    for j in jes:
        assert sum(x["dr"] for x in j["lines"]) == sum(x["cr"] for x in j["lines"])
    end = defaultdict(int)
    for p, a, b, dr, cr, e in tb:
        if p == "202611":
            end[a] = e
    assert sum(end.values()) == 0, "試算表不平"
    assert end["110101"] > 0, "台幣存款為負"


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
    G, st, ni_year = build_gl()
    jes = number_jes(G)
    tb = tb_rows(jes)
    self_check(G, jes, tb)
    Q, QADJ = build_quota()
    plan, bud = build_plan_budget(G)
    if schema_out:
        write_schema(schema_out)
    cb = write_sqlite(out, Q, QADJ, plan)
    for k, v in cb.items():
        print(f"sales.{k}", v)
    if not no_pg:
        ca = write_pg(admin, G, jes, tb, bud)
        for k, v in ca.items():
            print(f"{PG_DB}.{k}", v)


if __name__ == "__main__":
    main()

"""產生「宏鈞精密」工廠測試世界的兩個 SQLite 資料庫（決定性，固定 seed）。

  mock/data/mes.db  製造執行（產線、機台、工單、途程、報工、停機、保養、出貨）
  mock/data/qms.db  品質（檢驗、不良明細、特採、客訴退貨）

兩庫之間以批號（lot_no）、料號（item_no）、工單號（gd_no）關聯。
資料期間：生產日 2026-06-01 ~ 2026-11-30（出貨、退貨延伸到 2026-12-04）。

用法：python build_factory.py [輸出目錄]
"""
from __future__ import annotations

import math
import random
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

SEED = 20261205
D0 = date(2026, 6, 1)
D1 = date(2026, 11, 30)
CUTOFF = datetime(2026, 12, 4, 18, 0)
HOLIDAYS = {date(2026, 9, 25), date(2026, 10, 9), date(2026, 10, 10)}
TS = "%Y-%m-%d %H:%M:%S"

R = random.Random(SEED)


def ts(x: datetime) -> str:
    return x.strftime(TS)


# ---------------------------------------------------------------- 主檔
LINES = {
    "L1": dict(mc="一線", cj="CJ-A 機加工車間", bz="CNC 車削軸類",
               ops=[(10, "下料"), (20, "CNC車削"), (30, "去毛邊"), (40, "終檢包裝")],
               masch=["SAE-101", "DRH-102", "ENT-103", "PRF-104"], na="NA-1",
               night_wd={0, 1, 2, 3, 4}, day_wd={0, 1, 2, 3, 4, 5}, xiuxi={"B": 60, "Y": 60}),
    "L2": dict(mc="二線", cj="CJ-B 壓鑄車間", bz="壓鑄後加工閥體",
               ops=[(10, "壓鑄"), (20, "CNC銑削"), (30, "清洗"), (40, "氣密測試包裝")],
               masch=["DGM-201", "FRS-202", "WSC-203", "DPR-204"], na="NA-2",
               night_wd={0, 1, 2, 3, 4}, day_wd={0, 1, 2, 3, 4, 5}, xiuxi={"B": 60, "Y": 60}),
    "L3": dict(mc="三線", cj="CJ-C 粉末冶金車間", bz="粉末冶金燒結件",
               ops=[(10, "成形壓製"), (20, "燒結"), (30, "熱處理"), (40, "整形包裝")],
               masch=["PRS-301", "SNT-302", "HRT-303", "KAL-304"], na="NA-3",
               night_wd={0, 1, 2, 3, 4, 5}, day_wd={0, 1, 2, 3, 4, 5}, xiuxi={"B": 60, "Y": 30}),
}
ENGPASS = {"L1": "DRH-102", "L2": "FRS-202", "L3": "SNT-302"}
HERST = {"SAE": "Kasto", "DRH": "Index-Werke", "ENT": "Rösler", "PRF": "Marposs",
         "DGM": "Bühler", "FRS": "DMG Mori", "WSC": "Dürr Ecoclean", "DPR": "ATEQ",
         "PRS": "Dorst", "SNT": "Cremer", "HRT": "Ipsen", "KAL": "Osterwalder"}

KEHU = [("C001", "德昌汽車零件股份有限公司"), ("C002", "富陽機電股份有限公司"),
        ("C003", "Kessler Hydraulik GmbH"), ("C004", "宏晟工業有限公司"),
        ("C005", "北辰精工股份有限公司")]

# item_no, name, line, unit_wt_g, takt_s(舊欄), std_cost, customers
PRODUCTS = [
    ("P1101", "傳動軸 TS-22", "L1", 410.0, 42, 118.0, ["C001", "C004"]),
    ("P1102", "連接套 CS-8", "L1", 160.0, 30, 46.0, ["C002", "C004"]),
    ("P1109", "傳動軸 TS-30 工程樣品", "L1", 520.0, 50, 0.0, ["C001"]),
    ("P2201", "閥體 VB-40", "L2", 780.0, 50, 236.0, ["C003", "C002"]),
    ("P2202", "泵蓋 PC-12", "L2", 540.0, 44, 151.0, ["C003"]),
    ("P3301", "粉末齒輪 SG-18", "L3", 85.0, 9, 21.5, ["C001", "C005"]),
    ("P3302", "軸承座圈 BR-55", "L3", 132.0, 11, 33.0, ["C005", "C002"]),
]
RAW = [("M0011", "S45C 圓棒", "KG"), ("M0012", "SCM440 圓棒", "KG"), ("M0021", "ADC12 鋁錠", "KG"),
       ("M0031", "Fe-Cu-C 混合鐵粉", "KG"), ("M0032", "Fe-Ni-Mo 預合金粉", "KG"), ("M0091", "包裝紙箱", "PCS")]

# 版本：item, ver, eff_from, eff_to, bom_rev, ecn
VERS = [
    ("P1101", "A", "2025-03-01", "2026-08-31", "R3", "ECN-2503-07"),
    ("P1101", "B", "2026-09-01", None, "R4", "ECN-2608-15"),
    ("P1102", "A", "2024-11-01", None, "R2", "ECN-2410-02"),
    ("P1109", "X1", "2026-07-01", None, "R1", "ECN-2606-21"),
    ("P2201", "A", "2025-06-01", "2026-09-30", "R5", "ECN-2505-11"),
    ("P2201", "B", "2026-10-01", None, "R6", "ECN-2609-04"),
    ("P2202", "A", "2025-01-01", None, "R2", "ECN-2412-09"),
    ("P3301", "A", "2025-08-01", None, "R2", "ECN-2507-03"),
    ("P3302", "A", "2025-02-01", "2026-07-14", "R1", "ECN-2501-05"),
    ("P3302", "B", "2026-07-15", None, "R2", "ECN-2607-01"),
]
VER_SWITCH = {"P1101": (date(2026, 9, 1), "A", "B"), "P2201": (date(2026, 10, 1), "A", "B"),
              "P3302": (date(2026, 7, 15), "A", "B")}

# 理想週期（秒/件）：(item, ver, op) -> [(eff_from, ct)]
STD_CT = {}


def _ct(item, ver, op, *pairs):
    STD_CT[(item, ver, op)] = list(pairs)


for v in ("A", "B"):
    _ct("P1101", v, 10, ("2025-01-01", 18.0))
    _ct("P1101", v, 30, ("2025-01-01", 14.0))
    _ct("P1101", v, 40, ("2025-01-01", 16.0))
_ct("P1101", "A", 20, ("2025-03-01", 46.0))
_ct("P1101", "B", 20, ("2026-09-01", 41.0), ("2026-10-19", 38.0))   # IE 重測
_ct("P1102", "A", 10, ("2024-11-01", 14.0))
_ct("P1102", "A", 20, ("2024-11-01", 33.0))
_ct("P1102", "A", 30, ("2024-11-01", 12.0))
_ct("P1102", "A", 40, ("2024-11-01", 13.0))
_ct("P1109", "X1", 10, ("2026-07-01", 20.0))
_ct("P1109", "X1", 20, ("2026-07-01", 55.0))
_ct("P1109", "X1", 30, ("2026-07-01", 16.0))
_ct("P1109", "X1", 40, ("2026-07-01", 18.0))
for v, c20 in (("A", 53.0), ("B", 47.0)):
    _ct("P2201", v, 10, ("2025-01-01", 40.0))
    _ct("P2201", v, 20, ("2025-01-01", c20))
    _ct("P2201", v, 30, ("2025-01-01", 12.0))
    _ct("P2201", v, 40, ("2025-01-01", 26.0))
_ct("P2202", "A", 10, ("2025-01-01", 36.0))
_ct("P2202", "A", 20, ("2025-01-01", 44.0))
_ct("P2202", "A", 30, ("2025-01-01", 11.0))
_ct("P2202", "A", 40, ("2025-01-01", 22.0))
_ct("P3301", "A", 10, ("2025-08-01", 6.0))
_ct("P3301", "A", 20, ("2025-08-01", 9.0))
_ct("P3301", "A", 30, ("2025-08-01", 7.0))
_ct("P3301", "A", 40, ("2025-08-01", 5.0))
for v, c20 in (("A", 11.5), ("B", 10.0)):
    _ct("P3302", v, 10, ("2025-02-01", 7.0))
    _ct("P3302", v, 20, ("2025-02-01", c20))
    _ct("P3302", v, 30, ("2025-02-01", 8.0))
    _ct("P3302", v, 40, ("2025-02-01", 6.0))

# BOM（版次）：(parent, bom_rev, comp, qty_per, uom, eff_from, eff_to)
BOM = [
    ("P1101", "R3", "M0011", 0.465, "KG", "2025-03-01", "2026-08-31"),
    ("P1101", "R4", "M0012", 0.442, "KG", "2026-09-01", None),
    ("P1102", "R2", "M0011", 0.188, "KG", "2024-11-01", None),
    ("P1109", "R1", "M0012", 0.585, "KG", "2026-07-01", None),
    ("P2201", "R5", "M0021", 0.912, "KG", "2025-06-01", "2026-09-30"),
    ("P2201", "R6", "M0021", 0.861, "KG", "2026-10-01", None),
    ("P2202", "R2", "M0021", 0.628, "KG", "2025-01-01", None),
    ("P3301", "R2", "M0031", 88.0, "G", "2025-08-01", None),
    ("P3302", "R1", "M0032", 138.0, "G", "2025-02-01", "2026-07-14"),
    ("P3302", "R2", "M0032", 136.0, "G", "2026-07-15", None),
]
for it in ("P1101", "P1102", "P2201", "P2202", "P3301", "P3302"):
    BOM.append((it, {"P1101": "R3", "P1102": "R2", "P2201": "R5", "P2202": "R2", "P3301": "R2",
                     "P3302": "R1"}[it], "M0091", 0.02, "PCS", "2024-01-01", None))
# 補上新版次也要紙箱
BOM += [("P1101", "R4", "M0091", 0.025, "PCS", "2026-09-01", None),
        ("P2201", "R6", "M0091", 0.02, "PCS", "2026-10-01", None),
        ("P3302", "R2", "M0091", 0.004, "PCS", "2026-07-15", None)]

# 每箱入數（依包裝日生效）
PACK = [("P1101", 50, "2025-01-01"), ("P1101", 40, "2026-09-01"),
        ("P1102", 120, "2024-01-01"), ("P1109", 10, "2026-07-01"),
        ("P2201", 24, "2025-01-01"), ("P2202", 30, "2025-01-01"),
        ("P3301", 200, "2025-01-01"), ("P3301", 250, "2026-10-15"),
        ("P3302", 150, "2025-01-01")]

# (line, op) -> (scrap rate, rework rate)
RATES = {
    ("L1", 10): (0.004, 0.000), ("L1", 20): (0.012, 0.022), ("L1", 30): (0.003, 0.006), ("L1", 40): (0.006, 0.010),
    ("L2", 10): (0.025, 0.000), ("L2", 20): (0.010, 0.018), ("L2", 30): (0.001, 0.004), ("L2", 40): (0.014, 0.012),
    ("L3", 10): (0.006, 0.000), ("L3", 20): (0.009, 0.004), ("L3", 30): (0.007, 0.015), ("L3", 40): (0.003, 0.008),
}
ITEM_Q = {"P1101": 1.0, "P1102": 0.7, "P1109": 2.5, "P2201": 1.3, "P2202": 0.9, "P3301": 0.8, "P3302": 1.1}

GRUND = [
    ("G01", "Geplante Wartung", "計畫保養", "G", "WART"),
    ("G02", "Kein Auftrag", "無排程待機", "G", "LEER"),
    ("G03", "Schulung", "教育訓練", "G", "SCHUL"),
    ("R01", "Rüsten / Umbau", "換模換線", "G", "RUEST"),
    ("S01", "Störung (MDE automatisch)", "故障停機（MDE 自動偵測）", "U", "STOER"),
    ("S02", "Spindel / Mechanik", "主軸／機構故障", "U", "STOER"),
    ("S03", "Hydraulik", "油壓故障", "U", "STOER"),
    ("S04", "Elektrik / Steuerung", "電控故障", "U", "STOER"),
    ("M01", "Materialmangel", "缺料", "U", "MAT"),
    ("Q01", "Qualitätsproblem", "品質異常停機", "U", "QUAL"),
    ("K01", "Kurzstopp", "短暫停機", "U", "KURZ"),
]

BL_DM = [
    ("D901", "外觀不良", None, 1), ("D902", "尺寸不良", None, 1), ("D903", "功能不良", None, 1),
    ("D904", "材料不良", None, 1),
    ("D311", "刮傷碰傷", "D901", 2), ("D312", "毛邊披鋒", "D901", 2), ("D313", "鏽蝕變色", "D901", 2),
    ("D321", "外徑超差", "D902", 2), ("D322", "孔徑超差", "D902", 2), ("D323", "長度高度超差", "D902", 2),
    ("D331", "硬度不良", "D903", 2), ("D332", "洩漏", "D903", 2),
    ("D341", "氣孔砂孔", "D904", 2), ("D342", "裂紋", "D904", 2),
    ("D101", "刮傷", "D311", 3), ("D102", "碰傷", "D311", 3), ("D103", "毛邊", "D312", 3),
    ("D104", "鏽斑", "D313", 3), ("D105", "外徑偏大", "D321", 3), ("D106", "外徑偏小", "D321", 3),
    ("D107", "孔徑偏大", "D322", 3), ("D108", "長度超差", "D323", 3), ("D109", "硬度偏低", "D331", 3),
    ("D110", "氣密洩漏", "D332", 3), ("D111", "氣孔", "D341", 3), ("D112", "裂紋", "D342", 3),
    ("D113", "密度不足", "D341", 3),
]
BL_PARENT = {c: p for c, _, p, _ in BL_DM}
DEFECT_MIX = {
    "L1": [("D101", 3), ("D102", 4), ("D103", 5), ("D105", 6), ("D106", 4), ("D108", 3), ("D104", 1)],
    "L2": [("D111", 9), ("D110", 7), ("D107", 3), ("D101", 2), ("D103", 2), ("D112", 1)],
    "L3": [("D113", 6), ("D109", 7), ("D112", 3), ("D105", 2), ("D102", 2), ("D104", 1)],
}
AQL = [(2, 50, 8, 0, 1), (51, 90, 13, 1, 2), (91, 150, 20, 1, 2), (151, 280, 32, 2, 3),
       (281, 500, 50, 3, 4), (501, 1200, 80, 5, 6), (1201, 3200, 125, 7, 8), (3201, 99999, 200, 10, 11)]


def std_ct(item, ver, op, d: date) -> float:
    best = None
    for eff, ct in STD_CT[(item, ver, op)]:
        if eff <= d.isoformat():
            best = ct
    return best


def unit_wt(item):
    return next(p[3] for p in PRODUCTS if p[0] == item)


def bin_draw(n: int, p: float) -> int:
    if n <= 0 or p <= 0:
        return 0
    mu, sd = n * p, math.sqrt(n * p * (1 - p))
    if n * p < 30:
        # Poisson 近似
        L, k, prod = math.exp(-mu), 0, R.random()
        while prod > L:
            k += 1
            prod *= R.random()
        return min(k, n)
    return max(0, min(n, int(round(R.gauss(mu, sd)))))


# ---------------------------------------------------------------- 模擬
def days():
    d = D0
    while d <= D1:
        yield d
        d += timedelta(days=1)


def shift_start(d: date, bb: str) -> datetime:
    return datetime(d.year, d.month, d.day, 8 if bb == "B" else 20)


class World:
    def __init__(self):
        self.pb = []
        self.gd = []
        self.bg = []
        self.stst = []
        self.wx = []
        self.pm_plan = []
        self.lots = []          # dict per lot
        self.bg_id = 0
        self.stst_nr = 100000
        self.lot_seq = {}
        self.gd_seq = 0

    # ---------------- PM 計畫
    def plan_pm(self):
        self.pm_exec = {}  # (masch, date) -> plan_id
        pid = 0
        for ln, cfg in LINES.items():
            for i, m in enumerate(cfg["masch"]):
                dom = 5 + (i * 6 + int(ln[1]) * 3) % 20
                for mon in range(6, 12):
                    pid += 1
                    due = date(2026, mon, dom)
                    u = R.random()
                    status = "DONE"
                    if u < 0.70:
                        ex = due + timedelta(days=R.randint(-3, 5))
                    elif u < 0.84:
                        ex = due + timedelta(days=R.randint(8, 20))
                    elif u < 0.93:
                        ex, status = None, "MISS"
                    else:
                        ex, status = due + timedelta(days=R.randint(-2, 3)), "CANC"
                    if ex is not None:
                        while ex.weekday() not in cfg["day_wd"] or ex in HOLIDAYS:
                            ex += timedelta(days=1)
                        if ex > D1:
                            ex, status = None, "MISS"
                    rec = dict(plan_id=f"PM{pid:04d}", masch=m, due=due, ex=ex, status=status, wx_no=None)
                    self.pm_plan.append(rec)
                    if ex is not None and status == "DONE":
                        self.pm_exec[(m, ex)] = rec
                    elif status == "CANC":
                        self.pm_cancel = getattr(self, "pm_cancel", [])
                        self.pm_cancel.append((rec, ex))

    # ---------------- 工單
    def new_gd(self, ln, d, kind, item=None, ver=None):
        self.gd_seq += 1
        prods = [p for p in PRODUCTS if p[2] == ln and p[0] != "P1109"]
        if item is None:
            item = R.choice(prods)[0]
        if ver is None:
            if item in VER_SWITCH:
                sw, va, vb = VER_SWITCH[item]
                if d < sw:
                    ver = va
                elif d < sw + timedelta(days=21) and R.random() < 0.45:
                    ver = va        # 舊版工單尚未消化完
                else:
                    ver = vb
            else:
                ver = next(v[1] for v in VERS if v[0] == item)
        cust = R.choice(next(p[6] for p in PRODUCTS if p[0] == item))
        if kind in ("TR", "EN"):
            plan = R.choice([150, 200, 240, 300, 360]) if ln != "L3" else R.choice([1500, 2000, 3000])
            nsh = 1
        else:
            if ln == "L3":
                plan = R.randrange(9000, 30000, 500)
            elif ln == "L1":
                plan = R.randrange(1800, 6000, 100)
            else:
                plan = R.randrange(1200, 4200, 100)
            nsh = None
        g = dict(gd_no=f"MO{d:%y%m}{self.gd_seq:04d}", item=item, ver=ver, lx=kind, line=ln, kh=cust,
                 plan=plan, first=None, last=None, in_qty=0, nsh=nsh, fin=0)
        self.gd.append(g)
        return g

    def run(self):
        self.plan_pm()
        state = {ln: dict(cur=None, prev_key=None, cnt=0) for ln in LINES}
        for d in days():
            for bb in ("B", "Y"):
                for ln, cfg in LINES.items():
                    wd = d.weekday()
                    on = (wd in (cfg["day_wd"] if bb == "B" else cfg["night_wd"])) and d not in HOLIDAYS
                    self.pb.append((ln, d.isoformat(), bb, "Y" if on else "N", cfg["xiuxi"][bb]))
                    if not on:
                        continue
                    self.run_shift(ln, cfg, d, bb, state[ln])
        # 工單狀態
        for g in self.gd:
            if g["first"] is None:
                g["zt"] = "CANC"
            elif g["fin"] >= g["plan"] * 0.97 or g["lx"] in ("TR", "EN"):
                g["zt"] = "CLSD"
            else:
                g["zt"] = "REL"
        # 幾張取消的工單
        for i in range(9):
            ln = R.choice(list(LINES))
            g = self.new_gd(ln, D0 + timedelta(days=R.randint(0, 170)), "MP")
            g["zt"] = "CANC"

    def pick_wo(self, ln, d, st):
        cur = st["cur"]
        if cur is not None and (cur["lx"] in ("TR", "EN") or cur["fin"] >= cur["plan"]):
            cur = None
        if cur is None:
            st["cnt"] += 1
            u = R.random()
            if ln == "L1" and d >= date(2026, 7, 6) and u < 0.07:
                cur = self.new_gd(ln, d, "EN", item="P1109", ver="X1")
            elif u < 0.10:
                item = R.choice([p for p in PRODUCTS if p[2] == ln and p[0] != "P1109"])[0]
                ver = None
                if item in VER_SWITCH:
                    sw, va, vb = VER_SWITCH[item]
                    if sw - timedelta(days=25) <= d < sw:
                        ver = vb        # 新版試產
                cur = self.new_gd(ln, d, "TR", item=item, ver=ver)
            else:
                cur = self.new_gd(ln, d, "MP")
            st["cur"] = cur
        return cur

    def run_shift(self, ln, cfg, d, bb, st):
        g = self.pick_wo(ln, d, st)
        key = (g["item"], g["ver"], g["lx"])
        changeover = st["prev_key"] is not None and (st["prev_key"] != key or g["first"] is None)
        if st["prev_key"] is None:
            changeover = False
        st["prev_key"] = key
        if g["first"] is None:
            g["first"] = d
        g["last"] = d
        S = shift_start(d, bb)
        xiuxi = cfg["xiuxi"][bb]
        idle_line = None
        if R.random() < 0.035 and g["lx"] == "MP":
            idle_line = R.randint(60, 240)
        caps, avail = [], {}
        for (op, _), m in zip(cfg["ops"], cfg["masch"]):
            union = self.machine_events(ln, m, op, d, bb, S, changeover, idle_line, g)
            av = max(60.0, 720 - xiuxi - union)
            avail[op] = av
            ct = std_ct(g["item"], g["ver"], op, d)
            eff = R.uniform(0.86, 0.97) if m != ENGPASS[ln] else R.uniform(0.88, 0.97)
            cap = av * 60 / ct * eff
            caps.append(cap * (0.96 if op == 40 else 1.0))
        p10 = int(min(caps))
        if g["lx"] in ("TR", "EN"):
            p10 = min(p10, g["plan"] + R.randint(0, 20))
        else:
            remain = int((g["plan"] - g["fin"]) * 1.06) + 5
            p10 = min(p10, max(remain, 50))
        g["in_qty"] += p10
        # 兩個半班報工
        f = R.uniform(0.44, 0.56)
        halves = [int(p10 * f), p10 - int(p10 * f)]
        for h, n in enumerate(halves):
            hs = S + timedelta(hours=6 * h)
            he = hs + timedelta(hours=6)
            self.report_half(ln, cfg, g, d, bb, hs, he, n)

    def report_half(self, ln, cfg, g, d, bb, hs, he, n_in):
        qf = ITEM_Q[g["item"]] * (1.6 if g["lx"] in ("TR", "EN") else 1.0) * R.uniform(0.6, 1.5)
        rows = []
        p = n_in
        rw_total = 0
        good30 = 0
        for (op, _), m in zip(cfg["ops"], cfg["masch"]):
            sr, rr = RATES[(ln, op)]
            sc = bin_draw(p, min(0.5, sr * qf))
            rw = bin_draw(p - sc, min(0.5, rr * qf))
            gd_ = p - sc - rw
            rows.append([op, m, gd_, sc, rw])
            rw_total += rw
            p = gd_
        # 返工站
        good99 = int(round(rw_total * R.uniform(0.78, 0.92)))
        scrap99 = rw_total - good99
        # 返工良品回到最後一站
        rows[-1][2] += good99
        uw = unit_wt(g["item"])
        for op, m, gq, sq, rq in rows:
            dw = "PCS"
            vals = (gq, sq, rq)
            if ln == "L3" and op == 30:
                dw = "KG"
                vals = tuple(round(v * uw / 1000.0, 3) for v in vals)
            bs = hs + timedelta(minutes=R.randint(0, 6))
            be = he - timedelta(minutes=R.randint(0, 12), seconds=R.randint(0, 59))
            lot = None
            if op == 40 and gq > 0:
                lot = self.new_lot(be, g, gq, ln, d, bb, be)
            if R.random() < 0.015:
                infl = 1.0 + R.uniform(0.05, 0.4)
                self.add_bg(g, op, m, bb, bs, be, tuple(round(v * infl, 3) if dw == "KG" else int(v * infl)
                                                      for v in vals), dw, None, "Y")
            self.add_bg(g, op, m, bb, bs, be, vals, dw, lot, None)
            if op == 40:
                g["fin"] += gq
        if rw_total > 0:
            bs = hs + timedelta(minutes=R.randint(20, 60))
            be = he - timedelta(minutes=R.randint(0, 20))
            self.add_bg(g, 99, cfg["na"], bb, bs, be, (good99, scrap99, rw_total), "PCS", None, None)

    def add_bg(self, g, op, m, bb, bs, be, vals, dw, lot, zf):
        self.bg_id += 1
        self.bg.append((self.bg_id, g["gd_no"], op, m, bb, be.date().isoformat(), ts(bs), ts(be),
                        vals[0], vals[1], vals[2], dw, lot, zf, f"OP{R.randint(1, 48):03d}"))

    def new_lot(self, be, g, qty, ln, d, bb, t):
        k = be.date()
        self.lot_seq[k] = self.lot_seq.get(k, 0) + 1
        lot = f"LT{k:%y%m%d}{self.lot_seq[k]:03d}"
        self.lots.append(dict(lot=lot, gd=g, qty=qty, line=ln, pday=d, bb=bb, t=t))
        return lot

    # ---------------- 停機事件
    def machine_events(self, ln, m, op, d, bb, S, changeover, idle_line, g):
        occ = []   # (start_min, end_min)
        evs = []   # (start_min, end_min, code, quelle)
        E = 720.0

        def free(a, b):
            return a >= 0 and b <= E and all(b + 1 <= x or a >= y + 1 for x, y in occ)

        def free_ext(a, b):
            return b <= E and all(b + 1 <= x or a >= y + 1 for x, y in occ[:-1])

        def put(a, b, code, q):
            occ.append((a, b))
            evs.append((a, b, code, q))

        def place(dur, code, q, lo=0.0, hi=None):
            hi = E - dur if hi is None else hi
            for _ in range(40):
                a = R.uniform(lo, hi)
                if free(a, a + dur):
                    put(a, a + dur, code, q)
                    return a
            return None

        if changeover:
            dur = R.uniform(35, 95) if op in (10, 20) else R.uniform(12, 40)
            if ln == "L3" and op in (20, 30):
                dur = R.uniform(60, 130)
            a = R.uniform(0, 8)
            put(a, a + dur, "R01", "MAN")
        if idle_line:
            put(E - idle_line, E - 0.5, "G02", "MAN")
        pm = self.pm_exec.get((m, d)) if bb == "B" else None
        if pm is not None and pm["wx_no"] is None:
            dur = R.uniform(60, 150)
            a = place(dur, "G01", "MAN", 60, 400)
            if a is not None:
                pm["event"] = (self.stst_nr + len(evs), S + timedelta(minutes=a), S + timedelta(minutes=a + dur))
                pm["evidx"] = len(evs) - 1
        if R.random() < 0.012:
            place(R.uniform(30, 60), "G03", "MAN")
        lam = 0.32 if m == ENGPASS[ln] else 0.10
        nbd = sum(1 for _ in range(6) if R.random() < lam / 6)
        for _ in range(nbd):
            if R.random() < 0.18:
                dur = R.uniform(2.0, 4.8)     # 很快排除的故障
            else:
                dur = min(240, R.lognormvariate(math.log(38), 0.7))
            code = R.choice(["S02", "S03", "S04"])
            a = place(dur, "S01" if dur < 5 and R.random() < 0.6 else code, "MDE" if dur < 5 else "MAN")
            if a is not None and dur >= 5 and R.random() < 0.6:
                # MDE 同時自動記錄一筆，與人工登錄部分重疊
                ms = a + R.uniform(1, min(6, dur - 2))
                me = max(ms + 1.5, a + dur + R.uniform(-3, 4))
                if free_ext(a + dur, me):
                    evs[-1] = (ms, me, code, "MAN")
                    occ[-1] = (a, max(a + dur, me))
                    evs.append((a, a + dur, "S01", "MDE"))
        if R.random() < 0.07:
            place(R.uniform(12, 70), "M01", "MAN")
        if R.random() < 0.045:
            place(R.uniform(10, 50), "Q01", "MAN")
        nk = R.randint(2, 9) if op in (10, 20) else R.randint(0, 4)
        for _ in range(nk):
            dur = R.uniform(0.6, 4.9) if R.random() < 0.88 else R.uniform(5.2, 9.5)
            place(dur, "K01", "MDE")
        # 少數 3~5 分鐘的 S01 自動停機（MDE 沒歸類）
        if R.random() < 0.08:
            place(R.uniform(3.0, 4.9), "S01", "MDE")
        # 寫入
        union = 0.0
        ivs = sorted((max(0.0, a), min(E, b)) for a, b, _, _ in evs)
        cs, ce = None, None
        for a, b in ivs:
            if cs is None:
                cs, ce = a, b
            elif a <= ce:
                ce = max(ce, b)
            else:
                union += ce - cs
                cs, ce = a, b
        if cs is not None:
            union += ce - cs
        for i, (a, b, code, q) in enumerate(evs):
            a, b = max(0.0, a), min(E, b)
            self.stst_nr += 1
            st = S + timedelta(seconds=round(a * 60))
            en = S + timedelta(seconds=round(b * 60))
            dauer = math.ceil((en - st).total_seconds() / 60)
            self.stst.append((self.stst_nr, m, ts(st), ts(en), dauer, code, q, None))
            if code == "G01" and pm is not None and pm.get("evidx") == i:
                pm["event"] = (self.stst_nr, st, en)
                pm["wx_no"] = "pending"
            if code in ("S02", "S03", "S04") or (code == "S01" and q == "MDE" and (b - a) >= 5
                                                  and not any(c2 != "S01" and abs(a2 - a) < 7
                                                              for a2, _, c2, _ in evs)):
                self.add_cm(m, self.stst_nr, st, en)
        return union

    def add_cm(self, m, nr, st, en):
        no = f"WX{len(self.wx) + 1:05d}"
        ks = st + timedelta(minutes=R.randint(3, 25))
        if ks >= en:
            ks = st + (en - st) / 3
        wc = en - timedelta(minutes=R.randint(0, 8))
        if wc <= ks:
            wc = en
        techs = R.choice([1, 1, 1, 2])
        hr = round((wc - ks).total_seconds() / 3600 * techs, 2)
        cost = R.choice([0, 0, 0, R.randint(500, 3000), R.randint(2000, 28000)])
        self.wx.append([no, m, "CM", nr, ts(st), ts(ks), ts(wc), hr, cost, "WC"])
        if R.random() < 0.05:   # 重複報修，事後取消
            no2 = f"WX{len(self.wx) + 1:05d}"
            self.wx.append([no2, m, "CM", nr, ts(st + timedelta(minutes=2)), None, None, 0.0, 0, "QX"])

    def finish_pm(self):
        for rec in self.pm_plan:
            if rec["status"] == "DONE" and rec.get("wx_no") == "pending":
                nr, st, en = rec["event"]
                no = f"WX{len(self.wx) + 1:05d}"
                hr = round((en - st).total_seconds() / 3600 * R.choice([1, 2]), 2)
                self.wx.append([no, rec["masch"], "PM", nr, ts(st - timedelta(hours=R.randint(4, 48))),
                                ts(st), ts(en), hr, R.choice([0, 800, 1500, 3200, 5600]), "WC"])
                rec["wx_no"] = no
            elif rec["status"] == "DONE":
                # 計畫日當天沒開線（或事件放不下）：視為未執行
                rec["wx_no"] = None
                rec["status"] = "MISS"
            elif rec["status"] == "CANC":
                no = f"WX{len(self.wx) + 1:05d}"
                t = datetime.combine(rec["due"], datetime.min.time()) + timedelta(hours=9)
                self.wx.append([no, rec["masch"], "PM", None, ts(t - timedelta(days=1)), None, None, 0.0, 0, "QX"])
                rec["wx_no"] = no


# ---------------------------------------------------------------- 品質與出貨
def quality_and_shipping(w: World):
    jy, jybl, tc, ch, th = [], [], [], [], []
    seq = {"FQ": 0, "IP": 0, "TC": 0, "CH": 0, "TH": 0}

    def nid(k, t):
        seq[k] += 1
        return f"{k}{t:%y%m}{seq[k]:05d}"

    def aql(n):
        for lo, hi, s, ac, re in AQL:
            if lo <= n <= hi:
                return min(s, n), ac
        return n, 0

    def defects(jno, ln, n):
        if n <= 0:
            return
        mix = DEFECT_MIX[ln]
        tot = sum(wt for _, wt in mix)
        cnt = {}
        for _ in range(n):
            u, acc = R.uniform(0, tot), 0
            for c, wt in mix:
                acc += wt
                if u <= acc:
                    break
            if R.random() < 0.15:
                c = BL_PARENT[c]        # 舊習慣：只記到中類
            cnt[c] = cnt.get(c, 0) + 1
        for c, k in sorted(cnt.items()):
            jybl.append((jno, c, k))

    shipped_lots = []
    for lot in w.lots:
        g = lot["gd"]
        trial = g["lx"] in ("TR", "EN")
        t1 = lot["t"] + timedelta(minutes=R.randint(50, 420))
        if t1 > CUTOFF:
            continue
        n_s, ac = aql(lot["qty"])
        base = {"L1": 0.012, "L2": 0.022, "L3": 0.015}[lot["line"]] * ITEM_Q[g["item"]]
        if trial:
            base *= 1.8
        if lot["bb"] == "Y":
            base *= 1.35         # 夜班品質略差
        if R.random() < 0.08:
            base *= 4.0          # 偶發壞批
        bl = bin_draw(n_s, min(0.5, base))
        ok = bl <= ac
        j1 = nid("FQ", t1)
        sy = "Y" if trial else None
        jy.append((j1, "FQC", lot["lot"], g["gd_no"], g["item"], ts(t1), lot["qty"], n_s, bl,
                   "Y" if ok else "N", 1, None, sy, f"QC{R.randint(1, 9):02d}"))
        defects(j1, lot["line"], bl)
        final_ok = ok
        t_last = t1
        if ok and R.random() < 0.025:
            # 客戶抱怨後複檢：複檢不合格取代原判定
            t2 = t1 + timedelta(hours=R.randint(20, 90))
            if t2 <= CUTOFF:
                n2 = min(lot["qty"], n_s * 2)
                bl2 = max(ac + 1, bin_draw(n2, base * 3))
                j2 = nid("FQ", t2)
                jy.append((j2, "FQC", lot["lot"], g["gd_no"], g["item"], ts(t2), lot["qty"], n2, bl2, "N", 2, j1,
                           sy, f"QC{R.randint(1, 9):02d}"))
                defects(j2, lot["line"], bl2)
                final_ok, t_last = False, t2
                if R.random() < 0.5:
                    seq["TC"] += 1
                    tz = "APPR" if R.random() < 0.7 else "PEND"
                    tc.append((f"TC{seq['TC']:05d}", j2, lot["lot"], ts(t2 + timedelta(hours=3)).split()[0],
                               (t2 + timedelta(days=R.randint(1, 4))).date().isoformat() if tz == "APPR" else None,
                               tz, "廠長" if tz == "APPR" else None))
                    final_ok = tz == "APPR"
        elif not ok:
            u = R.random()
            if u < 0.55:
                t2 = t1 + timedelta(hours=R.randint(6, 40))
                if t2 <= CUTOFF:
                    n2 = n_s
                    bl2 = bin_draw(n2, base * 0.5)
                    ok2 = bl2 <= ac if R.random() < 0.88 else False
                    if not ok2:
                        bl2 = max(bl2, ac + 1)
                    j2 = nid("FQ", t2)
                    jy.append((j2, "FQC", lot["lot"], g["gd_no"], g["item"], ts(t2), lot["qty"], n2, bl2,
                               "Y" if ok2 else "N", 2, j1, sy, f"QC{R.randint(1, 9):02d}"))
                    defects(j2, lot["line"], bl2)
                    final_ok, t_last = ok2, t2
            elif u < 0.88:
                seq["TC"] += 1
                r2 = R.random()
                tz = "APPR" if r2 < 0.68 else ("PEND" if r2 < 0.84 else "REJ")
                pz = (t1 + timedelta(days=R.randint(1, 5))).date().isoformat() if tz != "PEND" else None
                tc.append((f"TC{seq['TC']:05d}", j1, lot["lot"], (t1 + timedelta(hours=2)).date().isoformat(), pz, tz,
                           R.choice(["廠長", "品保經理"]) if tz != "PEND" else None))
                final_ok = tz == "APPR"
                if tz == "APPR":
                    t_last = datetime.fromisoformat(pz) + timedelta(hours=9)
        lot["final_ok"] = final_ok
        # 出貨
        if final_ok and g["lx"] in ("MP", "EN"):
            sd = t_last + timedelta(days=R.randint(1, 7), hours=R.randint(0, 6))
            if sd > CUTOFF:
                continue
            lx = "N" if g["lx"] == "MP" else "S"
            parts = [lot["qty"]] if R.random() < 0.8 or lx == "S" else [lot["qty"] // 2, lot["qty"] - lot["qty"] // 2]
            for i, q in enumerate(parts):
                d2 = sd + timedelta(days=i * R.randint(2, 6))
                if d2 > CUTOFF:
                    continue
                cno = nid("CH", d2)
                ch.append((cno, g["kh"], g["item"], lot["lot"], d2.date().isoformat(), q, lx))
                shipped_lots.append((lot, d2, q, cno))
    # 退貨
    for lot, sd, q, cno in shipped_lots:
        g = lot["gd"]
        p = 0.07 if g["lx"] == "MP" else 0.0
        if lot["line"] == "L2":
            p *= 1.4
        if R.random() >= p:
            continue
        rd = sd + timedelta(days=R.randint(4, 50))
        if rd > CUTOFF:
            continue
        pack = pack_qty(g["item"], lot["pday"])
        if R.random() < 0.35 and q >= pack:
            dw, n = "BOX", R.randint(1, max(1, min(4, q // pack)))
        else:
            dw, n = "PCS", R.randint(3, min(q, 90))
        mix = DEFECT_MIX[lot["line"]]
        c = R.choice([x for x, _ in mix])
        zr = R.choices(["ZC", "GY", "KH", "WL"], [50, 14, 26, 10])[0]
        zt = "CANC" if R.random() < 0.08 else "OK"
        th.append((nid("TH", rd), g["kh"], rd.date().isoformat(), lot["lot"], g["item"], n, dw, c, zr, zt))
    # IPQC 巡檢
    for g in w.gd:
        if g["first"] is None:
            continue
        d = g["first"]
        while d <= g["last"]:
            if R.random() < 0.8 and d.weekday() < 6:
                t = datetime.combine(d, datetime.min.time()) + timedelta(hours=R.choice([10, 14, 22]),
                                                                          minutes=R.randint(0, 59))
                bl = 1 if R.random() < 0.12 else 0
                jno = nid("IP", t)
                jy.append((jno, "IPQC", None, g["gd_no"], g["item"], ts(t), None, 5, bl, "Y" if bl == 0 else "N",
                           1, None, None, f"QC{R.randint(1, 9):02d}"))
                defects(jno, g["line"], bl)
            d += timedelta(days=1)
    return jy, jybl, tc, ch, th


def pack_qty(item, d: date):
    best = None
    for it, q, eff in PACK:
        if it == item and eff <= d.isoformat():
            best = q
    return best


# ---------------------------------------------------------------- 寫檔
MES_DDL = """
CREATE TABLE scx_xian (xian_dm TEXT PRIMARY KEY, xian_mc TEXT, cj_mc TEXT, bz TEXT);
CREATE TABLE MASCHINE (MASCH_NR TEXT PRIMARY KEY, BEZEICHNUNG TEXT, XIAN_DM TEXT, OP_SEQ INTEGER,
  ENGPASS TEXT, HERSTELLER TEXT, BAUJAHR INTEGER, STATUS TEXT);
CREATE TABLE product (item_no TEXT PRIMARY KEY, item_name TEXT, item_type TEXT, base_uom TEXT,
  xian_dm TEXT, unit_wt_g REAL, takt_s REAL, std_cost REAL, active TEXT);
CREATE TABLE item_ver (item_no TEXT, ver TEXT, eff_from TEXT, eff_to TEXT, bom_rev TEXT, ecn_no TEXT,
  PRIMARY KEY (item_no, ver));
CREATE TABLE gylx (item_no TEXT, ver TEXT, op_seq INTEGER, op_mc TEXT, rk_flag TEXT, bg_dw TEXT,
  PRIMARY KEY (item_no, ver, op_seq));
CREATE TABLE std_ct (item_no TEXT, ver TEXT, op_seq INTEGER, eff_from TEXT, ideal_ct_s REAL,
  PRIMARY KEY (item_no, ver, op_seq, eff_from));
CREATE TABLE bom (parent_item TEXT, bom_rev TEXT, comp_item TEXT, qty_per REAL, comp_uom TEXT,
  eff_from TEXT, eff_to TEXT);
CREATE TABLE item_pack (item_no TEXT, pack_uom TEXT, qty_per_pack INTEGER, eff_from TEXT);
CREATE TABLE kehu (kh_dm TEXT PRIMARY KEY, kh_mc TEXT);
CREATE TABLE xt_dm (dm_lb TEXT, dm TEXT, dm_mc TEXT, PRIMARY KEY (dm_lb, dm));
CREATE TABLE xt_param (param_cd TEXT, param_val TEXT, eff_from TEXT, eff_to TEXT, bz TEXT);
CREATE TABLE gd (gd_no TEXT PRIMARY KEY, item_no TEXT, ver TEXT, gd_lx TEXT, xian_dm TEXT, kh_dm TEXT,
  plan_qty INTEGER, zt TEXT, kg_rq TEXT, wg_rq TEXT);
CREATE TABLE pb (xian_dm TEXT, sc_rq TEXT, banbie TEXT, kaiban TEXT, xiuxi_min INTEGER,
  PRIMARY KEY (xian_dm, sc_rq, banbie));
CREATE TABLE bg (bg_id INTEGER PRIMARY KEY, gd_no TEXT, op_seq INTEGER, masch_nr TEXT, banbie TEXT,
  bg_rq TEXT, bg_start TEXT, bg_end TEXT, good_qty REAL, scrap_qty REAL, rework_qty REAL, dw TEXT,
  lot_no TEXT, zf TEXT, czy TEXT);
CREATE TABLE STGRUND (GRUND_CD TEXT PRIMARY KEY, TEXT_DE TEXT, TEXT_ZH TEXT, KAT TEXT, TYP TEXT);
CREATE TABLE STILLSTAND (STST_NR INTEGER PRIMARY KEY, MASCH_NR TEXT, BEGINN TEXT, ENDE TEXT,
  DAUER_MIN INTEGER, GRUND_CD TEXT, QUELLE TEXT, BEMERKUNG TEXT);
CREATE TABLE wx_gd (wx_no TEXT PRIMARY KEY, masch_nr TEXT, wx_lx TEXT, stst_nr INTEGER, bx_sj TEXT,
  ks_sj TEXT, wc_sj TEXT, gs_hr REAL, bj_fy REAL, zt TEXT);
CREATE TABLE pm_plan (plan_id TEXT PRIMARY KEY, masch_nr TEXT, due_rq TEXT, wx_no TEXT);
CREATE TABLE ch_dan (ch_no TEXT PRIMARY KEY, kh_dm TEXT, item_no TEXT, lot_no TEXT, ch_rq TEXT,
  ch_qty INTEGER, ch_lx TEXT);
CREATE INDEX ix_bg_gd ON bg(gd_no);
CREATE INDEX ix_bg_lot ON bg(lot_no);
CREATE INDEX ix_st_m ON STILLSTAND(MASCH_NR, BEGINN);
"""

QMS_DDL = """
CREATE TABLE jy_dan (jy_no TEXT PRIMARY KEY, jy_lx TEXT, lot_no TEXT, gd_no TEXT, item_no TEXT,
  jy_sj TEXT, lot_qty INTEGER, cy_qty INTEGER, bl_qty INTEGER, pd_jg TEXT, jy_lc INTEGER,
  yjy_no TEXT, sy_bj TEXT, jyy TEXT);
CREATE TABLE jy_bl (jy_no TEXT, bl_dm TEXT, bl_qty INTEGER);
CREATE TABLE bl_dm (bl_dm TEXT PRIMARY KEY, bl_mc TEXT, sj_dm TEXT, cj INTEGER);
CREATE TABLE cy_gz (lot_min INTEGER, lot_max INTEGER, cy_qty INTEGER, ac INTEGER, re INTEGER);
CREATE TABLE tc_dan (tc_no TEXT PRIMARY KEY, jy_no TEXT, lot_no TEXT, sq_rq TEXT, pz_rq TEXT, zt TEXT,
  pzr TEXT);
CREATE TABLE kh_th (th_no TEXT PRIMARY KEY, kh_dm TEXT, th_rq TEXT, lot_no TEXT, item_no TEXT,
  th_qty INTEGER, th_dw TEXT, bl_dm TEXT, zr_dw TEXT, zt TEXT);
CREATE TABLE xt_dm (dm_lb TEXT, dm TEXT, dm_mc TEXT, PRIMARY KEY (dm_lb, dm));
CREATE INDEX ix_jy_lot ON jy_dan(lot_no);
"""


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "data"
    out.mkdir(parents=True, exist_ok=True)
    w = World()
    w.run()
    w.finish_pm()
    jy, jybl, tc, ch, th = quality_and_shipping(w)

    for name in ("mes.db", "qms.db"):
        (out / name).unlink(missing_ok=True)
    mes = sqlite3.connect(out / "mes.db")
    mes.executescript(MES_DDL)
    mes.executemany("INSERT INTO scx_xian VALUES (?,?,?,?)",
                    [(k, v["mc"], v["cj"], v["bz"]) for k, v in LINES.items()])
    rows = []
    for ln, cfg in LINES.items():
        for (op, opm), m in zip(cfg["ops"], cfg["masch"]):
            rows.append((m, f"{HERST[m[:3]]} {opm}機", ln, op, "J" if ENGPASS[ln] == m else "N", HERST[m[:3]],
                         R.randint(2009, 2023), "A"))
        rows.append((cfg["na"], f"Nacharbeitsplatz {ln} 返工站", ln, 99, "N", None, None, "A"))
    rows.append(("DRH-102A", "Index-Werke CNC車削機（舊）", "L1", 20, "N", "Index-Werke", 2004, "S"))
    rows.append(("PRS-301T", "Dorst 試驗壓機", "L3", 10, "N", "Dorst", 2018, "S"))
    mes.executemany("INSERT INTO MASCHINE VALUES (?,?,?,?,?,?,?,?)", rows)
    mes.executemany("INSERT INTO product VALUES (?,?,?,?,?,?,?,?,?)",
                    [(p[0], p[1], "FG", "PCS", p[2], p[3], p[4], p[5], "Y") for p in PRODUCTS] +
                    [(r[0], r[1], "RM", r[2], None, None, None, None, "Y") for r in RAW])
    mes.executemany("INSERT INTO item_ver VALUES (?,?,?,?,?,?)", VERS)
    gy = []
    for it, ver, *_ in VERS:
        ln = next(p[2] for p in PRODUCTS if p[0] == it)
        for op, opm in LINES[ln]["ops"]:
            gy.append((it, ver, op, opm, "Y" if op == 40 else "N", "KG" if (ln == "L3" and op == 30) else "PCS"))
        gy.append((it, ver, 99, "返工", "N", "PCS"))
    mes.executemany("INSERT INTO gylx VALUES (?,?,?,?,?,?)", gy)
    mes.executemany("INSERT INTO std_ct VALUES (?,?,?,?,?)",
                    [(k[0], k[1], k[2], eff, ct) for k, lst in sorted(STD_CT.items()) for eff, ct in lst])
    mes.executemany("INSERT INTO bom VALUES (?,?,?,?,?,?,?)", BOM)
    mes.executemany("INSERT INTO item_pack VALUES (?,?,?,?)", [(i, "BOX", q, e) for i, q, e in PACK])
    mes.executemany("INSERT INTO kehu VALUES (?,?)", KEHU)
    xt = [("gd_lx", "MP", "量產"), ("gd_lx", "TR", "試產"), ("gd_lx", "EN", "工程樣品"),
          ("gd_zt", "REL", "已發放"), ("gd_zt", "CLSD", "已結案"), ("gd_zt", "CANC", "取消"),
          ("banbie", "B", "白班"), ("banbie", "Y", "夜班"),
          ("wx_lx", "CM", "故障維修"), ("wx_lx", "PM", "預防保養"),
          ("wx_zt", "WC", "完工"), ("wx_zt", "QX", "取消"), ("ch_lx", "N", "一般出貨"), ("ch_lx", "S", "樣品")]
    mes.executemany("INSERT INTO xt_dm VALUES (?,?,?)", xt)
    mes.executemany("INSERT INTO xt_param VALUES (?,?,?,?,?)", [
        ("KURZSTOPP_MIN", "3", "2023-01-01", "2025-12-31", "短暫停機門檻（分）"),
        ("KURZSTOPP_MIN", "5", "2026-01-01", None, "短暫停機門檻（分），2026 年起調整"),
        ("LABOR_RATE", "620", "2025-01-01", "2026-08-31", "維修人工費率 元/小時"),
        ("LABOR_RATE", "700", "2026-09-01", None, "維修人工費率 元/小時"),
        ("PM_GRACE_DAYS", "7", "2025-01-01", None, "保養寬限天數"),
        ("SHIFT_CHANGE", "08:00", "2024-01-01", None, "換班時間"),
    ])
    gd_rows = [(g["gd_no"], g["item"], g["ver"], g["lx"], g["line"], g["kh"], g["plan"], g["zt"],
                g["first"].isoformat() if g["first"] else None, g["last"].isoformat() if g["last"] else None)
               for g in w.gd]
    mes.executemany("INSERT INTO gd VALUES (?,?,?,?,?,?,?,?,?,?)", gd_rows)
    mes.executemany("INSERT INTO pb VALUES (?,?,?,?,?)", w.pb)
    mes.executemany("INSERT INTO bg VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", w.bg)
    mes.executemany("INSERT INTO STGRUND VALUES (?,?,?,?,?)", GRUND)
    mes.executemany("INSERT INTO STILLSTAND VALUES (?,?,?,?,?,?,?,?)", w.stst)
    mes.executemany("INSERT INTO wx_gd VALUES (?,?,?,?,?,?,?,?,?,?)", w.wx)
    mes.executemany("INSERT INTO pm_plan VALUES (?,?,?,?)",
                    [(p["plan_id"], p["masch"], p["due"].isoformat(), p["wx_no"]) for p in w.pm_plan])
    mes.executemany("INSERT INTO ch_dan VALUES (?,?,?,?,?,?,?)", ch)
    mes.commit()
    mes.close()

    q = sqlite3.connect(out / "qms.db")
    q.executescript(QMS_DDL)
    q.executemany("INSERT INTO jy_dan VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", jy)
    q.executemany("INSERT INTO jy_bl VALUES (?,?,?)", jybl)
    q.executemany("INSERT INTO bl_dm VALUES (?,?,?,?)", BL_DM)
    q.executemany("INSERT INTO cy_gz VALUES (?,?,?,?,?)", AQL)
    q.executemany("INSERT INTO tc_dan VALUES (?,?,?,?,?,?,?)", tc)
    q.executemany("INSERT INTO kh_th VALUES (?,?,?,?,?,?,?,?,?,?)", th)
    q.executemany("INSERT INTO xt_dm VALUES (?,?,?)", [
        ("jy_lx", "FQC", "成品檢驗"), ("jy_lx", "IPQC", "製程巡檢"), ("pd_jg", "Y", "合格"), ("pd_jg", "N", "不合格"),
        ("tc_zt", "APPR", "核准"), ("tc_zt", "PEND", "簽核中"), ("tc_zt", "REJ", "駁回"),
        ("th_dw", "PCS", "件"), ("th_dw", "BOX", "箱"),
        ("zr_dw", "ZC", "製程"), ("zr_dw", "GY", "供應商"), ("zr_dw", "KH", "客戶端"), ("zr_dw", "WL", "物流"),
        ("th_zt", "OK", "已結案"), ("th_zt", "CANC", "取消")])
    q.commit()
    q.close()
    print(f"bg={len(w.bg)} stst={len(w.stst)} gd={len(w.gd)} lots={len(w.lots)} jy={len(jy)} tc={len(tc)} "
          f"ch={len(ch)} th={len(th)} wx={len(w.wx)}")


if __name__ == "__main__":
    main()

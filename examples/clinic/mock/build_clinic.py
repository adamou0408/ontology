"""連鎖診所測試世界產生器（固定亂數種子，可重現）。

用法：python build_clinic.py <out_dir>
產出：<out_dir>/his.db（門診系統）、<out_dir>/nhi.db（健保申報系統）
"""
from __future__ import annotations

import datetime as dt
import random
import sqlite3
import sys
from pathlib import Path

SEED = 20261205
START = dt.date(2026, 6, 1)
END = dt.date(2026, 11, 30)


def roc(d: dt.date) -> str:
    return f"{d.year - 1911:03d}{d.month:02d}{d.day:02d}"


# ---------------------------------------------------------------- 主檔
BRANCHES = [
    # BRCD, BRNM, BRNH, BRAD, BROP
    ("01", "禾安聯合診所信義院", "3501160012", "臺北市信義區松仁路88號", "0980315"),
    ("02", "禾安聯合診所板橋院", "3532070028", "新北市板橋區文化路一段200號", "1030701"),
    ("03", "禾安聯合診所竹北院", "3533050035", "新竹縣竹北市光明六路120號", "1100104"),
]

DEPTS = [
    # DPCD, DPNM, DPNH（健保科別代碼）
    ("11", "家庭醫學科", "01"),
    ("12", "內科", "02"),
    ("13", "小兒科", "04"),
    ("14", "耳鼻喉科", "09"),
    ("15", "皮膚科", "11"),
    ("16", "骨科", "06"),
    ("17", "眼科", "10"),
    ("18", "婦產科", "05"),
]

# DRID, DRNM, DPCD, 現在的主院區, 到職日, 狀態
DOCTORS = [
    ("DR0101", "陳柏宇", "11", "01", "1030801", "A"),
    ("DR0102", "林怡君", "11", "01", "1050201", "A"),
    ("DR0103", "黃建豪", "12", "01", "0990901", "A"),
    ("DR0104", "張雅婷", "12", "01", "1080301", "A"),
    ("DR0105", "李承翰", "13", "01", "1010601", "A"),
    ("DR0106", "王思穎", "14", "01", "1040101", "A"),
    ("DR0107", "吳家瑋", "15", "01", "1060801", "A"),
    ("DR0108", "劉冠廷", "16", "01", "1000501", "A"),
    ("DR0109", "蔡佩珊", "17", "01", "1070701", "A"),
    ("DR0110", "楊淑芬", "18", "01", "0981001", "A"),
    ("DR0211", "許志明", "11", "02", "1030701", "A"),
    ("DR0212", "鄭美玲", "12", "02", "1040901", "A"),
    ("DR0213", "謝宗翰", "13", "02", "1060301", "A"),
    ("DR0214", "洪詩涵", "13", "02", "1120801", "A"),
    ("DR0215", "郭俊傑", "14", "02", "1050601", "A"),
    ("DR0216", "曾郁婷", "15", "02", "1090201", "A"),
    ("DR0217", "邱明哲", "16", "02", "1080901", "A"),
    ("DR0318", "廖文彬", "11", "03", "1100104", "A"),
    ("DR0319", "賴雅雯", "11", "03", "1110301", "A"),
    ("DR0320", "周子軒", "13", "03", "1100104", "A"),
    ("DR0321", "徐嘉慧", "14", "03", "1100601", "A"),
    ("DR0322", "蘇冠宇", "17", "03", "1110901", "A"),
    ("DR0323", "江婉婷", "18", "03", "1100104", "A"),
    # 9/1 起從信義院調到竹北院（主檔只記現在的院區）
    ("DR0124", "何宗霖", "12", "03", "1060101", "A"),
    # 9/30 離職
    ("DR0125", "葉欣怡", "15", "01", "1070401", "Q"),
]

TRANSFER_DR = "DR0124"
TRANSFER_DAY = dt.date(2026, 9, 1)
LEFT_DR = "DR0125"
LEFT_DAY = dt.date(2026, 9, 30)
# 支援：(醫師, 支援院區, 星期幾 0=一)
SUPPORT = [("DR0107", "03", 2), ("DR0108", "02", 5), ("DR0213", "03", 1)]

ICD = {
    "J00": "急性鼻咽炎", "J06.9": "急性上呼吸道感染", "I10": "本態性高血壓",
    "E11.9": "第二型糖尿病", "E78.5": "高血脂症", "K21.9": "胃食道逆流",
    "R51": "頭痛", "M54.5": "下背痛", "K29.70": "胃炎", "N18.3": "慢性腎臟病第三期",
    "E03.9": "甲狀腺功能低下", "K76.0": "脂肪肝", "J02.9": "急性咽炎",
    "A09": "感染性腸胃炎", "J45.909": "氣喘", "H66.90": "中耳炎",
    "L20.9": "異位性皮膚炎", "Z23": "預防接種", "J30.9": "過敏性鼻炎",
    "J32.9": "慢性鼻竇炎", "H61.20": "耳垢栓塞", "R42": "眩暈", "L70.0": "尋常性痤瘡",
    "B35.3": "足癬", "L30.9": "皮膚炎", "L50.9": "蕁麻疹", "L81.4": "色素沉著",
    "M17.9": "膝骨關節炎", "M75.100": "旋轉肌袖症候群", "M79.1": "肌痛",
    "S93.401A": "踝扭傷", "M81.0": "骨質疏鬆症", "H10.9": "結膜炎", "H52.1": "近視",
    "H40.9": "青光眼", "H25.9": "老年性白內障", "H04.123": "乾眼症",
    "N76.0": "急性陰道炎", "N94.6": "經痛", "Z34.90": "正常妊娠檢查",
    "N95.1": "更年期症候群", "N39.0": "泌尿道感染",
}
DEPT_ICD = {
    "11": [("J06.9", 5), ("J00", 4), ("I10", 3), ("E11.9", 2), ("E78.5", 2), ("K21.9", 2), ("R51", 1), ("M54.5", 1)],
    "12": [("I10", 5), ("E11.9", 4), ("E78.5", 3), ("K29.70", 2), ("N18.3", 1), ("E03.9", 1), ("K76.0", 2)],
    "13": [("J06.9", 6), ("J02.9", 3), ("A09", 3), ("J45.909", 1), ("H66.90", 2), ("L20.9", 1), ("Z23", 2)],
    "14": [("J30.9", 5), ("J32.9", 3), ("J02.9", 3), ("H66.90", 1), ("H61.20", 1), ("R42", 1)],
    "15": [("L20.9", 3), ("L70.0", 4), ("B35.3", 2), ("L30.9", 3), ("L50.9", 2), ("L81.4", 1)],
    "16": [("M54.5", 4), ("M17.9", 4), ("M75.100", 2), ("M79.1", 3), ("S93.401A", 1), ("M81.0", 1)],
    "17": [("H10.9", 4), ("H52.1", 3), ("H40.9", 2), ("H25.9", 2), ("H04.123", 3)],
    "18": [("N76.0", 4), ("N94.6", 2), ("Z34.90", 2), ("N95.1", 2), ("N39.0", 2)],
}
CHRONIC_ICD = {"I10", "E11.9", "E78.5", "N18.3", "E03.9", "H40.9", "M81.0", "J45.909"}

# DGCD, DGNM, 健保單價點數, 自費單價, 每日量, 科別
DRUGS = [
    ("AC10001", "Acetaminophen 500mg", 2.0, 3, 3, "11 13 14 16"),
    ("AC10002", "Cetirizine 10mg", 1.6, 3, 1, "11 13 14 15"),
    ("AC10003", "Dextromethorphan 15mg", 1.5, 2, 3, "11 13 14"),
    ("AC10004", "Amoxicillin 500mg", 3.2, 6, 3, "11 13 14 18"),
    ("AC10005", "Ambroxol 30mg", 1.5, 2, 3, "11 13 14"),
    ("AC10006", "Famotidine 20mg", 1.8, 3, 2, "11 12"),
    ("AC10007", "Mosapride 5mg", 3.0, 5, 3, "11 12"),
    ("AC20001", "Amlodipine 5mg", 3.9, 6, 1, "11 12 C"),
    ("AC20002", "Losartan 50mg", 6.8, 10, 1, "11 12 C"),
    ("AC20003", "Metformin 500mg", 1.9, 3, 2, "11 12 C"),
    ("AC20004", "Atorvastatin 20mg", 8.6, 14, 1, "11 12 C"),
    ("AC20005", "Linagliptin 5mg", 26.5, 40, 1, "12 C"),
    ("AC20006", "Levothyroxine 50mcg", 2.1, 4, 1, "12 C"),
    ("AC30001", "Salbutamol 吸入劑", 120.0, 180, 0, "13 C"),
    ("AC30002", "Montelukast 4mg", 12.4, 18, 1, "13 14"),
    ("AC30003", "口服電解質液", 25.0, 40, 0, "13"),
    ("AC40001", "Fluticasone 鼻噴劑", 180.0, 260, 0, "14"),
    ("AC40002", "Fexofenadine 60mg", 5.5, 9, 2, "14 15"),
    ("AC50001", "Hydrocortisone 乳膏", 18.0, 30, 0, "15"),
    ("AC50002", "Adapalene 凝膠", 95.0, 150, 0, "15"),
    ("AC50003", "Terbinafine 乳膏", 42.0, 70, 0, "15"),
    ("AC60001", "Celecoxib 200mg", 7.8, 12, 1, "16"),
    ("AC60002", "Eperisone 50mg", 2.0, 3, 3, "16"),
    ("AC60003", "Alendronate 70mg", 45.0, 70, 0, "16 C"),
    ("AC70001", "Latanoprost 眼藥水", 230.0, 350, 0, "17 C"),
    ("AC70002", "Levofloxacin 眼藥水", 98.0, 150, 0, "17"),
    ("AC70003", "人工淚液", 60.0, 90, 0, "17"),
    ("AC80001", "Metronidazole 陰道錠", 6.5, 10, 1, "18"),
    ("AC80002", "Mefenamic acid 250mg", 1.8, 3, 3, "18"),
    # 純自費品項（健保不給付，點數 0）
    ("SP90001", "淡斑精華乳", 0.0, 1200, 0, "15 S"),
    ("SP90002", "高濃度玻尿酸人工淚液", 0.0, 480, 0, "17 S"),
    ("SP90003", "兒童益生菌", 0.0, 650, 0, "13 S"),
]
# 自費處置（不進處方，只進收費）
SELF_SERVICES = {
    "13": [(900, 1), (1500, 1)],         # 自費疫苗
    "15": [(1800, 2), (3500, 1), (600, 2)],  # 雷射、換膚、粉刺
    "17": [(800, 1)],                    # 隱形眼鏡驗配
    "18": [(1600, 1), (2200, 1)],        # 子宮頸抹片以外的自費檢查
    "16": [(1200, 1)],                   # 增生療法
    "11": [(500, 1)],                    # 自費健檢
    "12": [(500, 1)],
    "14": [(700, 1)],
}

SURNAMES = list("陳林黃張李王吳劉蔡楊許鄭謝洪郭邱曾廖賴徐周葉蘇莊呂江何蕭羅高潘簡朱鍾彭游詹胡施沈余盧梁趙顏柯翁魏孫戴")
GIVEN = list("家怡雅婷志明俊傑宗翰承恩冠宇子軒佳穎淑芬美玲建宏文彬信宏欣妤柏睿思妤品妍宥廷詠晴若涵采潔庭瑋")

PV = {  # 健保每月浮動點值（依費用年月）
    "2026-01": 0.9524, "2026-02": 0.9461, "2026-03": 0.9338, "2026-04": 0.9415,
    "2026-05": 0.9502, "2026-06": 0.9387, "2026-07": 0.9263, "2026-08": 0.9431,
    "2026-09": 0.9550, "2026-10": 0.9312,
}


def wpick(rng, pairs):
    total = sum(w for _, w in pairs)
    x = rng.random() * total
    for v, w in pairs:
        x -= w
        if x <= 0:
            return v
    return pairs[-1][0]


def doctors_at(branch: str, dept: str, day: dt.date) -> list[str]:
    out = []
    for drid, _n, dp, home, _s, _st in DOCTORS:
        if dp != dept:
            continue
        if drid == LEFT_DR and day > LEFT_DAY:
            continue
        b = home
        if drid == TRANSFER_DR and day < TRANSFER_DAY:
            b = "01"
        if b == branch:
            out.append(drid)
    for drid, sb, wd in SUPPORT:
        if sb == branch and day.weekday() == wd:
            dp = next(d[2] for d in DOCTORS if d[0] == drid)
            if dp == dept:
                out.append(drid)
    return out


def build(out_dir: Path) -> None:
    rng = random.Random(SEED)
    out_dir.mkdir(parents=True, exist_ok=True)
    days = []
    d = START
    while d <= END:
        if d.weekday() != 6:  # 週日休診
            days.append(d)
        d += dt.timedelta(days=1)

    # ------------------------------------------------ 病患
    patients = []  # dict
    n_real, n_test = 2000, 18
    test_slots = set(rng.sample(range(n_real + n_test), n_test))
    for i in range(n_real + n_test):
        is_test = i in test_slots
        ptno = f"PT{i + 1:06d}"
        sex = rng.choice(["1", "2"])
        if is_test:
            name = f"測試{'甲乙丙丁戊己庚辛壬癸'[i % 10]}{i % 7}"
            age = rng.randint(25, 60)
            kind = "1"
            home = rng.choice(["01", "02", "03"])
            reg_before = True
        else:
            name = rng.choice(SURNAMES) + rng.choice(GIVEN) + rng.choice(GIVEN)
            age = wpick(rng, [(rng.randint(0, 6), 12), (rng.randint(7, 17), 10), (rng.randint(18, 39), 22),
                              (rng.randint(40, 64), 30), (rng.randint(65, 92), 26)])
            kind = wpick(rng, [("1", 90), ("2", 6), ("3", 4)])
            home = wpick(rng, [("01", 45), ("02", 33), ("03", 22)])
            reg_before = rng.random() < 0.72
        bday = dt.date(2026, 6, 15) - dt.timedelta(days=int(age * 365.25) + rng.randint(0, 364))
        patients.append(dict(ptno=ptno, name=name, sex=sex, bday=bday, kind=kind, test=is_test,
                             home=home, reg_before=reg_before, age=age))

    def dept_prefs(p):
        a = p["age"]
        if a < 7:
            prefs = [("13", 10), ("14", 2), ("15", 1), ("17", 1)]
        elif a < 18:
            prefs = [("13", 5), ("14", 3), ("15", 3), ("17", 3), ("11", 2)]
        elif a < 65:
            prefs = [("11", 5), ("12", 3), ("14", 3), ("15", 3), ("16", 3), ("17", 2)]
            if p["sex"] == "2":
                prefs.append(("18", 4))
        else:
            prefs = [("12", 6), ("11", 4), ("16", 4), ("17", 4), ("14", 1)]
        return prefs

    # ------------------------------------------------ 掛號
    visits = []
    for p in patients:
        if p["test"]:
            nv = rng.randint(25, 45)
            chronic = False
        else:
            chronic = p["age"] >= 40 and rng.random() < 0.42
            nv = max(1, int(rng.gauss(32, 6))) if chronic else max(1, int(rng.expovariate(1 / 8.0)) + 1)
            nv = min(nv, 45)
        prefs = dept_prefs(p)
        main_depts = []
        for _ in range(rng.randint(1, 3)):
            dp = wpick(rng, prefs)
            if dp not in main_depts:
                main_depts.append(dp)
        p["chronic"] = chronic
        p["depts"] = main_depts
        # 新病人第一次來的日子
        first_day = days[0] if p["reg_before"] else rng.choice(days[: len(days) - 5])
        p["first_day"] = first_day
        pool = [x for x in days if x >= first_day]
        if not p["test"]:
            nv = max(1, round(nv * (0.35 + 0.65 * len(pool) / len(days))))
        for k in range(nv):
            dp = main_depts[0] if (chronic and rng.random() < 0.7) else rng.choice(main_depts)
            br = p["home"] if rng.random() < 0.9 else rng.choice(["01", "02", "03"])
            for _try in range(40):
                day = first_day if (k == 0 and not p["reg_before"]) else rng.choice(pool)
                docs = doctors_at(br, dp, day)
                if docs:
                    break
                if _try > 20:
                    br = rng.choice(["01", "02", "03"])
            else:
                continue
            visits.append(dict(pt=p, dept=dp, br=br, day=day, dr=rng.choice(docs)))

    visits.sort(key=lambda v: (v["day"], v["br"], v["dept"], v["dr"], v["pt"]["ptno"]))
    seq_per_day = {}
    hist = {}
    for v in visits:
        p = v["pt"]
        key = (v["day"], v["br"])
        seq_per_day[key] = seq_per_day.get(key, 0) + 1
        v["rgno"] = f"{roc(v['day'])}{v['br']}{seq_per_day[key]:04d}"
        v["sess"] = rng.choice(["1", "2"]) if v["day"].weekday() == 5 else wpick(rng, [("1", 45), ("2", 30), ("3", 25)])
        way = wpick(rng, [("1", 45), ("2", 40), ("3", 15)])
        v["way"] = way
        r = rng.random()
        if p["test"]:
            st = "2" if r < 0.80 else ("C" if r < 0.88 else ("R" if r < 0.94 else "0"))
        elif way == "1":  # 現場掛號不會爽約
            st = "2" if r < 0.93 else ("R" if r < 0.965 else ("1" if r < 0.985 else "C"))
        else:
            st = "2" if r < 0.79 else ("C" if r < 0.89 else ("0" if r < 0.965 else ("R" if r < 0.985 else "1")))
        v["st"] = st
        hk = (p["ptno"], v["dept"])
        if hk not in hist:
            hist[hk] = p["reg_before"] and rng.random() < 0.7
        v["fv"] = "0" if hist[hk] else "1"
        if st == "2":
            hist[hk] = True
        v["num"] = seq_per_day[key]

    # ------------------------------------------------ 診斷、處方、收費
    dx_rows, rx_rows, fe_rows = [], [], []
    fe_seq = 0

    def add_fee(rgno, tp, amt, day):
        nonlocal fe_seq
        fe_seq += 1
        fe_rows.append((f"{fe_seq:08d}", rgno, tp, int(amt), roc(day)))

    drug_by_dept = {}
    for dg in DRUGS:
        for tag in dg[5].split():
            if tag.isdigit():
                drug_by_dept.setdefault(tag, []).append(dg)

    for v in visits:
        p = v["pt"]
        rg = v["rgno"]
        regfee = {"01": 150, "02": 150, "03": 120}[v["br"]]
        if p["kind"] == "2":
            regfee = 50
        elif p["kind"] == "3":
            regfee = 200
        st = v["st"]
        v["nhi"] = None
        if st == "0":
            continue
        if st == "C":
            if rng.random() < 0.5:
                add_fee(rg, "1", 0, v["day"])
            continue
        if st in ("R", "1"):
            add_fee(rg, "1", regfee, v["day"])
            if st == "R":
                rday = v["day"] + dt.timedelta(days=1 if rng.random() < 0.15 else 0)
                add_fee(rg, "1", -regfee, rday)
            continue
        # 看診完成
        icds = DEPT_ICD[v["dept"]]
        chronic_pref = [x for x in icds if x[0] in CHRONIC_ICD]
        ndx = wpick(rng, [(1, 50), (2, 35), (3, 15)])
        chosen = []
        if p["chronic"] and chronic_pref and rng.random() < 0.75:
            chosen.append(wpick(rng, chronic_pref))
        while len(chosen) < ndx:
            c = wpick(rng, icds)
            if c not in chosen:
                chosen.append(c)
            elif len(chosen) >= len(icds):
                break
        primary_pos = 0
        if len(chosen) > 1 and rng.random() < 0.18:
            primary_pos = 1
        for i, c in enumerate(chosen):
            dx_rows.append((rg, i + 1, c, "1" if i == primary_pos else "0"))
        is_chronic_visit = chosen[primary_pos] in CHRONIC_ICD and p["chronic"]
        # 處方
        cands = list(drug_by_dept.get(v["dept"], []))
        nrx = wpick(rng, [(0, 10), (1, 25), (2, 35), (3, 22), (4, 8)])
        drug_pts = 0.0
        self_amt = 0
        rx_seq = 0
        if is_chronic_visit and rng.random() < 0.55:
            days_ = 28
            cands_c = [x for x in cands if "C" in x[5].split()] or cands
            picks = rng.sample(cands_c, min(len(cands_c), max(1, nrx)))
        else:
            days_ = rng.choice([3, 3, 5, 7, 7, 14]) if not is_chronic_visit else rng.choice([7, 14])
            normal = [x for x in cands if "S" not in x[5].split()]
            picks = rng.sample(normal, min(len(normal), nrx))
            if rng.random() < 0.06:
                sp = [x for x in cands if "S" in x[5].split()]
                if sp:
                    picks.append(sp[0])
        for dg in picks:
            rx_seq += 1
            selfpay = dg[2] == 0 or p["kind"] == "3"
            qty = dg[4] * days_ if dg[4] > 0 else 1
            rx_rows.append((rg, rx_seq, dg[0], qty, days_ if dg[4] > 0 else 0, "2" if selfpay else "1"))
            if selfpay:
                self_amt += dg[3] * qty
            else:
                drug_pts += dg[2] * qty
        v["chronic_rx"] = days_ >= 28 and drug_pts > 0
        # 收費
        add_fee(rg, "1", regfee, v["day"])
        copay = 0
        if p["kind"] == "1":
            copay = 50
            if drug_pts > 100 and not v["chronic_rx"]:
                copay += min(200, int(drug_pts * 0.2) // 10 * 10)
            add_fee(rg, "2", copay, v["day"])
        if p["kind"] == "3":
            self_amt += 400
        svc = SELF_SERVICES.get(v["dept"], [])
        prob = {"15": 0.22, "13": 0.08, "18": 0.10, "17": 0.08}.get(v["dept"], 0.04)
        if p["test"]:
            prob = 0.5
        if svc and rng.random() < prob:
            self_amt += wpick(rng, svc)
        if self_amt > 0:
            add_fee(rg, "3", self_amt, v["day"])
        if p["kind"] in ("1", "2") and not p["test"]:
            age_at = (v["day"] - p["bday"]).days // 365
            df = 420 if age_at < 6 else 352
            ph = 0 if drug_pts == 0 else (63 if v["chronic_rx"] else 37)
            tx = 0
            if v["dept"] == "14":
                tx = 50
            elif v["dept"] == "16" and rng.random() < 0.5:
                tx = rng.choice([120, 180, 250])
            elif v["dept"] == "15" and rng.random() < 0.15:
                tx = 150
            elif v["dept"] == "17":
                tx = 60
            dg = int(round(drug_pts))
            tot = df + dg + ph + tx
            v["nhi"] = dict(df=df, dg=dg, ph=ph, tx=tx, tot=tot, cp=copay, ap=tot - copay,
                            ct="04" if v["chronic_rx"] else "01")

    # ------------------------------------------------ 寫 HIS
    his = out_dir / "his.db"
    nhi = out_dir / "nhi.db"
    for f in (his, nhi):
        if f.exists():
            f.unlink()
    con = sqlite3.connect(his)
    c = con.cursor()
    c.executescript("""
    CREATE TABLE BRMA (BRCD TEXT PRIMARY KEY, BRNM TEXT, BRNH TEXT, BRAD TEXT, BROP TEXT);
    CREATE TABLE DPMA (DPCD TEXT PRIMARY KEY, DPNM TEXT, DPNH TEXT);
    CREATE TABLE DRMA (DRID TEXT PRIMARY KEY, DRNM TEXT, DPCD TEXT, BRCD TEXT, DRON TEXT, DRST TEXT);
    CREATE TABLE PTMA (PTNO TEXT PRIMARY KEY, PTNM TEXT, PTSX TEXT, PTBD TEXT, PTKD TEXT, PTFG TEXT, PTRD TEXT, PTBR TEXT);
    CREATE TABLE ICMA (ICCD TEXT PRIMARY KEY, ICNM TEXT);
    CREATE TABLE DGMA (DGCD TEXT PRIMARY KEY, DGNM TEXT, DGNP REAL, DGSP INTEGER);
    CREATE TABLE OPRG (RGNO TEXT PRIMARY KEY, PTNO TEXT, BRCD TEXT, DPCD TEXT, DRID TEXT, RGDT TEXT,
                       RGSN TEXT, RGNM INTEGER, RGWY TEXT, RGST TEXT, RGFV TEXT);
    CREATE TABLE OPDX (RGNO TEXT, DXSQ INTEGER, ICCD TEXT, DXPM TEXT, PRIMARY KEY (RGNO, DXSQ));
    CREATE TABLE OPRX (RGNO TEXT, RXSQ INTEGER, DGCD TEXT, RXQT REAL, RXDY INTEGER, RXTP TEXT, PRIMARY KEY (RGNO, RXSQ));
    CREATE TABLE OPFE (FENO TEXT PRIMARY KEY, RGNO TEXT, FETP TEXT, FEAM INTEGER, FEDT TEXT);
    """)
    c.executemany("INSERT INTO BRMA VALUES (?,?,?,?,?)", BRANCHES)
    c.executemany("INSERT INTO DPMA VALUES (?,?,?)", DEPTS)
    c.executemany("INSERT INTO DRMA VALUES (?,?,?,?,?,?)", DOCTORS)
    pt_rows = []
    for p in patients:
        if p["reg_before"]:
            rd = dt.date(2026, 5, 31) - dt.timedelta(days=rng.randint(0, 365 * 12))
            if p["test"]:
                rd = dt.date(2025, rng.randint(1, 12), rng.randint(1, 28))
        else:
            rd = p["first_day"]
        pt_rows.append((p["ptno"], p["name"], p["sex"], roc(p["bday"]), p["kind"],
                        "T" if p["test"] else "", roc(rd), p["home"]))
    c.executemany("INSERT INTO PTMA VALUES (?,?,?,?,?,?,?,?)", pt_rows)
    c.executemany("INSERT INTO ICMA VALUES (?,?)", sorted(ICD.items()))
    c.executemany("INSERT INTO DGMA VALUES (?,?,?,?)", [(d[0], d[1], d[2], d[3]) for d in DRUGS])
    c.executemany("INSERT INTO OPRG VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  [(v["rgno"], v["pt"]["ptno"], v["br"], v["dept"], v["dr"], roc(v["day"]), v["sess"],
                    v["num"], v["way"], v["st"], v["fv"]) for v in visits])
    c.executemany("INSERT INTO OPDX VALUES (?,?,?,?)", dx_rows)
    c.executemany("INSERT INTO OPRX VALUES (?,?,?,?,?,?)", rx_rows)
    c.executemany("INSERT INTO OPFE VALUES (?,?,?,?,?)", fe_rows)
    con.commit()
    con.close()

    # ------------------------------------------------ 健保申報
    con = sqlite3.connect(nhi)
    c = con.cursor()
    c.executescript("""
    CREATE TABLE CLHD (CLID TEXT PRIMARY KEY, CLBR TEXT, CLFM TEXT, CLTP TEXT, CLSD TEXT, CLST TEXT);
    CREATE TABLE CLDT (CLID TEXT, CDSQ INTEGER, CDPT TEXT, CDSN TEXT, CDDT TEXT, CDDP TEXT, CDDR TEXT, CDCT TEXT,
                       CDDF INTEGER, CDDG INTEGER, CDPH INTEGER, CDTX INTEGER, CDTO INTEGER, CDCP INTEGER, CDAP INTEGER,
                       PRIMARY KEY (CLID, CDSQ));
    CREATE TABLE CLRV (CLID TEXT, CDSQ INTEGER, RVSQ INTEGER, RVTP TEXT, RVPT INTEGER, RVDT TEXT, RVRS TEXT);
    CREATE TABLE PVMA (PVYM TEXT PRIMARY KEY, PVVL REAL);
    """)
    c.executemany("INSERT INTO PVMA VALUES (?,?)", sorted(PV.items()))
    brnh = {b[0]: b[2] for b in BRANCHES}
    dpnh = {d[0]: d[2] for d in DEPTS}
    months = ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10"]
    reviewed = {"2026-06", "2026-07", "2026-08", "2026-09"}
    batch_seq = 0
    hd_rows, dt_rows, rv_rows = [], [], []

    def new_batch(br, fm, tp, sd, stt):
        nonlocal batch_seq
        batch_seq += 1
        cid = f"Q{batch_seq:05d}"
        hd_rows.append((cid, brnh[br], fm, tp, sd.isoformat(), stt))
        return cid

    def put_lines(cid, vs, review):
        for i, v in enumerate(vs, start=1):
            n = v["nhi"]
            dt_rows.append((cid, i, v["pt"]["ptno"], v["rgno"], v["day"].isoformat(), dpnh[v["dept"]], v["dr"],
                            n["ct"], n["df"], n["dg"], n["ph"], n["tx"], n["tot"], n["cp"], n["ap"]))
            if not review:
                continue
            r = rng.random()
            cut = 0
            rvsq = 0
            rvday = dt.date.fromisoformat(fm + "-01") + dt.timedelta(days=rng.randint(70, 95))
            if r < 0.006:
                cut = n["ap"]
                rvsq += 1
                rv_rows.append((cid, i, rvsq, "2", cut, rvday.isoformat(), rng.choice(["0101", "0115", "0302"])))
            elif r < 0.045 and (n["dg"] > 0 or n["tx"] > 0):
                base = n["dg"] if n["dg"] > 0 else n["tx"]
                cut = max(1, int(base * rng.uniform(0.2, 1.0)))
                rvsq += 1
                rv_rows.append((cid, i, rvsq, "1", cut, rvday.isoformat(), rng.choice(["0201", "0203", "0310", "0412"])))
            if cut and rng.random() < 0.28:
                back = max(1, int(cut * rng.uniform(0.3, 1.0)))
                rvsq += 1
                rv_rows.append((cid, i, rvsq, "3", back, (rvday + dt.timedelta(days=rng.randint(40, 60))).isoformat(), "9001"))

    for fm in months:
        y, m = map(int, fm.split("-"))
        nm = dt.date(y + (m == 12), m % 12 + 1, 1)
        for br in ["01", "02", "03"]:
            vs = [v for v in visits if v["nhi"] and v["br"] == br and v["day"].strftime("%Y-%m") == fm]
            # 約 1% 漏報
            vs_claim = [v for v in vs if rng.random() >= 0.01]
            late = []
            if br == "01" and fm == "2026-07":
                late = [v for v in vs_claim if rng.random() < 0.03]
                late_ids = {v["rgno"] for v in late}
                vs_claim = [v for v in vs_claim if v["rgno"] not in late_ids]
            sd = nm + dt.timedelta(days=rng.randint(9, 17))
            stt = "2" if fm in reviewed else "1"
            if br == "02" and fm == "2026-08":
                cid = new_batch(br, fm, "1", sd, "X")
                put_lines(cid, vs_claim, False)
                cid = new_batch(br, fm, "1", sd + dt.timedelta(days=6), stt)
                put_lines(cid, vs_claim, fm in reviewed)
            else:
                cid = new_batch(br, fm, "1", sd, stt)
                put_lines(cid, vs_claim, fm in reviewed)
            if late:
                cid = new_batch(br, fm, "2", dt.date(2026, 9, 22), stt)
                put_lines(cid, late, fm in reviewed)

    c.executemany("INSERT INTO CLHD VALUES (?,?,?,?,?,?)", hd_rows)
    c.executemany("INSERT INTO CLDT VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", dt_rows)
    c.executemany("INSERT INTO CLRV VALUES (?,?,?,?,?,?,?)", rv_rows)
    con.commit()
    con.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    build(Path(sys.argv[1]))
    for db in ("his.db", "nhi.db"):
        con = sqlite3.connect(Path(sys.argv[1]) / db)
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            print(f"{db}\t{t}\t{con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]}")
        con.close()

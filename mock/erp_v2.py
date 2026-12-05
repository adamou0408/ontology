"""mock v2：仿鼎新 ERP 代號命名的業務主軸資料（虛構）。

表代號與欄位代號只模仿鼎新「代號式命名」的風格；每個欄位代表什麼是本專案虛構的，
不等於任何鼎新產品的真實定義。資料由固定亂數種子產生，每次完全相同。

業務主軸：客戶 COPMA → 訂單 COPTC/COPTD → 銷貨 COPTG/COPTH（銷退 COPTI）
          → 應收結帳 ACRTA/ACRTB → 收款 ACRTK/ACRTL
「今天」約定為 2026-12-01；資料期間 2026-06-01 到 2026-11-30。日期欄位是 'YYYYMMDD' 字串。

實體表名與欄位名建立成小寫（例如 coptc.tc003）。

用法：
  python mock/erp_v2.py postgresql <連線字串>  # 例：postgresql+psycopg://dev:dev@localhost/erp_mock
  python mock/erp_v2.py sqlite [路徑]          # 預設 mock/erp_v2.db（只用來測試儲存機制）
"""
from __future__ import annotations

import random
import sys
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import (CHAR, Column, MetaData, Numeric, String, Table, create_engine, insert)

SEED = 20261201
START = date(2026, 6, 1)
TODAY = date(2026, 12, 1)
TAX = 0.05

md = MetaData()
CMSRG = Table("CMSRG", md, Column("RG001", String(4), primary_key=True), Column("RG002", String(20)))
CMSMV = Table("CMSMV", md, Column("MV001", String(10), primary_key=True), Column("MV002", String(20)),
              Column("MV004", String(10)))
COPMA = Table("COPMA", md,
              Column("MA001", String(10), primary_key=True),   # 客戶代號
              Column("MA002", String(40)),                     # 客戶簡稱
              Column("MA005", String(10)),                     # 負責業務員 → CMSMV.MV001
              Column("MA017", CHAR(1)),                        # 客戶類型 1 一般 2 經銷 3 關係企業
              Column("MA018", String(4)),                      # 地區 → CMSRG.RG001
              Column("MA019", CHAR(1)),                        # 有效碼 Y 有效 N 停止往來
              Column("MA031", Numeric(4, 0)),                  # 收款天數
              Column("CREATE_DATE", CHAR(8)))
INVMB = Table("INVMB", md, Column("MB001", String(20), primary_key=True), Column("MB002", String(40)),
              Column("MB005", String(6)), Column("MB047", Numeric(12, 2)))
COPTC = Table("COPTC", md,
              Column("TC001", String(4), primary_key=True),    # 單別 220 一般訂單 221 樣品訂單
              Column("TC002", String(11), primary_key=True),   # 單號
              Column("TC003", CHAR(8)),                        # 訂單日期
              Column("TC004", String(10)),                     # 客戶代號
              Column("TC006", String(10)),                     # 業務員
              Column("TC027", CHAR(1)),                        # 確認碼 Y 已確認 N 未確認 V 作廢
              Column("TC029", Numeric(14, 2)),                 # 訂單金額（未稅）
              Column("TC030", Numeric(14, 2)))                 # 訂單稅額
COPTD = Table("COPTD", md,
              Column("TD001", String(4), primary_key=True), Column("TD002", String(11), primary_key=True),
              Column("TD003", String(4), primary_key=True),    # 序號
              Column("TD004", String(20)),                     # 品號
              Column("TD008", Numeric(12, 0)),                 # 訂單數量
              Column("TD009", Numeric(12, 0)),                 # 已交數量
              Column("TD011", Numeric(12, 2)),                 # 單價
              Column("TD012", Numeric(14, 2)),                 # 金額（未稅）
              Column("TD016", CHAR(1)))                        # 結案碼 N 未結 Y 自動結案 y 指定結案
COPTG = Table("COPTG", md,
              Column("TG001", String(4), primary_key=True),    # 單別 230 一般銷貨 231 樣品出貨
              Column("TG002", String(11), primary_key=True),
              Column("TG003", CHAR(8)),                        # 銷貨日期
              Column("TG004", String(10)),                     # 客戶代號
              Column("TG023", CHAR(1)),                        # 確認碼
              Column("TG045", Numeric(14, 2)),                 # 本幣銷貨金額（未稅）
              Column("TG046", Numeric(14, 2)))                 # 本幣稅額
COPTH = Table("COPTH", md,
              Column("TH001", String(4), primary_key=True), Column("TH002", String(11), primary_key=True),
              Column("TH003", String(4), primary_key=True),
              Column("TH004", String(20)), Column("TH008", Numeric(12, 0)), Column("TH012", Numeric(14, 2)),
              Column("TH014", String(4)), Column("TH015", String(11)), Column("TH016", String(4)))  # 來源訂單
COPTI = Table("COPTI", md,
              Column("TI001", String(4), primary_key=True),    # 單別 240 銷退
              Column("TI002", String(11), primary_key=True),
              Column("TI003", CHAR(8)),                        # 銷退日期
              Column("TI004", String(10)),                     # 客戶代號
              Column("TI005", String(4)), Column("TI006", String(11)),  # 原銷貨單
              Column("TI019", CHAR(1)),                        # 確認碼
              Column("TI010", Numeric(14, 2)))                 # 銷退金額（未稅）
ACRTA = Table("ACRTA", md,
              Column("TA001", String(4), primary_key=True),    # 單別 610 結帳單
              Column("TA002", String(11), primary_key=True),
              Column("TA003", CHAR(8)),                        # 結帳日期
              Column("TA004", String(10)),                     # 客戶代號
              Column("TA020", CHAR(1)),                        # 確認碼
              Column("TA029", Numeric(14, 2)),                 # 應收金額（含稅）
              Column("TA031", Numeric(14, 2)))                 # 已沖金額
ACRTB = Table("ACRTB", md,
              Column("TB001", String(4), primary_key=True), Column("TB002", String(11), primary_key=True),
              Column("TB003", String(4), primary_key=True),
              Column("TB005", String(4)), Column("TB006", String(11)),   # 來源銷貨單
              Column("TB009", Numeric(14, 2)))                           # 金額（含稅）
ACRTK = Table("ACRTK", md,
              Column("TK001", String(4), primary_key=True),    # 單別 620 收款單
              Column("TK002", String(11), primary_key=True),
              Column("TK003", CHAR(8)),                        # 收款日期
              Column("TK004", String(10)),                     # 客戶代號
              Column("TK020", CHAR(1)),                        # 確認碼
              Column("TK019", Numeric(14, 2)))                 # 收款金額
ACRTL = Table("ACRTL", md,
              Column("TL001", String(4), primary_key=True), Column("TL002", String(11), primary_key=True),
              Column("TL003", String(4), primary_key=True),
              Column("TL005", String(4)), Column("TL006", String(11)),   # 沖銷的結帳單
              Column("TL007", Numeric(14, 2)))                           # 沖銷金額


def d8(d: date) -> str:
    return d.strftime("%Y%m%d")


def generate():
    rnd = random.Random(SEED)
    rows = {t: [] for t in md.tables}
    regions = [("N", "北區"), ("C", "中區"), ("S", "南區"), ("E", "東區")]
    rows["CMSRG"] = [dict(RG001=a, RG002=b) for a, b in regions]
    staff = []
    for i in range(1, 13):
        staff.append(dict(MV001=f"E{i:04d}", MV002=f"業務{i:02d}", MV004=f"S{(i - 1) % 4 + 1}"))
    rows["CMSMV"] = staff
    cats = ["A01", "A02", "B01", "B02", "C01"]
    items = []
    for i in range(1, 61):
        items.append(dict(MB001=f"P{i:05d}", MB002=f"品名{i:03d}", MB005=cats[i % 5],
                          MB047=float(rnd.randrange(100, 20000, 10))))
    rows["INVMB"] = items

    custs = []
    for i in range(1, 401):
        r = rnd.random()
        typ = "1" if r < 0.7 else ("2" if r < 0.93 else "3")
        custs.append(dict(MA001=f"C{i:05d}", MA002=f"客戶{i:03d}", MA005=rnd.choice(staff)["MV001"],
                          MA017=typ, MA018=rnd.choices([x for x, _ in regions], [4, 3, 3, 1])[0],
                          MA019="N" if rnd.random() < 0.08 else "Y",
                          MA031=rnd.choice([30, 30, 60, 60, 90]),
                          CREATE_DATE=d8(date(2024, 1, 1) + timedelta(days=rnd.randrange(0, 1000)))))
    rows["COPMA"] = custs

    seq = {k: 0 for k in ["220", "221", "230", "231", "240", "610", "620"]}

    def no(kind, d):
        seq[kind] += 1
        return f"{d.strftime('%Y%m')}{seq[kind]:05d}"  # 年月＋流水號，11 碼

    days = (TODAY - START).days
    for c in custs:
        n = {"1": rnd.randrange(0, 8), "2": rnd.randrange(3, 16), "3": rnd.randrange(2, 8)}[c["MA017"]]
        if c["MA019"] == "N":
            n = rnd.randrange(0, 3)
        for _ in range(n):
            od = START + timedelta(days=rnd.randrange(days))
            if c["MA019"] == "N" and od > date(2026, 8, 1):
                continue
            sample = rnd.random() < 0.06
            tc001 = "221" if sample else "220"
            tc002 = no(tc001, od)
            conf = rnd.choices(["Y", "N", "V"], [90, 5, 5])[0]
            lines, total = [], 0.0
            for ln in range(1, rnd.randrange(2, 5)):
                it = rnd.choice(items)
                qty = rnd.randrange(1, 20) if c["MA017"] != "1" else rnd.randrange(1, 4)
                price = 0.0 if sample else float(it["MB047"])
                amt = round(price * qty, 2)
                total += amt
                lines.append(dict(TD001=tc001, TD002=tc002, TD003=f"{ln:04d}", TD004=it["MB001"], TD008=qty,
                                  TD009=0, TD011=price, TD012=amt, TD016="N"))
            rows["COPTC"].append(dict(TC001=tc001, TC002=tc002, TC003=d8(od), TC004=c["MA001"], TC006=c["MA005"],
                                      TC027=conf, TC029=round(total, 2), TC030=round(total * TAX, 2)))
            if conf != "Y":
                rows["COPTD"].extend(lines)
                continue
            # 出貨：多數在 1–20 天後；部分訂單只出一部分或尚未出貨
            ship_d = od + timedelta(days=rnd.randrange(1, 21))
            r = rnd.random()
            if ship_d >= TODAY or r < 0.08:
                rows["COPTD"].extend(lines)
                continue
            tg001 = "231" if sample else "230"
            tg002 = no(tg001, ship_d)
            ship_total = 0.0
            hl = []
            for i, ln in enumerate(lines, 1):
                q = ln["TD008"] if r > 0.2 else max(1, ln["TD008"] // 2)
                ln["TD009"] = q
                ln["TD016"] = "Y" if q == ln["TD008"] else ("y" if rnd.random() < 0.3 else "N")
                amt = round(ln["TD011"] * q, 2)
                ship_total += amt
                hl.append(dict(TH001=tg001, TH002=tg002, TH003=f"{i:04d}", TH004=ln["TD004"], TH008=q, TH012=amt,
                               TH014=tc001, TH015=tc002, TH016=ln["TD003"]))
            rows["COPTD"].extend(lines)
            gconf = "Y" if rnd.random() < 0.96 else "N"
            rows["COPTG"].append(dict(TG001=tg001, TG002=tg002, TG003=d8(ship_d), TG004=c["MA001"], TG023=gconf,
                                      TG045=round(ship_total, 2), TG046=round(ship_total * TAX, 2)))
            rows["COPTH"].extend(hl)
            if gconf != "Y":
                # 鼎新在銷貨單「確認」時才回寫訂單的已交數量與結案碼；未確認的出貨不影響訂單（holdout H12 找到的 mock 錯誤）
                for ln in lines:
                    ln["TD009"], ln["TD016"] = 0, "N"
            if gconf != "Y" or sample:
                continue
            # 銷退
            if rnd.random() < 0.07:
                rd = ship_d + timedelta(days=rnd.randrange(1, 15))
                if rd < TODAY:
                    ti002 = no("240", rd)
                    rows["COPTI"].append(dict(TI001="240", TI002=ti002, TI003=d8(rd), TI004=c["MA001"], TI005=tg001,
                                              TI006=tg002, TI019="Y",
                                              TI010=round(ship_total * rnd.choice([0.2, 0.5, 1.0]), 2)))
            # 結帳：銷貨月份的月底結帳（月結），每筆銷貨一張結帳單
            last = (ship_d.replace(day=28) + timedelta(days=4))
            bill_d = last - timedelta(days=last.day)
            if bill_d >= TODAY:
                continue
            ta002 = no("610", bill_d)
            ar = round(ship_total * (1 + TAX), 2)
            rows["ACRTA"].append(dict(TA001="610", TA002=ta002, TA003=d8(bill_d), TA004=c["MA001"], TA020="Y",
                                      TA029=ar, TA031=0.0))
            rows["ACRTB"].append(dict(TB001="610", TB002=ta002, TB003="0001", TB005=tg001, TB006=tg002, TB009=ar))
            # 收款：多數在收款天數附近收到，部分逾期未收、部分只收一部分
            due = bill_d + timedelta(days=int(c["MA031"]))
            pr = rnd.random()
            if pr < 0.15:
                continue
            pay_d = due + timedelta(days=rnd.randrange(-10, 25))
            if pay_d >= TODAY:
                continue
            paid = ar if pr > 0.25 else round(ar * 0.5, 2)
            tk002 = no("620", pay_d)
            rows["ACRTK"].append(dict(TK001="620", TK002=tk002, TK003=d8(pay_d), TK004=c["MA001"],
                                      TK020="Y" if rnd.random() < 0.97 else "N", TK019=paid))
            rows["ACRTL"].append(dict(TL001="620", TL002=tk002, TL003="0001", TL005="610", TL006=ta002, TL007=paid))
            if rows["ACRTK"][-1]["TK020"] == "Y":
                rows["ACRTA"][-1]["TA031"] = paid
    return rows


def lower_metadata() -> MetaData:
    """實體表名與欄位名一律小寫（抄進 PostgreSQL 後常見的樣子，查詢時不必加引號）。"""
    out = MetaData()
    for t in md.sorted_tables:
        Table(t.name.lower(), out, *[Column(c.name.lower(), c.type, primary_key=c.primary_key) for c in t.columns])
    return out


def build(url: str):
    eng = create_engine(url)
    low = lower_metadata()
    low.drop_all(eng)
    low.create_all(eng)
    data = generate()
    with eng.begin() as con:
        for t in md.sorted_tables:
            if data[t.name]:
                rows = [{k.lower(): v for k, v in r.items()} for r in data[t.name]]
                con.execute(insert(low.tables[t.name.lower()]), rows)
    return eng, {k.lower(): len(v) for k, v in data.items()}


def sqlite_url(path=None):
    path = Path(path) if path else Path(__file__).with_name("erp_v2.db")
    return f"sqlite:///{path}"


if __name__ == "__main__":
    kind = sys.argv[1] if len(sys.argv) > 1 else "sqlite"
    url = sqlite_url(sys.argv[2] if len(sys.argv) > 2 else None) if kind == "sqlite" else sys.argv[2]
    _, counts = build(url)
    print(url.split("@")[-1], counts)

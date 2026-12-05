"""產生虛構零售電商公司的 mock 資料庫（SQLite）。

用法：python3 mock/build_db.py [輸出路徑]，預設 mock/retail.db。
固定亂數種子，每次產生的資料完全相同，驗收題的標準答案才會穩定。
資料期間：2026-06-01 到 2026-11-30。「今天」約定為 2026-12-01。
"""
import random
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

SEED = 20261201
START = datetime(2026, 6, 1)
END = datetime(2026, 12, 1)  # 不含
TAX_RATE = 0.05

DDL = """
CREATE TABLE region (
  region_code TEXT PRIMARY KEY,
  region_name TEXT NOT NULL
);
CREATE TABLE store (
  store_id INTEGER PRIMARY KEY,
  store_name TEXT NOT NULL,
  region_code TEXT NOT NULL REFERENCES region(region_code),
  opened_at TEXT NOT NULL
);
CREATE TABLE customer (
  cust_id INTEGER PRIMARY KEY,
  cust_name TEXT NOT NULL,
  cust_type INTEGER NOT NULL,
  region_code TEXT NOT NULL REFERENCES region(region_code),
  status INTEGER NOT NULL,
  is_del INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE product_category (
  cat_code TEXT PRIMARY KEY,
  cat_name TEXT NOT NULL
);
CREATE TABLE product (
  prod_id INTEGER PRIMARY KEY,
  prod_name TEXT NOT NULL,
  cat_code TEXT NOT NULL REFERENCES product_category(cat_code),
  unit_price REAL NOT NULL,
  is_del INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE orders (
  order_id INTEGER PRIMARY KEY,
  cust_id INTEGER NOT NULL REFERENCES customer(cust_id),
  store_id INTEGER NOT NULL REFERENCES store(store_id),
  channel INTEGER NOT NULL,
  status INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  paid_at TEXT,
  amount REAL NOT NULL,
  discount REAL NOT NULL,
  paid_amount REAL,
  tax REAL
);
CREATE TABLE order_item (
  order_id INTEGER NOT NULL REFERENCES orders(order_id),
  line_no INTEGER NOT NULL,
  prod_id INTEGER NOT NULL REFERENCES product(prod_id),
  qty INTEGER NOT NULL,
  unit_price REAL NOT NULL,
  line_amount REAL NOT NULL,
  PRIMARY KEY (order_id, line_no)
);
CREATE TABLE refund (
  refund_id INTEGER PRIMARY KEY,
  order_id INTEGER NOT NULL REFERENCES orders(order_id),
  refund_amount REAL NOT NULL,
  refunded_at TEXT NOT NULL
);
"""

REGIONS = [("N", "北區"), ("C", "中區"), ("S", "南區"), ("E", "東區")]
CATEGORIES = [("A01", "家電"), ("A02", "3C"), ("B01", "生鮮"), ("B02", "零食飲料"), ("C01", "日用品")]


def ts(d):
    return d.strftime("%Y-%m-%d %H:%M:%S")


def build(path):
    rnd = random.Random(SEED)
    path = Path(path)
    if path.exists():
        path.unlink()
    con = sqlite3.connect(path)
    con.executescript(DDL)

    con.executemany("INSERT INTO region VALUES (?,?)", REGIONS)
    con.executemany("INSERT INTO product_category VALUES (?,?)", CATEGORIES)

    stores = []
    sid = 1
    for code, name in REGIONS:
        for i in range(2 if code != "E" else 1):
            stores.append((sid, f"{name[:1]}{i + 1}號店", code, "2020-01-01 00:00:00"))
            sid += 1
    con.executemany("INSERT INTO store VALUES (?,?,?,?)", stores)
    store_by_region = {}
    for s in stores:
        store_by_region.setdefault(s[2], []).append(s[0])

    products = []
    price_range = {"A01": (3000, 30000), "A02": (500, 40000), "B01": (50, 800), "B02": (30, 300), "C01": (40, 600)}
    for pid in range(1, 41):
        cat = CATEGORIES[(pid - 1) % len(CATEGORIES)][0]
        lo, hi = price_range[cat]
        products.append((pid, f"商品{pid:03d}", cat, float(rnd.randrange(lo, hi, 10)), 1 if pid in (7, 23) else 0))
    con.executemany("INSERT INTO product VALUES (?,?,?,?,?)", products)

    # 客戶：cust_type 1=個人 2=企業 3=內部員工；status 1=正常 9=停用
    customers = []
    for cid in range(1, 901):
        r = rnd.random()
        ctype = 1 if r < 0.78 else (2 if r < 0.95 else 3)
        region = rnd.choices([c for c, _ in REGIONS], weights=[4, 3, 3, 1])[0]
        status = 9 if rnd.random() < 0.08 else 1
        is_del = 1 if rnd.random() < 0.05 else 0
        created = datetime(2025, 1, 1) + timedelta(days=rnd.randrange(0, 700), seconds=rnd.randrange(86400))
        if created >= END:
            created = END - timedelta(days=rnd.randrange(1, 30))
        prefix = {1: "王小", 2: "股份有限公司", 3: "員工"}[ctype]
        name = f"{prefix}{cid}" if ctype != 2 else f"客戶{cid}{prefix}"
        customers.append((cid, name, ctype, region, status, is_del, ts(created)))
    con.executemany("INSERT INTO customer VALUES (?,?,?,?,?,?,?)", customers)

    orders, items, refunds = [], [], []
    oid, rid = 1, 1
    total_days = (END - START).days
    for c in customers:
        cid, _, ctype, cregion, status, is_del, created = c
        created_dt = datetime.strptime(created, "%Y-%m-%d %H:%M:%S")
        n = {1: rnd.randrange(0, 12), 2: rnd.randrange(2, 20), 3: rnd.randrange(3, 15)}[ctype]
        if status == 9:
            n = rnd.randrange(0, 4)
        for _ in range(n):
            day = rnd.randrange(total_days)
            created_at = START + timedelta(days=day, seconds=rnd.randrange(8 * 3600, 23 * 3600))
            if created_at < created_dt:
                continue
            if status == 9 and created_at > datetime(2026, 8, 1):
                continue
            channel = 2 if rnd.random() < 0.4 else 1
            # 門市：多數在客戶所在地區，約三成跨區（出差、線上由其他區出貨）
            region = cregion if rnd.random() < 0.7 else rnd.choice([r for r, _ in REGIONS])
            store_id = rnd.choice(store_by_region[region])
            nlines = rnd.randrange(1, 5)
            amount = 0.0
            lines = []
            for ln in range(1, nlines + 1):
                p = rnd.choice(products)
                qty = rnd.randrange(1, 4) if ctype != 2 else rnd.randrange(1, 12)
                line_amount = round(p[3] * qty, 0)
                amount += line_amount
                lines.append((oid, ln, p[0], qty, p[3], line_amount))
            discount = round(amount * rnd.choice([0, 0, 0, 0.05, 0.1, 0.2]), 0)
            # status 10=待付款 20=已付款 30=已出貨 40=已完成 90=已取消（取消一律發生在付款前）
            r = rnd.random()
            if r < 0.07:
                st, paid_at = 90, None
            elif r < 0.11 and created_at > END - timedelta(days=10):
                st, paid_at = 10, None
            else:
                delay = timedelta(minutes=rnd.randrange(1, 60)) if rnd.random() < 0.8 else timedelta(days=rnd.randrange(1, 6), minutes=rnd.randrange(600))
                paid = created_at + delay
                if paid >= END:
                    st, paid_at = 10, None
                else:
                    paid_at = paid
                    age = (END - paid).days
                    st = 40 if age > 14 else (30 if age > 3 else 20)
            if paid_at is None:
                paid_amount, tax = None, None
            else:
                paid_amount = amount - discount
                tax = round(paid_amount - paid_amount / (1 + TAX_RATE), 0)
            orders.append((oid, cid, store_id, channel, st, ts(created_at), ts(paid_at) if paid_at else None,
                           amount, discount, paid_amount, tax))
            items.extend(lines)
            # 退款金額為未稅；約 6% 的已付款訂單有退款（部分或全額）
            if paid_at is not None and rnd.random() < 0.06:
                net = paid_amount - tax
                ramt = round(net * rnd.choice([0.2, 0.5, 1.0]), 0)
                rat = paid_at + timedelta(days=rnd.randrange(1, 25))
                if rat < END:
                    refunds.append((rid, oid, ramt, ts(rat)))
                    rid += 1
            oid += 1
    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,?,?)", orders)
    con.executemany("INSERT INTO order_item VALUES (?,?,?,?,?,?)", items)
    con.executemany("INSERT INTO refund VALUES (?,?,?,?)", refunds)
    con.commit()
    con.close()
    return path


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name("retail.db")
    p = build(out)
    con = sqlite3.connect(p)
    for t in ["customer", "store", "product", "orders", "order_item", "refund"]:
        print(t, con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])

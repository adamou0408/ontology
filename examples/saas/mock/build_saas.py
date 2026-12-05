#!/usr/bin/env python3
"""build_saas.py — deterministic generator for the `saas_mock` PostgreSQL database.

A B2B SaaS company ("Lumen Cloud") selling seat-based plans plus metered API usage.
Billing system went live 2025-01-01 (book migrated in that day); usage metering data
starts 2025-12-01; the extract ends 2026-11-30 (business calendar Asia/Taipei, all
timestamps stored in UTC).

Usage:
    python build_saas.py [ADMIN_DSN] [--schema-out PATH]

ADMIN_DSN defaults to postgresql://dev:dev@localhost/postgres. The script drops and
recreates database saas_mock on the same server. Fixed seed -> identical data each run.
"""
from __future__ import annotations

import math
import random
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import psycopg

SEED = 20261130
H8 = timedelta(hours=8)
BILLING_START = date(2025, 1, 1)
USAGE_START = date(2025, 12, 1)
END_D = date(2026, 11, 30)


def tpe(d: date, sec: float = 0) -> datetime:
    """Asia/Taipei local midnight of d (+sec) as naive UTC datetime."""
    return datetime(d.year, d.month, d.day) - H8 + timedelta(seconds=sec)


END_T = tpe(END_D + timedelta(days=1))  # extraction instant


def tdate(dt: datetime) -> date:
    return (dt + H8).date()


def ts(dt):
    return "\\N" if dt is None else dt.strftime("%Y-%m-%d %H:%M:%S+00")


def ds(d):
    return "\\N" if d is None else d.isoformat()


def nv(x):
    return "\\N" if x is None else str(x)


def month_len(y, m):
    return (date(y + (m == 12), m % 12 + 1, 1) - date(y, m, 1)).days


def add_months(anchor: date, n: int) -> date:
    y, m = divmod(anchor.month - 1 + n, 12)
    y += anchor.year
    m += 1
    return date(y, m, min(anchor.day, month_len(y, m)))


def month_start(d: date) -> date:
    return d.replace(day=1)


def next_month(d: date) -> date:
    return add_months(d.replace(day=1), 1)


# ---------------------------------------------------------------- DDL
DDL = r"""
CREATE TABLE currencies (
  currency_code char(3) PRIMARY KEY,
  currency_name text NOT NULL,
  exponent      smallint NOT NULL
);

CREATE TABLE fx_rates (
  rate_date      date NOT NULL,
  base_currency  char(3) NOT NULL DEFAULT 'USD',
  quote_currency char(3) NOT NULL REFERENCES currencies,
  rate           numeric(14,6) NOT NULL,
  rate_type      text NOT NULL,
  PRIMARY KEY (rate_date, quote_currency, rate_type)
);

CREATE TABLE accounts (
  account_id        integer PRIMARY KEY,
  account_name      text NOT NULL,
  parent_account_id integer REFERENCES accounts,
  account_type      text NOT NULL,
  is_test           boolean NOT NULL DEFAULT false,
  country           char(2) NOT NULL,
  region            text NOT NULL,
  segment           text,
  billing_email     text,
  bill_to_parent    boolean NOT NULL DEFAULT false,
  status            text NOT NULL,
  churned_at        date,
  created_at        timestamptz NOT NULL
);

CREATE TABLE plans (
  plan_id          integer PRIMARY KEY,
  plan_code        text NOT NULL UNIQUE,
  plan_name        text NOT NULL,
  product_line     text NOT NULL,
  billing_interval text NOT NULL,
  interval_count   smallint NOT NULL,
  tier_rank        smallint,
  included_units   bigint,
  is_active        boolean NOT NULL DEFAULT true
);

CREATE TABLE plan_prices (
  price_id    integer PRIMARY KEY,
  plan_id     integer NOT NULL REFERENCES plans,
  currency    char(3) NOT NULL REFERENCES currencies,
  unit_amount bigint NOT NULL,
  version     smallint NOT NULL,
  valid_from  date NOT NULL,
  valid_to    date
);

CREATE TABLE coupons (
  coupon_id       integer PRIMARY KEY,
  code            text NOT NULL UNIQUE,
  percent_off     numeric(5,2) NOT NULL,
  duration        text NOT NULL,
  duration_months smallint
);

CREATE TABLE subscriptions (
  subscription_id      integer PRIMARY KEY,
  account_id           integer NOT NULL REFERENCES accounts,
  plan_id              integer NOT NULL REFERENCES plans,
  quantity             integer NOT NULL,
  currency             char(3) NOT NULL REFERENCES currencies,
  status               text NOT NULL,
  collection_method    text NOT NULL,
  coupon_id            integer REFERENCES coupons,
  mrr                  numeric(14,2),
  created_at           timestamptz NOT NULL,
  trial_start          timestamptz,
  trial_end            timestamptz,
  current_period_start timestamptz,
  current_period_end   timestamptz,
  cancel_at_period_end boolean NOT NULL DEFAULT false,
  canceled_at          timestamptz,
  ended_at             timestamptz,
  cancel_reason        text
);

CREATE TABLE subscription_versions (
  version_id            integer PRIMARY KEY,
  subscription_id       integer NOT NULL REFERENCES subscriptions,
  valid_from            timestamptz NOT NULL,
  valid_to              timestamptz,
  plan_id               integer NOT NULL REFERENCES plans,
  price_id              integer NOT NULL REFERENCES plan_prices,
  quantity              integer NOT NULL,
  unit_amount_override  bigint,
  discount_pct          numeric(5,2) NOT NULL DEFAULT 0,
  state                 text NOT NULL,
  change_reason         text NOT NULL
);

CREATE TABLE invoices (
  invoice_id       integer PRIMARY KEY,
  invoice_number   text NOT NULL UNIQUE,
  account_id       integer NOT NULL REFERENCES accounts,
  subscription_id  integer REFERENCES subscriptions,
  currency         char(3) NOT NULL REFERENCES currencies,
  status           text NOT NULL,
  billing_reason   text NOT NULL,
  created_at       timestamptz NOT NULL,
  issued_at        timestamptz,
  due_at           timestamptz,
  period_start     date,
  period_end       date,
  subtotal         bigint NOT NULL,
  tax_amount       bigint NOT NULL,
  total            bigint NOT NULL,
  amount_remaining bigint NOT NULL,
  paid_at          timestamptz,
  voided_at        timestamptz
);

CREATE TABLE invoice_lines (
  line_id         integer PRIMARY KEY,
  invoice_id      integer NOT NULL REFERENCES invoices,
  line_type       text NOT NULL,
  subscription_id integer REFERENCES subscriptions,
  plan_id         integer REFERENCES plans,
  description     text,
  quantity        bigint,
  unit_amount     bigint,
  amount          bigint NOT NULL,
  period_start    date,
  period_end      date
);

CREATE TABLE credit_notes (
  credit_note_id integer PRIMARY KEY,
  invoice_id     integer NOT NULL REFERENCES invoices,
  account_id     integer NOT NULL REFERENCES accounts,
  currency       char(3) NOT NULL,
  amount         bigint NOT NULL,
  tax_amount     bigint NOT NULL,
  reason         text NOT NULL,
  status         text NOT NULL,
  issued_at      timestamptz NOT NULL
);

CREATE TABLE payments (
  payment_id   integer PRIMARY KEY,
  invoice_id   integer NOT NULL REFERENCES invoices,
  account_id   integer NOT NULL REFERENCES accounts,
  currency     char(3) NOT NULL,
  amount       bigint NOT NULL,
  method       text NOT NULL,
  status       text NOT NULL,
  failure_code text,
  attempted_at timestamptz NOT NULL
);

CREATE TABLE refunds (
  refund_id      integer PRIMARY KEY,
  payment_id     integer NOT NULL REFERENCES payments,
  credit_note_id integer REFERENCES credit_notes,
  amount         bigint NOT NULL,
  currency       char(3) NOT NULL,
  status         text NOT NULL,
  created_at     timestamptz NOT NULL
);

CREATE TABLE disputes (
  dispute_id integer PRIMARY KEY,
  payment_id integer NOT NULL REFERENCES payments,
  amount     bigint NOT NULL,
  currency   char(3) NOT NULL,
  reason     text NOT NULL,
  status     text NOT NULL,
  opened_at  timestamptz NOT NULL,
  closed_at  timestamptz
);

CREATE TABLE usage_events (
  event_id        bigint PRIMARY KEY,
  idempotency_key text NOT NULL,
  account_id      integer NOT NULL,
  subscription_id integer,
  meter           text NOT NULL,
  quantity        bigint NOT NULL,
  occurred_at     timestamptz NOT NULL,
  received_at     timestamptz NOT NULL,
  source          text NOT NULL
);
"""

POST_DDL = r"""
ALTER TABLE usage_events ADD FOREIGN KEY (account_id) REFERENCES accounts;
ALTER TABLE usage_events ADD FOREIGN KEY (subscription_id) REFERENCES subscriptions;
CREATE INDEX ON accounts (parent_account_id);
CREATE INDEX ON subscriptions (account_id);
CREATE INDEX ON subscription_versions (subscription_id);
CREATE INDEX ON subscription_versions (valid_from, valid_to);
CREATE INDEX ON invoices (account_id);
CREATE INDEX ON invoices (issued_at);
CREATE INDEX ON invoice_lines (invoice_id);
CREATE INDEX ON payments (invoice_id);
CREATE INDEX ON usage_events (occurred_at);
CREATE INDEX ON usage_events (account_id);
CREATE INDEX ON usage_events (idempotency_key);
COMMENT ON TABLE subscription_versions IS 'One row per contiguous period in which a subscription''s plan/price/quantity/state did not change';
COMMENT ON COLUMN subscriptions.mrr IS 'MRR';
COMMENT ON COLUMN invoices.total IS 'Invoice total';
COMMENT ON COLUMN usage_events.idempotency_key IS 'Client supplied key';
"""

# ---------------------------------------------------------------- reference data
CURRENCIES = [("USD", "US Dollar", 2), ("EUR", "Euro", 2), ("TWD", "New Taiwan Dollar", 2), ("JPY", "Japanese Yen", 0)]
EXP = {c: e for c, _, e in CURRENCIES}
# local-price multipliers from USD cents to the currency's minor unit
CUR_MULT = {"USD": 1.0, "EUR": 0.92, "TWD": 30.0, "JPY": 1.5}

#            code, region, currency, tax rate, utc offset h, weight
COUNTRIES = [
    ("TW", "APAC", "TWD", 0.05, 8, 25), ("JP", "APAC", "JPY", 0.10, 9, 12), ("SG", "APAC", "USD", 0.0, 8, 6),
    ("AU", "APAC", "USD", 0.0, 10, 5), ("US", "NA", "USD", 0.0, -5, 25), ("CA", "NA", "USD", 0.0, -5, 4),
    ("DE", "EMEA", "EUR", 0.19, 1, 8), ("FR", "EMEA", "EUR", 0.20, 1, 5), ("NL", "EMEA", "EUR", 0.21, 1, 4),
    ("GB", "EMEA", "USD", 0.20, 0, 6),
]
CINFO = {c[0]: c for c in COUNTRIES}

# plan_id, code, name, product_line, interval, count, tier_rank, included_units, active, usd_unit_cents
PLANS = [
    (1, "starter_monthly", "Starter (monthly)", "core", "month", 1, 1, 50_000, True, 1500),
    (2, "starter_annual", "Starter (annual)", "core", "year", 1, 1, 50_000, True, 15000),
    (3, "growth_monthly", "Growth (monthly)", "core", "month", 1, 2, 500_000, True, 3900),
    (4, "growth_quarterly", "Growth (quarterly)", "core", "month", 3, 2, 500_000, True, 11115),
    (5, "growth_annual", "Growth (annual)", "core", "year", 1, 2, 500_000, True, 39000),
    (6, "scale_monthly", "Scale (monthly)", "core", "month", 1, 3, 2_000_000, True, 7900),
    (7, "scale_quarterly", "Scale (quarterly)", "core", "month", 3, 3, 2_000_000, True, 22515),
    (8, "scale_annual", "Scale (annual)", "core", "year", 1, 3, 2_000_000, True, 79000),
    (9, "enterprise_annual", "Enterprise (annual contract)", "core", "year", 1, 4, 10_000_000, True, 118800),
    (10, "sso_addon", "SSO add-on", "addon", "month", 1, None, None, True, 500),
    (11, "audit_log_addon", "Audit log add-on (annual)", "addon", "year", 1, None, None, True, 120000),
    (12, "premium_support", "Premium support", "addon", "month", 1, None, None, True, 50000),
    (13, "api_overage", "API calls overage (per 1,000)", "metered", "month", 1, None, None, True, 50),
    (14, "onboarding_package", "Onboarding package", "service", "one_time", 0, None, None, True, 300000),
    (15, "legacy_pro", "Pro (legacy)", "core", "month", 1, 2, 300_000, False, 2900),
]
PL = {p[0]: p for p in PLANS}
TIER_PLANS = {  # (tier, interval-kind) -> plan_id
    (1, "m"): 1, (1, "y"): 2, (2, "m"): 3, (2, "q"): 4, (2, "y"): 5,
    (3, "m"): 6, (3, "q"): 7, (3, "y"): 8, (4, "y"): 9,
}
PLAN_KIND = {1: "m", 2: "y", 3: "m", 4: "q", 5: "y", 6: "m", 7: "q", 8: "y", 9: "y", 15: "m"}
PRICE_INCREASE = date(2026, 4, 1)

COUPONS = [  # id, code, pct, duration, months
    (1, "LAUNCH20", 20, "repeating", 3), (2, "Q3PROMO30", 30, "repeating", 2), (3, "WELCOME50", 50, "once", None),
    (4, "PARTNER10", 10, "forever", None), (5, "ANNUAL15", 15, "forever", None),
]
CP = {c[0]: c for c in COUPONS}

NAME_A = ["Acme", "Nova", "Blue", "Peak", "Orbit", "Cedar", "Harbor", "Vertex", "Quartz", "Atlas", "Lumos", "Pioneer",
          "Summit", "Bright", "Delta", "Echo", "Falcon", "Granite", "Helix", "Iris", "Juniper", "Kite", "Lattice",
          "Maple", "Nimbus", "Onyx", "Polar", "Quill", "Ripple", "Sable", "Tidal", "Umbra", "Vista", "Willow",
          "Zenith", "Aurora", "Beacon", "Cobalt", "Drift", "Ember", "Fjord", "Glacier", "Horizon", "Indigo"]
NAME_B = ["Labs", "Systems", "Logistics", "Health", "Retail", "Analytics", "Foods", "Robotics", "Media", "Energy",
          "Capital", "Studio", "Networks", "Mobility", "Bio", "Software", "Freight", "Learning", "Finance", "Works"]
TW_NAMES = ["台灣精密", "新竹光電", "台北數位", "高雄港運", "宏遠物流", "永豐食品", "大同智能", "中華雲端", "南山醫材",
            "新光零售", "台中機械", "桃園航太", "嘉義農科", "東元資訊", "聯成電子", "富邦科技", "長榮物聯", "統一數據"]
JP_NAMES = ["Sakura", "Fuji", "Kaze", "Hikari", "Midori", "Tsubasa", "Yamato", "Hoshi", "Kumo", "Mirai"]
GROUP_NAMES = ["Meridian Group", "Orion Holdings", "Kestrel Industries", "Tatsumi Corporation", "Formosa United",
               "Northwind Global", "Helios Group", "Vantage Holdings", "Sterling Partners", "Pacific Rim Corp"]


@dataclass
class Account:
    id: int
    name: str
    parent: int | None
    type: str
    is_test: bool
    country: str
    segment: str | None
    created: datetime
    bill_to_parent: bool = False
    root: int = 0
    eff_segment: str = "SMB"
    status: str = "prospect"
    churned_at: date | None = None
    offline: bool = False
    nosub: bool = False
    subs: list = field(default_factory=list)


@dataclass
class Sub:
    id: int
    acc: Account
    kind: str
    currency: str
    collection: str
    coupon: int | None
    created: datetime
    trial_start: datetime | None = None
    trial_end: datetime | None = None
    versions: list = field(default_factory=list)
    canceled_at: datetime | None = None
    ended_at: datetime | None = None
    cancel_reason: str | None = None
    cancel_at_period_end: bool = False
    anchor: date | None = None
    n_months: int = 1
    paid_d: date | None = None
    periods: list = field(default_factory=list)
    legacy_mrr: float = 0.0
    ever_paused: bool = False
    usage_factor: float = 1.0


class World:
    def __init__(self):
        self.rng = random.Random(SEED)
        self.accounts: list[Account] = []
        self.subs: list[Sub] = []
        self.prices = []  # (price_id, plan_id, cur, amount, version, from, to)
        self.price_idx = {}
        self.invoices = []  # dicts
        self.fx_spot = {}  # (date, cur) -> rate

    # ------------------------------------------------------------ prices / fx
    def build_prices(self):
        pid = 0
        for p in PLANS:
            plan_id, usd = p[0], p[9]
            bump = p[3] == "core" and p[6] in (1, 2, 3) and plan_id != 15
            for cur in ("USD", "EUR", "TWD", "JPY"):
                base = round(usd * CUR_MULT[cur])
                if cur == "TWD":
                    base = int(round(base / 100.0)) * 100  # whole NT$
                pid += 1
                if bump:
                    self.prices.append((pid, plan_id, cur, base, 1, date(2024, 1, 1), PRICE_INCREASE))
                    self.price_idx[(plan_id, cur, 1)] = pid
                    pid += 1
                    nb = round(base * 1.1)
                    if cur == "TWD":
                        nb = int(round(nb / 100.0)) * 100
                    self.prices.append((pid, plan_id, cur, nb, 2, PRICE_INCREASE, None))
                    self.price_idx[(plan_id, cur, 2)] = pid
                else:
                    self.prices.append((pid, plan_id, cur, base, 1, date(2024, 1, 1), None))
                    self.price_idx[(plan_id, cur, 1)] = pid
        self.price_amt = {p[0]: p[3] for p in self.prices}

    def price_for(self, plan_id, cur, d: date):
        if d >= PRICE_INCREASE and (plan_id, cur, 2) in self.price_idx:
            return self.price_idx[(plan_id, cur, 2)]
        return self.price_idx[(plan_id, cur, 1)]

    def build_fx(self):
        r = random.Random(SEED + 1)
        self.fx_rows = []
        lvl = {"TWD": 31.2, "JPY": 152.0, "EUR": 0.935}
        drift = {"TWD": 0.00006, "JPY": -0.00022, "EUR": -0.00012}
        vol = {"TWD": 0.0025, "JPY": 0.0055, "EUR": 0.0040}
        d = date(2024, 12, 1)
        holidays = {date(2025, 1, 1), date(2025, 12, 25), date(2026, 1, 1), date(2025, 4, 18), date(2026, 4, 3),
                    date(2025, 12, 26), date(2026, 12, 25)}
        while d <= END_D:
            if d.weekday() < 5 and d not in holidays:
                for c in lvl:
                    lvl[c] *= math.exp(drift[c] + vol[c] * r.gauss(0, 1))
                    self.fx_spot[(d, c)] = round(lvl[c], 6)
                    self.fx_rows.append((d, c, round(lvl[c], 6), "spot"))
                self.fx_spot[(d, "USD")] = 1.0
                self.fx_rows.append((d, "USD", 1.0, "spot"))
            d += timedelta(days=1)
        for y, vals in ((2025, {"TWD": 31.0, "JPY": 150.0, "EUR": 0.92}), (2026, {"TWD": 32.5, "JPY": 155.0, "EUR": 0.94})):
            for c, v in vals.items():
                self.fx_rows.append((date(y, 1, 1), c, v, "budget"))
            self.fx_rows.append((date(y, 1, 1), "USD", 1.0, "budget"))

    # ------------------------------------------------------------ accounts
    def build_accounts(self):
        rng = self.rng
        used = set()
        aid = [1000]

        def pick_country(near=None):
            if near and rng.random() < 0.5:
                return near
            return rng.choices([c[0] for c in COUNTRIES], weights=[c[5] for c in COUNTRIES])[0]

        def name_for(country):
            for _ in range(200):
                if country == "TW" and rng.random() < 0.6:
                    n = rng.choice(TW_NAMES) + rng.choice(["股份有限公司", "科技股份有限公司", "企業社", "有限公司"])
                elif country == "JP" and rng.random() < 0.6:
                    n = rng.choice(JP_NAMES) + " " + rng.choice(NAME_B) + " K.K."
                else:
                    n = rng.choice(NAME_A) + " " + rng.choice(NAME_B)
                    n += rng.choice(["", " Inc.", " Ltd.", " GmbH" if country in ("DE",) else " LLC", " Co."])
                if n not in used:
                    used.add(n)
                    return n
                n2 = f"{n} {rng.randint(2, 99)}"
                if n2 not in used:
                    used.add(n2)
                    return n2
            raise RuntimeError

        def new(name, parent, typ, is_test, country, segment, created):
            aid[0] += rng.randint(1, 3)
            a = Account(aid[0], name, parent, typ, is_test, country, segment, created)
            self.accounts.append(a)
            return a

        def created_before_2025():
            return tpe(date(2021, 1, 1) + timedelta(days=rng.randint(0, 1450)), rng.randint(3600, 50000))

        def created_in(lo: date, hi: date):
            return tpe(lo + timedelta(days=rng.randint(0, (hi - lo).days)), rng.randint(3600, 50000))

        # corporate groups (parent / child / grandchild)
        group_names = list(GROUP_NAMES)
        for gi in range(110):
            seg = "Enterprise" if rng.random() < 0.6 else "Mid-Market"
            ctry = pick_country()
            if gi < len(group_names):
                nm = group_names[gi]
                used.add(nm)
            else:
                nm = name_for(ctry) + " Group"
            migrated = rng.random() < 0.55
            cr = created_before_2025() if migrated else created_in(date(2025, 1, 2), date(2026, 9, 30))
            root = new(nm, None, "customer", False, ctry, seg, cr)
            for _ in range(rng.choice([1, 2, 2, 3, 3, 4, 5])):
                cc = pick_country(ctry)
                ccr = cr + timedelta(days=rng.randint(0, 400)) if rng.random() < 0.7 else cr
                if ccr > END_T - timedelta(days=20):
                    ccr = cr
                ch = new(name_for(cc), root.id, "customer", False, cc, None, ccr)
                ch.bill_to_parent = rng.random() < 0.6
                if rng.random() < 0.18:
                    for _ in range(rng.randint(1, 3)):
                        gc_c = pick_country(cc)
                        gcr = ccr + timedelta(days=rng.randint(0, 200))
                        if gcr > END_T - timedelta(days=20):
                            gcr = ccr
                        gc = new(name_for(gc_c), ch.id, "customer", False, gc_c, None, gcr)
                        gc.bill_to_parent = rng.random() < 0.4
        # standalone customers & partners
        for _ in range(1950):
            ctry = pick_country()
            seg = rng.choices(["SMB", "Mid-Market", "Enterprise"], weights=[65, 28, 7])[0]
            migrated = rng.random() < 0.42
            cr = created_before_2025() if migrated else created_in(date(2025, 1, 2), date(2026, 11, 22))
            typ = "partner" if rng.random() < 0.018 else "customer"
            new(name_for(ctry), None, typ, False, ctry, seg, cr)
        # prospects (no subscription)
        for _ in range(140):
            ctry = pick_country()
            new(name_for(ctry), None, "customer", False, ctry, rng.choice(["SMB", "SMB", "Mid-Market"]),
                created_in(date(2025, 1, 2), date(2026, 11, 28))).nosub = True
        # legacy QA test accounts (flagged)
        for i in range(45):
            ctry = pick_country()
            nm = rng.choice(["Test Account", "QA Billing", "zz_test", "Demo Tenant", "Staging Org"]) + f" {i + 1:02d}"
            new(nm, None, "customer", True, ctry, rng.choice(["SMB", "Mid-Market", "Enterprise"]),
                created_in(date(2024, 6, 1), date(2026, 5, 20)))
        # flagged test group whose children are NOT flagged
        for gname, ctry in (("QA Holdings (TEST)", "TW"), ("Perf Bench Group", "JP")):
            root = new(gname, None, "customer", True, ctry, "Enterprise", created_in(date(2024, 9, 1), date(2025, 6, 1)))
            for k in range(3):
                nm = f"{name_for(ctry)}"  # realistic-looking child names
                new(nm, root.id, "customer", False, ctry, None, root.created + timedelta(days=k * 15 + 3))
        # internal accounts
        for nm in ("Lumen Cloud – Engineering", "Lumen Cloud – Load Testing", "Lumen Cloud – Sales Demo",
                   "Lumen Cloud – Customer Success", "Lumen Cloud – Data Platform", "Lumen Cloud – Finance",
                   "Lumen Cloud – Security", "Lumen Cloud – Marketing Site", "Lumen Cloud – SRE", "Lumen Cloud – Japan Office"):
            new(nm, None, "internal", False, "TW" if "Japan" not in nm else "JP", "Enterprise",
                created_in(date(2023, 1, 1), date(2024, 12, 1)))
        # sandbox accounts created after the 2026-06 CRM migration (is_test left false)
        for i in range(38):
            ctry = pick_country()
            base = rng.choice(NAME_A) + " " + rng.choice(NAME_B)
            nm = rng.choice([f"sbx-{base.lower().replace(' ', '-')}", f"Sandbox – {base}", f"{base} (UAT)"])
            if nm in used:
                nm += f" {i}"
            used.add(nm)
            new(nm, None, "sandbox", False, ctry, rng.choice(["SMB", "Mid-Market", "Enterprise"]),
                created_in(date(2026, 6, 3), date(2026, 11, 15)))

        byid = {a.id: a for a in self.accounts}
        self.byid = byid
        for a in self.accounts:
            r = a
            while r.parent is not None:
                r = byid[r.parent]
            a.root = r.id
            a.eff_segment = r.segment or "Mid-Market"
            a.offline = rng.random() < 0.05
        for a in self.accounts:
            dom = "lumencloud.io" if a.type == "internal" else (
                "example.com" if a.is_test else rng.choice(["com", "co", "io", "com.tw", "co.jp", "de"]))
            a.billing_email = f"billing{a.id}@{dom}" if "." in dom else f"ap@acct{a.id}.{dom}"

    # ------------------------------------------------------------ subscriptions
    def new_sub(self, acc, kind, cur, collection, coupon, created):
        s = Sub(len(self.subs) + 1, acc, kind, cur, collection, coupon, created)
        self.subs.append(s)
        acc.subs.append(s)
        return s

    def build_subscriptions(self):
        rng = self.rng
        for a in self.accounts:
            if a.nosub:
                continue  # remains a prospect (no subscription)
            if a.parent is None and any(x.parent == a.id for x in self.accounts) and a.type == "customer" \
                    and not a.is_test and rng.random() < 0.45:
                continue  # group shell with no own subscription
            self.make_core(a)
        # add-ons
        for s in list(self.subs):
            if s.kind != "core" or s.ever_paused or s.acc.type == "internal":
                continue
            v0 = s.versions[-1]
            if PL[v0["plan"]][6] is None or PL[v0["plan"]][6] < 2 or not s.paid_d:
                continue
            if rng.random() < 0.27:
                self.make_addon(s)
        # reactivations
        for a in self.accounts:
            if a.type not in ("customer", "partner") or a.is_test or not a.subs:
                continue
            cores = [s for s in a.subs if s.kind == "core"]
            last = cores[-1]
            if last.ended_at and last.paid_d and last.cancel_reason in ("customer_request", "payment_failed") \
                    and rng.random() < 0.12:
                d = tdate(last.ended_at) + timedelta(days=rng.randint(30, 200))
                if d < END_D - timedelta(days=10):
                    self.make_core(a, start=d, reactivation=True)

    def pick_plan(self, a, start_d, migrated):
        rng = self.rng
        seg = a.eff_segment if a.type != "internal" else "Enterprise"
        if a.parent is not None:
            seg = rng.choice([seg, seg, "Mid-Market"])
        if seg == "SMB":
            tier = 1 if rng.random() < 0.55 else 2
        elif seg == "Mid-Market":
            tier = 2 if rng.random() < 0.5 else 3
        else:
            tier = 3 if rng.random() < 0.4 else 4
        if tier == 1:
            kind = "m" if rng.random() < 0.75 else "y"
        elif tier == 2:
            kind = rng.choices(["m", "q", "y"], weights=[55, 15, 30])[0]
        elif tier == 3:
            kind = rng.choices(["m", "q", "y"], weights=[40, 15, 45])[0]
        else:
            kind = "y"
        plan = TIER_PLANS[(tier, kind)]
        if migrated and tier == 2 and kind == "m" and rng.random() < 0.15:
            plan = 15
        qty = {1: (1, 5), 2: (3, 25), 3: (15, 120), 4: (80, 800)}[tier]
        q = rng.randint(*qty)
        return plan, q

    def make_core(self, a: Account, start: date | None = None, reactivation=False, followup=False):
        rng = self.rng
        migrated = start is None and a.created < tpe(BILLING_START)
        if start is None:
            start = BILLING_START if migrated else tdate(a.created) + timedelta(days=rng.randint(0, 20))
        if start > END_D - timedelta(days=2):
            start = END_D - timedelta(days=2)
        cur = CINFO[a.country][2]
        plan, qty = self.pick_plan(a, start, migrated)
        if a.type == "internal":
            plan, qty = 9, rng.randint(50, 300)
        perf = a.parent is not None and self.byid[a.root].name == "Perf Bench Group"
        if perf:  # performance-benchmark tenants under a flagged test parent (children themselves not flagged)
            plan, qty = 9, rng.randint(600, 1200)
        tier = PL[plan][6]
        seg = a.eff_segment
        collection = "send_invoice" if (plan == 9 or (PLAN_KIND[plan] == "y" and seg != "SMB" and rng.random() < 0.5)) \
            else "charge_automatically"
        contract = collection == "send_invoice" and not migrated
        if contract and start.day != 1:  # contracts take effect on the 1st of the following month
            start = next_month(start)
            if start > END_D - timedelta(days=2):
                start = start.replace(day=1) if start.replace(day=1) <= END_D - timedelta(days=2) else END_D - timedelta(days=2)
        coupon = None
        if a.type == "partner":
            coupon = 4
        elif not migrated and not reactivation and not followup and a.type != "internal":
            x = rng.random()
            if date(2026, 7, 1) <= start <= date(2026, 9, 30) and x < 0.28:
                coupon = 2
            elif x < 0.10:
                coupon = 1
            elif x < 0.13:
                coupon = 3
            elif PLAN_KIND[plan] == "y" and seg == "Mid-Market" and x < 0.20:
                coupon = 5
        created = tpe(BILLING_START, 60) if migrated else (
            tpe(start, rng.randint(0, 600)) if contract else tpe(start, rng.randint(9 * 3600, 19 * 3600)))
        s = self.new_sub(a, "core", cur, collection, coupon, created)
        price = self.price_for(plan, cur, start if not migrated else date(2024, 12, 31))
        override = None
        disc = 0.0
        if plan == 9:
            override = int(round(self.price_amt[price] * (1 - rng.uniform(0.15, 0.40)) / (100 if cur != "JPY" else 1))) * (100 if cur != "JPY" else 1)
        elif PLAN_KIND[plan] == "y" and seg == "Mid-Market":
            disc = rng.choice([0, 0, 5, 10, 15])
        if a.type == "internal":
            disc = 100.0
        cfg = dict(plan=plan, price=price, qty=qty, override=override, disc=disc)
        n = 12 if PLAN_KIND[plan] == "y" else (3 if PLAN_KIND[plan] == "q" else 1)
        s.n_months = n
        # legacy MRR field: list price, ignores discounts/overrides and interval_count
        lp = self.price_amt[price] * qty / (12 if PL[plan][4] == "year" else 1)
        s.legacy_mrr = round(lp, 2)
        s.usage_factor = math.exp(rng.gauss(-0.25, 0.55))
        trial = (not migrated and not reactivation and not followup and not contract and a.type in ("customer", "partner", "sandbox")
                 and tier in (1, 2, 3) and rng.random() < 0.45)
        if trial:
            tdays = 14 if rng.random() < 0.85 else 28
            t0 = created
            ted = start + timedelta(days=tdays)
            te = tpe(ted)
            s.trial_start, s.trial_end = t0, te
            if te >= END_T:
                self.add_version(s, t0, None, cfg, "trialing", "new")
                return s
            self.add_version(s, t0, te, cfg, "trialing", "new")
            conv_p = 0.5 if a.is_test else (0.9 if a.parent is not None else 0.62)
            if rng.random() >= conv_p:
                s.ended_at = te
                s.canceled_at = te
                s.cancel_reason = "trial_expired"
                if not a.is_test and rng.random() < 0.3:
                    # converted by checking out a different plan instead of the trial subscription
                    self.make_core(a, start=ted + timedelta(days=rng.randint(0, 4)), followup=True)
                return s
            paid_d, paid_t, reason = ted, te, "trial_converted"
        else:
            paid_d = start
            paid_t = tpe(BILLING_START) if migrated else created
            reason = "migrated" if migrated else ("reactivated" if reactivation else "new")
        s.paid_d = paid_d
        if migrated:
            back = {12: 365, 3: 91, 1: 30}[n]
            s.anchor = date(2025, 1, 1) - timedelta(days=rng.randint(0, back - 1))
            if collection == "send_invoice":
                s.anchor = s.anchor.replace(day=1)
        else:
            s.anchor = paid_d
        self.simulate(s, paid_t, cfg, reason, migrated)
        return s

    def add_version(self, s, t0, t1, cfg, state, reason):
        s.versions.append(dict(vf=t0, vt=t1, plan=cfg["plan"], price=cfg["price"], qty=cfg["qty"],
                               override=cfg["override"], disc=cfg["disc"], state=state, reason=reason))

    def switch(self, s, t, cfg, state, reason):
        if s.versions[-1]["vf"] == t:  # change at the same instant: replace instead of a zero-length version
            s.versions.pop()
        else:
            s.versions[-1]["vt"] = t
        self.add_version(s, t, None, cfg, state, reason)

    def end_sub(self, s, t, req, reason, at_period_end):
        s.versions[-1]["vt"] = t
        s.ended_at = t
        s.canceled_at = req
        s.cancel_reason = reason
        s.cancel_at_period_end = at_period_end

    def hazard(self, s):
        a = s.acc
        base = {"SMB": 0.024, "Mid-Market": 0.012, "Enterprise": 0.006}[a.eff_segment]
        if a.is_test or a.type == "sandbox":
            base = 0.05
        if a.type == "internal":
            base = 0.0
        return base

    def simulate(self, s: Sub, paid_t, cfg, reason, migrated):
        rng = self.rng
        a = s.acc
        n = s.n_months
        k = 0
        while add_months(s.anchor, (k + 1) * n) <= tdate(paid_t) and add_months(s.anchor, k * n) < tdate(paid_t):
            k += 1
        if migrated:
            while add_months(s.anchor, k * n) < BILLING_START:
                k += 1
            # period containing 2025-01-01 was billed in the legacy system
            self.add_version(s, paid_t, None, cfg, "active", reason)
        else:
            self.add_version(s, paid_t, None, cfg, "active", reason)
        sched_end = None  # (boundary date, request time, reason)
        pending = None
        pause_left = 0
        pause_end_churn = None
        first = True
        while True:
            b = add_months(s.anchor, k * n)
            nb = add_months(s.anchor, (k + 1) * n)
            bt = tpe(b)
            if b > END_D:
                if b <= date(2026, 12, 3) and not sched_end and pause_left == 0 and s.versions[-1]["state"] == "active":
                    s.periods.append(dict(b=b, nb=nb, kind="draft", cfg=dict(cfg)))
                break
            if sched_end and sched_end[0] == b:
                self.end_sub(s, bt, sched_end[1], sched_end[2], True)
                break
            if pause_left > 0:
                pause_left -= 1
                if pause_left > 0:
                    k += 1
                    continue
                if pause_end_churn:
                    self.end_sub(s, bt, pause_end_churn, "customer_request", True)
                    break
                self.switch(s, bt, cfg, "active", "resumed")
            if pending:
                cfg = pending
                pending = None
                self.switch(s, bt, cfg, "active", "downgrade")
            # pause decision (monthly card subs only)
            if (not first and n == 1 and s.collection == "charge_automatically" and a.eff_segment != "Enterprise"
                    and a.type in ("customer", "partner") and rng.random() < 0.007):
                pause_left = rng.randint(1, 3) + 0
                s.ever_paused = True
                self.switch(s, bt, cfg, "paused", "paused")
                pause_end_churn = None
                if rng.random() < 0.22:
                    pe_t = tpe(add_months(s.anchor, (k + pause_left) * n))
                    req = bt + timedelta(seconds=rng.randint(86400, max(86400 * 2, int((pe_t - bt).total_seconds()) - 3600)))
                    if req < END_T:
                        pause_end_churn = req
                k += 1
                continue
            # dunning failure (monthly card)
            if (not first and n == 1 and s.collection == "charge_automatically" and a.type != "internal"
                    and rng.random() < 0.005):
                self.switch(s, bt, cfg, "past_due", "payment_failed")
                endt = bt + timedelta(days=14, seconds=rng.randint(0, 20000))
                s.periods.append(dict(b=b, nb=nb, kind="cycle", cfg=dict(cfg), fail=True, first=first))
                if endt < END_T:
                    self.end_sub(s, endt, endt, "payment_failed", False)
                break
            s.periods.append(dict(b=b, nb=nb, kind="cycle", cfg=dict(cfg), first=first))
            first = False
            nbt = tpe(nb)
            # mid-period upgrade
            tier = PL[cfg["plan"]][6]
            if a.type != "internal" and rng.random() < min(0.022 * n, 0.25) and cfg["plan"] != 15:
                t = bt + timedelta(seconds=rng.randint(86400 * 2, max(86400 * 3, int((nbt - bt).total_seconds()) - 86400 * 2)))
                if t < END_T:
                    new = dict(cfg)
                    kind = PLAN_KIND[cfg["plan"]]
                    if tier < 3 and rng.random() < 0.5 and (tier + 1, kind) in TIER_PLANS:
                        new["plan"] = TIER_PLANS[(tier + 1, kind)]
                        new["price"] = self.price_for(new["plan"], s.currency, tdate(t))
                        rsn = "upgrade"
                    else:
                        new["qty"] = cfg["qty"] + max(1, int(cfg["qty"] * rng.uniform(0.1, 0.6)))
                        rsn = "seat_add"
                    self.switch(s, t, new, "active", rsn)
                    s.periods.append(dict(b=b, nb=nb, kind="proration", t=t, old=dict(cfg), cfg=dict(new)))
                    cfg = new
            # churn decision
            hz = self.hazard(s)
            p = 1 - (1 - hz) ** n if n < 12 else min(0.9, hz * 9)
            if rng.random() < p:
                lo = max(bt, nbt - timedelta(days=330)) if n == 12 else bt
                req = lo + timedelta(seconds=rng.randint(3600, max(7200, int((nbt - lo).total_seconds()) - 3600)))
                if req < END_T:
                    if n == 1 and rng.random() < 0.10:
                        self.end_sub(s, req, req, "customer_request", False)
                        s.periods[-1]["immediate_cancel"] = req
                        break
                    sched_end = (nb, req, "customer_request")
                    s.canceled_at = req
                    s.cancel_at_period_end = True
            # downgrade at next boundary
            elif a.type != "internal" and rng.random() < min(0.012 * n, 0.15):
                new = dict(cfg)
                kind = PLAN_KIND[cfg["plan"]]
                tier = PL[cfg["plan"]][6]
                if tier and tier > 1 and rng.random() < 0.4 and (tier - 1, kind) in TIER_PLANS:
                    new["plan"] = TIER_PLANS[(tier - 1, kind)]
                    new["price"] = self.price_for(new["plan"], s.currency, nb)
                    new["override"] = None
                elif cfg["qty"] > 1:
                    new["qty"] = max(1, int(cfg["qty"] * rng.uniform(0.5, 0.85)))
                if new != cfg and nb <= END_D:
                    pending = new
            k += 1

    def make_addon(self, core: Sub):
        rng = self.rng
        start_d = core.paid_d + timedelta(days=rng.randint(10, 260))
        if core.ended_at and tpe(start_d) >= core.ended_at - timedelta(days=5):
            return
        if start_d > END_D - timedelta(days=3):
            return
        which = rng.choices([10, 11, 12], weights=[50, 25, 25])[0]
        cfgc = None
        t0 = tpe(start_d, rng.randint(3600, 30000))
        for v in core.versions:
            if v["vf"] <= t0 and (v["vt"] is None or v["vt"] > t0):
                cfgc = v
        if cfgc is None or cfgc["state"] != "active":
            return
        qty = cfgc["qty"] if which == 10 else 1
        price = self.price_for(which, core.currency, start_d)
        s = self.new_sub(core.acc, "addon", core.currency, core.collection, None, t0)
        s.n_months = 12 if which == 11 else 1
        s.anchor = start_d
        s.paid_d = start_d
        cfg = dict(plan=which, price=price, qty=qty, override=None, disc=0.0)
        s.legacy_mrr = round(self.price_amt[price] * qty / (12 if which == 11 else 1), 2)
        self.add_version(s, t0, None, cfg, "active", "new")
        k = 0
        while True:
            b = add_months(s.anchor, k * s.n_months)
            nb = add_months(s.anchor, (k + 1) * s.n_months)
            if b > END_D:
                if b <= date(2026, 12, 3) and not core.ended_at:
                    s.periods.append(dict(b=b, nb=nb, kind="draft", cfg=dict(cfg)))
                break
            if core.ended_at and tpe(b) >= core.ended_at:
                break
            s.periods.append(dict(b=b, nb=nb, kind="cycle", cfg=dict(cfg), first=(k == 0)))
            k += 1
        if core.ended_at:
            s.versions[-1]["vt"] = core.ended_at
            s.ended_at = core.ended_at
            s.canceled_at = core.canceled_at
            s.cancel_reason = core.cancel_reason
            s.cancel_at_period_end = core.cancel_at_period_end

    # ------------------------------------------------------------ invoices
    def line_amount(self, cfg):
        unit = cfg["override"] if cfg["override"] is not None else self.price_amt[cfg["price"]]
        return unit, int(round(unit * cfg["qty"] * (1 - cfg["disc"] / 100.0)))

    def bill_to(self, acc):
        return acc.parent if acc.bill_to_parent and acc.parent else acc.id

    def new_invoice(self, s, acc, issued, reason, ps, pe, lines, status="open"):
        inv = dict(acc=self.bill_to(acc), owner=acc, sub=s.id if s else None, cur=s.currency if s else CINFO[acc.country][2],
                   status=status, reason=reason, created=issued - timedelta(hours=1) if issued else None,
                   issued=issued, ps=ps, pe=pe, lines=lines, collection=s.collection if s else "send_invoice",
                   fail=False, voided=None, paid_at=None, payments=[], credits=[])
        # tax
        bt_acc = self.byid[inv["acc"]]
        rate = CINFO[bt_acc.country][3]
        sub_total = sum(l["amount"] for l in lines)
        tax = int(round(sub_total * rate))
        inv["subtotal"], inv["tax"], inv["total"] = sub_total, tax, sub_total + tax
        if tax and inv["cur"] == "EUR" and issued and issued >= tpe(date(2026, 7, 1)):
            lines.append(dict(type="tax", sub=None, plan=None, desc=f"VAT {int(rate * 100)}%", qty=None, unit=None,
                              amount=tax, ps=None, pe=None))
        self.invoices.append(inv)
        return inv

    def build_invoices(self):
        rng = self.rng
        for s in self.subs:
            acc = s.acc
            for per in s.periods:
                cfg = per["cfg"]
                if acc.type == "internal":
                    continue
                unit, amt = self.line_amount(cfg)
                plan = cfg["plan"]
                if per["kind"] in ("cycle", "draft"):
                    b, nb = per["b"], per["nb"]
                    lines = [dict(type="subscription", sub=s.id, plan=plan, desc=PL[plan][2], qty=cfg["qty"], unit=unit,
                                  amount=amt, ps=b, pe=nb - timedelta(days=1))]
                    if s.coupon:
                        c = CP[s.coupon]
                        applies = (c[3] == "forever" or (c[3] == "once" and per.get("first"))
                                   or (c[3] == "repeating" and b < add_months(s.paid_d, c[4])))
                        if applies and amt > 0:
                            lines.append(dict(type="discount", sub=s.id, plan=plan, desc=f"Coupon {c[1]}", qty=None,
                                              unit=None, amount=-int(round(amt * c[2] / 100.0)), ps=b, pe=nb - timedelta(days=1)))
                    if per["kind"] == "draft":
                        inv = self.new_invoice(s, acc, None, "subscription_cycle", b, nb - timedelta(days=1), lines, "draft")
                        inv["created"] = tpe(b) - timedelta(days=3) + timedelta(seconds=rng.randint(0, 3600))
                        continue
                    issued = tpe(b, rng.randint(5, 5400))
                    if per.get("first") and s.created > issued - timedelta(days=1) and s.created < tpe(nb):
                        issued = max(issued, s.created + timedelta(seconds=rng.randint(5, 120)))
                    inv = self.new_invoice(s, acc, issued, "subscription_create" if per.get("first") else "subscription_cycle",
                                           b, nb - timedelta(days=1), lines)
                    inv["fail"] = per.get("fail", False)
                    if per.get("immediate_cancel"):
                        inv["cancel_credit_at"] = per["immediate_cancel"]
                    if per.get("first") and s.kind == "core" and acc.eff_segment != "SMB" and s.anchor == s.paid_d \
                            and tdate(s.created) == s.paid_d and rng.random() < 0.35:
                        ol = [dict(type="one_time", sub=None, plan=14, desc="Onboarding package", qty=1,
                                   unit=self.price_amt[self.price_for(14, s.currency, b)],
                                   amount=self.price_amt[self.price_for(14, s.currency, b)], ps=b, pe=b)]
                        oi = self.new_invoice(s, acc, issued + timedelta(minutes=rng.randint(10, 300)), "manual", b, b, ol)
                        oi["sub"] = None
                    if rng.random() < 0.015:  # voided duplicate issued by mistake
                        dup = [dict(l) for l in lines if l["type"] != "tax"]
                        vi = self.new_invoice(s, acc, issued - timedelta(seconds=rng.randint(30, 600)), inv["reason"],
                                              b, nb - timedelta(days=1), dup, "void")
                        vi["voided"] = issued + timedelta(hours=rng.randint(1, 30))
                elif per["kind"] == "proration":
                    t = per["t"]
                    b, nb = per["b"], per["nb"]
                    td = tdate(t)
                    frac = (nb - td).days / (nb - b).days
                    ou, oa = self.line_amount(per["old"])
                    lines = [
                        dict(type="proration", sub=s.id, plan=per["old"]["plan"], desc=f"Unused time on {PL[per['old']['plan']][2]}",
                             qty=per["old"]["qty"], unit=ou, amount=-int(round(oa * frac)), ps=td, pe=nb - timedelta(days=1)),
                        dict(type="proration", sub=s.id, plan=plan, desc=f"Remaining time on {PL[plan][2]}", qty=cfg["qty"],
                             unit=unit, amount=int(round(amt * frac)), ps=td, pe=nb - timedelta(days=1)),
                    ]
                    self.new_invoice(s, acc, t + timedelta(seconds=rng.randint(2, 60)), "subscription_update", td,
                                     nb - timedelta(days=1), lines)

    def build_usage_invoices(self):
        rng = self.rng
        for (sid, cyc), q in sorted(self.billed.items()):
            s = self.subs[sid - 1]
            if s.acc.type == "internal" or cyc > date(2026, 10, 1):
                continue
            mend = tpe(next_month(cyc))
            plan = None
            for v in s.versions:
                if v["vf"] < mend and v["state"] != "trialing":
                    plan = v["plan"]
            if plan is None:
                continue
            allow = PL[plan][7] or 0
            if q <= allow:
                continue
            units = math.ceil((q - allow) / 1000)
            price = self.price_for(13, s.currency, cyc)
            unit = self.price_amt[price]
            lines = [dict(type="usage", sub=s.id, plan=13, desc=f"API calls overage ({q - allow:,} calls)", qty=units,
                          unit=unit, amount=units * unit, ps=cyc, pe=next_month(cyc) - timedelta(days=1))]
            issued = usage_issue(cyc) + timedelta(seconds=rng.randint(0, 900))
            inv = self.new_invoice(s, s.acc, issued, "usage", cyc, next_month(cyc) - timedelta(days=1), lines)

    # ------------------------------------------------------------ payments etc
    def build_payments(self):
        rng = self.rng
        self.invoices.sort(key=lambda i: (i["issued"] or i["created"], i["sub"] or 0))
        self.payments, self.refunds, self.credit_notes, self.disputes = [], [], [], []
        for idx, inv in enumerate(self.invoices, start=1):
            inv["id"] = idx
        for inv in self.invoices:
            inv["remaining"] = inv["total"]
            if inv["status"] in ("void", "draft"):
                if inv["status"] == "void":
                    inv["remaining"] = 0
                continue
            if inv["total"] <= 0:
                inv["status"] = "paid"
                inv["paid_at"] = inv["issued"]
                inv["remaining"] = 0
                continue
            issued = inv["issued"]
            acc = self.byid[inv["acc"]]
            method = "card" if inv["collection"] == "charge_automatically" else "bank_transfer"
            inv["due"] = issued + timedelta(days=30 if method == "bank_transfer" else 0)
            if method == "card":
                t = issued + timedelta(seconds=rng.randint(30, 3600))
                if inv["fail"]:
                    for off in (0, 3, 5, 7):
                        tt = t + timedelta(days=off, seconds=rng.randint(0, 7200))
                        if tt < END_T:
                            self.pay(inv, tt, "failed", method, rng.choice(["card_declined", "insufficient_funds", "expired_card"]))
                    inv["status"] = "uncollectible" if t + timedelta(days=14) < END_T else "open"
                    continue
                nfail = 0
                if rng.random() < 0.07:
                    nfail = rng.choice([1, 1, 2, 3])
                offs = [0, 3, 5, 7]
                ok = True
                for j in range(nfail):
                    tt = t + timedelta(days=offs[j], seconds=rng.randint(0, 7200))
                    if tt >= END_T:
                        ok = False
                        break
                    self.pay(inv, tt, "failed", method, rng.choice(["card_declined", "insufficient_funds", "expired_card", "processing_error"]))
                if not ok:
                    continue
                tt = t + timedelta(days=offs[nfail], seconds=rng.randint(0, 7200))
                if tt >= END_T:
                    continue
                p = self.pay(inv, tt, "succeeded", method, None)
                inv["status"], inv["paid_at"], inv["remaining"] = "paid", tt, 0
            else:
                late = rng.random()
                days = rng.uniform(3, 28) if late < 0.6 else (rng.uniform(28, 75) if late < 0.97 else 400)
                tt = issued + timedelta(days=days)
                tt = tpe(tdate(tt), rng.randint(3600 * 9, 3600 * 17) - 0)  # banking hours Taipei
                if tt >= END_T:
                    continue
                p = self.pay(inv, tt, "succeeded", method, None)
                recon = tt + timedelta(days=rng.randint(1, 6))
                inv["status"], inv["paid_at"], inv["remaining"] = "paid", recon, 0
        # credit notes, refunds, disputes
        cn_id = [0]

        def credit(inv, t, amount, reason, status="issued"):
            cn_id[0] += 1
            tax = int(round(amount * inv["tax"] / inv["total"])) if inv["total"] else 0
            cn = dict(id=cn_id[0], inv=inv["id"], acc=inv["acc"], cur=inv["cur"], amount=amount, tax=tax,
                      reason=reason, status=status, issued=t)
            self.credit_notes.append(cn)
            inv["credits"].append(cn)
            return cn

        for inv in self.invoices:
            if inv["status"] in ("void", "draft") or inv["total"] <= 0:
                continue
            succ = [p for p in inv["payments"] if p["status"] == "succeeded"]
            # immediate cancellation -> prorated credit (+ refund when paid by card)
            if inv.get("cancel_credit_at"):
                t = inv["cancel_credit_at"]
                frac = max(0.0, (inv["pe"] + timedelta(days=1) - tdate(t)).days / ((inv["pe"] - inv["ps"]).days + 1))
                amt = int(round(inv["total"] * frac))
                if amt > 0:
                    cn = credit(inv, t + timedelta(minutes=5), amt, "cancellation")
                    if succ:
                        self.refund(succ[0], cn, amt, t + timedelta(minutes=6))
                continue
            r = rng.random()
            if succ and succ[0]["method"] == "card" and r < 0.012:
                t = succ[0]["t"] + timedelta(days=rng.uniform(1, 25))
                if t < END_T:
                    cn = credit(inv, t, inv["total"], "requested_by_customer")
                    self.refund(succ[0], cn, inv["total"], t + timedelta(minutes=3))
                    succ[0]["status"] = "refunded"
                continue
            if succ and r < 0.024:
                t = succ[0]["t"] + timedelta(days=rng.uniform(5, 40))
                if t < END_T:
                    amt = int(round(inv["total"] * rng.uniform(0.1, 0.3)))
                    cn = credit(inv, t, amt, "service_credit")
                    if succ[0]["method"] == "card" and rng.random() < 0.4:
                        self.refund(succ[0], cn, amt, t + timedelta(minutes=3))
                continue
            if not succ and inv["status"] == "open" and inv["collection"] == "send_invoice" and r < 0.15:
                t = inv["issued"] + timedelta(days=rng.uniform(3, 20))
                if t < END_T:
                    credit(inv, t, int(round(inv["total"] * rng.uniform(0.05, 0.2))), "billing_error")
                continue
            if r < 0.03:
                t = inv["issued"] + timedelta(days=rng.uniform(1, 10))
                if t < END_T:
                    credit(inv, t, int(round(inv["total"] * rng.uniform(0.05, 0.3))), "billing_error", status="void")
                continue
            if succ and succ[0]["method"] == "card" and r < 0.038:
                p = succ[0]
                op = p["t"] + timedelta(days=rng.uniform(15, 75))
                if op < END_T:
                    x = rng.random()
                    st = "lost" if x < 0.42 else ("won" if x < 0.85 else "needs_response")
                    cl = op + timedelta(days=rng.uniform(20, 60)) if st != "needs_response" else None
                    if cl and cl >= END_T:
                        st, cl = "under_review", None
                    self.disputes.append(dict(id=len(self.disputes) + 1, pay=p, amount=p["amount"], cur=p["cur"],
                                              reason=rng.choice(["fraudulent", "product_not_received", "duplicate", "subscription_canceled"]),
                                              status=st, opened=op, closed=cl))
                    p["status"] = "disputed"
        # a few refunds that failed and were retried
        for rf in list(self.refunds):
            if rng.random() < 0.04:
                rf2 = dict(rf)
                rf["status"] = "failed"
                rf2["t"] = rf["t"] + timedelta(days=2)
                rf2["id"] = None
                if rf2["t"] < END_T:
                    self.refunds.append(rf2)
        for i, rf in enumerate(sorted(self.refunds, key=lambda x: x["t"]), start=1):
            rf["id"] = i

    def pay(self, inv, t, status, method, code):
        p = dict(id=len(self.payments) + 1, inv=inv["id"], acc=inv["acc"], cur=inv["cur"], amount=inv["total"],
                 method=method, status=status, code=code, t=t)
        self.payments.append(p)
        inv["payments"].append(p)
        return p

    def refund(self, p, cn, amount, t):
        if t >= END_T:
            return
        self.refunds.append(dict(id=None, pay=p["id"], cn=cn["id"], amount=amount, cur=p["cur"], status="succeeded", t=t))


def usage_issue(cyc: date) -> datetime:
    """usage statement for calendar month cyc is issued on the 2nd 10:00 Taipei of the next month"""
    return tpe(next_month(cyc) + timedelta(days=1), 10 * 3600)


# ---------------------------------------------------------------- usage generation
def last_weekday(d: date) -> date:
    x = next_month(d) - timedelta(days=1)
    while x.weekday() >= 5:
        x -= timedelta(days=1)
    return x


def hour_cum(offset_h):
    """cumulative weights over Taipei-clock hours for an account whose local offset is offset_h"""
    local = [0.15, 0.1, 0.08, 0.08, 0.1, 0.2, 0.4, 0.8, 1.3, 1.7, 1.8, 1.7, 1.4, 1.6, 1.8, 1.7, 1.5, 1.2, 0.9, 0.7, 0.55, 0.45, 0.35, 0.25]
    w = [0.0] * 24
    for lh in range(24):
        th = (lh - offset_h + 8) % 24
        w[th] = local[lh]
    cum, s = [], 0.0
    for x in w:
        s += x
        cum.append(s)
    return cum


def build_usage(world: World, out):
    """streams usage rows into `out` (callable taking a list of tab-joined lines); fills world.billed"""
    rng = random.Random(SEED + 7)
    billed = {}
    world.billed = billed
    eid = [0]
    buf = []
    cums = {o: hour_cum(o) for o in {c[4] for c in COUNTRIES}}
    hours = list(range(24))
    replay_lo = datetime(2026, 10, 19, 16, 0, 0)
    replay_hi = datetime(2026, 10, 20, 16, 0, 0)
    replay_at = datetime(2026, 10, 21, 3, 12, 0)
    cyc_issue = {}
    d = USAGE_START
    while d <= END_D:
        cyc_issue[d.replace(day=1)] = usage_issue(d.replace(day=1))
        d = next_month(d)
    cyc_list = sorted(cyc_issue)

    def emit(acc, sid, meter, qty, occ, rec, src, key):
        eid[0] += 1
        buf.append(f"{eid[0]}\t{key}\t{acc}\t{nv(sid)}\t{meter}\t{qty}\t{ts(occ)}\t{ts(rec)}\t{src}")
        if len(buf) >= 200_000:
            out(buf)
            buf.clear()

    def bill(sid, occ, rec, qty):
        c = tdate(occ).replace(day=1)
        i = cyc_list.index(c)
        while i < len(cyc_list) and rec > cyc_issue[cyc_list[i]]:
            i += 1
        if i < len(cyc_list):
            k = (sid, cyc_list[i])
            billed[k] = billed.get(k, 0) + qty

    big_batch = set()
    ents = [s for s in world.subs if s.kind == "core" and s.acc.type in ("customer", "partner") and not s.acc.is_test
            and s.versions and s.versions[-1]["plan"] == 9 and s.ended_at is None and s.paid_d and s.paid_d < date(2025, 10, 1)]
    for s in ents[:4]:
        big_batch.add(s.id)
    world.big_batch = big_batch
    print('big batch subs', sorted(big_batch), file=sys.stderr)

    for s in world.subs:
        if s.kind != "core":
            continue
        a = s.acc
        off = CINFO[a.country][4]
        cum = cums[off]
        for v in s.versions:
            if v["state"] == "paused":
                continue
            vf, vt = v["vf"], v["vt"] or END_T
            if vt <= tpe(USAGE_START) or vf >= END_T:
                continue
            plan = v["plan"]
            allow = PL[plan][7] or 1_000_000
            monthly = allow * s.usage_factor * (0.35 if v["state"] == "trialing" else 1.0)
            if a.type == "internal":
                monthly = 40_000_000 if "Load" in a.name else 3_000_000
            if a.type == "sandbox":
                monthly *= 2.5
            if a.parent is not None and world.byid[a.root].name == "Perf Bench Group":
                monthly = 150_000_000
            nev_base = {1: 1.4, 2: 2.4, 3: 4.0, 4: 7.0}.get(PL[plan][6] or 2, 2.4)
            billable = v["state"] in ("active", "past_due") and a.type != "internal"
            d0 = max(tdate(vf), USAGE_START)
            d1 = min(tdate(vt - timedelta(seconds=1)), END_D)
            d = d0
            while d <= d1:
                wk = 1.0 if d.weekday() < 5 else 0.35
                daily = monthly / 30.4 * wk * math.exp(rng.gauss(0, 0.3))
                n = max(1, int(nev_base * wk * (0.6 + rng.random() * 0.8) + 0.5))
                base_t = tpe(d)
                per = max(1, int(daily / n))
                for _ in range(n):
                    h = rng.choices(hours, cum_weights=cum)[0]
                    occ = base_t + timedelta(seconds=h * 3600 + rng.randint(0, 3599))
                    if occ < vf or occ >= vt:
                        continue
                    q = max(1, int(per * (0.5 + rng.random())))
                    if a.offline and rng.random() < 0.4:
                        rec, src = occ + timedelta(seconds=rng.randint(86400, 86400 * 9)), "batch_import"
                    elif rng.random() < 0.005:
                        rec, src = occ + timedelta(seconds=rng.randint(86400, 86400 * 4)), "batch_import"
                    else:
                        rec, src = occ + timedelta(seconds=rng.randint(1, 30)), "sdk"
                    if rec >= END_T:
                        continue  # not yet received at extraction
                    key = f"{a.id:05d}-{rng.getrandbits(48):012x}"
                    emit(a.id, s.id, "api_calls", q, occ, rec, src, key)
                    if billable:
                        bill(s.id, occ, rec, q)
                    if rng.random() < 0.012:
                        r2 = rec + timedelta(seconds=rng.randint(1, 7200))
                        if r2 < END_T:
                            emit(a.id, s.id, "api_calls", q, occ, r2, src, key)
                    if replay_lo <= occ < replay_hi and a.id % 3 == 0:
                        emit(a.id, s.id, "api_calls", q, occ, replay_at + timedelta(seconds=rng.randint(0, 5400)), "replay", key)
                    if rng.random() < 0.08:
                        emit(a.id, s.id, "webhook_deliveries", max(1, q // 20), occ,
                             occ + timedelta(seconds=rng.randint(1, 5)), "sdk", f"{a.id:05d}-{rng.getrandbits(48):012x}")
                # month-end reconciliation batch for a few enterprise tenants (Taipei 00:30-07:30, last weekday)
                if s.id in big_batch and billable and d == last_weekday(d):
                    for j in range(30):
                        occ = base_t + timedelta(seconds=1800 + j * 840 + rng.randint(0, 600))
                        if occ < vf or occ >= vt:
                            continue
                        q = int(allow * 0.0215 * (0.8 + rng.random() * 0.4))
                        rec = occ + timedelta(seconds=rng.randint(1, 30))
                        key = f"{a.id:05d}-{rng.getrandbits(48):012x}"
                        emit(a.id, s.id, "api_calls", q, occ, rec, "sdk", key)
                        bill(s.id, occ, rec, q)
                d += timedelta(days=1)
    # internal load test: 2026-10-14 16:00-23:59 UTC (= Taipei Oct 15 morning)
    lt = next(a for a in world.accounts if a.name == "Lumen Cloud – Load Testing")
    lts = next(s for s in lt.subs if s.kind == "core")
    for j in range(4000):
        occ = datetime(2026, 10, 14, 16, 0, 0) + timedelta(seconds=rng.randint(0, 8 * 3600 - 1))
        key = f"{lt.id:05d}-{rng.getrandbits(48):012x}"
        emit(lt.id, lts.id, "api_calls", rng.randint(40_000, 80_000), occ, occ + timedelta(seconds=2), "sdk", key)
    if buf:
        out(buf)
    return eid[0]


# ---------------------------------------------------------------- load
def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    admin = args[0] if args else "postgresql://dev:dev@localhost/postgres"
    if "--schema-out" in sys.argv:
        path = sys.argv[sys.argv.index("--schema-out") + 1]
        with open(path, "w") as f:
            f.write("-- saas_mock schema (DDL only)\n" + DDL.strip() + "\n" + POST_DDL.strip() + "\n")
        return
    w = World()
    w.build_prices()
    w.build_fx()
    w.build_accounts()
    w.build_subscriptions()

    with psycopg.connect(admin, autocommit=True) as c:
        c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='saas_mock' AND pid<>pg_backend_pid()")
        c.execute("DROP DATABASE IF EXISTS saas_mock")
        c.execute("CREATE DATABASE saas_mock")
    dsn = admin.rsplit("/", 1)[0] + "/saas_mock"
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        cur.execute(DDL)

        def copy(table, cols, rows):
            with cur.copy(f"COPY {table} ({cols}) FROM STDIN") as cp:
                cp.write("\n".join(rows) + "\n")

        # usage first (fills billed usage)
        n_usage = build_usage(w, lambda b: copy("usage_events", "event_id,idempotency_key,account_id,subscription_id,meter,quantity,occurred_at,received_at,source", b))
        w.build_invoices()
        w.build_usage_invoices()
        w.build_payments()
        # account status per CRM
        for a in w.accounts:
            cores = [s for s in a.subs if s.kind == "core"]
            if not cores:
                a.status = "prospect"
                continue
            live = [s for s in cores if s.ended_at is None]
            paid = [s for s in cores if s.paid_d]
            if live:
                st = live[-1].versions[-1]["state"]
                a.status = "trial" if st == "trialing" and not any(s.ended_at for s in paid) else "active"
                if st == "paused" and w.rng.random() < 0.35:
                    a.status = "churned"
                    a.churned_at = tdate(live[-1].versions[-1]["vf"]) + timedelta(days=w.rng.randint(0, 5))
            elif paid:
                a.status = "churned"
                req = max(s.canceled_at for s in paid)
                a.churned_at = tdate(req) + timedelta(days=w.rng.randint(0, 10))
            else:
                a.status = "prospect"
        copy("currencies", "currency_code,currency_name,exponent", [f"{c}\t{n}\t{e}" for c, n, e in CURRENCIES])
        copy("fx_rates", "rate_date,quote_currency,rate,rate_type", [f"{d}\t{c}\t{r}\t{t}" for d, c, r, t in w.fx_rows])
        # accounts must be inserted parents first
        rows = []
        for a in sorted(w.accounts, key=lambda a: (a.parent is not None, a.id)):
            pass
        order = []
        seen = set()

        def visit(a):
            if a.id in seen:
                return
            if a.parent:
                visit(w.byid[a.parent])
            seen.add(a.id)
            order.append(a)
        for a in w.accounts:
            visit(a)
        for a in order:
            rows.append("\t".join([str(a.id), a.name, nv(a.parent), a.type, "t" if a.is_test else "f", a.country,
                                   CINFO[a.country][1], nv(a.segment), a.billing_email, "t" if a.bill_to_parent else "f",
                                   a.status, ds(a.churned_at), ts(a.created)]))
        copy("accounts", "account_id,account_name,parent_account_id,account_type,is_test,country,region,segment,billing_email,bill_to_parent,status,churned_at,created_at", rows)
        copy("plans", "plan_id,plan_code,plan_name,product_line,billing_interval,interval_count,tier_rank,included_units,is_active",
             ["\t".join([str(p[0]), p[1], p[2], p[3], p[4], str(p[5]), nv(p[6]), nv(p[7]), "t" if p[8] else "f"]) for p in PLANS])
        copy("plan_prices", "price_id,plan_id,currency,unit_amount,version,valid_from,valid_to",
             ["\t".join([str(p[0]), str(p[1]), p[2], str(p[3]), str(p[4]), ds(p[5]), ds(p[6])]) for p in w.prices])
        copy("coupons", "coupon_id,code,percent_off,duration,duration_months",
             ["\t".join([str(c[0]), c[1], str(c[2]), c[3], nv(c[4])]) for c in COUPONS])
        rows, vrows = [], []
        vid = 0
        for s in w.subs:
            last = s.versions[-1]
            # status at extraction
            if s.ended_at and s.ended_at <= END_T:
                status = "canceled"
            else:
                status = last["state"]
            cps = cpe = None
            done = [p for p in s.periods if p["kind"] == "cycle"]
            if done:
                cps, cpe = tpe(done[-1]["b"]), tpe(done[-1]["nb"])
            rows.append("\t".join([str(s.id), str(s.acc.id), str(last["plan"]), str(last["qty"]), s.currency, status,
                                   s.collection, nv(s.coupon), f"{s.legacy_mrr:.2f}", ts(s.created), ts(s.trial_start),
                                   ts(s.trial_end), ts(cps), ts(cpe), "t" if s.cancel_at_period_end else "f",
                                   ts(s.canceled_at), ts(s.ended_at), nv(s.cancel_reason)]))
            for v in s.versions:
                vid += 1
                vrows.append("\t".join([str(vid), str(s.id), ts(v["vf"]), ts(v["vt"]), str(v["plan"]), str(v["price"]),
                                        str(v["qty"]), nv(v["override"]), f"{v['disc']:.2f}", v["state"], v["reason"]]))
        copy("subscriptions", "subscription_id,account_id,plan_id,quantity,currency,status,collection_method,coupon_id,mrr,created_at,trial_start,trial_end,current_period_start,current_period_end,cancel_at_period_end,canceled_at,ended_at,cancel_reason", rows)
        copy("subscription_versions", "version_id,subscription_id,valid_from,valid_to,plan_id,price_id,quantity,unit_amount_override,discount_pct,state,change_reason", vrows)
        rows, lrows = [], []
        lid = 0
        yr_seq = {}
        for inv in w.invoices:
            y = tdate(inv["issued"] or inv["created"]).year
            yr_seq[y] = yr_seq.get(y, 0) + 1
            num = f"LC-{y}-{yr_seq[y]:06d}" if inv["status"] != "draft" else f"DRAFT-{inv['id']}"
            rows.append("\t".join([str(inv["id"]), num, str(inv["acc"]), nv(inv["sub"]), inv["cur"], inv["status"],
                                   inv["reason"], ts(inv["created"]), ts(inv["issued"]), ts(inv.get("due")), ds(inv["ps"]),
                                   ds(inv["pe"]), str(inv["subtotal"]), str(inv["tax"]), str(inv["total"]),
                                   str(inv["remaining"]), ts(inv["paid_at"]), ts(inv["voided"])]))
            for l in inv["lines"]:
                lid += 1
                lrows.append("\t".join([str(lid), str(inv["id"]), l["type"], nv(l["sub"]), nv(l["plan"]), l["desc"],
                                        nv(l["qty"]), nv(l["unit"]), str(l["amount"]), ds(l["ps"]), ds(l["pe"])]))
        copy("invoices", "invoice_id,invoice_number,account_id,subscription_id,currency,status,billing_reason,created_at,issued_at,due_at,period_start,period_end,subtotal,tax_amount,total,amount_remaining,paid_at,voided_at", rows)
        copy("invoice_lines", "line_id,invoice_id,line_type,subscription_id,plan_id,description,quantity,unit_amount,amount,period_start,period_end", lrows)
        copy("credit_notes", "credit_note_id,invoice_id,account_id,currency,amount,tax_amount,reason,status,issued_at",
             ["\t".join([str(c["id"]), str(c["inv"]), str(c["acc"]), c["cur"], str(c["amount"]), str(c["tax"]), c["reason"],
                         c["status"], ts(c["issued"])]) for c in w.credit_notes])
        copy("payments", "payment_id,invoice_id,account_id,currency,amount,method,status,failure_code,attempted_at",
             ["\t".join([str(p["id"]), str(p["inv"]), str(p["acc"]), p["cur"], str(p["amount"]), p["method"], p["status"],
                         nv(p["code"]), ts(p["t"])]) for p in w.payments])
        copy("refunds", "refund_id,payment_id,credit_note_id,amount,currency,status,created_at",
             ["\t".join([str(r["id"]), str(r["pay"]), nv(r["cn"]), str(r["amount"]), r["cur"], r["status"], ts(r["t"])])
              for r in sorted(w.refunds, key=lambda x: x["id"])])
        copy("disputes", "dispute_id,payment_id,amount,currency,reason,status,opened_at,closed_at",
             ["\t".join([str(d["id"]), str(d["pay"]["id"]), str(d["amount"]), d["cur"], d["reason"], d["status"],
                         ts(d["opened"]), ts(d["closed"])]) for d in w.disputes])
        cur.execute(POST_DDL)
        conn.commit()
        cur.execute("ANALYZE")
        for t in ("accounts", "plans", "plan_prices", "coupons", "subscriptions", "subscription_versions", "invoices",
                  "invoice_lines", "credit_notes", "payments", "refunds", "disputes", "fx_rates", "usage_events"):
            print(t, cur.execute(f"SELECT count(*) FROM {t}").fetchone()[0])


if __name__ == "__main__":
    main()

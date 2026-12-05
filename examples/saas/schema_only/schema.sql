-- saas_mock schema (DDL only)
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

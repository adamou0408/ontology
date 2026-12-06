-- Source B 銷售與 CRM 系統（SQLite: sales.db）DDL only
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
CREATE INDEX ix_inv_date ON 發票(發票日期);
CREATE INDEX ix_inv_cust ON 發票(客戶編號);
CREATE INDEX ix_ship_order ON 出貨單(訂單號碼);
CREATE INDEX ix_opp_owner ON crm_opportunity(owner_id);

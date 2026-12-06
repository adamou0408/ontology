-- Source B 理賠系統（PostgreSQL: insure_claims）DDL only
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
CREATE INDEX ix_hdr_pol ON clm_hdr(pol_no);
CREATE INDEX ix_rsv_clm ON clm_rsv_hist(clm_no, rsv_dt, rsv_seq);
CREATE INDEX ix_pay_clm ON clm_pay(clm_no);
CREATE INDEX ix_rcv_clm ON clm_rcv(clm_no);

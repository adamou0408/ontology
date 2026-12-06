-- Source A 總帳與財報系統（PostgreSQL: fin_gl）DDL only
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
CREATE INDEX ix_jl_acct ON je_line(acct_no);
CREATE INDEX ix_jh_dt ON je_hdr(je_dt);

-- 宏鈞精密 工廠 MES / QMS 結構（只有 DDL，沒有資料）
-- 兩個 SQLite 資料庫：mes.db、qms.db

-- ===================== mes.db =====================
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

-- ===================== qms.db =====================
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

-- erp_mock：鼎新代號式命名的 ERP 抄寫庫（PostgreSQL，虛構 mock）。只有結構，沒有資料與計算規則。
-- 日期欄位是 'YYYYMMDD' 字串（CHAR(8)）。單據以（單別, 單號）為鍵；單身多一個序號。

-- 基本資料
CREATE TABLE cmsrg (            -- 地區
	rg001 VARCHAR(4) NOT NULL,  -- 地區代號
	rg002 VARCHAR(20),          -- 地區名稱
	PRIMARY KEY (rg001)
);

CREATE TABLE cmsmv (            -- 業務員
	mv001 VARCHAR(10) NOT NULL, -- 業務員代號
	mv002 VARCHAR(20),          -- 姓名
	mv004 VARCHAR(10),          -- 組別
	PRIMARY KEY (mv001)
);

CREATE TABLE copma (            -- 客戶
	ma001 VARCHAR(10) NOT NULL, -- 客戶代號
	ma002 VARCHAR(40),          -- 客戶簡稱
	ma005 VARCHAR(10),          -- 負責業務員 → cmsmv.mv001
	ma017 CHAR(1),              -- 客戶類型
	ma018 VARCHAR(4),           -- 地區 → cmsrg.rg001
	ma019 CHAR(1),              -- 有效碼
	ma031 NUMERIC(4, 0),        -- 收款天數
	create_date CHAR(8),        -- 建檔日期
	PRIMARY KEY (ma001)
);

CREATE TABLE invmb (            -- 品號
	mb001 VARCHAR(20) NOT NULL, -- 品號
	mb002 VARCHAR(40),          -- 品名
	mb005 VARCHAR(6),           -- 類別
	mb047 NUMERIC(12, 2),       -- 標準售價
	PRIMARY KEY (mb001)
);

-- 訂單
CREATE TABLE coptc (            -- 訂單單頭
	tc001 VARCHAR(4) NOT NULL,  -- 單別
	tc002 VARCHAR(11) NOT NULL, -- 單號
	tc003 CHAR(8),              -- 訂單日期
	tc004 VARCHAR(10),          -- 客戶代號
	tc006 VARCHAR(10),          -- 業務員
	tc027 CHAR(1),              -- 確認碼
	tc029 NUMERIC(14, 2),       -- 訂單金額
	tc030 NUMERIC(14, 2),       -- 訂單稅額
	PRIMARY KEY (tc001, tc002)
);

CREATE TABLE coptd (            -- 訂單單身
	td001 VARCHAR(4) NOT NULL,  -- 單別
	td002 VARCHAR(11) NOT NULL, -- 單號
	td003 VARCHAR(4) NOT NULL,  -- 序號
	td004 VARCHAR(20),          -- 品號
	td008 NUMERIC(12, 0),       -- 訂單數量
	td009 NUMERIC(12, 0),       -- 已交數量
	td011 NUMERIC(12, 2),       -- 單價
	td012 NUMERIC(14, 2),       -- 金額
	td016 CHAR(1),              -- 結案碼
	PRIMARY KEY (td001, td002, td003)
);

-- 銷貨與銷退
CREATE TABLE coptg (            -- 銷貨單頭
	tg001 VARCHAR(4) NOT NULL,  -- 單別
	tg002 VARCHAR(11) NOT NULL, -- 單號
	tg003 CHAR(8),              -- 銷貨日期
	tg004 VARCHAR(10),          -- 客戶代號
	tg023 CHAR(1),              -- 確認碼
	tg045 NUMERIC(14, 2),       -- 本幣銷貨金額
	tg046 NUMERIC(14, 2),       -- 本幣稅額
	PRIMARY KEY (tg001, tg002)
);

CREATE TABLE copth (            -- 銷貨單身
	th001 VARCHAR(4) NOT NULL,  -- 單別
	th002 VARCHAR(11) NOT NULL, -- 單號
	th003 VARCHAR(4) NOT NULL,  -- 序號
	th004 VARCHAR(20),          -- 品號
	th008 NUMERIC(12, 0),       -- 數量
	th012 NUMERIC(14, 2),       -- 金額
	th014 VARCHAR(4),           -- 訂單單別
	th015 VARCHAR(11),          -- 訂單單號
	th016 VARCHAR(4),           -- 訂單序號
	PRIMARY KEY (th001, th002, th003)
);

CREATE TABLE copti (            -- 銷退單
	ti001 VARCHAR(4) NOT NULL,  -- 單別
	ti002 VARCHAR(11) NOT NULL, -- 單號
	ti003 CHAR(8),              -- 銷退日期
	ti004 VARCHAR(10),          -- 客戶代號
	ti005 VARCHAR(4),           -- 原銷貨單別
	ti006 VARCHAR(11),          -- 原銷貨單號
	ti019 CHAR(1),              -- 確認碼
	ti010 NUMERIC(14, 2),       -- 銷退金額
	PRIMARY KEY (ti001, ti002)
);

-- 應收與收款
CREATE TABLE acrta (            -- 結帳單頭
	ta001 VARCHAR(4) NOT NULL,  -- 單別
	ta002 VARCHAR(11) NOT NULL, -- 單號
	ta003 CHAR(8),              -- 結帳日期
	ta004 VARCHAR(10),          -- 客戶代號
	ta020 CHAR(1),              -- 確認碼
	ta029 NUMERIC(14, 2),       -- 應收金額
	ta031 NUMERIC(14, 2),       -- 已沖金額
	PRIMARY KEY (ta001, ta002)
);

CREATE TABLE acrtb (            -- 結帳單身
	tb001 VARCHAR(4) NOT NULL,  -- 單別
	tb002 VARCHAR(11) NOT NULL, -- 單號
	tb003 VARCHAR(4) NOT NULL,  -- 序號
	tb005 VARCHAR(4),           -- 來源單別
	tb006 VARCHAR(11),          -- 來源單號
	tb009 NUMERIC(14, 2),       -- 金額
	PRIMARY KEY (tb001, tb002, tb003)
);

CREATE TABLE acrtk (            -- 收款單頭
	tk001 VARCHAR(4) NOT NULL,  -- 單別
	tk002 VARCHAR(11) NOT NULL, -- 單號
	tk003 CHAR(8),              -- 收款日期
	tk004 VARCHAR(10),          -- 客戶代號
	tk020 CHAR(1),              -- 確認碼
	tk019 NUMERIC(14, 2),       -- 收款金額
	PRIMARY KEY (tk001, tk002)
);

CREATE TABLE acrtl (            -- 收款沖銷明細
	tl001 VARCHAR(4) NOT NULL,  -- 單別
	tl002 VARCHAR(11) NOT NULL, -- 單號
	tl003 VARCHAR(4) NOT NULL,  -- 序號
	tl005 VARCHAR(4),           -- 沖銷結帳單別
	tl006 VARCHAR(11),          -- 沖銷結帳單號
	tl007 NUMERIC(14, 2),       -- 沖銷金額
	PRIMARY KEY (tl001, tl002, tl003)
);

-- Source A 核心保單系統（SQLite: policy.db）DDL only
CREATE TABLE 險種 (
  險種代碼 TEXT PRIMARY KEY,
  險種名稱 TEXT NOT NULL,
  商品別 TEXT NOT NULL,
  強制險註記 TEXT NOT NULL,
  附加險註記 TEXT NOT NULL
);
CREATE TABLE 業務員 (
  業務員代號 TEXT PRIMARY KEY,
  姓名 TEXT NOT NULL,
  通路 TEXT NOT NULL,
  所屬單位 TEXT,
  到職日 TEXT,
  離職日 TEXT
);
CREATE TABLE 被保險人 (
  被保險人編號 TEXT PRIMARY KEY,
  姓名 TEXT NOT NULL,
  身分別 TEXT NOT NULL,
  性別 TEXT,
  出生日期 TEXT,
  縣市 TEXT
);
CREATE TABLE 保單 (
  保單號碼 TEXT PRIMARY KEY,
  商品別 TEXT NOT NULL,
  被保險人編號 TEXT NOT NULL REFERENCES 被保險人,
  業務員代號 TEXT NOT NULL REFERENCES 業務員,
  建檔來源 TEXT NOT NULL,
  簽單日 TEXT NOT NULL,
  生效日 TEXT NOT NULL,
  到期日 TEXT NOT NULL,
  保單狀態 TEXT NOT NULL,
  退保日 TEXT,
  共保註記 TEXT NOT NULL,
  本公司承保比例 INTEGER NOT NULL,
  總保費 INTEGER NOT NULL,
  前保單號碼 TEXT,
  車牌號碼 TEXT,
  標的縣市 TEXT
);
CREATE TABLE 保單險種 (
  保單號碼 TEXT NOT NULL REFERENCES 保單,
  險種代碼 TEXT NOT NULL REFERENCES 險種,
  保險金額 INTEGER NOT NULL,
  簽單保費 INTEGER NOT NULL,
  PRIMARY KEY (保單號碼, 險種代碼)
);
CREATE TABLE 批改 (
  批改單號 TEXT PRIMARY KEY,
  保單號碼 TEXT NOT NULL REFERENCES 保單,
  批改類別 TEXT NOT NULL,
  險種代碼 TEXT NOT NULL REFERENCES 險種,
  批改生效日 TEXT NOT NULL,
  批改簽單日 TEXT NOT NULL,
  批改保費 INTEGER NOT NULL,
  批改說明 TEXT
);
CREATE TABLE 保費收款 (
  收款單號 TEXT PRIMARY KEY,
  保單號碼 TEXT NOT NULL REFERENCES 保單,
  批改單號 TEXT,
  收付日 TEXT NOT NULL,
  收付金額 INTEGER NOT NULL,
  收付方式 TEXT
);
CREATE TABLE 再保合約 (
  合約年度 INTEGER NOT NULL,
  險種代碼 TEXT NOT NULL REFERENCES 險種,
  自留比例 INTEGER NOT NULL,
  分出方式 TEXT NOT NULL,
  PRIMARY KEY (合約年度, 險種代碼)
);
CREATE INDEX ix_保單_簽單日 ON 保單(簽單日);
CREATE INDEX ix_批改_保單 ON 批改(保單號碼);

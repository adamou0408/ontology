# INBOX

> 使用者的原話與零散想法先放這裡，不必整理、不必完整。
> 只增不改。`inbox-triage` 分類後在行尾標記去向，例如 `→ H-003`、`→ OQ-012`、`→ 併入 H-001 規則 R2`、`→ 不做（D-009）`。

## 未分類

- 2026-12-05 使用者：「幫我探索ontology的定義，我想解決ai不懂專業領域的問題。」→ 已產出 docs/what-is-ontology.md；目標待寫成 H-001
- 2026-12-05 使用者：「flywheel 安裝起來 並引導我怎麼完成這個專案」→ D-001
- 2026-12-05 使用者：「先用預設」→ OQ-001 答案欄
- 2026-12-05 使用者：「我想做協助ai理解專業領域的題目」→ H-001（產品是通用方法，不綁單一領域）
- 2026-12-05 使用者：「我是數據部門，想讓數據應用轉型，讓ai都懂。1. 手邊沒有，需要mock。2. b 3. ai 調用欄位的方式跟人理解的不一樣」→ H-001 改寫、OQ-005/006 answered、D-002
- 2026-12-05 使用者：「1. R1、R3、R4 最常見，但全部都是有遇到 2. 都對 3. 沒有，開始建」→ H-001 R1–R6 確認；建 mock、驗收題、概念卡
- 2026-12-05 使用者：「我想在設定一下定位 1. 最後的接口會是mcp server 2. 希望用python做技術棧，用到修飾符，各種關聯的技巧，讓程式的關聯緊密且ssot，比較不會出錯 3. 整個semantic 的建立，會從mcp server 讓ai 分析資料填空來做到crud 這個semantic。 4. 專案要能重複使用，讓每個agent 對掛上了這個mcp 就可以知道語意層，就可以理解原生系統的api，database，資料解讀等等應用。」→ 變更分流：方向變，D-005、H-002、docs/architecture.md
- 2026-12-05 使用者：「1. 要核可 2. 我們用postgresql 3. 要 4. 元模型與語意內容的關係是？ 5. 那若action 跟api有關，或者action 是查sql 語法，或者action 要設計的那個環節執行呢？ 6. 加上一個功能是寫sql function，並且有sql function pool，然後規定每個sql function（fn）的output可以distinct 後接到其他fn 的input，達到輸入第一個fn的input 就可以fanout 後面的所有fn 的 dataframe。」→ OQ-009/010/011 answered、D-007；4、5 回答於 architecture 3.5、3.6；6 → H-003
- 2026-12-05 使用者：「7. 如此可以做到跨db 的function 可以一連串查找」→ H-003 R7、architecture 3.7 跨資料庫段落、OQ-014
- 2026-12-05 使用者：「編號一樣，其他照預設 那有同義詞的功能嗎？ 以及不同agent的semantic 是可以merge的嗎？ 或者可以移除？」→ OQ-012/013/014 answered；architecture 3.8、3.9；H-002 R6–R8；OQ-015
- 2026-12-05 使用者：「那語意層的資料累積來源有哪些可能呢?」→ architecture 3.10、D-011、OQ-016

## 已分類

- 

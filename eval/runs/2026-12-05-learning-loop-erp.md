# 學習迴圈一輪：ERP core 語意包（依 L 題組回饋）

> 日期 2026-12-05。身分：資料部門（草稿 `analyst`；核可 `steward1`、`steward2`）。全部經 MCP（propose／update／approve），沒有直接改 YAML。
> 輸入：上一輪 L 題組（`eval/holdout4.yaml`，從此不再是保留題）的回饋。量測工具：scratchpad 的 `ctx.py`（同一個 MCP session 逐題呼叫 `context`）。
> 結果：13 個詞全部對到預定物件；20 題 L 題預定物件在 `context` 的「最可能」都在前 2 名（19 題第 1 名）。驗收題 35/35，`fly check --fast` 通過，待核可 0。

## 回饋 → 變更 → 證據

| # | 回饋 | 變更（id，種類，動作） | 證據 |
| --- | --- | --- | --- |
| 1 | 真的進到公司帳戶 → receipts | `receipts`（metric，update）：加同義詞 進到公司帳戶、進帳、實際進帳 | L03 改成完整命中，第 1 名（原本沒命中，目錄第 16） |
| 1 | 過了約定付款日還沒付的錢、拖款超過90天 → overdue_ar | `overdue_ar`（metric，update）：加 過了約定付款日、超過約定付款日、拖款；not_ 加「依拖欠時間分區間是帳齡」 | L05、L20 完整命中，第 1 名（原本目錄第 16、15） |
| 1 | 拖欠時間／拖欠 → ar_aging | `ar_aging`（concept，update）：加 拖欠時間、拖欠多久、拖欠天數、拖欠；not_ 加「拖款超過 90 天／過了約定付款日是逾期」 | 「拖欠」「拖欠時間」完整命中；「拖款超過90天」仍指 overdue_ar 第 1 |
| 1, 3 | 幾張單／張數；需要訂單張數指標 | **新增** `order_count`（metric，propose）：已確認一般訂單 220 的張數，單頭一列算 1，排除關係企業；同義詞 訂單數、接單張數、張數、接了幾張、接了幾張單、幾張訂單 | `compute(order_count, period=202610)` = **231** = L06 gold；L06 完整命中第 1 |
| 1 | 一張訂單多大 → avg_order_amount | `avg_order_amount`（metric，update）：加 一張訂單多大、平均一張訂單、一張單多大 | L09 完整命中第 1 |
| 1 | 新開始跟我們做生意 → new_customer | `new_customer`（concept，update）：加 開始跟我們做生意、新開始做生意、新開始往來 | L10 完整命中第 1（原本目錄第 12） |
| 1 | 接了但還沒出貨 → unshipped_order | `unshipped_order`（concept，update）：加 接了但還沒出貨、還沒出貨的單 | L18 完整命中，第 2（第 1 是同題也要用的 unshipped_amount）；原本第 3 |
| 1 | 買最多、東西總共賣出去多少錢 → revenue | `revenue`（metric，update）：加 賣出去、買最多 | L01、L19 改成完整命中第 1；「買最多」原本目錄第 18 |
| 1 | 錢大概收回來幾成 → ar_collection_rate | `ar_collection_rate`（metric，update）：加 收回來幾成、收回幾成 | L08 完整命中第 1 |
| 1, 2 | 完全沒跟我們買過東西／沒跟我們買東西的客人；「有幾個客人」慣例 | `trading_customer`（concept，update）：定義開頭寫慣例「問『有幾個客人／幾家客戶』預設就數這個（題目另有說明除外）」並定義「沒跟我們買過東西的客人」；not_ 加兩條；examples 加 L07 型的正反例；同義詞加 幾個客人、沒跟我們買過東西、沒跟我們買東西、沒買過東西的客人 | 目錄那一行的開頭就是慣例；L07 完整命中第 1（原本目錄第 19）；照例子寫的 SQL 得 **52** = L07 gold |
| 3 | 退貨率 | **新增** `return_rate`（concept，propose）：銷退金額 ÷ 出貨金額（不扣銷退）× 100；計算方式 `compute(metric=returns_amount, ratio_to=gross_shipments)`；沒指定位數就取小數 2 位；uses returns_amount、gross_shipments | L16 完整命中第 1；一次 compute（group_by month，fill_zero）就拿到 numerator＝退貨金額、denominator＝銷售金額、比率（見下方 L16） |
| 4 | 數字不變 | 沒有改任何 SQL。核可時沒有要求 `accept_change`（口徑沒變） | 每次核可重跑受影響的題目：revenue 15/15、receipts 4/4、overdue_ar 3/3、new_customer 3/3、unshipped_order 2/2；其他 0 題受影響；最後 `evaluate` 35/35 |

每個物件都由 `steward1`、`steward2` 各核可一次（作者是 `analyst`）。`order_count`、`ar_aging` 第一版核可後又改了一次同義詞（下面「第二輪」），`return_rate` 也補了一次例子，都重新走完兩人核可。

**第二輪調整（看了第一輪結果才改）**
- `order_count` 拿掉「幾張單」：L18「哪幾張單接了但還沒出貨」會完整命中它，把 order_count 排到第 1。改成「接了幾張單」「幾張訂單」之後，單獨的「幾張單」仍由部分命中排第 1，L18 的 unshipped_order 從第 3 升到第 2。
- `ar_aging` 加單獨的「拖欠」（回饋有列）。風險：「拖欠超過 90 天」會被導到帳齡；已在兩邊的 not_ 寫清楚分界（拖欠時間＝帳齡，拖款／過了約定付款日＝逾期）。

## context 對 13 個詞的命中（前 → 後）

格式：完整命中與否／在「最可能」的名次／在目錄的名次。原本沒有任何命中時，目錄是照字母排，名次沒有意義（例如「拖欠」第 2）。

| 詞 | 預定物件 | 前 | 後 |
| --- | --- | --- | --- |
| 真的進到公司帳戶 | receipts | 否／—／16 | 是／1／1 |
| 過了約定付款日還沒付的錢 | overdue_ar | 否／—／15 | 是／1／1 |
| 幾張單 | order_count（新） | 否／—／—（物件不存在；只部分命中 order_intake） | 否（部分命中）／1／1 |
| 張數 | order_count（新） | 否／—／— | 是／1／1 |
| 完全沒跟我們買過東西 | trading_customer | 否／—／19 | 是／1／1 |
| 沒跟我們買東西的客人 | trading_customer | 否／—／19 | 是／1／1 |
| 一張訂單多大 | avg_order_amount | 否／—／7 | 是／1／1 |
| 新開始跟我們做生意 | new_customer | 否／—／12 | 是／1／1 |
| 拖欠時間 | ar_aging | 否／—／2 | 是／1／1 |
| 拖欠 | ar_aging | 否／—／2 | 是／1／1 |
| 退貨率 | return_rate（新） | 否／—／—（只部分命中 returns_amount） | 是／1／1 |
| 接了但還沒出貨 | unshipped_order | 否／1／1 | 是／1／1 |
| 買最多 | revenue | 否／—／18 | 是／1／1 |
| 拖款超過90天 | overdue_ar | 否／2／2 | 是／1／1 |
| 東西總共賣出去多少錢 | revenue | 否／1／1 | 是／1／1 |
| 錢大概收回來幾成 | ar_collection_rate | 否／1／1 | 是／1／1 |

L 題整題問句：預定物件在「最可能」的第 1 名，從 12 題變成 19 題。剩下的 L18 是第 2 名（同分時依 id 排序，第 1 是同題要用的 unshipped_amount）。
有副作用：L04、L20 的「最可能」第 2 名多了 trading_customer（問句裡有「客人」，部分命中新的同義詞）。預定物件仍是第 1 名。

## compute 重現 gold（`score_rows.py eval/holdout4.yaml`）

| 題 | 路徑 | 答案 | 計分 |
| --- | --- | --- | --- |
| L06 | `compute(order_count, period=202610)` | 231 | 對 |
| L07 | query（照 trading_customer 新例子寫的 SQL） | 52 | 對 |
| L16 | `compute(returns_amount, ratio_to=gross_shipments, period=202606..202611, group_by=[month], fill_zero=true)` | 金額兩欄和 gold 完全相同；退貨率取 2 位（0.84、1.56、5.01、2.38、7.05、4.54） | **錯**：gold 只取 1 位（0.8、1.6…），差距超過 0.5% |
| L16 | 同上，退貨率取 1 位 | 0.8、1.6、5.0、2.4、7.0、4.5 | 對 |

L16 跟 gold 不一致只差在進位位數：回饋第 3 項要求「沒指定就取 2 位」，但 holdout4 的 gold 是 `ROUND(…, 1)`，題目本身沒指定位數。**需要 lead 決定**：要嘛把 holdout4 L16 的 gold 改成 `ROUND(…, 2)`，要嘛把慣例改成 1 位。這一輪沒有改題目檔。

## 刻意沒改的東西

| 物件／項目 | 原因 |
| --- | --- |
| 客戶數指標（customer count metric） | 不適合做成 compute 指標。「有幾個客人」這類問題是集合條件（往來中、排除關係企業，再加 NOT EXISTS 某期間有沒有銷貨）；compute 做不了集合相減，做一個 count_distinct 指標反而會讓人用「有買的客戶數」去回答「往來中客戶數」，跟慣例衝突。改成把慣例與 COUNT 的寫法放進 `trading_customer` 的定義和例子（L07 照例子得 52，對）。 |
| `order_intake` | 不改。它的例子本來就寫 COUNT(*)，加了 order_count 之後「幾張」都完整命中 order_count。 |
| `inactive_customer` | 不改。「沒買東西的客人」容易誤用到它，但這條提醒已經寫在 trading_customer 的 not_（作答的模型會看到這邊）。 |
| `overdue_ar` 定義裡的「帳齡區間：1–30、31–60、60 天以上」 | 不在這次回饋範圍。它和 ar_aging 的帳齡用詞會打架（ablation README 記的 L15 錯誤原因就是帳齡起算日），建議下一輪處理。 |
| 驗收題 `eval/questions.yaml` | 受保護，沒改。新的 `order_count`、`return_rate` 以及 `trading_customer`、`ar_aging`、`avg_order_amount`、`ar_collection_rate` 目前**沒有任何驗收題用到**（核可時重跑 0 題）。這次改的只是同義詞與說明，不影響關卡，但這些物件以後改 SQL 時沒有東西擋。建議 lead 從 L06、L07、L09、L15、L16 挑題加進驗收題。 |
| 單獨的「客人」當同義詞 | 不加。L02、L12 這類應收題問句也有「客人」，加了會把含關係企業的應收題導向排除關係企業的往來中客戶。 |

## 第二輪（封存題組之後，只修一項）

- 來源：封存題 S18（強模型把「客人預設往來中」套到「沒再買的客人」名單）。封存題已用過，這次修改不再拿它計分。
- 修改：`trading_customer` 定義加【範圍】——往來中預設只用於計數；「誰沒再買／最後下單日」名單不限往來狀態、只排除關係企業；`not_` 補一條。analyst 提、steward1／steward2 核可（沒有驗收題用到它，未測：見 OQ-038）。

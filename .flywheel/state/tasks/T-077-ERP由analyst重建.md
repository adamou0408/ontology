# T-077 ERP 由模擬 analyst 從空白重建（取得乾淨的流程證據）

- 誰要的：使用者：「報告標註 ERP，並排一張卡讓模擬 analyst 從空白重建 ERP」；對應 H-002（照流程能建）
- 背景：ERP（core）138 個物件約 124 個沒走治理流程（手寫＋看了保留題錯誤後直接補），分數代表人工調整後的水準
- 能做小一點嗎：不動現有 core（它是 fly check 與受保護驗收題的基準）；重建在新的語意根目錄 `examples/erp_rebuild/semantics`（語意包名 `erp_rebuild`，連同一個 erp_mock，只讀）
- 排程：T-074（財務銷售）的 analyst 流程跑完、確認流程可用後再開工，沿用同一套角色

## 角色（同 T-040／T-074，隔離）

| 角色 | 看得到 | 產出 |
| --- | --- | --- |
| 出題者 | erp_mock、mock/erp_v2.py、現有 core 語意（只當真值參考） | /root/erp_rebuild_secret：**全新** 30 題（20 題一般＋10 題組合），每題 gold、naive、expect；verify.py；題目不得與 eval/questions.yaml、holdout、封存題重複或改寫 |
| analyst（建置者） | 只有 MCP（role analyst＋erp_rebuild 的 propose 權）＋一份 ERP 業務手冊（由出題者寫，刻意不完整、一處過時；放 examples/erp_rebuild/docs/） | 從空白建 erp_rebuild 語意包，照 docs/analyst-guide.md 流程；看不到 core 語意、看不到題目 |
| 領域專家 | 出題者的 truth＋MCP | 審核、修正 ≤ 20 次、核可 |
| MCP 作答者 | 只有 MCP（erp_rebuild） | 新 30 題分數 |
| 對照 | — | 同 30 題用現有 core 作答（人工版），比較兩者 |

## 完成條件

- [ ] 新 30 題 gold 全跑得出、gold≠naive
- [ ] analyst 只用 MCP 建置；記錄物件數、卡點、MCP 工具缺口
- [ ] 專家修改 ≤ 20；src/ 不為此修改（通用缺陷寫成卡）
- [ ] 分數：erp_rebuild 與 core 在同 30 題的對照，寫進 eval/runs/2026-12-0x-erp-rebuild.md；驗收報告 ERP 一列依結果更新
- [ ] 不影響現有 fly check（erp_rebuild 不加入 fly check，或加入且綠）

## 設計者紀錄（domain-designer，2026-12-06）

```
角色：domain-designer｜領域：ERP 重建（erp_rebuild，既有 mock 變形：略過第 2 步）
檔案：examples/erp_rebuild/README.md、docs/erp_business_handbook.md、schema_only/（README.md、erp_mock_schema.sql）、
      semantics/erp_rebuild/package.yaml（approvers: [expert, expert2]）、semantics/erp_rebuild/sources/erp_mock.yaml（status: draft，待 steward 核可）
機密：/root/erp_rebuild_secret/（truth.md、questions.yaml、questions_text_b1.md、questions_text_b2.md、verify.py、gold_answers_b1.json、gold_answers_b2.json）；/root/score_erp_rebuild.py（容差 0.5%）
可重跑：seed 20261201（mock/erp_v2.py，未重建、未寫入 erp_mock）；generate() 兩次雜湊相同 是；erp_mock 13 表雜湊＝generate() 輸出 是
規模：cmsrg 4、cmsmv 12、copma 400、invmb 60、coptc 1730、coptd 3491、coptg 1363、copth 2771、copti 75、acrta 1248、acrtb 1248、acrtk 619、acrtl 619
題目：b1 R01–R20、b2 R21–R30；gold 可跑 30/30；gold≠naive 30/30；naive 0.5% 也錯 30/30；score 自測 gold 30/30、naive 0/30
陷阱→題號（12 個）：
  T01 確認碼 Y：29 題（R05 以外全部）
  T02 關係企業排除業務指標、財務不排除：R01–03 R05–07 R09–14 R17–20 R22–25 R27 R29 R30
  T03 樣品不算賣出（件數／張數／單價）：R02 R09 R15
  T04 營收扣銷退：R11 R22 R23 R24 R29
  T05 結案碼 y 指定結案：R03 R10 R20
  T06 到期日從結帳日起算（手冊過時處）：R08 R10 R16 R26 R28
  T07 過去基準日應收餘額依收款日回推：R21 R26
  T08 回款天數依沖銷金額加權：R04
  T09 活躍客戶 90 天：R24
  T10 新客戶＝首張已確認一般訂單：R18 R22
  T11 退貨依原銷貨月歸屬：R05 R30
  T12 業務組歸屬（ma005→mv004）：R07 R08 R11 R25 R28
手冊：缺 5 條（T02、T05、T07、T08、T09）＋過時 1 處（§6.3 到期日），細節在 truth.md
未完成／風險：封存題（/root/sealed）依 project-rules 第 7 條未讀，無法比對是否重複，請 lead 核對；
  T01 幾乎每題都有，單看 T01 鑑別力低，鑑別力主要來自 T02／T05／T06／T07；R06（約 1%）、R04（約 3%）是差距最小的兩題。
  erp_rebuild 未加入 fly check；fly check --fast 通過（load 3.6）。
```

## 結果

## 驗收

- lead 核對（2026-12-06）：/root/sealed 不存在於此容器（隨舊容器消失）；封存題當時的題目與作答已在 eval/runs/2026-12-05-holdout*，設計者已比對 eval/questions.yaml 與 holdout1–4，視為無重複。analyst 建置依 D-165 排在擋上線的卡之後

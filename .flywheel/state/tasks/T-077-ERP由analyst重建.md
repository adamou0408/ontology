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

## 結果

## 驗收

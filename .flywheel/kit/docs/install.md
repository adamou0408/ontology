# 安裝、後裝、升級、卸載

> 類型：程序｜讀者：設定環境的人或 agent｜結論：所有東西都放在 `.flywheel/`；對專案既有檔案只做三件可還原的事；`fly uninstall` 會還原。

這些指令可以自己執行，也可以對 agent 說「安裝 flywheel」「卸載 flywheel」「換成完整版」，由它照這份文件做並先讓你確認。

`fly <指令>` 代表 `python3 .flywheel/bin/flywheel.py <指令>`（Windows 上可能是 `python`）。只需要 Python 3.8 以上，不需要安裝任何套件。

## fly 會動到什麼

| 位置 | 做什麼 | 卸載時 |
| --- | --- | --- |
| `.flywheel/` | fly 自己的全部檔案與專案狀態 | 保留（加 `--purge` 才刪） |
| `AGENTS.md` | 加入一段有標記的區塊；檔案不存在才建立 | 移除區塊；原檔還原 |
| `CLAUDE.md` | 沒有引用 `AGENTS.md` 時，加入一行有標記的引用 | 同上 |
| `.claude/skills/fly-*`、`flyl-*` | 複製 skill，名稱加前綴 | 刪除 |
| `.claude/agents/fly-*` | 複製 agent 定義（只有 `full`） | 刪除 |
| `.claude/settings.json` | 加入兩個 hook 與權限規則，不動既有的 | 只移除 fly 加入的 |

不會動：專案的程式碼、既有的 skill 與 agent、既有的規則內容、建置設定、CI。
同名衝突時 fly 會跳過並回報，不會覆蓋。修改共用檔案前，原檔會備份到 `.flywheel/backup/`。

## 版本控制

把整個 `.flywheel/`（含 `manifest.json` 與 `backup/`）和投影出去的檔案一起提交，團隊的每個人才能用同一份紀錄卸載。
會自動轉換換行字元的環境（例如 Windows 上的 git 預設值）可能讓檔案雜湊對不上，卸載時這些檔案會被當成「改過」而保留；確認沒有自己的修改後加 `--force` 即可。

## 新專案或既有專案，步驟相同

```mermaid
flowchart LR
    A[放入 .flywheel/] --> B[fly install --dry-run]
    B --> C{看起來對嗎}
    C -- 對 --> D[fly install]
    C -- 有衝突 --> E[調整 profile 或 disabled] --> B
    D --> F[fly doctor]
    F --> G[開新的對話<br/>agent 主動帶上手]
    G --> H[確認 project.json]
    H --> I[開始使用]
```

1. 把 `.flywheel/` 放進專案根目錄：從 clone 下來的 repo 執行 `python3 <repo>/.flywheel/bin/flywheel.py bootstrap <專案目錄>`，或解壓縮，或請 agent 依 `BOOTSTRAP.md` 建立。這一步不影響任何既有檔案。也可以把 repo 的網址貼給 agent，請它照 README 的「給 AI agent」一節做。
2. `fly install --dry-run`：列出將要新增與修改的檔案，不寫入。
3. `fly install`：預設 profile 是 `core`。
4. `fly doctor`：確認安裝完整。
5. 請使用者開一個新的對話。agent 會主動盤點專案（adopt）、請他確認 `project.json` 的設定，再帶他做六個上手練習。

## Profile

| profile | 裝什麼 | 適合 |
| --- | --- | --- |
| `bare` | 規則區塊、狀態檔、hook、權限 | 模型很強；專案已有完整規範；想先試水溫 |
| `core` | 再加 7 個 skill：onboard、adopt、resume、handoff、brief、inbox-triage、oq | 多數情況的起點 |
| `full` | 全部 16 個 skill 與 4 個 agent | 需要多角色分工與獨立驗收 |

切換：`fly install --profile <名稱>`。多出來的投影會自動移除。
停用個別 skill：把名稱加進 `.flywheel/project.json` 的 `disabled`，再執行 `fly sync`。

## 依專案階段的接法

| 階段 | 建議 profile | 從哪裡開始 | 不要做 |
| --- | --- | --- | --- |
| 剛開始 | `core`，第一個功能時升到 `full` | `inbox-triage` | 一開始就把所有流程跑滿 |
| 開發中 | `core` 或 `full` | 新需求走完整流程；進行中的工作各建一張任務單 | 替既有程式碼回頭補假設卡與規格 |
| 收尾 | `core` | `resume`、`handoff`、`oq`、`change-triage` | 引入新的流程關卡 |
| 維運 | `bare` 或 `core` | 每個修正先補一個會失敗的測試 | 大規模整理 |

既有程式碼的原則：**碰到哪裡，補到哪裡。**

## 專案已經有自己的設定時

| 既有的東西 | fly 的處理 |
| --- | --- |
| `AGENTS.md`、`CLAUDE.md` 有內容 | 只在檔尾加入標記區塊；區塊第一句聲明「與既有規則衝突時以既有規則為準」 |
| 已有同樣用途的 skill | `adopt` 會列出來，建議把 fly 對應的 skill 加進 `disabled` |
| `.claude/skills/fly-*` 剛好已存在 | 跳過並回報 |
| `settings.json` 已有 hook 與權限 | 保留；fly 只追加自己的 |
| `settings.json` 不是合法 JSON | 跳過 hook 與權限設定並回報 |
| 已有規格、測試情境的固定位置 | 在 `project.json` 的 `paths` 指向它們，沿用既有格式 |

## 其他工具

`fly install --target generic` 只處理 `AGENTS.md` 與 `.flywheel/`。規則區塊裡的 skill 索引指向 `.flywheel/kit/skills/`，任何能讀檔的 agent 都能照做。hook 改用該工具的機制，或用 git pre-commit、CI 執行 `fly check`。

## 日常指令

自己執行，或用說的請 agent 執行並轉述。

| 指令 | 用途 |
| --- | --- |
| `fly next` | 依目前狀態建議下一步，以及該對 agent 說的那句話 |
| `fly status` | 一頁現況 |
| `fly board` | 產生圖表版現況 `.flywheel/state/BOARD.md` |
| `fly check --fast`／`fly check` | 快速檢查／完整檢查 |
| `fly gc` | 歸檔已完成的任務單 |
| `fly sync` | 改過 skill 或設定後重新投影 |
| `fly doctor` | 檢查安裝 |

## 升級

從新版的 repo 執行 `python3 <repo>/.flywheel/bin/flywheel.py bootstrap <專案目錄>`（只取代 `.flywheel/kit/` 與 `.flywheel/bin/`），再執行 `fly sync`。`.flywheel/state/`、`.flywheel/local/`、`.flywheel/project.json` 不會被動到。kit 內有檔案和原版不同時，`bootstrap` 會停下並列出它們：先把要保留的修改搬到 `.flywheel/local/skills/`，並把原名加進 `project.json` 的 `disabled`（否則 kit 版與 local 版會同時出現），再重新升級；確定不要這些修改才加 `--force`。

## 卸載

| 指令 | 結果 |
| --- | --- |
| `fly uninstall --dry-run` | 列出將要移除與還原的項目 |
| `fly uninstall` | 移除所有投影與設定，還原共用檔案；保留 `.flywheel/`（狀態檔是專案知識） |
| `fly uninstall --purge --yes` | 連 `.flywheel/` 一起刪除，不留痕跡 |

共用檔案在安裝後沒被改過：還原成安裝前的內容，一字不差。安裝後被改過：只移除 fly 加入的部分，保留你的修改。
被改過的 fly 投影檔會保留並回報；加 `--force` 才刪。
卸載後想留下知識：`.flywheel/state/` 都是一般的 Markdown，可以直接搬到專案的文件目錄。

## 重新推導設定

模型升級、或規則越來越多時，執行 `refine`：不看現有的 skill，從 `CHARTER.md` 與實際紀錄重新推導最小設定。最精簡可以回到 `bare`。

## 安裝後驗收

- [ ] `fly doctor` 沒有 ✗
- [ ] `fly status` 顯示正確的 profile
- [ ] 新的對話裡，使用者隨便說一句話，agent 就回報現況並主動提議上手
- [ ] 說一句隨口的需求，它先記進 `INBOX.md`
- [ ] 請它做 handoff，關掉再開，能接著做
- [ ] `fly uninstall --dry-run` 列出的項目符合預期

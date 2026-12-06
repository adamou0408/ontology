# T-080 把模擬角色固定成 skill／agent（使用者：「開卡做，用 T-077 試跑」）

- 誰要的：使用者：「開發環節是不是都要有模擬的角色agent 以及對應的skill？」「開卡做，用 T-077 試跑」；對應 H-002、H-003（可重複、可交接）
- 背景：這兩天實際用過 8 種角色，但隔離規則與產出格式只寫在 lead 的派工訊息裡，每次可能不同、換 session 接不起來
- 能做小一點嗎：先做 5 個領域角色＋把 kit 的 implementer／verifier 裝起來；其他照舊

## 做什麼

1. **profile 由 core 升到 full**（kit 內建：多出 build-loop、verify 等 skill 與 implementer／verifier／analyst／architect 4 個 agent），執行 `fly install --profile full` 或改 project.json 後 `fly sync`；確認不覆蓋既有 skill
2. **5 個本專案 local skill**（.flywheel/local/skills/<名稱>/SKILL.md＋cases.md，格式照 kit/skills/teach/SKILL.md；`fly sync` 後在 Claude Code 以 `flyl-` 前綴出現）：

| skill | 能看 | 不能看 | 產出 |
| --- | --- | --- | --- |
| domain-designer | 全部（含 src 只讀） | — | mock 產生器（固定 seed、可重跑、只建自己的庫）、手冊（刻意不完整＋一處過時，truth 記錄）、schema_only、/root/<領域>_secret（truth.md、questions.yaml、questions_text_b*.md、verify.py、gold_answers）、/root/score_<領域>.py、dev-setup.sh 補建庫；gold 全跑得出、gold≠naive 且 naive 在 0.5% 容差也錯；回報不得含答案數字 |
| baseline-answerer | 資料庫（只 SELECT／唯讀）＋questions_text | secret 其他檔、score 腳本、docs、schema_only、產生器、任務單、任何語意包 | 答案 JSON＋每題 SQL 與理由；回報沒把握的題號 |
| analyst-builder | MCP（HTTP、analyst token，read＋propose）＋領域 docs＋docs/analyst-guide.md、semantic-guide.md | secret、score、產生器、schema_only、README、任務單、作答紀錄、其他語意包 | 語意草稿（不得核可、不得直接寫 yaml）、建置報告：物件數、指定清單逐項表（A 照抄／B 看資料／C 要問人）、不確定清單（業務語言訪談單）、卡點與 MCP 缺口；第 0 步基礎設施（空白 package.yaml、auth 檔、啟 HTTP server、Source 由 steward token 核可）要寫清楚是 steward 代做 |
| domain-expert | truth.md＋MCP（steward token） | questions.yaml 的 gold／expect（只能看 truth 的規則說明）、作答紀錄 | 回答不確定清單、update／propose 修正（≤ 20 次，計數）、核可、expert.yaml 驗收題（expect 由 MCP 跑 gold 取得）、審核紀錄 |
| mcp-answerer | 只有 MCP（analyst 或 business token）＋questions_text | 其他一切 | 答案 JSON＋每題用的工具與出處（citation_text）；計分由 lead 跑 score |

3. **把專案規則寫進 kit agent 的本地補充**（若 kit 支援 local 覆寫則用 local；否則寫在 local skill `project-rules` 讓 implementer／verifier 讀）：寫的人不驗收；guard 改動要差分（eval/tools/guard_differential_*）；計時與 fly check 以 load < 6 為準（等不到記錄 uptime、單跑重跑）；PG 測試名稱隔離（T-079）；共用 PG erp_mock、saas_mock 只讀；不改 eval/questions.yaml；不讀 /root/*_secret（除了自己角色允許的）；commit 前 fetch＋merge 並檢查 rc 再提交（KNOWHOW）
4. **AGENTS.md 的 skill 索引表**補上這 5 個 local skill 的使用時機（AGENTS.md 是 kit 產生的區塊，改用 kit 支援的方式；不支援就只在 .flywheel/local/skills/README.md 寫索引）
5. **試跑**：T-077（ERP 由 analyst 從空白重建）全程只用這些 skill 派工；試跑後依實際問題修 skill（cases.md 記錄）

- 輸入：本卡；T-040、T-074 卡的角色表與設計者紀錄；docs/analyst-guide.md；examples/insurance/runs/expert-interview-sheet.md；.flywheel/kit/skills/teach/SKILL.md、verify/SKILL.md、build-loop/SKILL.md；.flywheel/kit/agents/*.md；.flywheel/kit/docs/install.md
- 允許路徑：.flywheel/local/**、.flywheel/project.json（profile）、fly install／sync 產生的 .claude/**、AGENTS.md（只限 kit 支援的方式）、本卡結果段

## 完成條件

- [ ] profile full 生效，`fly doctor` 無錯；既有 skill 沒被覆蓋
- [ ] 5 個 local skill 建好、`fly sync` 後出現在 .claude/skills/flyl-*；每個都有「能看／不能看／產出／完成條件／回報格式」
- [ ] 專案規則寫在 implementer／verifier 讀得到的地方
- [ ] T-077 試跑完成（另見 T-077 卡），試跑中發現的 skill 缺口寫進各 cases.md 並修正
- [ ] fly check --fast 通過

## 結果

### 實作者（2026-12-06，做 1～4 項；第 5 項試跑另派）

| 項目 | 結果 |
| --- | --- |
| 1 profile full | `fly install --profile full`（先 --dry-run）：新增 10 個 kit skill（build-loop、verify、teach、retro、refine、spec-writer、example-mapping、decision-card、change-triage）與 4 個 agent（.claude/agents/fly-analyst／architect／implementer／verifier.md）；既有 7 個 fly-* skill 未動；project.json profile=full |
| 2 local skill | `.flywheel/local/skills/` 下 domain-designer、baseline-answerer、analyst-builder、domain-expert、mcp-answerer，各有 SKILL.md（能看／不能看、步驟、檢查清單、回報格式、最小範例）＋cases.md；`fly sync` 後出現在 .claude/skills/flyl-* |
| 3 專案規則 | kit agent 不支援本地覆寫（flywheel.py 只投影 kit/agents/*.md）→ 寫成 local skill `project-rules`（11 條規則＋提交流程＋回報欄位），派工給 implementer／verifier 時在訊息裡要求先讀 `flyl-project-rules` |
| 4 索引 | AGENTS.md 區塊由 kit/agents-block.md 產生、不支援 local 項目 → 索引寫在 `.flywheel/local/skills/INDEX.md`（不寫 README.md：它是 kit 檔，改了 doctor 警告、bootstrap 升級會停；與本卡原寫法不同，B 級） |

- **權限被還原並已補回**：install 與每次 sync 都把 `Bash(git push *)` 加回 settings.json 的 `ask`（kit PERMS 預設），會蓋掉 D-101 的 allow。已移除，settings.json 與安裝前內容相同（git diff 無差異）。之後任何人跑 sync 都要再移除一次（已記 KNOWHOW、project-rules）。
- 預期問題（寫進 analyst-builder cases 3，待 T-077 試跑確認）：`role: analyst` 的工具白名單排除所有寫入工具（auth.py ANALYST_EXCLUDED），analyst 要提案得改用 `tools:` 白名單。
- 檢查：`fly doctor` 只剩既有的「STATE.md 45 行」警告；`fly check --fast` 通過（4 秒；load 9.8，快速檢查無計時測試）。
- 資產：6 個 local skill＋cases、INDEX.md、KNOWHOW 一條。未改 src、eval/questions.yaml；未讀 /root/*_secret、/root/sealed。
- 未做：第 5 項試跑；LEDGER 列留給 lead 彙整。

## 驗收

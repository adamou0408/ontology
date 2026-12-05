# Fact-check: acceptance report + lifecycle guide + tpl.html R (2026-12-05)

Recomputed: `score_rows.py eval/holdout4.yaml L_*.rows.json` and `eval/holdout3.yaml C[34]_run*.rows.json`; counted ✓ in `C[12]_run*.score.md`; path counts from examples/*/runs/*.json; ran `fly check` (green: 4 packages ✓, pytest 1395 passed / 5 skipped / 2 xfailed, 23 "hard-coded date" warnings).
Not recomputable: S01–S20 (gold not in repo), clinic/factory/SaaS b1/b2/b3 (question+gold files not in repo).

AR = eval/runs/2026-12-05-acceptance-report.md, LG = docs/lifecycle-guide.md, TPL = docs/site/tpl.html

| doc | location | claim | evidence | verdict | suggested correction |
| --- | --- | --- | --- | --- | --- |
| AR | L4 | every implementation card was independently verified by another agent | AR §4 itself: T-024 not verified; tasks/T-014 "待驗收", no t014-verify.md | wrong | "Every card except T-014 and T-024 was independently verified" |
| AR | L8 | 5 conditions, 3 need the user | AR §5 rows 1–3 = 你 | correct | — |
| AR | L12 | 4 domains, PG+SQLite, single/multi-system | examples/*, STATE | correct | — |
| AR | L12 | built with "零程式修改" (zero code changes) | T-017 (factory builder report → compute cross-Source fixes), T-020 (generic fixes from clinic/factory/saas builds), T-023 ("工廠包恢復可啟動"), commit f873ecb | wrong | "no domain-specific code branches; generic fixes found during the builds went into T-017/T-020" |
| AR | L13 | seen questions 20/20 in all 4 domains | commit 381da9e: clinic b1 19/20 strict (20 lenient); b3 16/20 then 20/20 after builder pass2 (f2dd7d1); b1 never re-run | misleading | "clinic b1 19/20 strict (20 lenient)" |
| AR | L13 | unseen 8–10/10 (numeric) | numeric: clinic 9/10 (expert-log §8), factory 10/10, SaaS 10/10; strict 8/8/6 | wrong | "numeric 9–10/10 (strict 6–8/10)" |
| AR | L13 | ERP holdout 18–19/20 | score_rows recompute: C3 19,18; C4 18,18,18 | correct | — |
| AR | L13, §3 | sealed set 18/20, numeric 19/20, no semantics 8/20; haiku 15/19 | ablation/README L60–64, LEDGER L27 | correct (not reproducible: gold not in repo; questions/gold written by agents, not user-reviewed — README L58, omitted in AR) | add caveat |
| AR | L14 | all issues from five verification rounds are fixed | T22V-1 still strict xfail (T-024 result; fly check shows 2 xfailed); T23V-4 accepted limitation (D-074: customer-level totals still revealed); D-072 differencing residual risk accepted; T-024 fixes unverified | misleading | "fixed or accepted as residual risk (D-072/D-074); T22V-1 test still xfail; T-024 unverified" |
| AR | L15 | fly check green, ~1400 tests + 4 package checks | my run: 1395 passed, 5 skipped, 2 xfailed, 4 ✓ | correct | mention 2 xfail + 23 warnings |
| AR | L21 | ERP 7–8/20 (small 6), K 20/20, L 18–19 (small 18), post-loop 19 | recompute: L_C1 8,7,haiku 6; L_C4_postloop 19 | correct | — |
| AR | L22 | clinic baseline b1 16, b3 8 | commit 381da9e | correct | — |
| AR | L22 | clinic seen 20/20, 20/20 | b1 19/20 strict (381da9e) | misleading | "b1 19 (20 lenient), b3 20" |
| AR | L22 | clinic b2 8/10 (1 real error); after one loop numeric 10/10 | expert-log §8: strict 8, numeric 9 (C25); post-loop answered by **sonnet**, strict 7/10, numeric 10/10 | misleading (model change + strict drop omitted) | "after loop (sonnet): numeric 10/10, strict 7/10" |
| AR | L22 | clinic expert edits 18/20 | expert-log §7 "累計 18／20" | correct (26 if 10 rejected calls counted; 10 self-approvals in round 1, §6) | — |
| AR | L23 | factory 7/20, 20/20, b2 strict 8/10 numeric 10/10 | only commit msg ec5e620 + STATE L16; no score report in examples/factory/runs; F-question gold not in repo | unsupported | add a factory score file like saas/runs/mcp-score.md |
| AR | L23 | factory 343 drafts, 19/20 edits | factory builder-report L8; expert-log summary | correct | — |
| AR | L24 | SaaS 0/20, 20/20, 6/10, 10/10, 263 objects, 8 edits | saas/runs/mcp-score.md L7–8; builder-report L20; expert-log | correct | — |
| AR | L26 | only real 口徑 error in unseen sets was clinic C25 | ERP L15 (帳齡起算日; C3/C4 haiku), L18 (C4 run1, sonnet), L07 (ambiguity), sealed S18 (both models; triggered ERP loop round 2) — README L38, L67–69 | wrong | list S18, L15, L18 as 口徑 errors |
| AR | L27 | compute dominates: SaaS 23/30, factory 17 | path counts: SaaS 18+5 compute; factory 12+5 | correct | — |
| AR | L27 | free SQL only for set logic ("沒買過", quarter start/end) | factory free_sql F03 (missing shift dimension), F24/F25 (last-inspection, cross-DB); ERP free SQL incl. 帳齡分桶 (README L37) | misleading | "free SQL for set logic, missing dimensions, cross-system" |
| AR | §3 K table | C1 11,11,10; C2 20×3; C3 19,20,20; C4 20×3 | score.md ✓ counts; score_rows on holdout3 | correct | — |
| AR | §3 L table | C1 8,7 (haiku 6); C3 19,18 (haiku 18); C4 18×3 (sonnet 17, haiku 18) | score_rows recompute | correct | — |
| AR | §4 | T-011/12, T-015/16, T-017/18/19, T-020–T-023 verdicts and follow-ups | each *verify.md verdict line; T-016/T-018/T-019 cards | correct | — |
| AR | §4 | readiness #2: 16 fixed, 3 partial, 2 accepted, 1 open | row count of R-01..22 = 16/3/2/1; but review's own total line (readiness-review-2 L56) says "fixed 14" | correct (source internally inconsistent) | note source says 14 |
| AR | §4 | N-1 fixed, N-2 classified, rest T-022 | T-022 card L6 (N-1 in T-021 V3-03; N-2 D-066) | correct | — |
| AR | §4 | T22V-1 per D-070/D-074 | T-024 result: verify test still xfail; deciding record is D-072 | misleading (minor) | "T22V-1 accepted per D-072/D-074, test still xfail" |
| AR | §5 | conditions list | readiness-review-2 L76–90 | correct but incomplete | add: N-3 compute_url_env not set (T-022 L68, unshipped_amount warns at prod start); sales/dept packages not built (cond 8); require_eval + OQ-038 questions; role on every token (N-8) |
| AR | §6 | D-044→D-056 is an "assumed" decision | DECISIONS L51, L63: both level B, not assumed | wrong | move to B decisions or note it is B |
| AR | §6 | OQ-032/037/038/039 listed as assumed decisions | OQ.md: OQ-032 answered; OQ-037/038/039 open | misleading | split "assumed" vs "open" |
| AR | §6 | OQ-039 default | OQ.md L48 also has pii (phone, email, ID) | misleading (minor omission) | add pii class |
| AR | §6 | D-029, D-038, OQ-034, OQ-036 defaults | DECISIONS L36, L45; OQ.md L43, L45 | correct | — |
| LG | L32 | 10–11 → 20/20 ×3; unseen 7–8 → 18–19; small model 18 | recompute | correct | — |
| LG | L47 | refuses superuser and unapproved Sources (deploy §1, §2) | deploy.md L20–25, L159 | correct | — |
| LG | L50 | prod startup refuses if DB role can read sensitive columns | deploy.md §1.1, §3.4 (SQLite only warns) | correct | — |
| LG | L53 | N-2 caught derived line amount | readiness-review-2 N-2 | correct | — |
| LG | L56 | dialect differences handled by server; semantic files need no rewrite | semantic SQL is written per Source dialect; only compute-generated SQL is dialect-aware (sources.py) | unsupported | "compute handles dialect; metric SQL is written in the Source's dialect" |
| LG | L64 | approve re-runs affected questions incl. indirect rules/relations/sources; SEMANTIC_APPROVE_EVAL=all | governance.py:725–753, D-061 | correct (D-061 risk: incomplete `uses` not re-run) | — |
| LG | L68 | clinic first 20 questions, 16 right without semantics | 381da9e | correct | — |
| LG | L92 | 205 / 343 / 263 drafts | clinic builder-report L3, factory L8, saas L20 | correct | — |
| LG | L113 | D-040 cap 20; 18 / 19 / 8 | DECISIONS L47; expert logs | correct | — |
| LG | L117 | core 2 approvers, dept can be 1, no self-approval | semantics/core/package.yaml; governance.py:1023 | correct (omits ≥3 approvers needed, N-10) | — |
| LG | L120, L128, L131, L198 | accept_change; deploy §5 + exit 2; .audit/audit.jsonl + application_name; sha256 doc check | governance; deploy.md §3.4/§5; audit.py:39; governance.py:1228, store.py:527 | correct | — |
| LG | L179 | first holdout batch 88.6% | holdout-15.md L7: 13/15=86.7%; 88.6% = batches 1+2 combined 31/35 (holdout2-20 L19) | wrong | "first two batches 31/35 (88.6%)" |
| LG | L179 | next new batch 19/20; 4th batch 18 → 19 after loop | holdout3-20 L3; README | correct | — |
| LG | L179 | clinic unseen 8/10, after loop numeric 10/10 | strict 8 vs numeric 10; numeric before was 9; after = sonnet, strict 7 | misleading | "numeric 9 → 10 (strict 8 → 7, different model)" |
| LG | L183 | D-063 holdout gold not changed | DECISIONS L70 | correct | — |
| LG | L201 | snapshot uses period end (MRR Q3 = Sep end) | D-064/D-067; saas expert-log Q3 | correct | — |
| LG | L204 | churn 74 vs 71; per_period refuses across months and points to start/end rule | saas expert-log #2; compute.py:457–474 | correct (nuance: allowed when grouped by month; hint generic) | — |
| LG | L217 | no domain-specific code branches | T-007/T-020 intent | correct | — |
| LG | L231 | clinic "沒看過的題（數值）" 8/10 | numeric was 9/10 (8 is strict) | wrong | 9/10 |
| LG | L230–233 | seen 20/20 all domains | clinic b1 19 strict | misleading | as AR |
| LG | L232 | factory 10/10 | commit msg only | unsupported | as AR |
| LG | L260 | 九成是缺口徑 | no measurement in repo | unsupported | "most errors" or cite counts |
| TPL | R ERP | 7.5→18.5, label 7–8 → 18–19 | plotting midpoints | correct | — |
| TPL | R clinic | b=12/20 | 12 is the mean of b1=16 and b3=8 (two different sets), not a measurement; a=9/10 contradicts LG (8/10) | misleading | show b1 16/20 or range; keep 9/10 numeric and fix LG |
| TPL | R factory, SaaS | 7/20→10/10, 0/20→10/10 | baseline on seen b1 (20 q); after = unseen b2 numeric (10 q, no baseline on b2); strict 8/10, 6/10 hidden | misleading | label as different sets, or plot b1 20/20 vs baseline |

## Important evidence the report omits

1. ERP loop round 2 (S18 fix to trading_customer v5) was approved **untested**: no eval question covers trading_customer (learning-loop-erp L81, OQ-038). The fix has not been checked on new questions.
2. Clinic loop round 2 (C22 ROC month, expert-log §9) is done but not checked on new questions. STATE.md L24 still lists it as the next round, so STATE is stale.
3. The first ERP holdout (13/15 = 86.7%) was below the 90% gate (H-004).
4. fly check is green but has 2 xfail (one is T22V-1) and 23 "hard-coded date" warnings in the example packages. 14 SaaS metric files still use `now()`.
5. T-022 L68: unshipped_amount has no compute_url_env, so prod start warns (N-3 is unresolved in config).
6. Department packages (sales) are not built (readiness cond 8 / R-15).
7. OQ-035 (TD009 write-back timing) is still open.
8. In clinic round 1 the expert self-approved 10 entries, before the author-exclusion rule took effect (expert-log §6).
9. readiness-review-2 L56 total says "fixed 14", which conflicts with its own table (16).

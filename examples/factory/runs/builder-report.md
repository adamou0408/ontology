# Builder report: factory semantic package (built from blank, all draft)

Date: 2026-12-05 · identity: builder · package: `factory`
(SEMANTIC_ROOT=/home/user/ontology/examples/factory/semantics)

The steward approved the `mes` and `qms` Sources. Everything else was proposed or updated only through MCP: propose, update, query, profile, describe_source. Nothing has been approved.

`pending()` shows **343 draft objects**, and `gaps()` shows **0 gaps**.

`evaluate()` passes the one smoke question, 1/1. It also flags `B01: 缺 naive` (the question has no `naive` field), which is a problem in the eval file, not in the semantics.

## 1. Objects proposed

| kind | n | notes |
| --- | --- | --- |
| document | 1 | `plant_kpi_manual` (v2.3). 61 basis citations point to §1–§9 |
| semantic_type | 22 | `production_date` (08:00 day boundary), `cal_date`, `timestamp_s`, machine_id, line_id, work_order_no, item_no, item_version, op_seq, lot_no, customer_id, stop_reason_code, stop_no, operator_id, maint_order_no, pm_plan_id, inspection_no, defect_code, return_no, concession_no, shipment_no, bom_rev |
| codeset | 21 | Shift, work-order type and status, maintenance type and status, shipment type, stop category/type/reason (German and Chinese), stop source, machine status, Y/N, bottleneck J/N, report unit PCS/KG, item type, inspection type, judgement, concession status, return unit, responsibility, return status |
| table | 26 | All 19 MES tables and all 7 QMS tables. Each has a grain, keys, and German/pinyin names in its aliases and description. The two `xt_dm` tables are `mes_codes` and `qms_codes` |
| field | 169 | Every column, with meaning, unit, codeset and semantic type. Personal data is marked `pii` (`czy`, `jyy`) and `std_cost` is marked confidential |
| relation | 31 | 25 many-to-one links (machine→line, report→work order/machine, work order→item/line/customer, shipment lot→stock-point report, PM plan→maintenance order, defect→parent defect, retest→original inspection, …). 6 cross-database lot/work-order/customer links are declared `n-n` on purpose (see tool problem 3) |
| metric | 25 | Listed below. Every metric declares `outputs`, and ratios are split into two metrics |
| concept | 25 | 13 business terms and 12 KPI recipes; listed below |
| rule | 23 | All have `sql_any`. Listed below |

**Metrics.** Every value column is `value`, aggregated with sum.

| Area | Metrics | Time attribution |
| --- | --- | --- |
| Production | `output_qty`, `first_op_input_qty`, `rework_recovered_qty`, `first_pass_good_qty`, `scrap_qty`, `rework_sent_qty` | production day |
| OEE | `oee_planned_time_min`, `oee_run_time_min`, `downtime_loss_min`, `oee_ideal_time_min`, `oee_processed_qty`, `oee_good_qty` | production day; all output `engpass` |
| Equipment | `equipment_run_time_min`, `failure_count`, `failure_downtime_min` | production day |
| Maintenance | `pm_due_count`, `pm_ontime_count`, `maintenance_cost` | due date (PM counts); completion time (cost) |
| Quality (QMS) | `fqc_lot_count`, `fqc_lot_pass_count`, `fqc_sample_qty`, `fqc_defect_qty` | date of the lot's first inspection |
| Returns | `responsible_return_qty` (QMS), `normal_shipment_qty` (MES) | return date / shipment date |
| Material | `theoretical_material_qty` | production day; must be grouped by component (`comp_item`) because units differ |

**KPI concepts.** Each concept's SQL is a monthly reference result, and its definition gives the compute `ratio_to` recipe:
- `kpi_oee`: line OEE uses the bottleneck machine; plant OEE weights the three lines by planned production time.
- `kpi_availability`, `kpi_performance`, `kpi_quality_rate`.
- `kpi_final_yield`, `kpi_fpy`, `kpi_scrap_rate`.
- `kpi_lot_pass_rate`, `kpi_defect_rate`.
- `kpi_return_ppm`: the numerator is in QMS and the denominator in MES.
- `kpi_mtbf`, `kpi_mttr`, `kpi_pm_rate`.

**Business-term concepts:** production_day, trial_work_order, trial_shift, bottleneck_machine, stock_point_operation, rework_station, planned_downtime, microstop, failure_stop, final_inspection, passed_lot, responsible_return.

**Rules:**
- **Report rows:** void reports excluded, 08:00 production day, trial orders excluded from KPIs (materials still count), stock-point output only, rework counted once, kilograms converted to pieces.
- **Stops and OEE:** planned stops are only G01/G02/G03, overlapping stops merged, microstop threshold read from the parameter table, line OEE uses the bottleneck machine, rework station excluded from OEE.
- **Quality:** trial lots excluded, FQC only, last inspection counts, only an approved concession (`APPR`) counts as passed.
- **Returns and shipments:** sample shipments excluded, customer-fault returns excluded, cancelled returns excluded, boxes converted to pieces using the pack spec at the packing date.
- **Lookups:** ideal cycle time by work-order version, labor rate by completion date, PM grace days from the parameter table, BOM by work-order version.

**November 2026 reference values** (all from the draft SQL, checked with query):

| KPI | Value |
| --- | --- |
| Output | 225,426 pcs |
| Final yield | 96.81 % |
| FPY | 94.40 % |
| Scrap rate | 3.19 % |
| Line OEE: L1 / L2 / L3 | 73.5 % / 68.0 % / 78.0 % |
| Plant OEE | 73.3 % |
| FQC lot pass rate | 95.3 % (264/277) |
| FQC defect rate | 2.36 % |
| Return ppm | ≈ 4,678 (1,060 / 226,595) |
| PM achievement, October | 75 % |

## 2. Manual vs data and system tables

| # | Manual says | What the data / system tables show | What I built |
| --- | --- | --- | --- |
| 1 | §4: stops of 3 min or less are microstops | `xt_param.KURZSTOPP_MIN` = 3 until 2025-12-31 and **5 from 2026-01-01** | Threshold read from the parameter table by date. November with 5 vs 3 min: downtime loss 13,540 vs 16,955 min; failures 80 vs 139 |
| 2 | §6: 7-day grace; labor rate from system parameters (no value given) | `PM_GRACE_DAYS` = 7. `LABOR_RATE` = **620 until 2026-08-31, 700 from 2026-09-01** | Both read from `xt_param` by date |
| 3 | §4: microstops are a matter of duration | MDE code K01 "Kurzstopp" includes stops of 5.2–10 min. Some S01 failure records are 2–5 min | Microstops decided by actual seconds against the threshold, not by code |
| 4 | §4: changeover counts as a loss | STGRUND puts R01 under KAT=G (geplant) | Planned stops are an explicit list (G01/G02/G03); R01 counted as loss |
| 5 | §1: report date ≠ production day | `bg_rq` always equals the date of `bg_end` (entry date); 2,080 night-shift rows differ from their production day | Production day = `date(bg_start,'-8 hours')` |
| 6 | Not in manual | `bg.zf='Y'` (123 rows) are void duplicates: same work order, operation and start time as a correction row, usually with a larger quantity | Excluded everywhere (rule `void_reports_excluded`) |
| 7 | Not in manual | Return status `CANC` (7) and maintenance status `QX` (32) are cancellations | Excluded. The manual is silent, so this needs confirmation |
| 8 | §8: pack spec "at packing time" | Packing date is embedded in the lot number (LTyymmdd = stock-point report entry date). `item_pack` changed for P1101 (50→40 on 2026-09-01) and P3301 (200→250 on 2026-10-15) | Pack spec chosen by the lot-number date |
| 9 | §4: ideal cycle time by version and date | `std_ct` has several dates per version (e.g. P1101 B op20: 41 s from 2026-09-01, 38 s from 2026-10-19). Work-order version can differ from the version in effect on the day (MO26100127 runs P2201 A after A expired; trials run version B early) | Cycle time = work-order version + operation + latest `eff_from` ≤ production day |
| 10 | §2: heat treatment is reported in kg | Only L3 operation 30 is in kg (616 rows). `product.unit_wt_g` exists; `product.takt_s` is a different, older number | kg × 1000 ÷ unit weight (g), rounded; `takt_s` marked "not for OEE" |
| 11 | §7: trial lots excluded from quality | QMS `sy_bj='Y'` matches exactly the MES TR/EN work orders (22 orders) | Filter on `sy_bj IS NULL` |
| 12 | §3 | Rework station `rework_qty` = sum of rework sent from the other operations, confirmed per work order | Rework counted only from operations other than 99 |
| 13 | §4: breaks are "in the shift schedule" | `pb.xiuxi_min` = 60, except L3 night shift = 30. Shifts with `kaiban='N'` have no reports and no stops | Planned time = 720 − break − planned stops, open shifts only |

## 3. Open questions for the expert

1. **Microstop boundary.** Is a stop of exactly the threshold a microstop (≤, as the manual's "以下" implies) or only below it? I used ≤, on actual seconds.
2. **Merge, then threshold.** I merge overlapping stops first, then apply the threshold to the merged event.
3. **OEE at month level.** A×P×Q is computed from monthly machine totals. A per-shift product averaged over the month would differ slightly.
4. **Plant OEE weight.** I weight by the bottleneck machine's planned time per line. Each line's planned time could also mean something else.
5. **Defect rate and sample quantity.** These are attributed to the lot's first-inspection date, the same as the lot pass rate. The manual specifies this only for the lot pass rate.
6. **Inspection date.** Inspection month uses the calendar day of `jy_sj`, not the 08:00 production day.
7. **Equipment run time for MTBF.** It is planned time minus downtime loss, including trial shifts. Changeover therefore shortens run time. Is that intended?
8. **Pack-spec copy in the return metric.** `responsible_return_qty` carries an inline copy of `item_pack`, because the table lives in MES and the returns in QMS. It must be resynced whenever pack specs change.
9. **Unconfirmed code meanings.** Machine `STATUS=S` = decommissioned, and `zf` = void (作廢), are inferred from the data. Please confirm.
10. **Scrap/rework on kg rows.** Kilogram scrap and rework quantities are converted with the same unit weight as good parts.
11. **PM plans.** `pm_plan` has no status, and 5 plans have no maintenance order. Both count as not achieved.
12. **No acceptance questions yet.** Please add eval questions to protect these definitions. The eval file is protected, so I could not add them via MCP. Suggested checks:
    - November output (225,426, not 225,072)
    - L2 OEE uses the bottleneck machine
    - Return ppm with box conversion
    - MTTR uses stop records
    - Microstop threshold of 5 min

## 4. Tool problems

1. **Draft Sources are fully blocked.** describe_source, profile and query all refuse until the Source is approved, so you cannot start from blank. The steward had to approve the Sources first.
2. **Document sha256 is not filled in.** `propose(document)` leaves `sha256` empty and gaps() reports it, even though the entity marks it `content_hash("path")`. Workaround: I computed the file's sha256 and set it with `update`.
3. **compute can try to join across databases.**
   - Dimensions are found through any table whose single key has the same semantic type, and through any n-1 relation, without checking the Source.
   - A QMS metric with a key typed `item_no` or `customer_id` would therefore be joined to MES tables, and the SQL would fail.
   - Workaround: QMS metrics leave item and customer columns untyped, and cross-database relations are declared `n-n`.
   - Also, ratio_to cannot work across Sources: return ppm has to be two computes divided by hand.
4. **Timestamp formats break period filters.**
   - For a string time column, `time_bound` only substitutes YYYY/MM/DD into the format. A format like `YYYY-MM-DD hh:mm:ss` would produce the literal bound `'2026-11-01 hh:mm:ss'` and compare wrongly.
   - Workaround: `timestamp_s` and the timestamp fields use the prefix format `YYYY-MM-DD`.
   - The time column must have the same semantic type as `time_field`, so production-day metrics point `time_field` at `pb.sc_rq` (`sch_prod_date`), which is a proxy.
5. **Code labels collide with other names.** Code labels and aliases share the business name layer, so common labels ("取消", "已結案", "件", "試產", "故障", "計畫停機") collided across codesets and concepts. I had to qualify the labels (e.g. "退貨取消", "試產（TR）").
6. **Ids are package-wide.** Ids are unique across kinds, so a field and a codeset cannot both be `wo_type`; I renamed fields to `wo_kind`, `wo_state`, `machine_stat`.
7. **Draft rules cannot be checked.** Rule coverage (`sql_any`) only applies to approved rules, so it could not be verified at propose time. I checked coverage by hand. Approval order matters: approve metrics and concepts before rules, or together.
8. **context and compute ignore drafts.** "11 月二線 OEE 多少" therefore matched nothing until approval, and the question is now in `unmatched_questions`.
9. **The smoke question is incomplete.** `evaluate` reports eval question B01 has no `naive` field.

Files: generators and SQL are in `/tmp/claude-0/s/092506221805/scratchpad/fbuild/`. `sql/*.sql` holds every metric's SQL. `batch.py` and `mc` run many MCP calls in one stdio session.

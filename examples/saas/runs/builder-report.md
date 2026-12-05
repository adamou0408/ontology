# Builder report: saas semantic layer (Lumen Cloud billing DB)

Built from blank on 2026-12-05 (SEMANTIC_TODAY=2026-12-01), identity `builder`. All writes went through MCP `propose`/`update`.
Only the Source `billing` is approved (by `steward`). Everything else is a **draft**, waiting for the domain expert.

## 1. Counts by kind

| kind | count | status |
| --- | --- | --- |
| source | 1 (`billing`) | approved (steward) |
| document | 1 (`finance_handbook`, sha256 set) | draft |
| semantic_type | 10 | draft |
| codeset | 26 | draft |
| table | 15 (every table in the DB) | draft |
| field | 138 (every column in the DB; `gaps()` = 0) | draft |
| relation | 23 (all n-1 FKs) | draft |
| rule | 16 (all with `sql_any`) | draft |
| concept | 4 | draft |
| metric | 29 | draft |
| **total** | **263** (262 pending) | |

Acceptance questions: B02–B19 were added to `eval/builder.yaml`. Each has a gold and a naive SQL, and each naive result differs from its gold.
Current `evaluate()` is 1/19 because the metrics are still drafts. I ran a **scratch copy** of the package with every object flipped to approved (`/tmp/.../scratchpad/simroot`, not the real package). There, `evaluate()` = **19/19**, and `compute` works for every metric, including ratio_to, compare, group_by on account_region/segment and plan_product_line, and the codeset labels.
B01 (from the lead) has no `naive`, so `evaluate` reports a gold_problem on it. I did not edit B01.

## 2. What was built

**Shared conventions (inside every metric SQL)**
- A recursive `tree` CTE maps each account to its **top parent** (`customer_id`). It sets `excluded` when the account or any ancestor is `is_test`, or when its type is `internal` or `sandbox`.
- Dates are **Taipei calendar dates** (`AT TIME ZONE 'Asia/Taipei'`). Time outputs use the type `taipei_date`.
- Month-end snapshot = the state just before the 1st of the next month at 00:00 Taipei: `valid_from < t AND (valid_to IS NULL OR valid_to >= t)`.
- Versions with `change_reason='migrated'` are treated as already existing before go-live. This gives a 2024-12-31 opening-book snapshot, so customers who were already paying at go-live are not counted as "new" in Jan 2025.
- Amounts are divided by `10^currencies.exponent`.
  - MRR family: converted with that year's 1/1 budget rate. Month-over-month, GRR and NRR convert both ends at the **later** year's rate.
  - Financial metrics: converted with the spot rate on or before the Taipei date.

**Metrics** (every one has outputs, time_field, definition, not_, examples, basis, and Chinese and English aliases):

| group | metrics | additivity |
| --- | --- | --- |
| Recurring revenue | `mrr`, `arr`, `paying_customers`, `paid_seats` | snapshot (one month-end per period) |
| Customer flow | `new_customers`, `reactivated_customers`, `churned_customers`, `opening_paying_customers`, `mrr_movement` (new / expansion / contraction / churn / reactivation) | additive (monthly) |
| Retention | `grr_retained_mrr` / `grr_base_mrr`, `gross_churned_mrr`; `nrr_current_mrr` / `nrr_base_mrr` (snapshot) | ratio via `ratio_to` |
| Trials | `converted_trials` / `new_customer_trials` | additive, by trial start date |
| Revenue | `recognized_revenue` (allocated daily, rolled up by month; revenue_type), `deferred_revenue` (snapshot), `billings` | |
| AR & cash | `accounts_receivable` (snapshot, aging_bucket), `cash_collected` (payment / refund / dispute_lost), `refunds_amount`, `disputes_opened`, `disputes_lost_amount`, `days_to_collect` (avg) | |
| Payments | `card_first_attempt_failures` / `card_first_attempts` | ratio |
| Usage | `api_calls`, `usage_volume` (by meter) | additive |

Key values from the scratch run:

| metric | value |
| --- | --- |
| MRR, 2026-10 month-end | 9,750,090 USD |
| ARR, 2026-11 month-end | 123,647,177 USD |
| Paying customers, Oct | 1,500 |
| Logo churn, Oct | 1.36% |
| GRR, Nov | 98.83% |
| NRR, Nov | 104.5% |
| Trial conversion, Sep | 66.7% |
| Recognized revenue, Oct | 10,385,262 USD |
| Deferred revenue, Nov | 54.2M USD |
| AR, Nov | 9,434,861 USD |
| Cash collected, Nov | 14,916,819 USD |
| Card failure rate, Nov | 7.05% |
| API calls, Oct | 2.61B |

**Rules (16):**
- `exclude_test_accounts`, `exclude_internal_sandbox_accounts`, `roll_up_to_top_parent`
- `exclude_void_draft_invoices`, `tax_is_not_revenue`, `issued_credit_notes_only`
- `dedupe_usage_events`, `taipei_calendar`
- `successful_refunds_only`, `successful_payment_statuses`
- `recurring_lines_only_for_mrr`, `mrr_counts_active_past_due`
- `mrr_budget_fx`, `finance_spot_fx`, `minor_currency_units`
- `do_not_use_subscription_mrr_column`

I checked locally that every metric and concept SQL contains a `sql_any` fragment for every rule that applies to it.

**Concepts (4):** `customer_logo`, `excluded_account`, `paying_customer` (current list), `paused_customer`.

## 3. Handbook vs data conflicts (the semantics follow the data; each one is flagged)

1. **Sandbox account type exists but is not in the handbook.** There are 38 `account_type='sandbox'` accounts (Sandbox – …, sbx-…, (UAT)), with 91 paid invoices (about 3.1M in minor units, mixed currencies) and 7.4k usage events. I exclude them like test accounts.
2. **Quarterly plans.** The handbook only says annual plans are divided by 12. The data has quarterly plans stored as `billing_interval='month', interval_count=3`. I divide by `interval_count`.
3. **`subscriptions.mrr` is unreliable.** It does not divide quarterly plans by 3, ignores `unit_amount_override`, is stale after downgrades, and is stored in minor units. Its sum is about 10× the real MRR. Not used.
4. **`credit_notes.amount` includes tax.** I checked: `tax_amount/amount = rate/(1+rate)`. The revenue reduction uses `amount − tax_amount`, and AR subtracts the full `amount`.
5. **Payment statuses `refunded` and `disputed` are payments that succeeded first.** If cash counted only `succeeded`, refunds would be subtracted twice (refunds are 278 full refunds plus partial ones).
6. **Usage events contain duplicates.** About 21.3k duplicate rows by `idempotency_key`, including a `replay` batch on 2026-10-20. Deduplicated.
7. **`invoices.paid_at` lags the payment time** by 0–6 days on 10% of invoices. The handbook says to use payments; I did.
8. **November 2026 usage is not invoiced yet** (usage is billed early the next month). Recognized usage revenue for Nov is therefore 0 in the data.
9. **Price increase.** The handbook says existing subscriptions keep the old price until a plan change. In the data, 81 downgrades after 2026-04-01 kept the v1 price. I use the price_id recorded on the version.
10. **No 2024 budget rate.** The 2024-12-31 go-live snapshot uses the 2025 budget rate.
11. **`accounts.status` and `accounts.churned_at` disagree with subscriptions.** 7 accounts marked "churned" and 49 marked "prospect" are paying at Nov month-end. Not used for metrics.
12. **Spot rates only exist Mon–Fri.** This matches the handbook, and the fallback to the prior business day is implemented.

## 4. Open doubts for the domain expert (numbered)

1. Should sandbox/UAT accounts be excluded everywhere (MRR, revenue, cash, AR, usage)? Their invoices are actually paid.
2. Churn, GRR and churn rate are monthly. For a quarter or a year, should they be computed directly over the window (opening customers at the window start vs. the window end, as the handbook implies), rather than summing monthly numerators and denominators as `compute` would?
3. Snapshot metrics (MRR, ARR, paying customers, seats, AR, deferred, NRR) are only correct with a single-month `period`. Is "MRR for Q3" meant as the September month-end?
4. Trial conversion: should cohorts be attributed by trial **start** (current choice) or trial **end**? Do we count trials or distinct customers? Should trials still inside the 30-day window be excluded from the denominator?
5. Card failure rate denominator: currently invoices whose first attempt was by card (this includes about 106 manual invoices). Should it be limited to `subscriptions.collection_method='charge_automatically'`?
6. Cash collected, refunds and dispute losses: which FX rate (event-date spot is assumed)? Should cash be reported in USD at all?
7. AR history: `uncollectible` invoices have no write-off date, so they are excluded from **all** historical month-ends. Should they count as AR before the write-off?
8. AR: should a credit note issued after the month-end but before the close count? (Currently: only notes issued before the snapshot instant.)
9. Deferred revenue ignores credit notes. Should a credit note reduce deferred revenue for its unexpired service period?
10. Recognized revenue for uncollectible invoices stays recognized (bad debt is separate). Is that correct?
11. Is MRR movement for a customer who goes from paused to cancelled reported as contraction (at pause) and then nothing (at end)? Currently the churn month shows no MRR change, and churned_customers counts them only when the start month had MRR > 0.
12. Should go-live customers (2025-01-01) whose first version is `migrated` but whose data starts mid-2025 be treated as existing customers? (Current approach: yes for all `migrated` versions.)
13. The handbook says partners count as paying customers. Partner segment, region and country come from the partner itself (top parent). Confirm.

## 5. Tool problems hit

- **Labels and aliases collide across codesets.** Code labels share the business-layer namespace with metrics and concepts, so labels such as 試用中, 暫停, 成功/失敗, 匯款, 客戶, 扣款失敗 and API calls collided between unrelated codesets and metrics. I had to prefix labels (變更：…, 明細：…, 訂閱…, 退款…). This is very noisy for code values.
- **Object ids are global across kinds.** A field named `currency_code` collided with the semantic_type, and a metric `usage_quantity` collided with a field.
- **`compute` and `list_dimensions` only use approved objects.** Draft metrics cannot be dry-run, so I tested with a scratch copy where everything was flipped to approved.
- **Snapshot metrics have no "as-of a period end" semantic in compute.** `additivity: snapshot` blocks time grouping and compare, but a quarter or year `period` still sums all month-ends. `:as_of` exists but can only bind to today, and executable checks would not bind it, so the snaps CTE uses `now() AT TIME ZONE 'Asia/Taipei'`. As a result the gold SQL also depends on the wall clock.
- **Ratios through `compute` are monthly only** (see doubt 2). Gross revenue churn is expressed as `gross_churned_mrr ÷ grr_base_mrr`.
- **Typing `subscription_id` or `invoice_id` as keys** would create a second path to `accounts` (child account vs. top parent) and force `via`. I left them untyped in the metric outputs.
- **`evaluate` requires a `naive` on every question**, including the lead's B01, which has none.
- **`mcp_call.py` starts one server per call** (about 2–5 s each). I used a single-session batch client for the roughly 300 writes.

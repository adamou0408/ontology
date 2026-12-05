# saas_mock — schema only

A B2B SaaS company ("Lumen Cloud") that sells seat-based subscription plans plus metered API usage.
This folder holds only the structure of the database; it says nothing about how metrics should be computed.

- Engine: PostgreSQL. Database name: `saas_mock`.
- Build: `python examples/saas/mock/build_saas.py [ADMIN_DSN]` (default `postgresql://dev:dev@localhost/postgres`); it drops and recreates `saas_mock` from a fixed seed.
- `schema.sql`: DDL of all tables (regenerate with `build_saas.py --schema-out schema.sql`).
- The billing system went live on 2025-01-01. Usage metering data starts 2025-12-01. The extract ends 2026-11-30.

## Tables

| table | one row per |
| --- | --- |
| `currencies` | currency |
| `fx_rates` | currency × date × rate type |
| `accounts` | customer account (accounts can have a parent account) |
| `plans` | sellable plan |
| `plan_prices` | plan × currency × price version |
| `coupons` | coupon definition |
| `subscriptions` | subscription |
| `subscription_versions` | period of a subscription with unchanged plan, price, quantity and state |
| `invoices` | invoice |
| `invoice_lines` | invoice line |
| `credit_notes` | credit note issued against an invoice |
| `payments` | payment attempt |
| `refunds` | refund attempt |
| `disputes` | card dispute (chargeback) |
| `usage_events` | metered usage event received from clients |

## Approximate row counts

| table | rows |
| --- | --- |
| accounts | 2.7 k |
| subscriptions | 3.0 k |
| subscription_versions | 4.6 k |
| invoices | 28 k |
| invoice_lines | 31 k |
| payments | 31 k |
| usage_events | 1.8 M |

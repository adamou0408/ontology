# Production-readiness review #2: semantic-layer MCP server (snapshot eval_code6 @ 03a0ad6)

Reviewer: independent and read-only. Target deployment: one company server, one MCP server process per department, staff Claude agents connecting over HTTP, reading a PostgreSQL copy of the ERP.

Evidence method:
- Code reading of `src/semantic_mcp/*`, `docs/deploy.md` and `DECISIONS.md`.
- Test suite on the snapshot: 967 passed, 5 skipped, 1 xfailed (a known English-stemming limitation).
- Live probes against `serve --http` on port 8765, using a scratch copy of the semantics at `scratchpad/rr2/`, four tokens (2 stewards, 1 analyst, 1 business) and only read-only SQL on erp_mock. The probe client is `scratchpad/rr2/bin/c.py` and the audit output is `scratchpad/rr2/audit.jsonl`.
- One probe was blocked by the sandbox: querying a draft Source. R-04 is judged from code only.

## Verdict: READY WITH CONDITIONS. It cannot be deployed as-is.

The engineering has caught up with almost all of review #1:
- HTTP plus per-user token, roles, and package ACLs
- two-person approval with author exclusion
- approved-only Sources
- a SQL guard plus a startup privilege check
- LIMIT pushdown with a server-side cursor and a byte cap
- clamps on fan-out
- an audit log of every call, including 401s
- package file locks and atomic writes
- a pinned lockfile

Go-live still depends on three blocker conditions, and none of them are big code changes:
1. **Sensitive-column protection is not real yet.** Only 1 of 64 fields is classified. An unclassified sibling column gives the masked value away (N-2). The D-058 startup check fails open when a table name does not resolve (N-1).
2. **The H-004 accuracy gate has not been measured on the real schema** (R-05 / OQ-032).
3. **A-level decisions are still `assumed` and not confirmed by the user:** D-029 (token auth instead of SSO), D-038 (roles) and OQ-037.

## R-01..R-22 status

| id | status | evidence |
|---|---|---|
| R-01 HTTP/auth | **fixed** (SSO deferred, OQ-037 open; D-029 still assumed) | deploy.py:136-148 `build_http_app` with `TableTokenVerifier`. Probe: wrong token → 401, logged as `unauthenticated`. A biz token on a stew1 session → 404 "Session not found". The DB URL lives only on the server. |
| R-02 identity/approval | **fixed** | Identity comes from the token (`gov.identity = current_user_name`). Package ACL is checked in `ToolHook.check` and again inside the lock (`authorize_write`). The `approvers` list is supported, and the author may not approve. Probe: stew1 approve → 1/2. stew2 (the author) → `denied`. |
| R-03 PII masking | **partial** | App-layer masking now covers query, fanout, profile and compute dimensions (D-034/047/048/059). The D-058 startup check works: in prod mode on the mock it exited with "coptd.td011 readable". It is still partial for three reasons. Only 1 of 64 fields is classified. Masking is bypassable by design: `SUM(td011) GROUP BY pk` returned per-line prices, which is documented. The DB check has gaps (N-1, N-2, N-4). |
| R-04 draft Source exec | **fixed** (code) | server.py `_source_url` refuses a Source that is not approved. `SEMANTIC_ALLOW_DEV_URL` defaults to 0 (sources.py `dev_mode`). `may_execute` also covers evaluation. No live probe (sandbox denied). |
| R-05 H-004 gate | **open** | STATE.md: the ERP L-set is 18–19/20 on the **mock**. The real-schema run (OQ-032, export due week 3) has not happened, and the "2 weeks with no new 口徑 (definition) errors" condition has not been measured. |
| R-06 guard bypass | **fixed** | sources.py:47-63 deny list now includes `ts_stat`/`ts_rewrite`/`query_to_*`/`pg_stat_get_*`. Any function whose string argument looks like SQL is refused. `_check_role` refuses superuser, `pg_read_all_data`, `pg_monitor` and similar. Probe: `pg_stat_activity` was rejected. |
| R-07 memory | **fixed** | sources.py `run`: `LIMIT` is wrapped around the query, plus a `DECLARE … CURSOR`/`FETCH` loop and the `SEMANTIC_MAX_RESULT_BYTES` 20 MB cap. |
| R-08 approve memory | **fixed** | governance.py:862-894 `_sql_value` computes `SELECT agg(..) FROM (sql) q` with limit=1. `SEMANTIC_EVAL_MAX_ROWS` applies. |
| R-09 fanout limits | **fixed** | server.py `fanout`: depth is clamped to 0..5 and rows to the cap. The deadline is 45 s and `FANOUT_MAX_INPUTS` applies. KeyError/ValueError/TypeError become `{"error"}`. |
| R-10 audit | **fixed** | audit.py, `ToolHook._log`, `AuthFailureLog`. Probe: every call is logged with user, args, status and ms. `application_name=semantic_mcp:<user>` is set. |
| R-11 concurrency | **fixed** | governance.py:200-232 uses `package_lock` (RLock + `fcntl.flock`). The CAS `_on_disk` re-check happens before commit. Writes are atomic with fsync. Probe: 8 parallel proposes and 6 parallel updates of one object gave versions 1..7 with no gaps and no loss. Residual risk: N-7. |
| R-12 rules warn-only | **accepted, D-030** (and D-033 compute applies rules) | |
| R-13 DB hangs | **fixed** | `connect_timeout` 5 s, `pool_pre_ping`, pool_size 2 + 3. Statement timeout 30 s. A SQLite progress handler handles timeouts there. |
| R-14 error leaks | **fixed** (residual: boolean oracle) | `safe_error`: quoted values are replaced with "…". Data-class errors (22/23/54) have their digits stripped. Connection errors become "DB unreachable". Probes: `current_database()::int` → `"…"`, `chr(max(td011)*1e5)` → `…`. A divide-by-zero oracle still works, which is inherent and why the DB REVOKE is the real control. |
| R-15 config validation | **fixed** (content gap: no `sales` package) | deploy.py `prepare` exits with code 2 on an unknown package, semantic errors, an unwritable audit log, a missing `url_env`, an unsafe role, or a bad auth file. Only `core` exists, so per-department packages are still unbuilt. |
| R-16 reload cost | **fixed** | The `_fingerprint` skips `.history`, `.drafts`, `.git` and lock files. Not benchmarked at roughly 10k objects. |
| R-17 v1 surface gaps | **accepted, D-031/D-039** | |
| R-18 durability | **fixed, needs config** | `_atomic_write` with fsync. The `.history` append is fsynced. `SEMANTIC_GIT_COMMIT=1` auto-commits, but it is **off by default**. |
| R-19 shared role | **fixed** (doc) | `_DENY_TABLES` (pg_stat_activity, pg_shadow…). Per-department roles are described in deploy.md §1.1. Not enforced, since the server cannot tell whether a role is shared. |
| R-20 packaging | **fixed** | `mcp>=2.3,<3`. `requirements.lock` pins 44 packages, including uvicorn, starlette and sqlglot. There are no hashes, pytest is in the prod lock, and no version is reported (low). |
| R-21 approval coverage | **partial / accepted D-055** | Approval now returns an `untested` warning, and `require_eval` exists. The core `package.yaml` sets **neither `approvers` nor `require_eval`**. OQ-038: 6 metrics have no question. |
| R-22 input size | **partial** | `SEMANTIC_MAX_PAYLOAD_BYTES` 64 KB. `evaluate` is removed from business (D-057), but there is still no rate limit for analyst/steward and no per-user call rate limit. |

Totals: fixed 14 (R-01, 02, 04, 06–11, 13–16, 18, 19, 20 counted with their notes), partial 3 (R-03, R-21, R-22), accepted 2 (R-12, R-17), open 1 (R-05).

## New findings

| id | sev | blocker? | area | finding | evidence | fix |
|---|---|---|---|---|---|---|
| N-1 | high | **yes** | D-058 check | `readable_columns` resolves tables with `to_regclass(quote_ident(t))`. A schema-qualified name (`public.coptd`) or any case difference from the real table (`COPTD`, and entities.py:50 gives `COPTC` as the example) does not resolve. Such a column is **silently skipped**, so the startup check passes while the column is readable. The check **fails open**. | Probe: `readable_columns(url, [("coptd","td011"),("public.coptd","td011"),("COPTD","td011")])` → only `coptd` returned. Code: sources.py `_COLUMN_PRIV_SQL`, comment "表或欄位不存在的不列（不報錯）" (missing tables or columns are not listed and raise no error). | Resolve with `to_regclass(t)`, falling back to lower(). Treat any sensitive (table, column) that does not resolve as a **startup failure**. Add tests for uppercase and schema-qualified names. |
| N-2 | high | **yes** | classification | Only `order_line_price` (td011) is confidential. `coptd.td012` (line amount = qty × price) is unclassified, so price = td012/td008 shows in plain text. Salesperson names, customer names and the like are not classified either. Masking td011 therefore protects nothing, and the D-058 check only looks at that one field. | Probe: `SELECT x.* FROM coptd x` → td011 `***`, td012 `70840.0`, td008 `4`. Also `profile` `top` values for td012. grep: 1 `sensitivity: confidential` in the semantics. | Before go-live, do a classification pass over the **real** schema covering cost, price, margin, amount-derivable columns and PII. Get it reviewed by the data owner (A-level). Treat every derived column as sensitive too. |
| N-3 | high | no (needs decision) | masking vs metrics | Strict REVOKE of td011, as D-058 requires, breaks `unshipped_amount`, which computes `(td008-td009)*td011`. Setting `SEMANTIC_ALLOW_SENSITIVE_READ=1` instead reopens the bypasses. Compute with `group_by:["order_key"]` (business role) returns per-order amounts, which is accepted under D-048 but derives price for single-line orders. | Probe: biz `compute unshipped_amount group_by order_key` → per-order values. | Decide per department: expose a DB view or column-safe derived column for the metric, or make td011 non-confidential for sales. Do not ship with ALLOW_SENSITIVE_READ. |
| N-4 | medium | no | D-058 coverage over time | The check runs **once at startup**. It is skipped with only a warning if the DB is unreachable then, and it is never re-run. `engine()` re-checks superuser but not column privileges. A daily ETL that recreates tables, together with deploy.md §1's `ALTER DEFAULT PRIVILEGES … GRANT SELECT`, or a newly approved `sensitivity`, re-exposes columns until the next restart. Separately, `SEMANTIC_ALLOW_DEV_URL=1` silently disables the check. | deploy.py:93-130 (only caller of `readable_columns`). sources.py `engine` / `_check_role`. | Run the check on first connection of each engine and periodically (or after each approval of a field), failing closed. Log a loud warning when dev mode skips it. Remove `ALTER DEFAULT PRIVILEGES` from the per-department role recipe. |
| N-5 | medium | no | privacy | `gaps()` returns the last 20 **raw unmatched questions of all users**. The business role can call it. `ToolHook._filter` filters the `gaps` list but not `unmatched_questions`, and the records have package only, with no user. If departments share `SEMANTIC_ROOT`, the leak crosses departments. | Probe: stew1 asked "王小明 身分證 A123456789 …" ("Wang Xiaoming, national ID A123456789 …"). biz `gaps()` returned it verbatim. | Exclude `unmatched_questions` for non-stewards. Filter by package. Consider redacting IDs and phone numbers before logging. |
| N-6 | medium | no | deployment | deploy.md §3's command uses `--host 0.0.0.0`. With a non-local host the SDK turns off DNS-rebinding and Host checks, and the server speaks plain HTTP, so a client that skips nginx sends its bearer token in clear. The nginx example is right (127.0.0.1); the command contradicts it. | docs/deploy.md §3 first code block. mcp `server.py:1164` only auto-enables protection for localhost. | Bind to 127.0.0.1 behind the TLS proxy (or terminate TLS in uvicorn), and add a firewall rule for the port. |
| N-7 | low | no | approval integrity | `approve(id)` takes no expected version or hash. A proposer can `update` a draft right after an approver reviewed it, and the approver then approves the unseen version. Prior approvals are voided and the author cannot approve, so this needs a careless second approver. | server.py `approve(id, accept_change)`. Probe: 6 concurrent updates all returned ok (last writer wins on drafts). | Add an optional `version` (or `content_hash`) argument to approve and refuse on mismatch. |
| N-8 | low | no | auth defaults | `semantic_mcp token` prints a template with **no `role`**. A user with no role and no tools gets **all tools**, including query and profile (D-045 legacy). Startup does not warn about missing roles. | __main__.py `_token`. auth.py `User.allows`. check.py `auth_tool_warnings` only checks bad tool names. | Template `role: business`. Warn at startup, or refuse in HTTP mode, when role and tools are both missing. |
| N-9 | low | no | operability | There is no health or readiness endpoint (`/health` → 404), no metrics, no version in server info, and no per-user rate or concurrency limit. With pool 2+3, a sixth concurrent DB call waits up to 30 s for a connection. | Probe: 404. sources.py `_pool_size`. | Add `/healthz` (process plus DB ping), expose the version, and add a simple per-token concurrency limit. Size the pool to the department's headcount. |
| N-10 | low | no | governance ops | core has `approvals_required: 2` and authors cannot approve, so **at least 3 people with approve rights** are needed, otherwise steward proposals cannot take effect. `approvers` and `require_eval` are not set. | semantics/core/package.yaml. Probe: rrtype0, updated by both stewards, cannot be approved by anyone. | Set `approvers` (3 or more) and `require_eval: true` for metric-bearing packages. Close OQ-038. |
| N-11 | low | no | data retention | The audit log stores full SQL and context questions, which may contain PII. Rotation is external (logrotate) and a write failure is fail-open (stderr only). | audit.py `write`. | Put the audit log under the PII retention policy and alert on stderr "稽核紀錄寫入失敗" (audit log write failed). |

Blocker/high: N-1, N-2 (blockers); N-3 (high, needs a decision).

## Conditions for go-live

1. **Fix N-1**: the sensitive-column check must fail closed when a table or column cannot be resolved. Add the case and schema tests.
2. **Classification pass on the real schema** (N-2). Every cost, price, margin, amount-derivable and PII column gets `sensitivity`. The data owner signs off. Then create per-department PG roles with column-level REVOKE (deploy.md §1.1). The server must start **without** `SEMANTIC_ALLOW_SENSITIVE_READ`, `SEMANTIC_ALLOW_SUPERUSER` and `SEMANTIC_ALLOW_DEV_URL`.
3. **Resolve the N-3 metric/REVOKE conflict** per department, for example with a safe DB view.
4. **R-05**: re-run the eval on the real schema export (OQ-032). Meet H-004 (90% or better) before trial, and measure the 2-week window during the trial.
5. **User confirms the assumed A-level decisions** D-029, D-038 and OQ-037 (token table instead of SSO, roles). Business users get `role: business`, and every auth entry has a role (N-8).
6. **Deployment hygiene**:
   - Bind to 127.0.0.1 behind the TLS proxy (N-6).
   - Set `SEMANTIC_GIT_COMMIT=1`.
   - Keep the audit log on backed-up storage with a retention policy.
   - Give each department its own `SEMANTIC_ROOT` feedback directory, or apply the N-5 fix.
   - Restart, or re-run the privilege check, after any ETL that recreates tables (N-4).
7. **Governance**: at least 3 approvers on core, with `approvers` and `require_eval` set (N-10). Add the OQ-038 eval questions.
8. Build the department packages (`sales`, imports core) and run `fly check` green on them.

Recommended but not blocking: N-4 periodic re-check, N-5 gaps filter, N-7 version-pinned approve, N-9 health endpoint and rate limits.

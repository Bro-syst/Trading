# Operations And Observability

Status: `active_architecture_rule`

## Purpose

This document defines operational expectations for OTC Desk Backend.

## Runtime Configuration

Configuration must come from environment/settings, not hardcoded production
values.

Settings changes must update:

- `.env.example` or runbook where applicable;
- tests for validation/defaults;
- deployment notes if production behavior changes.

Secrets must not be committed to docs, tests or defaults.

The operational database checkpoint is singleton head
`0016_trading_workspace`.

The deployment configures separate Admin and Client frontend origins, audiences
and cookie names. Admin Portal uses port `5173` locally; the implemented Client
Portal uses port `5174`.

Staff-creation idempotency (`POST /api/admin/v1/staff`) additionally requires
`OTC_IDEMPOTENCY_HMAC_KEY` with at least 32
characters. Production startup rejects both the built-in development default and
the committed `.env.example` value `replace-with-at-least-32-characters`. The
value is excluded from settings repr and validation input details and must be
supplied through the deployment secret store; it must never appear in logs,
audit metadata or persistence.

## Health And Readiness

Current routes:

- `GET /api/v1/health`;
- `GET /api/v1/health/readiness`;
- `GET /api/v1/metrics` (operational Prometheus text endpoint, excluded from
  OpenAPI).

Readiness must check required runtime dependencies when they exist. If a new
dependency is added, define whether it affects readiness, degraded behavior or
only feature-level errors.

## Structured Operational Logging

The API and password-delivery worker emit one canonical JSON object as the log
message. The deployment log formatter/collector must retain that JSON message
without serializing request or exception objects. `OTC_LOG_LEVEL`
accepts only `DEBUG`, `INFO`, `WARNING` or `ERROR`; production rejects `DEBUG`.

Implemented event contracts are deliberately small and bounded:

| Event | Fields after `timestamp`, `level`, `event` |
| --- | --- |
| `http.request.completed` | validated/generated `request_id`, bounded `surface`, bounded `method`, integer `status_code`, capped `duration_ms` |
| `http.request.unhandled_failure` | validated/generated `request_id`, bounded `surface` |
| `dependency.readiness.completed` | validated/generated `request_id`, boolean `ready`, bounded `reason` |
| `password_delivery.batch.completed` | aggregate non-negative `claimed`, `sent`, `retried`, `dead_lettered` counts |
| `password_delivery.batch.failed` | no variable fields |

Request surfaces are only `admin`, `client`, `health`, `readiness`, `metrics`
or `other`; methods are the fixed HTTP method set or `OTHER`. Raw URL paths and
query strings never become fields. Worker events have no HTTP request and
therefore no request id; the process supervisor supplies instance correlation.
The worker converts an unexpected per-batch exception to a fixed safe failure
and its top-level process boundary emits only `error_code=internal_error`; raw
tracebacks and exception messages are forbidden on stderr.

Logs must not contain:

- raw paths, query strings, request/response bodies, headers or cookies;
- email addresses or other submitted identity values;
- raw passwords;
- raw setup/reset/refresh/CSRF tokens;
- raw TOTP codes;
- TOTP secrets;
- recovery codes;
- password/token hashes or protected capability envelopes;
- private keys;
- full token-bearing URLs;
- exception text, SQL or provider responses.

Request/correlation context should be propagated where available.

The backend validates or generates `X-Request-ID` for every HTTP request and
returns it in the response. Portal error handling may log this validated id and
a fixed event name, but must not log request headers, cookies, bodies, submitted
validation input or raw exception text. Unexpected Admin/Client API failures are
returned as the safe `internal_error` envelope; health and readiness retain their
existing status and body contracts.

## Metrics

`GET /api/v1/metrics` returns Prometheus `text/plain; version=0.0.4` with
`Cache-Control: no-store`. It exposes aggregate operational state only and has
no user, account, session, request-id, URL, email, token, code, secret, hash or
exception labels. It is intentionally not a browser API: production must
restrict it to the monitoring network at the ingress/firewall and must not
publish it through either portal origin.

Implemented families:

| Metric | Bounded labels |
| --- | --- |
| `otc_http_requests_total` | `surface`, `method`, `status_class` |
| `otc_http_request_duration_seconds` | `surface` and fixed `le` buckets |
| `otc_auth_security_outcomes_total` | `category`, `contour`, `result` |
| `otc_dependency_readiness_checks_total` | `dependency`, `state` |
| `otc_dependency_ready` | `dependency` |
| `otc_password_delivery_batches_total` | `result` |
| `otc_password_delivery_messages_total` | `result` |

HTTP labels collapse unknown input to `other`, `OTHER` or `unknown`.
Authentication metrics are derived from the already-sanitized security-audit
event and are published only after the owning database transaction commits;
rollback and savepoint rollback discard queued outcomes. The database audit is
the authoritative security record: metrics are not an audit or billing store.

The registry is process-local and resets on restart. Scrape and aggregate every
API worker independently. The password-delivery process updates the same
bounded registry inside its own process and emits the matching structured batch
event; because the worker has no HTTP server, production monitoring derives the
cross-process delivery series from those aggregate events or a supervisor-side
collector. It must not scrape the API process and assume those counters describe
the separate worker.

At minimum alert on sustained readiness failure, elevated Admin/Client login
failure or lock outcomes, 5xx request outcomes, repeated delivery batch failure,
dead letters and absence of supervised worker batch events. Thresholds belong
to the deployment capacity/SLO configuration, not application constants.

## Audit

Security-sensitive actions must create transaction-local audit evidence:

- login/session events;
- password setup/reset;
- TOTP changes;
- operator lifecycle changes;
- client account/user lifecycle changes;
- session revoke/logout-all.

Audit metadata must be sanitized.

Runtime Admin auth/session/password/TOTP (`admin.auth.*`) and internal
Admin-management (`admin.platform_admin.created|blocked|archived|sessions_revoked`)
events use the required `AdminSecurityAuditWriter` application port. Authenticated
operations record the acting Admin and target separately; public login/password
flows record a null actor and only a safely resolved target UUID. Each event has
an explicit result, and mutation plus event commit or roll back together.
Operator CLIs write their own prefixes: `operator.platform_admin.*` and
`operator.totp_secrets.rotated` (Platform Admin and TOTP-rotation CLIs) and
`ops.client_account.*` / `ops.client_user.*` (Client IAM CLI).
Platform Admin and TOTP-rotation CLIs obtain a stable operator actor reference
only from `OTC_OPERATOR_ACTOR_REF` supplied by the trusted execution
context; argv cannot override it.

Client auth writes only the `client.auth.login_succeeded`,
`client.auth.login_failed`, `client.auth.login_locked`,
`client.auth.session_refreshed`, `client.auth.session_revoked`,
`client.auth.logout_all`, `client.auth.password_setup_completed` and
`client.auth.password_reset_completed` facts. Metadata contains safe Client ids
and counts only.

Client TOTP adds exactly
`client.auth.totp_enrollment_started`, `client.auth.totp_enabled`,
`client.auth.totp_disabled`, `client.auth.totp_challenge_failed`,
`client.auth.totp_login_succeeded` and
`client.auth.totp_reset_by_operator`. Their metadata is limited to safe ids and
counts; codes, factor secrets, challenge/cookie/token values and exception text
are forbidden.

Admin client management adds `admin.client_account.*` and
`admin.client_user.*` events for create, lifecycle, explicit session revoke,
password replacement and TOTP reset. Metadata contains the Admin actor id,
target account/user ids, status transition and aggregate counts only. In the
Trading application the Admin API routes only the user events
(`admin.client_user.*`); `admin.client_account.*` events are emitted by the
not-routed account use cases. Passwords,
raw idempotency keys/bodies, HMAC fingerprints, TOTP material, challenges,
cookies and session tokens are forbidden.

Creation replay state is stored in `client_admin_idempotency_records` at
Alembic head `0016_trading_workspace` (table created by `0011`). Only SHA-256 raw-key hashes,
keyed-HMAC canonical-intent fingerprints and schema-validated safe creation
responses are persisted for exactly 24 hours using PostgreSQL database time.
The claim, target/Auth Hub writes and audit share one Unit of Work; failed
target/audit work leaves no committed claim. Readiness response shape is
unchanged, but deployment must migrate to this head before serving these routes.

## Email Outbox

Email outbox rows must not store raw token-bearing URLs, raw tokens, passwords,
TOTP secrets or recovery codes.

Template context must be safe for persistence and support/debug inspection.

Password actions use the shared `pd1` protected-capability contour and the
supervised `scripts/password_delivery_worker.py` process. The API transaction
persists only the token hash, protected envelope and safe template metadata.
The worker contacts SMTP outside database transactions, records fixed error
classes, applies bounded retry/dead-letter policy and writes safe
`password_delivery.*` audit events. Stdout contains aggregate batch counts;
neither output stream may contain provider exceptions, credentials, envelope
contents or links.

Migration `0014_password_delivery` is a maintenance-fenced, forward-only
application rollout because pre-0014 writers cannot satisfy its token/outbox
constraints. Production release must stop and verify absence of old writers,
rehearse backup restore, migrate, deploy only compatible API/worker binaries and
smoke both contours before reopening traffic. After the first protected row,
rollback means roll forward to a corrected compatible build; schema downgrade
requires the separately authorized pre-migration database restore procedure.

Queue depth, oldest due row, fixed dead-letter class and worker restarts are
required signals. API readiness does not claim SMTP delivery readiness because
delivery is an independently supervised background process. At-least-once
delivery and manual recovery/key-rotation procedures are documented in
`backend/docs/guides/password_delivery_operations.md`.

## Management Scripts

Scripts under `scripts/` must:

- be idempotent where practical;
- avoid printing secrets unexpectedly;
- return non-zero on failure;
- have tests for parsing/critical behavior when changed;
- be documented in `docs/development/local_runbook.md` or `docs/guides/`.

Current scripts: `platform_admin_cli.py` (plus `create_admin.py` and
`create_platform_admin.py` shortcuts to `create`), `client_user_cli.py`,
`password_delivery_worker.py`, `totp_secret_key_cli.py`,
`auth_retention_cli.py` and the disposable-database `reset_db.py`.

The backend provides `scripts/client_user_cli.py` for
account/user bootstrap and recovery. It requires explicit `dev`/`test`/`prod`
selection, validates exact singleton migration head
`0016_trading_workspace`, keeps
passwords out of argv/output/audit and disposes its engine. The full command
surface is documented in `docs/guides/client_user_cli.md`.
The `reset-totp` command invalidates factor/pending/challenge state and
revokes the target user's Client sessions in one application Unit of Work.

Admin and Client sessions share the lifecycle fields introduced by
`0015_session_lifecycle`: fixed absolute expiry, refresh-advanced bounded idle
expiry and paired revocation timestamp/reason. The scheduled
`scripts/auth_retention_cli.py` command deletes only terminal authentication
records in bounded, idempotent batches with count-only output. A non-terminal
password-delivery row prevents its token from being pruned; terminal outbox
history is preserved through `ON DELETE SET NULL`. Scheduling, monitoring and
recovery are defined in
`backend/docs/guides/auth_session_retention_operations.md`.

## Final Gate

Final acceptance uses:

```bash
bash scripts/final_gate.sh
```

The gate currently runs:

```bash
poetry run pytest -p no:cacheprovider --cov=app --cov-branch --cov-report=term-missing
poetry run ruff check .
poetry run mypy src/app scripts
poetry check --lock
poetry run alembic heads
```

If a change modifies final acceptance requirements, update this document,
`README.md`, runbook and tests/evidence in the same increment.

## Degraded Behavior

New integrations must define:

- timeout behavior;
- retry policy;
- user/operator-safe error;
- audit/log visibility;
- readiness impact;
- manual recovery path.

Do not hide production dependency failures behind silent success.

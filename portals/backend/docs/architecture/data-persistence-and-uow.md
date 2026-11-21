# Data Persistence And Unit Of Work

Status: `active_architecture_rule`

## Purpose

This document defines persistence, SQLAlchemy, Alembic, repository and
transaction rules.

## Database Ownership

OTC Desk Backend owns one backend database/schema for both isolated portal
contours. The current singleton Alembic head is
`0016_trading_workspace`.

The contour migration is `0008_client_contour_foundation`. Its downgrade is
allowed only while no `client_panel` row exists in any affected shared table.
Auth account uniqueness is `(email_normalized, contour)`, so one normalized
address may exist once in each contour and lookup must always include contour.

Current source-of-truth tables include auth/session/security/operator data.
Future OTC Desk business tables (quotes, orders, deals, balances, ...) require
a reviewed TZ and migrations.

Migration chain (revision id is what `alembic heads` prints; the file name may
differ):

| File | Revision id | Scope |
| --- | --- | --- |
| `0001_stage_1_baseline.py` | `0001_stage_1_baseline` | empty baseline |
| `0002_security_foundation.py` | `0002_security_foundation` | sessions, audit, outbox |
| `0003_auth_hub.py` | `0003_auth_hub` | Auth Hub accounts and password tokens |
| `0004_admin_contour.py` | `0004_admin_contour` | admin users and TOTP enrollments |
| `0007_cross_contour_hardening.py` | `0007_cross_contour_hardening` | wider admin TOTP secret columns (0005/0006 do not exist) |
| `0008_client_contour_foundation.py` | `0008_client_contour_foundation` | allow `client_panel` in shared contour checks |
| `0009_client_identity.py` | `0009_client_identity` | client accounts/users |
| `0010_client_totp_challenge.py` | `0010_client_totp_challenge` | Client TOTP and login challenges |
| `0011_client_management_idempotency.py` | `0011_client_admin_idempotency` | Admin client-management idempotency (now used by `POST /staff`) |
| `0012_admin_totp_login_challenge.py` | `0012_admin_totp_challenge` | Admin login challenges |
| `0013_totp_secret_aead.py` | `0013_totp_secret_aead` | AES-GCM TOTP envelopes |
| `0014_password_delivery.py` | `0014_password_delivery` | protected password delivery |
| `0015_session_lifecycle.py` | `0015_session_lifecycle` | idle expiry, revocation reasons, retention |
| `0016_trading_workspace.py` | `0016_trading_workspace` | single Trading workspace: seeds one active `client_accounts` row on an empty database and adds unique index `uq_client_accounts_trading_workspace`; refuses multiple or non-active accounts (online migration only) |

New migrations use the next free number, a file name equal to the revision id,
and `down_revision` set to the current head.

Migration `0009_client_identity` adds `client_accounts -> client_users` with `ON DELETE
RESTRICT`, global Client-contour normalized-email uniqueness and terminal soft
archive. Its downgrade refuses while any Client account exists and never
implicitly removes shared auth/session/audit rows. Application services own
account/user/Auth Hub/session/audit atomicity; the SQLAlchemy repository remains
commit-free.

The password/session API adds no table or migration. Its application service owns atomic login
counters, sessions, refresh CAS/reuse, password token consumption and sanitized
audit/outbox effects over the accepted `0009_client_identity` head.

Migration `0010_client_totp_challenge` adds protected factor/enrollment secrets
and hash-only bounded single-use
login challenges. Replacement locks the Client user before invalidating and
inserting current state. Challenge attempts/consume use conditional updates;
successful consume, login-protection reset, one session and audit commit in the
same Unit of Work. Its downgrade refuses while a factor is enabled or either
TOTP table contains data and never removes Client identity rows.

Migration `0012_admin_totp_challenge` (file `0012_admin_totp_login_challenge.py`) adds the Admin factor consistency check
and hash-only bounded single-use Admin login challenges. Replacement and
verification lock the owning Admin row, so concurrent replacement leaves one
live challenge and concurrent verification can consume it only once. Challenge
consume, Admin session creation and `last_login_at` update commit atomically.
Downgrade refuses while Admin challenge records exist.

`client_iam` owns client accounts, users, factor/challenge and module-local
Admin idempotency records. The idempotency store keeps only raw-key SHA-256 hashes,
keyed-HMAC intent fingerprints and schema-validated safe `201` responses, and
its migration refuses downgrade while records exist. Future business records belong to their own
module and reference `client_account_id`, never a specific login as their owner.
Cross-module foreign keys use explicit lifecycle behavior; client account/user
archive is soft/terminal and hard delete is not an application operation.

Business-record rules for OTC modules:

- owner column `client_account_id UUID NOT NULL` with a foreign key to
  `client_accounts.id ON DELETE RESTRICT` and an index leading with it;
- optional `created_by_client_user_id` / `created_by_admin_id` as actor
  references, never as the owner;
- monetary amounts and prices as `Numeric` with explicit precision/scale (never
  float), asset/currency codes as constrained text;
- status columns with a CHECK constraint matching the module's state machine;
  transitions use conditional updates (`WHERE status = :expected`) or row locks;
- timestamps `timestamptz` from database time for ordering-sensitive records;
- financial records are append-only or soft-terminal; no hard delete through
  the application.

## SQLAlchemy Session Rules

- Use one configured engine/pool per process.
- API and long-running workers use the bounded `OTC_DB_POOL_SIZE`,
  `OTC_DB_MAX_OVERFLOW` and
  `OTC_DB_POOL_TIMEOUT_SECONDS` settings. One-shot operator adapters
  use the same connect/statement deadlines with `NullPool`.
- Every runtime connection uses bounded connect, command and PostgreSQL
  statement timeouts; a process must not create an unbounded side engine that
  bypasses `create_database_engine`.
- Use short-lived sessions per request/use case/test.
- Do not store a global `AsyncSession`.
- Do not pass sessions into unrelated background work after request lifetime.
- Repositories must use the session supplied by the application/UoW boundary.

## Repository Rules

Repositories may:

- load and persist module-owned records;
- map ORM rows to domain/application records;
- use SQLAlchemy queries;
- expose narrow methods aligned with use cases.

Repositories must not:

- commit or rollback transactions;
- open unrelated database connections;
- call HTTP clients/provider SDKs;
- emit API responses;
- hide business decisions in generic `save_anything` methods.

## Unit Of Work Rules

Write use cases with persistent changes should have an explicit transaction
boundary in the application layer.

The transaction boundary owns:

- repository calls;
- commit/rollback;
- idempotency record updates where required;
- outbox/audit persistence that must be atomic with the state change.

External calls should not run inside an open DB transaction unless a reviewed TZ
documents why this is safe.

## Model Separation

Keep separate:

- ORM models;
- domain/application entities;
- API request/response schemas;
- integration/provider payloads;
- audit/event/outbox payloads.

Do not return ORM models directly from API routes.

## Alembic Rules

- Every schema change requires an Alembic migration.
- Migration revision names must describe the owned scope.
- Migrations must be deterministic and reviewable.
- Downgrade policy must be explicit when a destructive change is introduced.
- Tests or documented commands must verify Alembic heads.

Current local gate checks:

```bash
poetry run alembic heads   # must print exactly one head
```

`alembic` refuses to run unless `OTC_MIGRATION_ENVIRONMENT` is exported and
matches `OTC_APP_ENV` (for example
`OTC_MIGRATION_ENVIRONMENT=dev poetry run alembic upgrade head`).

For data-sensitive changes, add migration tests or repository tests that prove
constraints/indexes/defaults.

## Idempotency And Concurrency

State-changing commands that can be retried must define idempotency semantics.

Critical token/session/security flows must have race tests where concurrent
consume/revoke/refresh behavior matters.

Atomic consume/update patterns are required for single-use tokens:

```text
match token hash + not consumed + not expired -> update consumed marker -> return row
```

Do not implement read-then-write token consumption without concurrency tests.

## Outbox, Audit And Safe Metadata

Security-sensitive changes must persist audit evidence where required by the
module/service. Raw tokens, passwords, TOTP secrets, recovery codes and private
keys must not appear in audit metadata or email outbox rows.

If future async events are added:

- facts must be versioned;
- critical facts must be durable with the local state change;
- consumers must be idempotent;
- payloads must not contain secrets.

# Authentication session and retention operations

Status: `implemented_at_0015_session_lifecycle`

## Purpose

Admin Portal and Client Portal use the shared Auth Hub session table while
preserving contour-specific cookies, audiences and API namespaces. Migration
`0015_session_lifecycle` adds the common idle-session lifecycle, explicit
revocation reasons and the schema required by the bounded authentication-record
retention command.

This command removes terminal authentication records. It is not an email-outbox
retention policy and must not be used as one.

## Session lifecycle

Every new Admin or Client session has two independent deadlines:

- `expires_at` is the fixed absolute deadline created at login and is never
  extended by refresh;
- `idle_expires_at` is the inactivity deadline. A successful atomic refresh
  advances it by `OTC_SESSION_IDLE_TIMEOUT_SECONDS`, but never beyond
  `expires_at`.

Ordinary API reads do not extend the idle deadline. Current-principal checks,
refresh and session lists all reject both absolute-expired and idle-expired
sessions. The default idle timeout is one hour; configuration must keep it at
least as long as the access-token TTL and no longer than the absolute refresh/
session TTL.

New revocations persist one of these stable reason codes:

- `logout`, `logout_all`, `manual_revoke`, `password_replaced`;
- `identity_blocked`, `identity_archived`;
- `account_blocked`, `account_archived`;
- `totp_reset`, `refresh_reuse`.

The database requires `revoked_at` and `revocation_reason` to be either both
null or both present. Existing revoked rows are backfilled as `legacy_revoked`;
that migration-only value preserves historical truth and is not emitted by new
application operations.

## Migration and deployment

The singleton Alembic head is `0015_session_lifecycle`. Before deploying API,
workers or operator commands:

1. stop old writers or keep them behind the normal maintenance fence;
2. take and rehearse the deployment backup/restore checkpoint;
3. set `OTC_MIGRATION_ENVIRONMENT` to the target environment;
4. run `poetry run alembic upgrade head` from `backend/`;
5. verify `poetry run alembic current` reports only
   `0015_session_lifecycle`;
6. deploy the compatible API, password worker and scheduled retention command;
7. smoke Admin and Client login, refresh, session list and logout.

The migration backfills `last_seen_at` from `created_at` and
`idle_expires_at` from the existing absolute expiry, so it does not invalidate
an existing session earlier than its former deadline. It also changes the
password-token/outbox foreign key to `ON DELETE SET NULL`: terminal delivery
history survives token pruning, while a pending or retry outbox row continues
to protect its token from deletion.

## Retention configuration

Configure these bounded settings in the deployment configuration store:

```text
OTC_AUTH_RETENTION_DAYS=30
OTC_AUTH_PRUNE_BATCH_SIZE=500
OTC_AUTH_PRUNE_MAX_BATCHES=100
```

The batch size applies independently to each authentication-record category in
one transaction. The maximum number of transactions bounds one invocation.
Use values that fit the PostgreSQL lock, WAL and maintenance budget; do not
raise limits to turn the command into an unbounded delete.

An item is eligible only after the configured retention window:

- a session whose absolute expiry or revocation time is older than the cutoff;
- an expired or consumed password token, unless a non-terminal delivery row
  still references it;
- an expired or confirmed Admin TOTP enrollment;
- an expired, confirmed or invalidated Client TOTP enrollment;
- an expired, consumed or invalidated Admin/Client TOTP login challenge.

Active identities, active TOTP factors stored on identity rows, non-terminal
password deliveries, security audit events and email-outbox history are outside
the deletion set.

## Dry run and apply

Run an explicit count-only preview first:

```bash
poetry run python scripts/auth_retention_cli.py --env prod --dry-run
```

Then run the bounded mutation:

```bash
poetry run python scripts/auth_retention_cli.py --env prod --apply
```

Both modes require an explicit `dev`, `test` or `prod` environment, a valid
`postgresql+asyncpg` URL and the exact singleton schema head. Output contains
only fixed category names, integer counts, a total and `remaining=true|false`;
it never contains record ids, email addresses, tokens, hashes or exception
text.

For dry-run, `remaining=true` means at least one eligible record exists. For
apply, `remaining=true` is a conservative signal that the configured maximum
number of non-empty batches was reached; schedule another invocation. The next
run is idempotent and continues from the remaining rows. A final invocation
that prints `total=0 remaining=false` confirms the bounded drain.

## Scheduling and failure handling

Run one `--apply` invocation from the deployment scheduler at the approved
maintenance cadence. Do not wrap the command in an infinite in-process loop.
The scheduler owns retries, concurrency limits and alerting.

Alert on:

- `configuration_error` or `database_error` on stderr/non-zero exit;
- repeated `remaining=true` without a falling dry-run count;
- an unexpected increase in eligible records;
- PostgreSQL lock/statement timeout or scheduler overlap.

Concurrent invocations use row locking with `SKIP LOCKED`; they may divide the
eligible rows but must not double-delete them. On interruption or database
failure, the current transaction rolls back and earlier committed batches stay
complete. Diagnose the fixed error class, restore the dependency/configuration
precondition and rerun the same command. Never repair state by manually
deleting authentication rows or disabling schema constraints.

# Client IAM Operator CLI

Status: `active_operator_guide`

This guide describes the implemented Client identity bootstrap and recovery
commands. Client HTTP APIs and the browser application are documented
separately; the CLI is an operator interface, not a replacement for them. The
day-to-day path is the Admin Portal page `Сотрудники` (`/staff`), which uses
`GET`/`POST /api/admin/v1/staff` and `/api/admin/v1/client-users/{id}/...`
(there is no account-creation route in the Trading application); the CLI
covers bootstrap and recovery. Outside Trading, `create-account` creates the
account and its first user with role `client_admin`; CLI actions are audited
as `ops.client_account.*` / `ops.client_user.*`.

Trading allows exactly one Client account (the staff workspace, unique index
`uq_client_accounts_trading_workspace`). Migration `0016_trading_workspace`
seeds it, without users, on a fresh database, so `create-account` is expected to
fail there with `A Client account already exists and Trading allows exactly one`
and changes nothing (the single transaction is rolled back; the seeded row is
the migration's, not a leftover of the failed call). On a fresh Trading database
create the first user in the seeded account instead:

```bash
poetry run python scripts/client_user_cli.py list-accounts --env dev
poetry run python scripts/client_user_cli.py add-user \
  --env dev --account-id <account-id-from-list-accounts> \
  --email owner@example.test --role client_admin
```

Run commands from `backend` only after the database is at the exact singleton
migration head `0016_trading_workspace`:

```bash
OTC_MIGRATION_ENVIRONMENT=dev poetry run alembic upgrade head
poetry run alembic heads
```

Every command requires an explicit `--env dev`, `--env test` or `--env prod`;
no environment is selected by default. The selection maps exactly to `.env`,
`.env.test` or `.env.prod`, and the command fails closed unless that file
provides a `postgresql+asyncpg` database URL with a database name. Password
commands use a masked prompt unless
`--password-stdin` is present. The stdin form reads exactly one
newline-terminated line. There is deliberately no `--password VALUE` option.

## Account And User Commands

```bash
poetry run python scripts/client_user_cli.py create-account \
  --env dev --email owner@example.test

poetry run python scripts/client_user_cli.py add-user \
  --env dev --account-id <client-account-uuid> \
  --email staff@example.test --role client_user

poetry run python scripts/client_user_cli.py list-accounts --env dev

poetry run python scripts/client_user_cli.py list-users \
  --env dev --account-id <client-account-uuid>

poetry run python scripts/client_user_cli.py set-password \
  --env dev --user-id <client-user-uuid>
```

For a non-interactive approved secret provider, pipe one line and opt in
explicitly:

```text
<approved-secret-provider-command> | poetry run python \
  scripts/client_user_cli.py set-password --env dev \
  --user-id <client-user-uuid> --password-stdin
```

Never place a password directly in argv, shell history, logs or an audit
record.

## Lifecycle And Session Commands

```bash
poetry run python scripts/client_user_cli.py block-account \
  --env dev --account-id <client-account-uuid>
poetry run python scripts/client_user_cli.py unblock-account \
  --env dev --account-id <client-account-uuid>
poetry run python scripts/client_user_cli.py archive-account \
  --env dev --account-id <client-account-uuid>

poetry run python scripts/client_user_cli.py block-user \
  --env dev --user-id <client-user-uuid>
poetry run python scripts/client_user_cli.py unblock-user \
  --env dev --user-id <client-user-uuid>
poetry run python scripts/client_user_cli.py archive-user \
  --env dev --user-id <client-user-uuid>

poetry run python scripts/client_user_cli.py revoke-sessions \
  --env dev --account-id <client-account-uuid>
poetry run python scripts/client_user_cli.py revoke-sessions \
  --env dev --user-id <client-user-uuid>
```

Block/archive revokes the affected Client sessions and disables matching Auth
Hub access atomically. Archive is terminal. Replaying an already-achieved
lifecycle status or revoking an already-empty session set is a successful safe
operation. Password replacement always rehashes and revokes, including when
the supplied text matches the previous password.

The CLI provides an atomic Client factor recovery command:

```bash
poetry run python scripts/client_user_cli.py reset-totp \
  --env dev --user-id <client-user-uuid>
```

It clears the active factor, invalidates pending enrollment and login challenge
state, revokes every Client session for the user and writes only safe ids/counts
to audit in one Unit of Work. It never prints a secret, code, challenge or token.

## Output And Failure Safety

List output contains stable identifiers, e-mail, role/status and timestamps.
Mutation output contains target identifiers, final status and the revoked
session count where relevant. Neither output contains password/hash, login
lock counters, session tokens or TOTP data.

Exit codes:

- `0`: success;
- `1`: validation, not-found, conflict, wrong/missing schema or safe database
  failure;
- `2`: argparse usage error.

A missing/wrong schema prints a migration remediation message. A database
failure prints only `Client IAM database operation failed.` and a correlation
id; driver/SQL exception text is not exposed. The command always disposes its
one-shot, non-pooled database engine. Zero, obsolete, arbitrary or multiple
Alembic heads fail closed;
the CLI never prints the observed revision values.

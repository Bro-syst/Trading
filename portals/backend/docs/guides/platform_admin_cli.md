# Platform Admin CLI

`scripts/platform_admin_cli.py` is the supported operator adapter for bootstrap
and recovery of Admin Portal identities. It is intentionally thin: mutations go
through `PlatformAdminManagementService`, a shared unit of work and the security
audit writer. The script does not issue ad-hoc ORM updates or commit partial
state.

Signed-in administrators can create, block, archive and revoke sessions of
other administrators in the Admin Portal. `unblock`, `set-password` and
`reset-totp` for another administrator exist only in this CLI. CLI actions are
audited as `operator.platform_admin.*`.

## Safety contract

- every command requires an explicit `--env dev`, `--env test` or `--env prod`;
- every command requires a stable operator identity injected by the trusted
  shell/supervisor as `OTC_OPERATOR_ACTOR_REF`; it is never accepted
  as a free-form argv option;
- the selected files are `.env`, `.env.test` and `.env.prod` respectively;
- the CLI never logs the database URL, SQL, a password, a password hash or a raw
  exception;
- every command checks the required Admin/Auth/Audit tables and the exact single
  Alembic head `0015_session_lifecycle` before it can mutate state;
- every successful mutation and its security audit event commit atomically;
- a service, repository or audit failure rolls the entire transaction back;
- errors contain a stable `error_code` and a generated `correlation_id` for
  operational investigation.

The historical `--password` option is disabled because normal argv values can
leak through shell history and process inspection. It is rejected before normal
argument parsing, and the supplied value is never echoed or used.

## Password input

Password commands use a masked interactive prompt by default:

```bash
export OTC_OPERATOR_ACTOR_REF=operator:local-admin
poetry run python scripts/platform_admin_cli.py create \
  --env dev \
  --email admin@example.test
```

For non-interactive automation, use a secret manager that writes exactly one
newline-terminated value to stdout and connect it to `--password-stdin`:

```bash
export OTC_OPERATOR_ACTOR_REF=operator:approved-automation
<secret-manager-command> | poetry run python scripts/platform_admin_cli.py create \
  --env prod \
  --email admin@example.test \
  --password-stdin
```

`--password-stdin` is rejected when stdin is a TTY, when input is not terminated
by one newline, when it contains a second line, NUL/embedded carriage return or
exceeds the password bound. Do not use a password literal in `echo`, `printf`, a
shell argument or a checked-in script.

The actor reference is audit identity, not a secret. Production automation must
set it from the authenticated deployment/operator context to a stable value
(for example a workforce identity or approved automation principal). The CLI
fails configuration validation when it is absent or malformed. Do not use an
email/target identity as the operator actor and do not let the command caller
override a supervisor-owned value through command arguments.

The compatibility entry points remain available and forward to `create` with
the same safety rules:

```bash
poetry run python scripts/create_admin.py --env dev --email admin@example.test
poetry run python scripts/create_platform_admin.py --env dev --email admin@example.test
```

## Commands

List administrators:

```bash
poetry run python scripts/platform_admin_cli.py list --env dev
```

Create an administrator (`--role` is optional and currently restricted to
`platform_admin`):

```bash
poetry run python scripts/platform_admin_cli.py create \
  --env dev \
  --email admin@example.test \
  --role platform_admin
```

Replace a password. The operation invalidates pending login challenges and
revokes all active Admin sessions:

```bash
poetry run python scripts/platform_admin_cli.py set-password \
  --env dev \
  --email admin@example.test
```

Block, unblock or terminally archive an identity:

```bash
poetry run python scripts/platform_admin_cli.py block \
  --env dev --email admin@example.test
poetry run python scripts/platform_admin_cli.py unblock \
  --env dev --email admin@example.test
poetry run python scripts/platform_admin_cli.py archive \
  --env dev --email admin@example.test
```

Blocking and archiving inactivate the matching Auth Hub identity, invalidate
pending login challenges and revoke active sessions. Unblocking is allowed only
from `blocked`; an archived identity cannot be reactivated.

Revoke sessions without changing account status:

```bash
poetry run python scripts/platform_admin_cli.py revoke-sessions \
  --env dev --email admin@example.test
```

Reset TOTP after verified operator recovery:

```bash
poetry run python scripts/platform_admin_cli.py reset-totp \
  --env dev --email admin@example.test
```

TOTP reset clears the active protected secret, removes pending enrollments,
invalidates login challenges and revokes all active sessions. The target user
must sign in with the password and enroll TOTP again.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Command completed successfully. |
| `2` | CLI/input error, including disabled `--password`. |
| `3` | Selected environment configuration or database URL is invalid. |
| `4` | Database is unavailable or schema/head preflight failed. |
| `5` | Stable application operation error or identity invariant failure. |

Do not retry an operation blindly. Record the `correlation_id`, inspect the
security audit and database readiness, then repeat only after the cause is
understood. A repeated create can correctly return
`platform_admin_email_exists`; archived identities are intentionally terminal.

## Database preparation

Use migrations for an existing environment:

```bash
OTC_MIGRATION_ENVIRONMENT=dev poetry run alembic upgrade head
poetry run alembic heads
```

`scripts/reset_db.py` is only for disposable local/test databases. It is
destructive and is not a production recovery mechanism.

## Related documents

- [`../development/local_runbook.md`](../development/local_runbook.md)
- [`../architecture/admin_contour.md`](../architecture/admin_contour.md)
- [`../architecture/data-persistence-and-uow.md`](../architecture/data-persistence-and-uow.md)
- [`../architecture/operations-and-observability.md`](../architecture/operations-and-observability.md)

# OTC Desk Backend

FastAPI API/BFF for two isolated browser contours:

- Admin Portal under `/api/admin/v1/*`;
- Client Portal under `/api/client/v1/*`.

Implemented runtime scope includes health/readiness/metrics, administrator and
client password authentication, DB-backed cookie sessions,
refresh/logout/session revocation, password setup/reset, TOTP management, Admin
and Client TOTP login challenges, administrator management, client accounts
with account-scoped users (Trading keeps exactly one account),
Admin staff/client-user management APIs, protected SMTP password delivery, security audit
persistence, request-correlated redacted JSON operational events, bounded
process-local metrics and operator CLIs.

The Alembic head is `0016_trading_workspace`. The Trading Admin API manages
employees through `/api/admin/v1/staff`. An internal account preserves identity
and session compatibility and is seeded on a fresh database by the migration.
An existing active account is preserved with its ID and users. The migration
refuses multiple accounts or an inactive account. The historical template
account-management APIs are absent from the Trading application.

Session idle expiry and bounded terminal authentication-record pruning are
documented in
[`docs/guides/auth_session_retention_operations.md`](docs/guides/auth_session_retention_operations.md).

OTC business modules (quotes/RFQ, orders, deals, settlement, balances,
onboarding documents, reporting) are not implemented yet. Each is added as its
own module through a reviewed TZ; see the
[new business module guide](docs/architecture/new-business-module-guide.md)
and the [product overview](../docs/product/otc-desk-overview.md).

## Current state

The foundation was inherited from the Simple Portal template; its acceptance
history is kept read-only in
[`docs/history/template-acceptance/`](../docs/history/template-acceptance/) and
is not evidence for OTC Desk releases. Current engineering properties: Admin and
Client login use hash-only bounded TOTP challenges; password delivery uses the
protected transactional outbox; configuration fails closed in production;
TOTP/password-delivery secrets use authenticated encryption; security mutations
are audited atomically. A live deployment still requires the
environment-specific controls in the production deployment contract and the
open items in the [production backlog](../docs/development/production-backlog.md).

Toolchain: Python 3.12, Poetry 1.8, in-project virtualenv at `backend/.venv`,
PostgreSQL (also required by the test suite).

## Local run

```bash
cp .env.example .env
poetry install
OTC_MIGRATION_ENVIRONMENT=dev poetry run alembic upgrade head
export OTC_OPERATOR_ACTOR_REF=operator:local-admin
poetry run python scripts/platform_admin_cli.py create --env dev --email admin@example.test
poetry run uvicorn --app-dir src app.main:app --reload --host 127.0.0.1 --port 8011
```

Configure a development SMTP endpoint, then run the delivery process separately:

```bash
poetry run python scripts/password_delivery_worker.py run --env dev
```

## Shared Trading database

For integrated Trading, set `OTC_DATABASE_URL` to the same PostgreSQL
database as Trading's `DATABASE_URL` and set `OTC_DATABASE_SCHEMA=auth`.
Run the usual `alembic upgrade head` using a migration role with permission
to create the schema. The auth application, operator CLI and email worker
use that schema on every connection. The Trading migrator uses `public` and
can run before or after Alembic. The existing reset command is available
for standalone `public` mode only.

Run backup and restore through the Trading procedure while writers are
stopped. The dump includes both schemas and the file archive contains the
registered originals. After a successful restore, previous portal sessions
are revoked; users sign in again. Preserve the original TOTP wrap keys
outside the database backup to keep existing authenticator enrollments usable.

## Production image

The project-owned multi-stage [`Dockerfile`](Dockerfile) produces a non-root
Backend runtime. The exact same image digest runs the API and the separately
supervised password-delivery worker. Production settings are injected only at
runtime; no populated `.env` or secret belongs in the image. Build, migration,
readiness and rollback order is defined in the workspace
[`production deployment contract`](../docs/deployment/production-deployment.md).

See the [password-delivery operations guide](docs/guides/password_delivery_operations.md)
for production configuration, retry/dead-letter behavior, monitoring and key
rotation.

The create command uses a masked password prompt. Never pass passwords as
normal command-line arguments; see the
[Platform Admin CLI guide](docs/guides/platform_admin_cli.md) for safe
`--password-stdin` automation.

Use [docs/START_HERE.md](docs/START_HERE.md) as the developer handbook and
[docs/development/local_runbook.md](docs/development/local_runbook.md) for the
full local procedure.

Operational endpoints are `GET /api/v1/health`,
`GET /api/v1/health/readiness` and `GET /api/v1/metrics`. The metrics endpoint
is Prometheus text, excluded from OpenAPI and must be restricted to the
monitoring network in production. See the
[operations and observability contract](docs/architecture/operations-and-observability.md).

## Verification

```bash
bash scripts/final_gate.sh
```

The gate runs, in order:

```bash
poetry run pytest -p no:cacheprovider --cov=app --cov-branch --cov-report=term-missing
poetry run ruff check .
poetry run mypy src/app scripts
poetry check --lock
poetry run alembic heads
```

Pytest includes PostgreSQL-backed suites that read `OTC_DATABASE_URL` from
`.env` and create/drop temporary databases, so the database user needs
`CREATEDB`. Coverage fails below 90% (`fail_under` in `pyproject.toml`).

Production changes follow feature-first ownership, thin API adapters,
application-owned transactions/UoW, stable safe errors, atomic auditability and
reproducible test gates. Billing and WEB Kassa are engineering pattern
references only; their domain modules and infrastructure are not dependencies
of this project.

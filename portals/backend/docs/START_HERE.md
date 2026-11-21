# OTC Desk Backend: Start Here

This backend serves both the internal Admin Portal and the separate Client
Portal. Their sessions, cookies, CSRF policy and route namespaces are isolated.

## Implemented product surface

- Admin authentication, password reset by e-mail, sessions, TOTP settings and
  internal administrator management (administrators are peers; an admin
  creates another admin with e-mail + password);
- client accounts containing one or more client users (`client_admin`,
  `client_user`); there is no self-registration. Trading allows exactly one
  account (the staff workspace, seeded by migration `0016_trading_workspace`);
- Admin staff onboarding: `POST /api/admin/v1/staff` adds an employee
  (`client_user`) to that workspace from e-mail + initial password and
  `GET /api/admin/v1/staff` lists them (Admin Portal page `Сотрудники`,
  `/staff`); the Admin can replace a client user's password, block, unblock or
  archive a user, revoke sessions and reset TOTP via
  `/api/admin/v1/client-users/{id}/...`. There are no account-creation or
  account-lifecycle routes in the Admin API (the account is seeded by the
  migration; account lifecycle is the operator CLI only);
- Client password login, atomic inline TOTP challenge, sessions and security
  settings;
- PostgreSQL persistence and Alembic migrations through
  `0016_trading_workspace`;
- protected password-reset delivery for both contours through the shared
  transactional SMTP worker;
- request-correlated redacted JSON operational events and bounded Prometheus
  metrics for HTTP, committed authentication outcomes and readiness;
- platform-admin, client-user, TOTP-key and retention operator CLIs.

Not implemented: changing one's own password while signed in (either contour),
web-based password change for another administrator (CLI `set-password` only),
issuing password-setup links (the confirm endpoints exist, but nothing issues
setup tokens), client company profile fields, and any OTC trading module.
Admin access to the Client Portal is an open decision in
[ADR-0002](../../docs/adr/0002-admin-access-to-client-portal.md).

The browser applications live in `admin-portal/` and `client-portal/`. The
product baseline is the [OTC Desk overview](../../docs/product/otc-desk-overview.md).
Quotes/RFQ, orders, deals, settlement, balances and reporting are future
business modules, not implicit backend responsibilities.

## New developer path

1. Read the [architecture baseline](architecture/README.md) and, before
   adding OTC functionality, the
   [new business module guide](architecture/new-business-module-guide.md).
2. Follow the [local runbook](development/local_runbook.md).
3. Consult the [API contract index](api/target_api_contract_index.md).
4. Use the [Platform Admin CLI](guides/platform_admin_cli.md) and
   [Client User CLI](guides/client_user_cli.md) guides for local identities.
5. Follow the [TOTP key-rotation guide](guides/totp_secret_key_rotation.md)
   before changing the deployment encryption key.
6. Follow the [password-delivery operations guide](guides/password_delivery_operations.md)
   before enabling SMTP or rotating its envelope key.
7. Follow the [session and authentication-retention guide](guides/auth_session_retention_operations.md)
   before scheduling authentication-record pruning or changing session TTLs.
8. Review the workspace [release QA contract](../../docs/development/release-qa.md)
   and [production deployment contract](../../docs/deployment/production-deployment.md)
   before describing a change as releasable.

## Local launch

From `backend/`:

```bash
cp .env.example .env
poetry install
OTC_MIGRATION_ENVIRONMENT=dev poetry run alembic upgrade head
export OTC_OPERATOR_ACTOR_REF=operator:local-admin
poetry run python scripts/platform_admin_cli.py create --env dev --email admin@example.test
poetry run uvicorn --app-dir src app.main:app --reload --host 127.0.0.1 --port 8011
```

The Admin CLI prompts for the password without echo. Passwords must never be
passed in argv; its guide documents the bounded `--password-stdin` mode for a
secret-manager pipe.

```bash
curl http://127.0.0.1:8011/api/v1/health
curl http://127.0.0.1:8011/api/v1/health/readiness
curl http://127.0.0.1:8011/api/v1/metrics
```

The metrics endpoint is for a restricted monitoring network in production,
not for either browser portal. See
`docs/architecture/operations-and-observability.md` for the safe event and
bounded-label contracts.

The default database and required environment variables are documented in
`.env.example` and the runbook.

## Production discipline

The code base is the OTC Desk foundation inherited from the Simple Portal
template. Template release acceptance is history only
([template acceptance archive](../../docs/history/template-acceptance/)); it
is not evidence that OTC Desk or a particular environment is releasable. Live
release requires the documented secrets, digests, origins, migrations and
restore checkpoint. New changes must preserve contour isolation, use
application-owned transactions, produce safe stable errors and audit security
mutations without secrets. Billing and WEB Kassa are engineering pattern
references only; adopt a pattern only after adapting it to this project's
contracts and ownership.

## Verification

```bash
bash scripts/final_gate.sh
```

The Backend gate runs Pytest with branch coverage (fails below 90%), Ruff,
MyPy, Poetry lock validation and the singleton Alembic head. Pytest needs a
reachable PostgreSQL from `OTC_DATABASE_URL` whose user may create databases. The workspace-wide types, coverage, migration, deployment,
security and browser checks are owned by `scripts/release_qa.sh` as documented
in the workspace release QA contract.

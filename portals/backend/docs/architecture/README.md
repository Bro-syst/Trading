# OTC Desk Backend Architecture

Status: `active_architecture_baseline`

This directory is the mandatory backend architecture baseline for
`backend`.

Every implementation brief, code review and release check must reference this
directory before production code is written.

## Current Product Scope

OTC Desk Backend is the API/BFF for two implemented, isolated portal
contours. The current singleton Alembic head is
`0015_session_lifecycle`.

Current active runtime scope:

- health, dependency-readiness and restricted operational metrics endpoints;
- request-correlated redacted JSON operational events and bounded process-local
  metrics;
- local operator login with enforced password plus optional-enabled TOTP
  challenge before session issuance;
- operator user management;
- sessions, refresh, logout and logout-all;
- password setup/reset;
- protected password-reset delivery with leased retry/dead-letter processing;
- TOTP setup/confirm/disable;
- cookie auth, CSRF, same-origin checks and security audit events;
- management scripts for local/bootstrap operator accounts.

Implemented portal foundation:

- `client_panel` contour config/JWT/cookie/session primitives (shared
  infrastructure, contour-specific settings);
- `client_iam` account/user persistence and CLI;
- `/api/client/v1/*` password/session/TOTP APIs and real TOTP login challenge;
- `/api/admin/v1/clients*` client-management family and Admin Portal `Clients`
  consumers at protected `/clients` and `/clients/:clientAccountId` routes;
- separate Client Portal with public password routes and protected Settings/
  Logout shell.

Not current runtime scope (future OTC Desk business modules or product
decisions):

- quotes/RFQ, orders, deals and trade lifecycle;
- settlement, balances and positions;
- client onboarding/KYC documents and company profile;
- client-user self-service password change and invitation (setup) links;
- admin access to the Client Portal (open:
  [ADR-0002](../../../docs/adr/0002-admin-access-to-client-portal.md));
- chat, notifications, dashboards/reporting;
- external market-data, custody, payment or compliance integrations.

Each enters scope only through an explicit product brief, a reviewed TZ and
the [new business module guide](new-business-module-guide.md). Code or docs
inherited from the template or from reference projects are never scope.

Implemented is not synonymous with production-ready. Consult the
[production gap register](../../../docs/development/production-backlog.md)
for security, delivery, deployment and operational blockers.

## Required Reading Order

Before changing backend code, read:

1. `docs/START_HERE.md`.
2. This file.
3. `architecture.md`.
4. `project-boundaries.md`.
5. `package-structure.md`.
6. `module-boundaries.md`.
7. `api-contracts.md`.
8. `security-foundation.md`.
9. `data-persistence-and-uow.md`.
10. `development-standards.md`.
11. `testing-strategy.md`.
12. `tz-writing-rules.md`.
13. `production-code-checklist.md`.
14. `architecture-review-checklist.md`.
15. `agent-development-rules.md`.
16. `operations-and-observability.md`.
17. `client_contour.md` when work touches either portal contour.
18. `new-business-module-guide.md` when adding an OTC business module.

For implementation work, also read the selected TZ, implementation plan,
current API docs and relevant code/tests.

## Active Architecture Sources

- `architecture.md` - target runtime architecture.
- `project-boundaries.md` - allowed and forbidden product contours.
- `package-structure.md` - filesystem and ownership rules.
- `module-boundaries.md` - module responsibilities and dependency direction.
- `api-contracts.md` - API/version/error/DTO rules.
- `security-foundation.md` - auth, tokens, cookies, CSRF, TOTP and audit.
- `data-persistence-and-uow.md` - database, SQLAlchemy, Alembic, repository and
  UoW rules.
- `development-standards.md` - production coding standards.
- `testing-strategy.md` - test types, commands and coverage requirements.
- `tz-writing-rules.md` - required TZ structure.
- `production-code-checklist.md` - implementation handoff gate.
- `architecture-review-checklist.md` - architecture and release review gate.
- `agent-development-rules.md` - agent-specific execution rules.
- `operations-and-observability.md` - runtime operations and observability.
- `../../../docs/deployment/production-deployment.md` - immutable image,
  process, production environment, health and rollback contract shared by all
  three applications.
- `admin_contour.md` - Admin Portal user/security contour details.
- `auth_hub.md` - internal auth foundation details.
- `client_contour.md` - authoritative Client Portal ownership and isolation boundary.
- `cross_contour_hardening.md` - bidirectional contour isolation baseline.
- `new-business-module-guide.md` - step-by-step procedure for a new OTC
  business module.
- `../api/target_api_contract_index.md` - every implemented route.
- `../development/local_runbook.md` and `../guides/` - local runbook and
  operator guides.

## Non-Negotiable Development Rules

- Production code must trace to a reviewed implementation brief or an architecture
  decision.
- Chat-only requirements are not implementation scope.
- FastAPI routes stay thin.
- Business logic belongs in application services/use cases.
- Domain, ORM, API DTO, integration DTO and event payload models stay separate.
- Repositories do not commit transactions.
- Writes use Unit of Work where persistence is involved.
- Secrets, raw tokens and credentials are never persisted in logs, audit events,
  outbox rows, API responses or test fixtures.
- Mutating cookie-authenticated endpoints enforce CSRF and same-origin.
- New or changed production code must have `>= 90%` changed-slice coverage.
- Critical security, auth, token, TOTP, session and persistence paths require
  explicit scenario tests.
- `scripts/final_gate.sh` must pass before final acceptance unless a blocker is
  recorded in durable review evidence.
- Client business records are owned by `client_account_id`, and every
  client-facing read/write is scoped to the authenticated principal's account.

## Acceptance Commands

From `backend`:

```bash
bash scripts/final_gate.sh
```

Equivalent checks:

```bash
poetry run pytest -p no:cacheprovider --cov=app --cov-branch --cov-report=term-missing
poetry run ruff check .
poetry run mypy src/app scripts
poetry check --lock
poetry run alembic heads
```

The final gate runs the test suite with branch coverage (`pytest-cov`) and
fails when whole-suite coverage drops below 90% (`fail_under` in
`pyproject.toml`). The `>= 90%` requirement also applies to the changed
production slice, so acceptance evidence must record the changed-file coverage
rows from the report, not only the aggregate number.

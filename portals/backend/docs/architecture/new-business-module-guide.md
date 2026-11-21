# Adding An OTC Business Module

Status: `active_development_standard`

Step-by-step procedure for adding an OTC Desk business module (quotes/RFQ,
orders, deals, settlement, balances, onboarding documents, ...). It applies the
rules in [module-boundaries.md](module-boundaries.md),
[data-persistence-and-uow.md](data-persistence-and-uow.md),
[api-contracts.md](api-contracts.md) and
[security-foundation.md](security-foundation.md); when they disagree, those
documents win and this guide must be fixed.

## 0. Before code

1. Product brief exists and is consistent with
   [`docs/product/otc-desk-overview.md`](../../../docs/product/otc-desk-overview.md).
   Open product decisions are recorded as ADRs under `docs/adr/`.
2. A TZ is written per [tz-writing-rules.md](tz-writing-rules.md), including the
   [business module section](tz-writing-rules.md#additional-requirements-for-otc-business-modules),
   and reviewed with [architecture-review-checklist.md](architecture-review-checklist.md).
3. The TZ fixes the module slug (snake_case, e.g. `quotes`), its route
   prefixes, tables, state machine, audit events and tests. If the slug or a
   file path contains a term blocked by `tests/test_stage_1_scope.py` (e.g.
   `order`, `settlement`), the TZ states how that guard is narrowed.

## 1. Package layout

```text
src/app/modules/<module>/
  __init__.py
  api/
    router.py            # Client contour: /api/client/v1/<module>/*
    admin_router.py      # Admin contour:  /api/admin/v1/<module>/* (if needed)
    schemas.py           # request/response DTOs (separate admin_schemas.py if large)
    dependencies.py      # service wiring (session factory -> UoW -> repository -> service)
    errors.py            # stable error code -> (HTTP status, safe message)
  application/
    dto.py               # commands/queries/results (frozen dataclasses)
    ports.py             # repository/clock/audit protocols
    service.py           # use cases; owns commit/rollback
    errors.py
  infrastructure/db/
    models.py            # SQLAlchemy models
    repository.py        # commit-free persistence
```

Copy the shape of `client_iam` (it has both contours); do not import its
repositories or models.

## 2. Ownership and authorization

- Every business table has `client_account_id UUID NOT NULL` referencing
  `client_accounts.id` with `ON DELETE RESTRICT`; indexes lead with it.
- Client routes take the account from `ClientPrincipalDep`
  (`app.modules.client_iam.api.dependencies`;
  `principal.identity.client_account_id`, `principal.identity.user_id`) and
  never from the path/body. Another account's record yields the module's
  not-found error.
- Mutating Client routes add `ClientCSRFDep`; Admin routes use
  `AdminPrincipalDep` and `AdminCSRFDep` from `app.modules.admin.api.dependencies`.
- Role rules (`client_admin` vs `client_user`) exist only if the TZ defines
  them and are enforced in the application service.
- Admin access to client data happens through the module's Admin routes, not
  through the Client Portal (see
  [ADR-0002](../../../docs/adr/0002-admin-access-to-client-portal.md)).

## 3. Persistence and migration

1. Add models in `infrastructure/db/models.py` (rules: Numeric money, CHECK
   constraints for statuses, `timestamptz`; see
   [data-persistence-and-uow.md](data-persistence-and-uow.md)).
2. Import them in `src/app/infrastructure/db/models/__init__.py` so Alembic
   metadata sees them.
3. Add `alembic/versions/00NN_<scope>.py` with `revision = "00NN_<scope>"` and
   `down_revision` = current head; write explicit upgrade and a downgrade that
   refuses when it would destroy business data.
4. Set `EXPECTED_SCHEMA_REVISION` in `src/app/infrastructure/db/schema.py` to
   the new revision (operator CLIs and the worker refuse any other head).
5. Update tests and docs that pin the previous head
   (`grep -rn 0016_trading_workspace tests docs README.md`).
6. Verify: `OTC_MIGRATION_ENVIRONMENT=dev poetry run alembic upgrade head` and
   `poetry run alembic heads` (exactly one head).

## 4. Application layer

- One service method per use case; it opens the Unit of Work, calls the
  repository, writes the audit event and commits once; any failure rolls back.
- State transitions use conditional updates or `SELECT ... FOR UPDATE`; the
  losing concurrent request gets a stable conflict error.
- Money is `Decimal` end to end; validation errors have stable codes.
- Retryable creates (RFQ, order submit) require an `Idempotency-Key`; reuse the
  pattern of `client_iam` Admin creation (key hash + keyed-HMAC intent
  fingerprint + stored safe response) inside the module's own table.
- External calls (market data, custody, e-mail) run outside the DB transaction
  or through the outbox.

## 5. API layer

- Routers declare the prefix once:
  `APIRouter(prefix="/api/client/v1/<module>", tags=["client-<module>"])`.
- Include them in `src/app/api/router.py` (`api_router.include_router(...)`).
- Handlers parse input, resolve principal/CSRF, call one service method and map
  errors to the `{code, message}` envelope; no SQL, no commits.
- Lists follow the pagination contract in [api-contracts.md](api-contracts.md).
- Add every route to the
  [API contract index](../api/target_api_contract_index.md).

## 6. Audit and observability

- Event names `<module>.<entity>.<action>` (Client-initiated) and
  `admin.<module>.<entity>.<action>` (Admin-initiated), written through
  `SecurityAuditEventWriter` in the same transaction, with `contour`,
  `subject_id` and sanitized metadata (ids, statuses; amounts only if the TZ
  approves).
- Do not add metric labels with account, user or instrument ids.
- New settings go to `Settings` (`OTC_` prefix) and `.env.example` with a
  comment; production validation for anything secret.

## 7. Tests

Minimum set (see [testing-strategy.md](testing-strategy.md#business-module-tests)):

- `tests/test_<module>_service.py` - use cases, state machine, errors, audit;
- `tests/test_<module>_api.py` - routes, DTOs, CSRF/same-origin, error envelope,
  cross-account and cross-contour refusal;
- `tests/test_<module>_postgres.py` - migration upgrade/downgrade policy,
  constraints, concurrent transitions, idempotency.

## 8. Frontends and docs

- Admin Portal and Client Portal call only their own namespace; update
  `admin-portal/` and `client-portal/` API clients and their docs.
- Update `src/app/modules/README.md`, [module-boundaries.md](module-boundaries.md),
  [project-boundaries.md](project-boundaries.md) and the product overview.
- Run `bash scripts/final_gate.sh` and record coverage per
  [production-code-checklist.md](production-code-checklist.md).

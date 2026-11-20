# Backend Development Standards

Status: `active_development_standard`

## Purpose

This document defines production coding standards for OTC Desk Backend.

## Traceability

Every production change must trace to:

- reviewed TZ requirement;
- approved architecture decision;
- failing test/bug report linked to current scope;
- documented cleanup item in the current plan.

Do not implement requirements that exist only in chat.

## Toolchain

- Python 3.12, Poetry 1.8, in-project `backend/.venv`; commands run through
  `poetry run` from `backend/`.
- Ruff (`E`, `F`, `I`, `B`, `UP`; line length 100) and MyPy with
  `disallow_untyped_defs` over `src/app` and `scripts` must be clean.
- Dependencies change only through `poetry add`/`poetry lock`; `poetry check
  --lock` must pass.
- Configuration is read only through `app.infrastructure.config.settings`
  (`OTC_` prefix); every new setting is documented in `.env.example`.
- `bash scripts/final_gate.sh` is the single local acceptance command.

## Python Standards

- Python 3.12+ syntax is allowed.
- Use type hints for public functions, services, repositories and DTOs.
- Prefer small explicit functions over broad generic helpers.
- Use `Protocol` or narrow interfaces where it improves testability.
- Avoid raw `dict` across layer boundaries when a typed object is reasonable.
- Keep error types stable and testable.

## FastAPI Standards

Routes should:

- be small and readable;
- delegate to application services;
- use explicit dependencies;
- return response models;
- map known errors consistently.

Routes should not:

- perform business workflows;
- construct SQL queries;
- commit transactions;
- call external services directly.

## Application Service Standards

Application services should:

- own use-case orchestration;
- validate business rules;
- call repositories through explicit transaction boundaries;
- create audit/outbox records where required;
- return typed results.

Application services should not:

- import FastAPI request/response classes;
- leak database row objects to routes;
- hide unrelated feature behavior in a single god service.

## Infrastructure Standards

Infrastructure adapters should:

- implement technical boundaries;
- normalize provider/database errors;
- keep secrets redacted;
- be testable without real external services when possible.

Infrastructure adapters should not:

- decide module business policy;
- know frontend screen state;
- silently swallow production failures.

## Error Handling

Use stable error codes and categories. Do not expose raw exceptions or database
details to API callers.

Sensitive failures must be anti-enumeration safe where applicable:

- login;
- password reset request;
- token setup/reset flows.

## Security Coding Rules

- Raw passwords are never stored or returned.
- Raw tokens are delivered once and only hashes are stored.
- TOTP secrets are protected at rest.
- Mutating cookie-authenticated endpoints enforce CSRF and same-origin.
- Secrets are not logged, audited, persisted in outbox rows or included in test
  snapshots.
- Permission checks happen server-side.
- Frontend visibility is never authorization.
- Client business data is always filtered by the principal's
  `client_account_id`.

## Business Module Standards

- Follow [new-business-module-guide.md](new-business-module-guide.md).
- Money and prices are `Decimal` in code and `Numeric` in PostgreSQL; never
  float; rounding is explicit.
- Statuses are enums/literals validated in the application layer and by DB
  CHECK constraints.
- Timestamps are timezone-aware UTC; ordering-sensitive times come from the
  database.

## SOLID And Maintainability

- One module/file/class should have a clear reason to change.
- Avoid giant service classes and broad repository methods.
- Keep dependency direction from API to application to infrastructure.
- Add abstractions only when they reduce real duplication or isolate a real
  boundary.
- Do not refactor unrelated code inside a feature TZ.

## Documentation Sync

When code changes behavior, update relevant docs in the same increment:

- selected TZ;
- API docs;
- architecture docs when a rule changes;
- runbook/operations docs when commands or runtime behavior changes;
- review/checklist evidence.

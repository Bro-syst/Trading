# OTC Desk Backend Package Structure

Status: `active_architecture_rule`

## Purpose

This document defines where backend code belongs and how new files should be
placed.

## Root Layout

```text
backend/
  alembic/                 # migrations owned by this backend
  docs/                    # architecture, API, runbooks and review evidence
  scripts/                 # local/bootstrap/operational scripts
  src/app/
    main.py                # FastAPI app factory
    api/                   # top-level API composition and health routes
    common/                # generic shared helpers and errors
    infrastructure/        # DB, config, security, HTTP, audit, email
    modules/               # feature/business modules
  tests/                   # pytest suite
```

## `src/app/main.py`

Owns:

- FastAPI app creation;
- settings wiring;
- middleware registration;
- exception handler registration;
- lifespan cleanup;
- top-level router inclusion.

Must not own:

- feature route registration;
- business logic;
- database queries;
- one-off startup side effects not covered by tests.

## `src/app/api`

Owns:

- top-level `api_router`;
- health/readiness routes;
- shared API dependencies only when they are truly cross-module.

Rules:

- feature routers are included here by importing module router entrypoints;
- route groups remain versioned and explicit;
- top-level API code must not import repositories directly.

## `src/app/modules/<module>`

Recommended module layout:

```text
modules/<module>/
  api/
    router.py
    schemas.py
    dependencies.py
  application/
    service.py
  infrastructure/
    db/
      models.py
      repository.py
  __init__.py
```

Use this layout when adding runtime behavior unless a TZ explains a smaller
scope.

## Module Layers

`api/router.py`:

- FastAPI endpoints;
- request parsing;
- dependency injection;
- response/error mapping.

`api/schemas.py`:

- request and response DTOs;
- frontend-safe field names;
- stable examples where helpful.

`api/dependencies.py`:

- authenticated subject/context extraction;
- module-local dependency wiring;
- CSRF/same-origin dependencies where route-specific.

`application/service.py`:

- business use cases;
- transaction boundaries;
- orchestration;
- audit/outbox triggering.

`infrastructure/db/models.py`:

- SQLAlchemy ORM models;
- table names, constraints and indexes;
- no API DTO fields by accident.

`infrastructure/db/repository.py`:

- persistence operations;
- no commits;
- no HTTP/provider calls;
- returns domain/application objects or narrow records.

## Shared Infrastructure

`src/app/infrastructure` contains reusable platform primitives only:

- `config` for settings;
- `db` for engine/session/base/readiness;
- `security` for password, tokens, cookies, CSRF, TOTP, secret protection;
- `audit` for security audit helpers;
- `email` for outbox helpers.

Future (not yet present): an `http` package for generic internal HTTP/service
client helpers. Create it only when the first such adapter is added; until then
`httpx` must not be called directly from modules.

Do not add module business rules to shared infrastructure.

## Client IAM Package

`src/app/modules/client_iam` follows the same
module layout and owns account/user/status/TOTP/challenge data, application use
cases, a client-facing `/api/client/v1/*` adapter and an admin-authenticated
`/api/admin/v1/staff` + `/api/admin/v1/client-users/*` adapter. It owns API-neutral account/user
application and persistence layers, `api/`,
`application/auth_*` and `infrastructure/db/auth_repository.py` for Client
password/session behavior, plus `application/totp_*`,
`infrastructure/db/totp_repository.py` and the TOTP routes.
The Client adapters are consumed by `client-portal` at singleton head
`0016_trading_workspace`.

The Admin module may authenticate the management actor, but it must not own or
import Client IAM ORM/repository internals. Generic cryptography, cookie, JWT
and session mechanics stay in `app.infrastructure`; contour-specific lifecycle
decisions stay in the owning module.

## Tests Layout

Tests live under `tests/`.

Expected naming:

- `test_<module>_api.py`;
- `test_<module>_service.py`;
- `test_<module>_repository.py`;
- `test_<security_area>.py`;
- `test_alembic_<scope>.py` or migration-specific tests where applicable.

Tests should import public module functions/classes where practical. Avoid
testing implementation details unless the behavior is a security/transaction
invariant.

## File Ownership Rule

Every new production file must have an owner:

- `api`;
- `application`;
- `infrastructure`;
- `common`;
- `script`;
- `migration`.

If a file does not fit one owner, the design is too broad for direct
implementation and needs TZ/architecture review.

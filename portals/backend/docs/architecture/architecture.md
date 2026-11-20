# OTC Desk Backend Target Architecture

Status: `active_architecture_rule`

## Purpose

This document defines the target backend architecture for `backend`.
It is the source of truth for code structure, dependency direction and module
composition.

## Runtime Shape

OTC Desk Backend is a Python/FastAPI application under:

```text
backend/src/app
```

The application is one service with two implemented, isolated browser contours:
the internal Admin Portal and the separate Client Portal. This is not two
copied backends: shared security primitives stay contour-neutral and each
identity/API surface has an explicit owner. The current singleton Alembic head
is `0015_session_lifecycle`.

Default stack:

| Area | Requirement |
| --- | --- |
| Language | Python 3.12+ |
| API framework | FastAPI |
| Settings | pydantic-settings |
| Database | PostgreSQL |
| ORM/migrations | SQLAlchemy 2.x and Alembic |
| Tests | pytest, pytest-asyncio, pytest-cov (PostgreSQL-backed suites included) |
| Lint/types | Ruff and MyPy with required annotations (`src/app`, `scripts`) |
| Packaging | Poetry 1.8, in-project `.venv` |
| HTTP clients | httpx only behind infrastructure/client adapters |
| API contracts | Versioned, documented and tested |

## Composition

Application composition must stay simple and predictable:

```text
app.main.create_app()
  -> settings, middleware, exception handlers, lifespan
  -> include app.api.router.api_router
  -> app.api.router composes top-level route groups
  -> module routers expose stable APIRouter entrypoints
```

Rules:

- `app.main` owns app factory, middleware and lifespan only.
- `app.main` must not become a registry of feature routes.
- `app.api.router` is the top-level composition point.
- Every module with HTTP routes exposes explicit router entrypoints from its
  `api/` package (`client_iam` has `api/router.py` for the Client contour and
  `api/admin_router.py` for Admin management).
- Route prefixes are declared once at the module router boundary.
- API route handlers are transport adapters, not business services.

## Active Modules

Current active modules:

| Module | Purpose | Rules |
| --- | --- | --- |
| `app.modules.auth_hub` | Contour-neutral credential/password-token foundation reused by Admin and Client auth flows. | No portal policy and no OTC business logic. |
| `app.modules.admin` | Admin Portal login/session/security and operator user management. | Owns current user/admin APIs only. No role hierarchy or product-domain logic. |
| `app.modules.client_iam` | Client accounts, users, lifecycle, password/session API, TOTP/challenges and Admin-management interfaces. | Owns Client identity/CLI, password/session, TOTP persistence/application/API/reset and the Admin client-management routes. |
| `app.infrastructure` | DB/UoW, config, security primitives, email outbox/worker, audit and observability helpers. | Generic infrastructure only. No module business rules. |
| `app.common` | Safe API error envelope/request id middleware and small shared helpers. | Generic only; avoid domain dumping. |

Future modules must be added only after a reviewed TZ names:

- owner module;
- route prefix and API contract;
- data ownership;
- dependencies;
- tests and coverage requirements;
- explicit out-of-scope behavior.

`client_panel` is the Client security contour (settings, JWT audience,
cookies) and `/api/client/v1/*` is its transport surface; neither is a place
for shared business logic. Its client-facing adapter belongs
to `client_iam`; the Admin management adapter remains under `/api/admin/v1/*`
and calls Client IAM application interfaces rather than owning client data.

## Dependency Direction

Allowed dependency direction:

```text
api/router.py
  -> api/dependencies.py
  -> api/schemas.py
  -> application/service.py
  -> infrastructure adapters/repositories
```

Domain/application code must not depend on FastAPI request/response objects.
Infrastructure must not import route handlers. Route handlers must not call
other route handlers.

## Layer Responsibilities

API layer may:

- parse path, query, body and headers;
- resolve authenticated subject and request context;
- call one application service/use case;
- map stable application errors to HTTP responses;
- return API schemas.

API layer must not:

- execute ad-hoc SQL;
- commit database transactions;
- call provider SDKs or raw HTTP clients directly;
- contain lifecycle/state-machine business decisions;
- authorize using frontend-visible flags only.

Application layer may:

- orchestrate use cases;
- validate business rules;
- use repositories through a Unit of Work;
- call infrastructure clients through typed interfaces;
- create audit/outbox records where needed;
- return application DTOs/results.

Application layer must not:

- import FastAPI route handlers;
- persist raw secrets/tokens;
- bypass repository/UoW ownership;
- own frontend-only presentation logic.

Infrastructure layer may:

- implement repositories, DB session handling, migrations and external clients;
- implement security primitives;
- map provider/database errors to safe application errors.

Infrastructure layer must not:

- contain module product decisions that belong in application services;
- expose raw provider/database internals to API responses;
- silently commit changes outside the UoW/application boundary.

## SOLID Requirements

- Single responsibility: routes, use cases, repositories, security primitives
  and DTO mappers have separate reasons to change.
- Open/closed: add use cases through module-local services/adapters, not by
  branching generic shared code for each feature.
- Liskov: protocol/interface implementations must preserve error and transaction
  semantics expected by tests.
- Interface segregation: avoid giant service/client/repository interfaces.
- Dependency inversion: application code depends on repository/client protocols
  or narrow concrete adapters, not transport/database details.

## Extension Rule

New OTC Desk domains such as quotes/RFQ, orders, deals, settlement or balances
must be added as explicit modules following the
[new business module guide](new-business-module-guide.md). They must not be
hidden inside `admin` or `client_iam` merely because those modules already
serve the portals.

When a change does not fit existing ownership, stop and update architecture/TZ
before coding.

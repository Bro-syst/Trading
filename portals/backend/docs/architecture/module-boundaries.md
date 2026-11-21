# OTC Desk Backend Module Boundaries

Status: `active_architecture_rule`

## Purpose

This document defines module ownership and dependency rules.

## Current Modules

### `auth_hub`

Current purpose:

- contour-neutral account records used by portal auth flows;
- password setup/reset token handling;
- password hashing integration.

May own:

- auth account persistence;
- password setup/reset token persistence;
- hash-only opaque token records;
- anti-enumeration reset behavior.

Must not own:

- HTTP routes (it has none; contour modules expose its flows);
- any OTC business domain (quotes, orders, deals, balances, documents);
- frontend route decisions;
- client account/user lifecycle, TOTP policy or portal UI behavior.

### `admin`

Current purpose:

- Admin Portal administrator management (create with e-mail + password,
  block, archive, revoke sessions);
- login/session/security APIs consumed by `admin-portal/`;
- TOTP state;
- operator lifecycle actions;
- session revoke/logout flows.

May own:

- `/api/admin/v1/*` current auth/session/user routes;
- admin/operator user persistence;
- operator TOTP state;
- operator security actions;
- mapping to frontend-safe admin/user DTOs.

Must not own:

- role hierarchy unless reviewed TZ adds it;
- Client IAM records or routes (the `/staff` and `/client-users/*` adapter lives in `client_iam`
  and only reuses `admin.api.dependencies.AdminPrincipalDep`/`AdminCSRFDep`);
- OTC business workflows (quotes, orders, deals, settlement); Admin-facing
  routes of a business module belong to that module;
- copied client/partner/domain-specific behavior.

### `infrastructure`

Current purpose:

- reusable technical adapters and primitives.

May own:

- DB engine/session/readiness;
- settings;
- password/token/JWT/cookie/CSRF/TOTP primitives;
- secret protection;
- safe metadata sanitization;
- email outbox primitives;
- audit helper primitives;
- generic HTTP service client helpers (future; add an `http` package only when
  the first adapter is introduced).

Must not own:

- module-specific business decisions;
- route-level product behavior;
- UI-driven branch logic;
- data models that belong to a module.

### `client_iam`

Owns:

- `client_accounts` and `client_users`, including active/blocked/archived lifecycle;
- client roles, login-attempt state, TOTP factors and login challenges;
- client identity application commands/queries and their audit facts;
- client-facing and admin-management transport adapters.

The module owns Client password/session transport and orchestration, plus TOTP
factor/enrollment/challenge persistence, application policy, Client routes and
CLI reset. Roles `client_admin` and `client_user` are stored and returned but
currently grant no different Client Portal permissions; a business module that
needs role-based rules must specify them in its TZ. Its Client families are consumed by the implemented Client Portal at
singleton head `0016_trading_workspace`.

Must not own generic password hashing, secret protection, cookie/JWT algorithms,
shared session mechanics, Admin identities or future product records. Business
records reference `client_account_id`; they do not belong to an individual login.

The Admin management adapter (`client_iam/api/admin_router.py`) authenticates
an Admin principal through the `admin` module's public API dependencies and
calls narrow Client IAM application interfaces. The `admin` module never
becomes the persistence owner. Future business modules expose their Admin
routes the same way.

## Future Module Rule

Create a new module when a feature has its own business lifecycle, persistence
or API surface.

Likely future modules:

- `quotes` / `rfq` for price requests and quotes;
- `orders` / `deals` for order intake and the trade lifecycle;
- `settlement` / `balances` for settlement instructions, balances and positions;
- `client_profile` / `onboarding` for company data and documents.

Names are examples only. A reviewed TZ must approve the actual module name and
scope; follow the [new business module guide](new-business-module-guide.md).
Note that `tests/test_stage_1_scope.py` currently rejects `src/app` paths
containing `order`, `settlement`, `psp`, `aml`, `cashdesk`, `sumsub` or
`merchant_compliance`; a TZ that introduces such a module must update that
guard deliberately.

## Dependency Rules

Allowed:

- routes call application services;
- application services call repositories and infrastructure clients;
- repositories use DB sessions supplied by the application/UoW boundary;
- modules import generic infrastructure.

Forbidden:

- route handler calls another route handler;
- route handler performs SQL directly;
- repository commits a transaction;
- repository calls external HTTP/provider clients;
- infrastructure imports module route handlers;
- shared infrastructure branches on module-specific business rules;
- module imports template, reference-project or other packages outside `backend`.

## Cross-Module Calls

For now, prefer application-service calls inside the same process only when the
target module explicitly exposes a stable application interface. Do not reach
into another module's repository/model internals.

When future modules become independently deployable, cross-module access must
move to documented API/events. Design new module boundaries so that extraction
remains possible.

## DTO And Model Separation

Each module must keep separate:

- API request/response schemas;
- application command/query/result DTOs where needed;
- ORM models;
- integration/provider payloads;
- event/audit payloads.

Do not reuse ORM models as API responses. Do not pass raw request dicts through
application and repository layers when a typed object is reasonable.

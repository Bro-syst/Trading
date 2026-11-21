# OTC Desk application contours

Status: `current_product_architecture`

## System shape

OTC Desk consists of three separately owned applications:

| Application | Responsibility | Browser/API boundary |
| --- | --- | --- |
| Backend | FastAPI composition, persistence, security, application services and operations CLI | exposes health, Admin and Client API namespaces |
| Admin Portal | Internal operator UI for administrators, security settings and staff (client-user) management | calls `/api/admin/v1/*` only |
| Client Portal | Staff working cabinet (Trading) and personal security settings | calls `/api/client/v1/*` only |

The two frontends are separate packages, route trees, builds, environments,
brands and storage namespaces. Neither frontend imports runtime internals from
the other.

## Repository and runtime layout

```text
portals/
  backend/        FastAPI app (src/app), Alembic, operator CLIs, tests
  admin-portal/   React/Vite Admin Portal       (dev :5173)
  client-portal/  React/Vite Client Portal      (dev :5174)
  deployment/     production Compose + nginx
  qa/             Playwright/Axe browser acceptance
  scripts/        workspace release gate
  docs/           cross-app architecture, product, ADR, specs, deployment
```

```text
Admin browser  ──HTTPS──> admin-portal nginx ──/api/──┐
                                                       ├──> api (uvicorn :8011) ──> PostgreSQL
Client browser ──HTTPS──> client-portal nginx ─/api/──┘          ▲
                                         password-worker (same image) ──> SMTP
```

Each portal is served same-origin with its own `/api/` proxy; the two public
origins are distinct. Per-application architecture:
[Backend](../../backend/docs/architecture/README.md),
[Admin Portal](../../admin-portal/docs/architecture/README.md),
[Client Portal](../../client-portal/docs/architecture/README.md).

## Backend ownership

- `admin` owns internal administrator lifecycle and the Admin API adapter.
- `client_iam` owns client accounts, client users, roles/statuses, login abuse
  protection, Client TOTP state/challenges, client lifecycle use cases and the
  Admin-authenticated staff/client-user management adapter (`/staff`,
  `/client-users/*`).
- `auth_hub` owns contour-neutral account credentials and opaque password
  setup/reset contracts; it does not own client lifecycle.
- shared infrastructure owns configuration, JWT, cookies, CSRF, refresh
  rotation, cryptography, session persistence, audit and outbox primitives.
- repositories are commit-free; application services and Unit of Work own
  transactions, audit/outbox writes, session revocation and idempotency.

Future client business modules reference `client_account_id`. They do not put
business records in `client_iam` and do not attach tenant ownership to an Admin
identity or, by default, a single client user.

## Authentication isolation

The contours are `admin_panel` and `client_panel`. Each has an expected JWT
audience, principal type, origin and unique access/refresh/CSRF cookie names.
Route composition selects the contour before resolving the principal.

```text
Admin browser  -> /api/admin/v1/*  -> Admin principal
Client browser -> /api/client/v1/* -> Client account + user principal
```

Cross-contour authentication fails in both directions. Whether an
administrator may act in the Client Portal is an open product decision
([ADR-0002](../adr/0002-admin-access-to-client-portal.md)); until it is
accepted, an administrator who needs the Client Portal uses a separate client
user identity. Mutating cookie routes
validate CSRF and same-origin. Server-side application code derives actor,
subject and tenant identifiers; request payloads cannot override them.

## Backend route boundaries

- `/api/v1/health` and `/api/v1/health/readiness` are operational endpoints.
- `/api/admin/v1/*` contains Admin authentication, sessions, password/TOTP,
  internal-user management and staff/client-user management (`/staff`,
  `/client-users/*`; Trading has exactly one client account, so there are no
  account-management routes).
- `/api/client/v1/*` contains Client authentication, sessions, password flows,
  TOTP and the safe current-user profile. The Trading business routes
  (`/api/client/v1/trading/*`) are registered by the root Trading FastAPI
  application (`fastapi_trading_routes.py`), not by `backend/`.

New namespaces require a documented owner, versioned DTOs, stable safe errors,
authentication/CSRF policy, data ownership and contract tests.

## Admin Portal boundary

The Admin Portal route tree includes public login/password-access pages and
protected `/admins`, `/admins/:adminId`, `/settings` and `/staff` pages.
`admin-portal/src/modules/Clients` (the `/staff` page) consumes only Admin
management contracts. It never authenticates as a client and never calls
`/api/client/v1/*`.

Transport DTOs are validated and mapped at the API edge. Pages and UI use local
camelCase models. Client account/user lifecycle decisions, idempotency and
authorization remain backend responsibilities.

## Client Portal boundary

`client-portal` is an independent React/Vite package. Its public routes cover
login and password-access flows. Its protected pages are `/trading` (the
landing page after sign-in, module `src/modules/Trading`) and `/settings`.

The client app stores non-sensitive preferences under the
`otc_client_portal:` namespace. The Trading module keeps unfinished-operation
state (drafts, pending requests, upload records) in `sessionStorage` keys
`trading-*`; explicit sign-out removes unsent drafts of the signed-out user
(`app/registerSignOutCleanup.ts`, `modules/Trading/model/signOutCleanup.ts`)
and keeps records of requests that were sent or have an unknown outcome.
Password/reset values, TOTP enrollment
material and challenge tokens are not placed in JavaScript-managed
`localStorage`, `sessionStorage` or IndexedDB. Browser-managed authentication
and CSRF cookies retain their configured lifetime. Provisioning and challenge
material remain in component memory only for the active flow.

## Data boundary

The database currently owns:

- Admin and Client auth accounts, password-token and session state;
- internal administrator users and TOTP state;
- `client_accounts` (exactly one row in Trading), `client_users`, Client TOTP
  enrollment/challenge state and staff-management idempotency;
- safe security audit and delivery outbox records.

The current singleton migration head is `0016_trading_workspace`, after
`0008_client_contour_foundation`, `0009_client_identity`,
`0010_client_totp_challenge`, `0011_client_admin_idempotency` and
`0012_admin_totp_challenge`; it follows the TOTP AEAD migration
`0013_totp_secret_aead`, protected password delivery
`0014_password_delivery` and shared session lifecycle/retention schema
`0015_session_lifecycle`, followed by the single Trading workspace
`0016_trading_workspace`. `client_users.client_account_id` is restrictive on
delete. Downgrade must refuse when client or TOTP data prevents safe
restoration; silent tenant or factor-data deletion is forbidden.

## Dependency direction

```text
API adapter -> application use case -> repository/provider interface
                                      -> infrastructure implementation
```

API handlers parse, authenticate, call one use case and map results. They do
not contain business workflows, SQL or commits. ORM models never become API
responses. Cross-module calls use explicit public interfaces rather than
private imports.

## Expansion rules

Dashboard, requests, files, conversations and finance require separate modules
with their own source of truth, migrations, API contracts, permissions, audit,
operations and tests. WEB Kassa and Billing remain read-only sources of
engineering patterns; their domain modules are not OTC Desk dependencies.

### Adding an OTC business module

Quotes/RFQ, orders, deals, settlement, balances and client onboarding are each
a business module that spans all three applications:

1. **TZ first** — an umbrella spec under `docs/specs/` per the
   [workspace TZ rules](../development/tz-writing-rules.md); new
   architectural decisions go to `docs/adr/`.
2. **Backend** — a new package `backend/src/app/modules/<module>/` with
   `api/` (separate Admin and Client routers, mounted under
   `/api/admin/v1/<module>` and `/api/client/v1/<module>`), `application/`
   (use cases, UoW, audit), `domain/` and `infrastructure/db/` (models,
   repositories); a new Alembic revision on the single chain. Records
   reference `client_account_id`; the client router derives it from the
   authenticated principal, never from the request.
3. **Admin Portal** — a feature module `admin-portal/src/modules/<Module>/`
   (api adapter + DTO validation, model, hooks, pages, ui, tests), protected
   route and navigation entry.
4. **Client Portal** — a feature module `client-portal/src/modules/<Module>/`
   with the same layering, protected route and navigation entry; Settings stops
   being the only authenticated page.
5. **Gates and docs** — per-app tests and gates, browser journeys for the
   key flows, and updates to the API contract index, routing docs and product
   overview.

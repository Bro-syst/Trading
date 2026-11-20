# Backend Contract Rules

Status: `active_policy`.

This document defines how Admin Portal code consumes backend
contracts.

## Source Of Truth

OTC Desk admin backend routes are the browser-facing source of truth.

Frontend must call only:

- `/api/admin/v1/*` for authenticated admin workflows;
- explicitly documented public admin auth routes for login, password setup and
  password reset.

Frontend must not call:

- raw internal services;
- database or queue endpoints;
- provider APIs;
- customer/public API namespaces;
- another frontend's backend namespace.

## Contract Readiness States

Every endpoint used by frontend must be in one of these states:

| State | Meaning | Production UI calls allowed |
|---|---|---|
| `planned` | Documented but not implemented or verified. | No |
| `implemented` | Backend route exists, but frontend has not verified it. | No, unless TZ accepts a limited spike |
| `integration_ready` | Backend route exists, its browser wire contract is agreed and frontend contract tests cover it. | Yes, through a reviewed product change with frontend contract tests. |
| `deprecated` | Route is being replaced. | No new usage |
| `disabled` | Route must not be used. | No |

## API Module Rules

Each module API must:

- keep endpoint paths inside `api/`;
- use the configured `apiClient`;
- define transport payload types separately from frontend models;
- map snake_case transport fields to camelCase frontend fields;
- validate required fields;
- reject invalid identity/reference fields instead of inventing values;
- encode path params;
- pass query params explicitly;
- rely on `core` interceptors for auth, CSRF, locale, application version,
  request id and errors;
- accept and pass the shared query owner's `AbortSignal` for server reads.

Pages/components must not:

- build backend URLs;
- know transport DTO shapes;
- parse backend errors directly;
- call `axios` directly;
- set trusted context headers manually.

## Current Admin API Baseline

Backend sources:
[`backend/src/app/modules/admin/api/router.py`](../../../backend/src/app/modules/admin/api/router.py)
(auth, sessions, TOTP, admins) and
[`backend/src/app/modules/client_iam/api/admin_router.py`](../../../backend/src/app/modules/client_iam/api/admin_router.py)
(clients, client users). Both are mounted under `/api/admin/v1`.

Route families consumed by this app:

| Family | Frontend owner |
|---|---|
| `/api/admin/v1/auth/*` (login, TOTP verify, refresh, logout, sessions, password access) | `core/auth` (`authService.ts`), `Settings` |
| `/api/admin/v1/users/me` | `core/auth` |
| `/api/admin/v1/auth/totp*` (own factor management) | `AdminSecurity` |
| `/api/admin/v1/admins*` | `Admins` |
| `/api/admin/v1/clients*`, `/api/admin/v1/client-users*` | `Clients` |

No module calls `/api/client/v1/*`; `Clients` tests assert this. The frontend
diagnostics sink (`core/diagnostics`) writes a fixed-schema event to the
browser console and calls no endpoint. New route families must be listed in a
TZ and covered by contract tests before production use.

## Password Delivery Links

Password links are a browser/backend boundary contract. The backend password
delivery worker builds absolute Admin links
(`backend/src/app/infrastructure/email/link_builder.py`):
`/password-setup#setup_token=<opaque-token>` and
`/password-reset/confirm#reset_token=<opaque-token>`. Compatibility aliases
may carry the same fragments. The token must never appear before `#`, in a
Referer, query parameter, log, storage entry or persisted full URL. The browser
scrubs the fragment synchronously and the API adapter sends the token only as
the `token` member of the POST JSON body.

## Endpoint Registry

| Method | Path | Owner | Readiness | Evidence |
|---|---|---|---|---|
| `GET` | `/api/admin/v1/users/me` | `core/auth` | `integration_ready` | `authService`, provider and route-guard tests cover current-user mapping, confirmed-401 anonymous state, inactive/locked state, transient/invalid unavailable state and retry. |
| `POST` | `/api/admin/v1/auth/refresh` | `core/auth` | `integration_ready` | `authService` and auth interceptor tests cover refresh calls and unauthorized fallback. |
| `POST` | `/api/admin/v1/auth/login` | `core/auth` | `integration_ready` | Returns authenticated context or memory-only `totp_required`; password-step tests prove the challenge response does not authenticate. |
| `POST` | `/api/admin/v1/auth/totp/verify` | `core/auth` | `integration_ready` | `authService`, provider and inline login tests cover atomic completion, terminal challenges and secret clearing. |
| `POST` | `/api/admin/v1/auth/logout` | `core/auth` | `integration_ready` | `authService` and auth provider tests cover logout state clearing. |
| `POST` | `/api/admin/v1/auth/logout-all` | `core/auth` | `integration_ready` | `authService` tests cover command result mapping. |
| `GET` | `/api/admin/v1/auth/sessions` | `Settings` | `integration_ready` | `authService` and admin sessions panel tests cover list mapping and UI states. |
| `DELETE` | `/api/admin/v1/auth/sessions/:sessionId` | `Settings` | `integration_ready` | `authService` and admin sessions panel tests cover revocation flow. |
| `POST` | `/api/admin/v1/auth/password-setup/confirm` | `app/password-access` | `integration_ready` | `authService` and password access page tests cover token submission and success state. |
| `POST` | `/api/admin/v1/auth/password-reset/request` | `app/password-access` | `integration_ready` | `authService` and password access page tests cover request submission and safe response handling. |
| `POST` | `/api/admin/v1/auth/password-reset/confirm` | `app/password-access` | `integration_ready` | `authService` and password access page tests cover token submission and session revocation result. |
| `GET` | `/api/admin/v1/admins` | `Admins` | `integration_ready` | `adminsApi.test.ts` covers exact path/method, payload and mapping; see path-encoding note below. |
| `GET` | `/api/admin/v1/admins/:adminId` | `Admins` | `integration_ready` | `adminsApi.test.ts` covers exact path/method, payload and mapping; see path-encoding note below. |
| `POST` | `/api/admin/v1/admins` | `Admins` | `integration_ready` | `adminsApi.test.ts` covers exact path/method, payload and mapping; see path-encoding note below. |
| `POST` | `/api/admin/v1/admins/:adminId/block` | `Admins` | `integration_ready` | `adminsApi.test.ts` covers exact path/method, payload and mapping; see path-encoding note below. |
| `POST` | `/api/admin/v1/admins/:adminId/archive` | `Admins` | `integration_ready` | `adminsApi.test.ts` covers exact path/method, payload and mapping; see path-encoding note below. |
| `POST` | `/api/admin/v1/admins/:adminId/revoke-sessions` | `Admins` | `integration_ready` | `adminsApi.test.ts` covers exact path/method, payload and mapping; see path-encoding note below. |
| `GET` | `/api/admin/v1/auth/totp` | `AdminSecurity` | `integration_ready` | `adminSecurityApi` and TOTP panel tests cover state mapping and UI states. |
| `POST` | `/api/admin/v1/auth/totp/enrollment` | `AdminSecurity` | `integration_ready` | `adminSecurityApi` and TOTP panel tests cover enrollment mapping. |
| `POST` | `/api/admin/v1/auth/totp/confirm` | `AdminSecurity` | `integration_ready` | `adminSecurityApi` and TOTP panel tests cover confirmation and validation errors. |
| `POST` | `/api/admin/v1/auth/totp/disable` | `AdminSecurity` | `integration_ready` | `adminSecurityApi` and TOTP panel tests cover disable flow and safe error handling. |
| `GET` | `/api/admin/v1/clients` | `Clients` | `integration_ready` | Contract tests cover pagination, ordering, DTO mapping and page states. |
| `POST` | `/api/admin/v1/clients` | `Clients` | `integration_ready` | Contract tests cover Admin CSRF/idempotency, exact body/header and ephemeral-password handling. |
| `GET` | `/api/admin/v1/clients/:clientAccountId` | `Clients` | `integration_ready` | Contract tests cover detail/errors, encoded UUID and strict DTO validation. |
| `GET` | `/api/admin/v1/clients/:clientAccountId/users` | `Clients` | `integration_ready` | Contract tests cover account-scoped pagination and URL recovery. |
| `POST` | `/api/admin/v1/clients/:clientAccountId/users` | `Clients` | `integration_ready` | Contract tests cover role/redaction/idempotency and pagination reset. |
| `POST` | `/api/admin/v1/clients/:clientAccountId/block` | `Clients` | `integration_ready` | Confirmed lifecycle command with session revocation and authoritative refresh. |
| `POST` | `/api/admin/v1/clients/:clientAccountId/unblock` | `Clients` | `integration_ready` | Confirmed repeat-safe lifecycle command with authoritative refresh. |
| `POST` | `/api/admin/v1/clients/:clientAccountId/archive` | `Clients` | `integration_ready` | Confirmed terminal lifecycle command with read-only result. |
| `POST` | `/api/admin/v1/clients/:clientAccountId/revoke-sessions` | `Clients` | `integration_ready` | Confirmed repeat-safe command with explicit revocation count. |
| `GET` | `/api/admin/v1/client-users/:clientUserId` | `Clients` | `integration_ready` | Contract tests cover detail/errors, encoded UUID and strict DTO validation. |
| `POST` | `/api/admin/v1/client-users/:clientUserId/block` | `Clients` | `integration_ready` | Confirmed lifecycle command with session revocation. |
| `POST` | `/api/admin/v1/client-users/:clientUserId/unblock` | `Clients` | `integration_ready` | Confirmed repeat-safe lifecycle command. |
| `POST` | `/api/admin/v1/client-users/:clientUserId/archive` | `Clients` | `integration_ready` | Confirmed terminal lifecycle command with read-only result. |
| `POST` | `/api/admin/v1/client-users/:clientUserId/revoke-sessions` | `Clients` | `integration_ready` | Confirmed repeat-safe command with explicit revocation count. |
| `POST` | `/api/admin/v1/client-users/:clientUserId/password` | `Clients` | `integration_ready` | Non-retried ephemeral password command with redaction and session revocation. |
| `POST` | `/api/admin/v1/client-users/:clientUserId/reset-totp` | `Clients` | `integration_ready` | Confirmed factor/challenge invalidation with safe result. |

Known gap: `Admins` (`adminId`) and `Settings` session revocation
(`sessionId`) interpolate path params without `encodeURIComponent`, unlike
`Clients` (`encodedUuid`). Align them with the "encode path params" rule when
those files are next changed.

This registry is the baseline for the current code, not a permanent approval.
When an implementation changes an existing endpoint contract, its TZ must restate
the readiness, source backend evidence and frontend contract tests for the
changed behavior.

## Error Handling

Backend errors must be mapped to safe frontend states:

- unauthorized;
- forbidden;
- not found;
- validation;
- conflict;
- locked;
- server/unavailable;
- network/timeout;
- unknown.

The shared error projection is closed. A mapped or intercepted error may contain
only the local `kind`, numeric HTTP `status`, a code from the frontend-owned
allow-list, and a bounded request id validated from the approved
`x-request-id` response header. Backend/Axios/native messages, descriptions,
details, response/request/config/data/body/header objects and correlation values
from response bodies must never enter application state or UI support details.
Unknown backend codes and invalid request ids are dropped.

The same boundary applies after an HTTP success. Every adapter which decodes or
maps a response runs that projection inside the shared success-response decoder;
a rejected decoder throws only the plain closed projection with local code
`api_response_contract_invalid`. The original Zod/native error, its issues,
message, stack and cause are discarded before the rejection leaves the adapter.
React resource/state owners project once more before retaining an unknown cause.

Backend and local codes have separate source registries. A backend response may
provide only an approved backend code and cannot spoof
`api_response_contract_invalid` or `client_page_protocol_mismatch`; presentation
and support helpers consume their reviewed union. HTTP status is accepted only
by the single shared reader and only when it is a finite integer from `100`
through `599`. Both transport mapping and defensive state projection use that
reader, without coercion.

UI error text follows one order: localized approved code, localized local kind,
then a call-site-owned fallback. It never reads `error.message`. Support details
may expose only the approved code and validated request id. This rule applies to
Admins flows and to auth, password access, Settings, AdminSecurity and
Clients consumers of the shared interceptor.

Query keys are portal-local and contain no secret or raw request payload.
Logout, unauthorized transitions and authenticated identity changes clear all
private server state owned by the Admin QueryClient. Current query key roots:
`admin-users`, `admin-auth`, `clients`. Paginated resources are current only
when their collection key, requested URL offset and request generation all
match the active request, and the backend echoes that offset plus the fixed
limit (`CLIENT_PAGE_SIZE = 50` for `Clients`). Stale, out-of-order or protocol-mismatch
responses cannot render or trigger automatic URL correction. Navigation
correction is budgeted to at most one automatic `REPLACE` per explicit logical
episode.

## Security Rules

Mandatory:

- session/auth state is backend-driven;
- browser code never sends trusted internal actor/account/project headers;
- state-changing calls use centralized CSRF handling;
- admin commands define confirmation UX before implementation;
- idempotency, reason and audit requirements must be defined before adding
  destructive or security-sensitive command UI;
- frontend permissions are display guards only; backend remains enforcement.

Client lifecycle, password replacement, TOTP reset and session-revoke commands
require explicit confirmation. Password values are ephemeral masked form input:
they are never stored in browser persistence, logs, error state or retry queues,
and are not automatically retried.

## Contract Test Requirements

For each API module endpoint, tests must prove:

- exact route path;
- HTTP method;
- query params;
- request payload fields;
- path param encoding;
- response mapping;
- rejection of invalid required fields;
- safe handling of optional fields.

For critical flows, add page/model tests proving the UI consumes the API module
without bypassing it.

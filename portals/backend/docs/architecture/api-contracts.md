# OTC Desk Backend API Contracts

Status: `active_architecture_rule`

## Purpose

This document defines API rules for the isolated Admin Portal and Client Portal
contours and future OTC Desk backend modules.

## Current API Surface

Current route groups (exact list: [API contract index](../api/target_api_contract_index.md)):

- `/api/v1/health`, `/api/v1/health/readiness`;
- `/api/v1/metrics` (operations-only, excluded from OpenAPI and restricted by
  production ingress/firewall policy);
- `/api/admin/v1/auth/*`, `/api/admin/v1/users/me`, `/api/admin/v1/admins*`
  (module `admin`);
- `/api/admin/v1/clients*`, `/api/admin/v1/client-users/*` (module
  `client_iam`, Admin-authenticated);
- `/api/client/v1/auth/*`, `/api/client/v1/users/me` (module `client_iam`).

Admin password login returns either the authenticated context or
`{"auth_state":"totp_required","challenge_token":"<opaque>","expires_at":"..."}`.
The latter response sets no auth cookies. `POST /api/admin/v1/auth/totp/verify`
accepts `challenge_token` and `code`; only successful atomic consume returns the
authenticated context and Admin cookies. Both public steps require the
configured Admin `Origin` or `Referer`.

No browser may cross namespaces: Admin Portal calls only `/api/admin/v1/*` and
Client Portal calls only `/api/client/v1/*`.

The metrics route is not a browser contract. It returns bounded aggregate
Prometheus series, carries no user/request identifiers and must be reachable
only from the production monitoring network.

The backend path name `admins` remains for compatibility; the product meaning
is peer administrators. UI-facing language uses the reviewed product term.

## Versioning

- Public/internal frontend APIs must use versioned prefixes.
- Breaking changes require a reviewed TZ and migration/compatibility plan.
- Route names, response shapes and error codes are part of the contract.
- Do not publish undocumented runtime routes.

## Route Handler Rules

FastAPI route handlers must:

- validate request path/query/body through schemas;
- resolve authenticated subject/context through dependencies;
- enforce CSRF/same-origin for mutating cookie-authenticated endpoints;
- call application service/use case;
- map application errors to stable HTTP errors;
- return frontend-safe response DTOs.

FastAPI route handlers must not:

- contain business state transitions;
- run ad-hoc SQL;
- commit transactions;
- call provider SDKs/raw HTTP clients directly;
- trust frontend-visible state as authorization.

## Request Requirements

State-changing endpoints should define:

- actor/subject;
- request id/correlation id where available;
- idempotency semantics where duplicate submission is possible;
- CSRF/same-origin behavior;
- audit requirement for sensitive actions;
- validation errors.

When idempotency is intentionally not required, the TZ must say why.

## Response Requirements

Responses must:

- expose frontend-safe fields only;
- avoid leaking password hashes, raw tokens, TOTP secrets, internal stack traces
  or database details;
- use stable status fields and stable error codes;
- keep compatibility fields only when a portal needs them.

## Client Data Scoping

Client-facing business routes never accept a `client_account_id` that widens
access: the account is taken from the authenticated Client principal, and
every read/write filters by it. A record of another account returns the same
`404`-style error as a missing record (no existence leak). Admin routes may
address any account explicitly by `{client_account_id}`.

## Pagination

List endpoints use `limit` (default 50, max 200) and `offset` (default 0) with
a deterministic order (current lists: `created_at DESC, id DESC`) and return
`{items, total, limit, offset}`. New lists follow this unless the TZ justifies
cursor pagination.

## Error Model

The stable error envelope for both portal namespaces is:

```json
{ "code": "stable_machine_code", "message": "safe human-readable message" }
```

Every Admin and Client API response carries a validated `X-Request-ID` header.
The backend propagates an incoming canonical UUID or generates a new UUID when
the header is missing, malformed or ambiguous. Browser clients may read this
header through CORS. The request id is available as `request.state.request_id`
inside API error handlers, but is intentionally not added to the JSON body so
the existing stable domain-error DTO remains compatible.

All request validation failures below `/api/admin/v1` and `/api/client/v1` use
`validation_error` with a generic message. They must never return FastAPI/Pydantic
validation details because those details can contain the submitted `input`.
Unexpected exceptions use HTTP 500 with `internal_error` and a generic message;
exception strings, SQL, request bodies, credentials and tokens are forbidden in
the response.

Each module must map errors into stable categories:

- validation;
- authentication failed;
- access denied;
- not found;
- conflict/business rule violation;
- idempotency replay/conflict;
- expired/consumed token;
- integration unavailable;
- retryable failure;
- unexpected internal error.

HTTP responses must not expose raw exceptions. Tests must cover representative
error cases for new endpoints.

Every runtime change must freeze exact DTO fields, status codes, error codes,
authentication/CSRF rules, lifecycle effects and retry/idempotency behavior in
its product brief before code is written. Architecture namespace reservation
is not permission to invent a runtime contract.

## Schema Ownership

API schemas live in module `api/schemas.py` unless shared by design.

Rules:

- API schemas are not ORM models.
- API schemas are not database migration definitions.
- Internal provider payloads do not leak through API schemas.
- Field names use frontend contract language, not necessarily DB column names.

## OpenAPI Compatibility

Routes should provide stable response models and status codes. If OpenAPI
changes, the TZ must state frontend impact and required tests.

## Docs Sync

When an API changes, update in the same increment:

- API docs under `docs/api/` when relevant;
- selected TZ acceptance criteria;
- frontend/backend contract review evidence when the frontend consumes it;
- tests that prove the new/changed contract.

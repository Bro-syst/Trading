# OTC Desk Backend Security Foundation

Status: `active_architecture_rule`

## Purpose

This document defines mandatory security requirements for OTC Desk Backend.

## Passwords

Passwords are hashed through the approved password hasher. Raw passwords must
never be stored, logged, returned in API responses, persisted in audit metadata
or written into outbox rows.

Password validation rules must be enforced server-side. Frontend validation is
only usability support.

Current password paths:

| Path | Admin contour | Client contour |
| --- | --- | --- |
| Initial password | set by the creating admin (`POST /api/admin/v1/admins`) or CLI | set by an admin (`POST /api/admin/v1/clients`, `.../clients/{id}/users`) or CLI |
| Replacement by someone else | CLI `platform_admin_cli.py set-password` only | `POST /api/admin/v1/client-users/{id}/password` or CLI; revokes the user's sessions |
| Forgotten password | e-mail reset link (`#reset_token`), needs SMTP worker | same |
| Change own password while signed in | not implemented | not implemented |
| Setup link (`#setup_token`) | confirm endpoint exists; nothing issues setup tokens yet | same |

## Opaque Tokens

Setup, reset, refresh and similar delivery tokens must be opaque.

New and replacement passwords use one Backend-authoritative policy in
`infrastructure/security/password_policy.py`: 8–256 characters, at least one
ASCII uppercase letter, lowercase letter and digit, with NUL/CR/LF rejected.
Admin and Client UIs may project this policy for immediate feedback, but every
create/setup/reset/change application service enforces it before hashing or
mutation. Login deliberately does not revalidate an existing stored password.

Rules:

- return/send raw token only through the intended one-time delivery channel;
- store only token hashes;
- compare hashes server-side;
- consume single-use tokens atomically;
- reject expired, consumed or wrong-scope tokens;
- never persist full token-bearing URLs.

Browser password-delivery capabilities have one canonical transport format:
the delivery worker builds a contour-specific absolute route whose setup secret
is `#setup_token=<opaque-token>` or whose reset secret is
`#reset_token=<opaque-token>`. A raw capability must never be placed in a query
parameter, HTTP request URL or Referer. Portal entrypoints apply
`Referrer-Policy: no-referrer`; pages synchronously scrub the fragment and keep
the value in memory only; confirmation APIs accept it only in the POST JSON
body. Query-carried token values are rejected and scrubbed, not supported as a
legacy contract.

## Sessions And Cookies

Both portal contours use cookie-based auth with separate principals, audiences,
origins and cookie names at singleton Alembic head
`0015_session_lifecycle`.

TOTP secrets for both contours use versioned AES-256-GCM envelopes with an
authenticated key identifier. `OTC_TOTP_SECRET_WRAP_KEY` is the sole
write key; `OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS` is a bounded
read/rotation keyring. Runtime rejects plaintext and legacy envelopes. Migration
`0013_totp_secret_aead` is the only legacy conversion boundary, and the
operator rotation procedure is documented in
`backend/docs/guides/totp_secret_key_rotation.md`.

Client and Admin login both enforce an enabled TOTP factor through separate,
expiring, attempt-limited and consume-once challenge families. No authenticated
session or cookie is issued before successful factor verification.

Rules:

- access and refresh cookies are HTTP-only;
- CSRF cookie is readable by frontend only for double-submit validation;
- every session has a fixed absolute deadline and a bounded idle deadline;
- only a successful atomic refresh advances idle expiry, and it never advances
  the absolute deadline;
- current-principal resolution, refresh and session lists reject absolute- or
  idle-expired sessions;
- refresh rotation must reject token reuse;
- logout, logout-all, lifecycle, password and TOTP recovery actions must revoke
  appropriate sessions with a stable bounded reason;
- session list/revoke APIs must only expose current-user-safe data.

Terminal session, password-token and TOTP workflow records are removed only by
the bounded, idempotent retention command documented in
`backend/docs/guides/auth_session_retention_operations.md`. Pending/retry
password delivery protects its token from deletion, and neither audit events
nor email-outbox history belong to this retention set.

The six cookie names (defaults from `.env.example`) are:

| Contour | Access | Refresh | CSRF |
| --- | --- | --- | --- |
| `admin_panel` | `otc_admin_at` | `otc_admin_rt` | `otc_admin_csrf` |
| `client_panel` | `otc_client_at` | `otc_client_rt` | `otc_client_csrf` |

All six names must be globally distinct. Access/refresh are always HttpOnly;
CSRF is script-readable only for double-submit. Admin and Client cookies must
never authenticate the opposite contour.

## JWT Access Tokens

Access tokens are scoped to their expected contour and audience. Admin uses
an Admin user principal in contour `admin_panel`, audience
`otc-admin` and configured origin `http://localhost:5173`. Client uses
a Client user principal in contour `client_panel`, audience
`otc-client` and configured origin `http://localhost:5174`.
Either token/principal must fail when decoded or resolved as the opposite
contour. Environment-specific origins may replace the local defaults but must
remain distinct.

Token decode must verify:

- signature;
- expiry;
- audience;
- subject;
- expected auth/session context.

## CSRF And Same-Origin

Every mutating cookie-authenticated endpoint must enforce CSRF and same-origin
checks against its configured portal origin. The local targets are Admin
`http://localhost:5173` and Client `http://localhost:5174`; production
values are configuration, never hardcoded trust.

The check requires:

- CSRF cookie;
- matching CSRF header;
- `Origin` or `Referer` matching configured frontend origins.

Safe HTTP methods may be exempt only when they do not mutate server state.

## TOTP

TOTP setup/confirm/disable must:

- use standard TOTP verification;
- store active and pending secrets protected at rest;
- return manual setup key/QR data only during pending setup;
- never log or audit raw secrets;
- have negative tests for invalid code, missing state and disabled state.

Client and Admin login challenges store only a token hash, expire, bound
attempts and are single-use. Password success for an enabled factor creates
only the contour-owned challenge; it creates no auth session or portal cookie.
Verification conditionally consumes the challenge and issues the matching
contour session/cookies in the same application Unit of Work. Reaching the
attempt limit invalidates the challenge. Client additionally applies its
configured login lock; Admin keeps its existing account lifecycle policy.

Admin TOTP factor/enrollment/login-challenge state remains Admin-owned. Client TOTP factor/enrollment/login-challenge
policy belongs to `client_iam`; generic verification and secret protection
remain shared infrastructure. Once enabled, TOTP is a real second login step
in both contours and no authenticated session exists before atomic challenge
verification.

## Email Outbox

Email outbox rows must be safe to inspect.

Forbidden in outbox body/context:

- raw tokens;
- token-bearing URLs;
- passwords;
- TOTP secrets;
- recovery codes;
- private keys.

Password delivery stores the capability only as a versioned AES-256-GCM `pd1`
envelope. Associated data binds outbox id, password-token id, contour, purpose
and template. Before sending, the worker verifies the envelope recipient, token
hash, token expiry/consumption state and the token/outbox contour and purpose.
Raw token material may exist only in worker memory immediately before provider
delivery.

Token and outbox creation share one application transaction. Workers claim with
database time, `FOR UPDATE SKIP LOCKED`, a bounded lease and a random claim
token; provider I/O happens after the claim transaction commits. Result writes
use compare-and-set on that claim token. Delivery is explicitly at least once,
uses a deterministic message/idempotency identifier and has bounded retry plus
dead-letter behavior.

`OTC_PASSWORD_DELIVERY_WRAP_KEY` is the write key and the bounded
`OTC_PASSWORD_DELIVERY_PREVIOUS_WRAP_KEYS` list exists only for
rotation/drain. Delivery keys must be distinct from JWT, TOTP and idempotency
keys. Operational details are documented in
`backend/docs/guides/password_delivery_operations.md`.

## Authorization

- Admin principals are peers: every active admin may call every
  `/api/admin/v1/*` route; self block/archive/revoke via `/admins/{id}/*` is
  rejected with `admin_self_action_forbidden`.
- Client principals are confined to their own `client_account_id`. Roles
  `client_admin`/`client_user` currently carry no extra permissions; business
  modules must define role rules explicitly in their TZ and enforce them in
  application services, never only in the UI.
- An admin identity never authenticates in the Client contour (see
  [ADR-0002](../../../docs/adr/0002-admin-access-to-client-portal.md)).

## Audit

Sensitive actions must create safe audit evidence:

- login/session events where implemented;
- password setup/reset;
- TOTP lifecycle changes;
- user lifecycle changes;
- session revoke/logout-all;
- for business modules: every state transition with financial effect (quote
  accepted, order placed/cancelled, deal confirmed, settlement status), with
  actor, contour and target ids.

Audit metadata must be sanitized through approved helpers
(`infrastructure/security/safe_metadata.py`,
`infrastructure/audit/security_events.py`).

## Error Safety

Security endpoints must avoid account enumeration where required. Password reset
request responses should not reveal whether an account exists.

API errors must expose stable safe codes, not raw exceptions, SQL errors,
provider details or secrets.

## Tests Required

Security changes require tests for:

- success path;
- invalid credentials/token/code;
- expired/consumed token;
- concurrent token consume where relevant;
- CSRF refusal;
- same-origin refusal;
- secret redaction in audit/outbox/log-adjacent metadata;
- session revoke/refresh behavior.

Changed security production code must satisfy `>= 90%` changed-slice coverage.

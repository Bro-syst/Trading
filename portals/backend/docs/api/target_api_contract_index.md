# OTC Desk Backend API Contract Index

Status: `active_contract`

This is the complete index of implemented routes of `backend` (verified
against `src/app/api/router.py`, `src/app/modules/admin/api/router.py`,
`src/app/modules/client_iam/api/router.py` and
`src/app/modules/client_iam/api/admin_router.py`). Every new or changed route
must be added here in the same increment.

OTC Desk Backend serves the internal Admin Portal and the separate Client
Portal. The current singleton Alembic head is `0015_session_lifecycle`.
Release blockers are tracked separately in the
[production backlog](../../../docs/development/production-backlog.md).

## Active Route Groups

| Area | Routes | Owner module | Count |
| --- | --- | --- | --- |
| Health/readiness/metrics | `/api/v1/*` | `app.api` | 3 |
| Admin auth, sessions, password, TOTP, current user | `/api/admin/v1/auth/*`, `/api/admin/v1/users/me` | `admin` | 15 |
| Administrators | `/api/admin/v1/admins*` | `admin` | 6 |
| Admin client management | `/api/admin/v1/clients*`, `/api/admin/v1/client-users/*` | `client_iam` | 16 |
| Client auth, sessions, password, TOTP, current user | `/api/client/v1/*` | `client_iam` | 15 |

All routes are implemented and consumed by `admin-portal/` or
`client-portal/` (metrics only by monitoring). The `/admins*` path name is kept
for compatibility; product language calls these records administrators.

Not provided by any route: self-registration, changing one's own password
while signed in, issuing password-setup links, unblocking an administrator,
replacing another administrator's password or resetting another
administrator's TOTP (the last three only via `scripts/platform_admin_cli.py`).

## Health

- `GET /api/v1/health`
- `GET /api/v1/health/readiness`
- `GET /api/v1/metrics`

Readiness checks database connectivity and Alembic revision state without
returning database URLs or raw exception details.
Metrics uses Prometheus text format, is excluded from OpenAPI and exposes only
bounded aggregate labels. Production ingress/firewall policy must restrict it
to the monitoring network; neither browser portal consumes it.

## Admin Portal Auth And Sessions

- `POST /api/admin/v1/auth/login`
- `POST /api/admin/v1/auth/totp/verify`
- `POST /api/admin/v1/auth/refresh`
- `POST /api/admin/v1/auth/logout`
- `POST /api/admin/v1/auth/logout-all`
- `GET /api/admin/v1/auth/sessions`
- `DELETE /api/admin/v1/auth/sessions/{session_id}`
- `GET /api/admin/v1/users/me`

`POST /auth/login` takes `email` + `password` and returns either the
authenticated context (with cookies) or `auth_state: "totp_required"` with a
`challenge_token`; `POST /auth/totp/verify` takes `challenge_token` + `code`.

Session behavior:

- access and refresh tokens are delivered in Admin Portal cookies;
- refresh uses rotation, retains the login-time absolute session expiry and
  advances idle expiry only within that absolute bound;
- current-principal resolution, refresh and lists reject absolute- and
  idle-expired sessions in both contours;
- logout, revoke and identity-security operations persist the stable
  revocation reason together with the timestamp;
- session payloads expose real `last_seen_at`, `idle_expires_at`, `expires_at`
  and nullable revocation metadata without token/hash fields;
- mutating cookie-authenticated routes require CSRF and same-origin checks;
- public password and TOTP verification steps require the configured Admin
  origin; password success with an enabled factor returns only a hash-stored,
  bounded, single-use challenge and sets no cookies;
- successful TOTP verification consumes that challenge and creates the Admin
  session in one Unit of Work.

## Password Setup And Reset

- `POST /api/admin/v1/auth/password-setup/confirm`
- `POST /api/admin/v1/auth/password-reset/request`
- `POST /api/admin/v1/auth/password-reset/confirm`

Only reset tokens are issued today (`/password-reset/request`); nothing issues
setup tokens yet, so `/password-setup/confirm` is ready but unused. Tokens are opaque, hash-stored, time-limited and
single-use. Reset request responses must not reveal whether an account exists.
Issuance atomically persists the token hash, protected `pd1` capability and
outbox row. The shared SMTP worker creates absolute contour-specific links with
the raw token only in a purpose-specific fragment: `#setup_token=...` for setup
and `#reset_token=...` for reset. It never generates a token query parameter or
persists/logs a full token-bearing URL. Admin and Client browsers consume and
synchronously scrub the fragment under `Referrer-Policy: no-referrer`; confirm
endpoints receive the raw token only as the `token` field of the POST JSON body.

## Client Portal Auth, Sessions And Passwords

- `POST /api/client/v1/auth/login`
- `POST /api/client/v1/auth/refresh`
- `POST /api/client/v1/auth/logout`
- `POST /api/client/v1/auth/logout-all`
- `GET /api/client/v1/auth/sessions`
- `DELETE /api/client/v1/auth/sessions/{session_id}`
- `POST /api/client/v1/auth/password-setup/confirm`
- `POST /api/client/v1/auth/password-reset/request`
- `POST /api/client/v1/auth/password-reset/confirm`
- `GET /api/client/v1/users/me`

These routes use only the Client audience, principal, origin and configured
Client access/refresh/CSRF cookie names. Mutating cookie-authenticated routes
require Client CSRF/same-origin. Public login/setup/reset routes require the
configured Client public origin. Reset request is anti-enumeration safe and
atomically enqueues a protected capability for the shared SMTP worker. After
`OTC_CLIENT_LOGIN_MAX_FAILED_ATTEMPTS` failed passwords, login is temporarily
locked for `OTC_CLIENT_LOGIN_LOCK_SECONDS`.

Client sessions follow the same fixed-absolute/sliding-idle lifecycle and
revocation-reason contract described above. Authentication-record pruning is an
operator command, not a browser API.

## TOTP

Admin routes (`/auth/totp/verify` is listed with Admin auth above):

- `GET /api/admin/v1/auth/totp`
- `POST /api/admin/v1/auth/totp/enrollment`
- `POST /api/admin/v1/auth/totp/confirm`
- `POST /api/admin/v1/auth/totp/disable`

TOTP secrets are protected at rest. Raw secrets are returned only during pending
enrollment setup and must not be stored in audit or outbox metadata. Admin login
uses the same no-session-before-verification rule while retaining its separate
Admin identity, audience, cookie names and route namespace.

Client routes:

- `GET /api/client/v1/auth/totp`
- `POST /api/client/v1/auth/totp/enrollment`
- `POST /api/client/v1/auth/totp/confirm`
- `POST /api/client/v1/auth/totp/disable`
- `POST /api/client/v1/auth/totp/verify`

Client enrollment returns raw provisioning material only in the immediate
create response; later status returns a pending summary with explicit null URI
and setup-key fields. When TOTP is enabled, password login returns only
`totp_required`, a one-time challenge token and expiry, without auth cookies or
a session. Public-origin verification atomically consumes the hash-stored
challenge before issuing one Client session and its cookies.

## Administrators

- `GET /api/admin/v1/admins`
- `POST /api/admin/v1/admins` (`email`, `password`, optional `role`, only
  `platform_admin`)
- `GET /api/admin/v1/admins/{admin_id}`
- `POST /api/admin/v1/admins/{admin_id}/block`
- `POST /api/admin/v1/admins/{admin_id}/archive`
- `POST /api/admin/v1/admins/{admin_id}/revoke-sessions`

Administrators are peers. Block/archive/revoke-sessions on one's own id is
rejected with `admin_self_action_forbidden`. Do not introduce a role hierarchy
or product-domain permissions unless a reviewed OTC Desk requirement adds them.

## Admin Client Management

- `GET /api/admin/v1/clients`
- `POST /api/admin/v1/clients`
- `GET /api/admin/v1/clients/{client_account_id}`
- `GET /api/admin/v1/clients/{client_account_id}/users`
- `POST /api/admin/v1/clients/{client_account_id}/users`
- `POST /api/admin/v1/clients/{client_account_id}/block`
- `POST /api/admin/v1/clients/{client_account_id}/unblock`
- `POST /api/admin/v1/clients/{client_account_id}/archive`
- `POST /api/admin/v1/clients/{client_account_id}/revoke-sessions`
- `GET /api/admin/v1/client-users/{client_user_id}`
- `POST /api/admin/v1/client-users/{client_user_id}/block`
- `POST /api/admin/v1/client-users/{client_user_id}/unblock`
- `POST /api/admin/v1/client-users/{client_user_id}/archive`
- `POST /api/admin/v1/client-users/{client_user_id}/revoke-sessions`
- `POST /api/admin/v1/client-users/{client_user_id}/password`
- `POST /api/admin/v1/client-users/{client_user_id}/reset-totp`

Request bodies:

- `POST /clients`: `{email, password}` - creates the account and its first
  user with role `client_admin`; returns `201 {account, primary_user}`;
- `POST /clients/{client_account_id}/users`: `{email, password, role_code}`
  with `role_code` `client_admin` | `client_user`; returns `201 {user}`;
- `POST /client-users/{client_user_id}/password`: `{new_password}`; returns
  `{target_type, id, result: "password_replaced", revoked_sessions}` and
  revokes that user's sessions;
- lifecycle/revoke/reset-totp commands take an empty JSON object `{}` and return
  `{target_type, id, status, revoked_sessions}`.

`ClientAccount` is `{id, status, created_at, updated_at}` (no company name
yet); `ClientUser` is `{id, client_account_id, email, role_code, status,
totp_enabled, last_login_at, created_at, updated_at}`. Lists use `limit`
default 50/max 200 and `offset` default 0, ordered by `created_at DESC, id
DESC`, and return `{items, total, limit, offset}`. Errors use the standard safe
envelope.

Only an existing active Admin principal may call these routes. Every POST uses
the established Admin CSRF/same-origin protection. Account/user creation also
requires a 16..128 printable-ASCII `Idempotency-Key` header (missing:
`400 idempotency_key_required`). Its raw value and request body are never
persisted: PostgreSQL stores only the SHA-256 key hash, keyed HMAC-SHA-256
canonical-intent fingerprint and schema-validated safe `201` response for 24
hours. Same unexpired key/same intent replays; changed intent returns
`409 idempotency_key_conflict`.

Account block/archive revokes the sessions of all its users; user
block/archive and TOTP reset revoke that user's sessions; archive is terminal.
Repeating a command whose target status is already reached succeeds safely.

## Browser consumers

The Admin Portal consumes the Admin-management family on protected `/clients`
and `/clients/:clientAccountId` pages. The separate Client Portal consumes the
Client auth/session/password/TOTP families. Client and Admin routes use the safe
`{ "code": string, "message": string }` envelope with request correlation and
without reflected input or exception details.
All route families require exact contract tests when behavior changes.

## Not Yet Implemented

- OTC business APIs: quotes/RFQ, orders, deals, settlement, balances,
  onboarding documents, reporting. Each will be a module-owned route group
  (`/api/client/v1/<module>/*` and/or `/api/admin/v1/<module>/*`) added through
  the [new business module guide](../architecture/new-business-module-guide.md).
- Public registration or standalone login APIs; partner portal, cashdesk, PSP,
  AML/KYB/Sumsub APIs from the template or reference projects are not OTC Desk
  scope.

Any new route group requires a reviewed TZ, this index update and contract
tests before it is considered done.

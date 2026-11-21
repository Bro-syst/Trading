# Client Portal product requirements

Status: `implemented_foundation` — product overview and roles:
[otc-desk-overview.md](otc-desk-overview.md)

## Purpose

OTC Desk provides a Client Portal that is separate from the internal Admin
Portal. A client account is the durable tenant and may contain multiple client
users. Future requests, files, conversations and financial records must belong
to `client_account_id`, not to an administrator and normally not to an
individual client user.

The initial product surface is intentionally small: account access, password
access flows, sessions, TOTP, personal settings and logout. It does not include
a dashboard or business workflows.

## Users and operational scenarios

1. An internal administrator creates a client account and its first
   `client_admin` user, entering the user's email and initial password.
   There is no self-registration and no invitation email on creation: the
   administrator hands the initial password to the user out of band.
2. An administrator adds further `client_admin` or `client_user` users to the
   same account.
3. A client user signs in with a password. If TOTP is enabled, password success
   creates only a short-lived TOTP challenge; a full session is created only
   after successful verification.
4. A client user opens Settings, views and revokes sessions, logs out from all
   sessions, enrolls or disables TOTP, changes local theme/locale preferences
   and logs out.
5. An administrator lists accounts and users, views details, blocks, unblocks
   or archives them, revokes sessions, resets TOTP and sets an initial or
   replacement password.
6. An operator can perform the same bootstrap and recovery actions with
   `backend/scripts/client_user_cli.py` without exposing passwords or stored
   secrets.

Current Trading build (migration `0016_trading_workspace`): exactly one client
account exists (seeded by the migration), so scenarios 1, 2 and 5 are served by
the Admin Portal page `Сотрудники` (`/staff`): an administrator lists and adds
employees (role `client_user`, e-mail + initial password) and manages them; the
Admin API has no account creation, list or lifecycle routes.

## Data and lifecycle requirements

### Client account

- UUID identity;
- status: `active`, `blocked` or `archived`;
- timezone-aware creation and update timestamps;
- one-to-many ownership of client users;
- block or archive revokes sessions for all users in the account;
- archive is terminal; application hard delete is not exposed.

### Client user

- UUID identity and required `client_account_id`;
- email plus normalized email unique within the Client Portal contour;
- role code `client_admin` or `client_user`;
- status: `active`, `blocked` or `archived`;
- last-login and lifecycle timestamps;
- block or archive revokes that user's sessions;
- `client_users.client_account_id` uses `ON DELETE RESTRICT`.

The same normalized email may exist once in the Admin Portal and once in the
Client Portal because authentication always selects an expected contour.

## Client API contract

All browser endpoints use `/api/client/v1` and Client-specific cookies.

| Method | Path | Required behavior |
| --- | --- | --- |
| `POST` | `/auth/login` | Password login; returns either authenticated context or a TOTP challenge. |
| `POST` | `/auth/totp/verify` | Atomically consumes a valid challenge and then creates the session. |
| `POST` | `/auth/refresh` | Rotates the Client refresh session with CSRF and same-origin checks. |
| `POST` | `/auth/logout` | Revokes the current session and clears Client cookies. |
| `POST` | `/auth/logout-all` | Revokes all sessions for the current client user. |
| `GET` | `/auth/sessions` | Lists only the current client's own sessions. |
| `DELETE` | `/auth/sessions/{session_id}` | Revokes an owned non-current session. |
| `POST` | `/auth/password-setup/confirm` | Consumes an opaque single-use setup token. |
| `POST` | `/auth/password-reset/request` | Returns an anti-enumeration-safe response. |
| `POST` | `/auth/password-reset/confirm` | Consumes an opaque reset token and revokes sessions. |
| `GET` | `/users/me` | Returns the safe current user/account profile. |
| `GET` | `/auth/totp` | Returns safe TOTP status without provisioning material. |
| `POST` | `/auth/totp/enrollment` | Starts enrollment and returns material only in this one-time response. |
| `POST` | `/auth/totp/confirm` | Confirms enrollment with a code. |
| `POST` | `/auth/totp/disable` | Disables TOTP after code verification. |

Password recovery is operational through the shared transactional SMTP worker.
Reset issuance atomically stores the token hash, protected `pd1` capability and
outbox row; the worker validates their contour, purpose, recipient and token
binding before delivery. The neutral request response remains mandatory so the
UI never reveals whether an account exists.

The worker generates contour-specific absolute links with the raw capability
only after `#`: Client setup uses
`/password/setup#setup_token=<opaque-token>` and Client reset uses
`/password/reset/confirm#reset_token=<opaque-token>`. Admin uses the equivalent
canonical Admin routes and the same purpose-specific fragment keys. Both
portals synchronously scrub the fragment, never persist or log the token, apply
`Referrer-Policy: no-referrer`, and submit the token only in the confirmation
POST body. Query-token links are rejected and scrubbed.

## Admin management contract

Admin management remains under `/api/admin/v1` and requires an active Admin
Portal principal. The implemented families are:

- `GET/POST /clients`;
- `GET /clients/{client_account_id}`;
- `GET/POST /clients/{client_account_id}/users`;
- `GET /client-users/{client_user_id}`;
- account `block`, `unblock`, `archive` and `revoke-sessions` commands;
- user `block`, `unblock`, `archive`, `revoke-sessions` and `reset-totp`
  commands;
- `POST /client-users/{client_user_id}/password`.

Current Trading build (21.11.2026): the `/clients*` families and the account
commands are not routed; instead `GET/POST /staff` lists and adds employees
(role `client_user`) in the single workspace account, and the `/client-users/*`
families above are routed as listed (`client_iam/api/admin_router.py`).

Account and user creation require `Idempotency-Key`. Passwords are write-only,
hashed immediately, never returned/logged/audited, and replacement revokes all
sessions for the target user. Mutations require Admin CSRF and same-origin
validation. The backend, not frontend visibility, enforces every permission.

## Client Portal routes and navigation

The standalone `client-portal` application has exactly these route families:

- public: `/login`, `/password/setup`, `/password/reset`,
  `/password/reset/confirm`;
- protected: `/` redirects to `/settings`, and `/settings` renders the sole
  authenticated page;
- local catch-all: `*` renders a safe not-found page.

The authenticated shell contains Settings and Logout only. It must not import
Admin Portal runtime code or contain client-management, dashboard, request,
file, chat, finance, cashdesk, order or settlement navigation.

Current Trading build (21.11.2026): the protected routes are `/trading` (the
landing page; `/` redirects to it) and `/settings`, and the shell contains
Trading, Settings and Logout (`core/router/routes.tsx`, `shared/navigation.tsx`).
The Trading page includes chats and files; whether this requirement is revised
for the Trading build is an owner decision.

## Security requirements

- `admin_panel` and `client_panel` use distinct JWT audiences, access/refresh/
  CSRF cookie names, configured origins and principals.
- Admin cookies and tokens cannot authenticate Client APIs, and Client cookies
  and tokens cannot authenticate Admin APIs.
- Every mutating cookie-authenticated endpoint enforces CSRF and same-origin.
- Client account and user identity are derived server-side; the browser never
  chooses an arbitrary tenant scope.
- TOTP challenges are hash-only, short-lived, attempt-limited and single-use.
- No authenticated session or cookie is created before required TOTP succeeds.
- Password, setup/reset token, refresh token, session token, TOTP secret and
  challenge material are never logged, audited or persisted raw.
- Login and reset responses do not reveal whether an account exists.
- Password and TOTP failures have bounded temporary lock behavior.
- Security-sensitive lifecycle actions are atomic with session revocation and
  safe audit records.

## CLI requirements

`client_user_cli.py` requires an explicit `dev`, `test` or `prod` environment
and a trusted operator actor reference. It supports these commands:
`create-account`, `add-user`, `list-accounts`, `list-users`,
`set-password`, account/user `block`, `unblock` and `archive`,
`revoke-sessions`, and `reset-totp`.

Passwords are read from a masked prompt or the bounded `--password-stdin`
channel, never command-line arguments. The CLI must validate the database
migration version, use application services and transactions, sanitize
operational failures and never print secrets.

## Out of scope

- public self-registration;
- social login or Google OAuth;
- complex client RBAC or a general role editor;
- client dashboard, requests, files and chat;
- OTC trading workflows (quotes/RFQ, orders, deals, settlement, balances,
  KYB/AML onboarding): planned as separate modules, each specified by its own
  TZ ([overview](otc-desk-overview.md));
- payment, cashdesk, PSP or merchant behavior;
- a runtime dependency on WEB Kassa or Billing.

## Product acceptance

A release is acceptable only when Backend, Admin Portal and Client Portal
targeted and full checks pass independently, database migrations are rehearsed,
bidirectional contour isolation and secret-redaction tests pass, production
configuration fails closed, deployment artifacts are verified and all changed
production slices reach at least 90% coverage. Authentication and security
slices target at least 95% line coverage plus explicit negative, concurrency
and rollback scenarios.

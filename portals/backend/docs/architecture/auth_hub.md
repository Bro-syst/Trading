# Internal Auth Foundation

Status: `active_architecture_rule`

## Purpose

`app.modules.auth_hub` is retained as the contour-neutral credential/token
foundation for OTC Desk Backend. It is not a public identity product and
does not own portal-specific users or policy.

## Current Responsibilities

The module may own:

- contour-scoped auth account records needed by approved portal login/setup/reset flows;
- password setup/reset token records;
- opaque token hash storage;
- password hashing integration;
- internal helpers needed by the `admin` and `client_iam` modules.

Credential lookup is always explicit by normalized e-mail plus typed contour.
It never loads one contour and infers or falls back to another. The same
normalized e-mail may therefore exist once in each approved contour.

## Current Non-Responsibilities

The module must not own:

- public standalone login frontend routes;
- client account/user lifecycle, TOTP factors or login-challenge policy;
- partner portal login;
- domain-specific handoff flows;
- HTTP routes (contour modules expose its flows);
- OTC business domains (quotes, orders, deals, balances, documents).

## Token Rules

Setup/reset token flows must:

- store only token hashes;
- deliver raw tokens only through intended one-time channel;
- consume tokens atomically;
- reject expired/consumed/wrong-scope records;
- avoid account enumeration where applicable;
- never persist full token-bearing URLs.

## Password Rules

Password flows must:

- hash passwords with the approved hasher;
- validate policy server-side;
- avoid logging raw passwords;
- revoke sessions where reset semantics require it;
- keep API responses safe and stable.

## API Boundary

Admin Portal local auth endpoints live under `/api/admin/v1/auth/*` unless
an explicit compatibility route is documented in the selected TZ.

Client Portal password/session endpoints live under
`/api/client/v1/auth/*` and are transport/use-case ownership of `client_iam`.
They reuse Auth Hub credential/setup/reset records without moving Client IAM
policy into Auth Hub. `client_iam` owns TOTP endpoints/challenge; Auth Hub
remains factor-policy neutral. The current singleton Alembic head is
`0016_trading_workspace`.

Do not add new public `/api/v1/account-identity/*` behavior unless active architecture
and TZ approve it.

## Tests Required

Changes must cover:

- valid setup/reset/login behavior;
- invalid credentials/token;
- expired and consumed tokens;
- atomic consume/concurrency where relevant;
- anti-enumeration reset behavior;
- no raw token leakage to database/outbox/audit metadata.

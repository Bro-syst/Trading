# Cross-Contour Hardening

Status: `active_architecture_rule`

## Purpose

OTC Desk Backend has implemented Admin and Client Portal runtimes. This
document defines their bidirectional isolation (current head
`0016_trading_workspace`).

## Scope

Hardening applies to:

- Admin Portal cookies;
- JWT audience/context;
- refresh token rotation;
- setup/reset token replay protection;
- CSRF and same-origin enforcement;
- TOTP secret protection;
- safe audit metadata;
- safe email outbox context;
- copied-scope exclusion;
- Client/Admin principal, origin, audience, route and storage isolation.

## Cookie And Token Isolation

Settings must reject unsafe cookie configuration:

- all Admin and Client access, refresh and CSRF cookie names must be distinct;
- cookies must have appropriate HTTP-only/readable properties;
- production settings must not use development-only secret defaults.

Access tokens, refresh/session records, CSRF values and authenticated principals
must be accepted only for the expected contour. Admin credentials must fail on
Client routes and Client credentials must fail on Admin routes.

## Replay Protection

Single-use token flows must be atomic and covered by tests. Read-then-write
consume logic is not acceptable for security tokens.

Refresh rotation is one conditional database update matching contour, session,
presented hash, token version, active state and expiry. A concurrent loser marks
reuse and revokes the session, including a token returned by the winner; this is
the deliberate fail-closed policy.

## Secret Protection

TOTP secrets and future comparable secrets must be protected at rest. New writes
must use the approved protector. Legacy compatibility must be explicit and
tested when present.

## Leakage Controls

The following must not contain raw tokens/secrets:

- email outbox body/context;
- audit metadata;
- logs;
- API responses;
- list/detail endpoints;
- tests committed as static fixtures.

## Copied Scope Audit

Runtime source files must remain free of domains copied from the template or
reference projects:

- partner portal;
- domain-specific BFF;
- cashdesk;
- payment-processing order/settlement/PSP runtime;
- AML/KYB/Sumsub.

`tests/test_stage_1_scope.py` enforces this by rejecting `src/app` file paths
containing `aml`, `cashdesk`, `order`, `psp`, `settlement`, `sumsub` or
`merchant_compliance`. OTC orders and settlement are legitimate future modules:
their reviewed TZ must narrow this guard explicitly rather than work around it
with renamed paths. Code must never be copied from another product wholesale.

## Tests Required

Hardening changes require tests for:

- cookie/JWT config validation;
- CSRF refusal;
- same-origin refusal;
- token replay/concurrency;
- TOTP secret wrapping;
- outbox/audit redaction;
- copied-scope absence where practical;
- bidirectional route/JWT/cookie/session/origin/browser-storage isolation.

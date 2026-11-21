# Client Portal Architecture Docs

Status: `active_policy`

App-local architecture baseline for `client-portal`. It describes the code as
it is now and the rules for growing it into OTC trading modules. Workspace-wide
rules live in [engineering standards](../../../docs/development/engineering-standards.md);
system boundaries live in [portal contours](../../../docs/architecture/portal-contours.md).

## Reading order

1. [architecture.md](architecture.md) — boundary, layers, providers, error
   handling, i18n, storage policy.
2. [package-structure.md](package-structure.md) — actual folders and ownership.
3. [routing-rules.md](routing-rules.md) — routes, guards, adding protected pages.
4. [login-app-architecture.md](login-app-architecture.md) — auth/session state,
   login + TOTP challenge, password links, logout.
5. [backend-contracts.md](backend-contracts.md) — every consumed endpoint, DTO
   and error mapping.
6. [development-guide.md](development-guide.md) — how to build and add a feature
   module.
7. [testing-strategy.md](testing-strategy.md) — tools, thresholds, commands.
8. [tz-writing-rules.md](tz-writing-rules.md) — what a feature spec must contain.
9. [architecture-review-checklist.md](architecture-review-checklist.md) — review
   and acceptance checklist.
10. [trading-audit.md](trading-audit.md) — measured problems of `modules/Trading`
    and the order in which they are fixed.
11. [tz-trading-refactor.md](tz-trading-refactor.md) — spec of the Trading
    refactor (in Russian): actual structure (§6), decisions (§14), pre-testing
    changes and sign-out cleanup (§15).

## Current scope

Implemented: login (with TOTP second step), password reset and setup pages,
`/trading` (offers, recipient chats and queue, file review, transfer history),
`/settings` (profile, sessions, TOTP, theme/locale), logout.

Not implemented: self-registration, change-own-password, social login,
dashboard, and further OTC business features (quotes/RFQ, orders, deals,
balances). Whether administrators may use the Client Portal is an open
decision: [ADR-0002](../../../docs/adr/0002-admin-access-to-client-portal.md).

Template history (from the "Simple Portal" baseline) is kept in
[docs/history/template-acceptance](../../../docs/history/template-acceptance/)
and is not a statement about the current OTC Desk release.

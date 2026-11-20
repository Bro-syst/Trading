# Workspace TZ writing rules

Status: `active_development_standard`

## Purpose

A TZ (technical specification) is the durable source of truth for a change.
Chat history is not. This document defines how to specify a **feature that
spans more than one application** — every OTC business module (quotes/RFQ,
orders, deals, settlement, balances, client onboarding) does. Single-app
changes follow only that app's rules:

- Backend: [backend TZ rules](../../backend/docs/architecture/tz-writing-rules.md)
- Admin Portal: [admin TZ rules](../../admin-portal/docs/architecture/tz-writing-rules.md)
- Client Portal: [client TZ rules](../../client-portal/docs/architecture/tz-writing-rules.md)

A cross-app TZ is an umbrella: it fixes the shared contract and splits the work
into per-app slices; each slice satisfies its app's rules.

## Location and naming

- Product TZ: `docs/specs/TZ-NNN-<slug>.md` (umbrella, cross-app).
- Optional per-app slices: `docs/specs/TZ-NNN-<slug>/backend.md`,
  `admin-portal.md`, `client-portal.md`.
- Architectural decisions discovered while writing go to `docs/adr/` as a
  separate ADR; the TZ links to it.

## Status values

`draft` → `review` → `approved` → `in_progress` → `implemented` →
`verified`. Implementation starts only from `approved`. A TZ that changes
after approval returns to `review`.

## Required sections

```markdown
# TZ-NNN <Title>

Status: draft
Owner: <person/role>
Related: <ADRs, previous TZ, backlog items>

## 1. Goal
## 2. Actors and scenarios
## 3. In scope
## 4. Out of scope
## 5. Domain model and ownership
## 6. Backend: API contract
## 7. Admin Portal
## 8. Client Portal
## 9. Security, permissions and audit
## 10. Operations and observability
## 11. Migration and rollout
## 12. Tests and acceptance criteria
## 13. Slices and order of work
## 14. Documentation updates
## 15. Open questions
```

### Section requirements

1. **Goal** — the business outcome in 2–5 sentences; what is measurably
   different after release.
2. **Actors and scenarios** — numbered scenarios per actor: administrator,
   `client_admin`, `client_user`, operator (CLI), background worker. Include
   failure and edge scenarios (blocked account, expired quote, concurrent
   action).
3. **In scope** — an exhaustive list; anything not listed is out of scope.
4. **Out of scope** — explicit exclusions, especially tempting neighbours.
5. **Domain model and ownership** — entities, fields with types, statuses and
   allowed transitions (table or state diagram), invariants. Client business
   data is owned by `client_account_id`; record the acting `client_user_id` /
   `admin_user_id` as actor, not owner. Money and quantities: decimal type,
   precision/scale, currency/asset codes, rounding rule. Time: UTC,
   timezone-aware.
6. **Backend: API contract** — for every endpoint: contour
   (`/api/admin/v1` or `/api/client/v1`), method/path, request/response DTOs,
   status codes, stable error codes, idempotency (`Idempotency-Key` for creating
   commands), pagination/sorting, CSRF policy, side effects. Owning backend
   module; new tables and migration name.
7. **Admin Portal** — routes, navigation entry, pages and UI states (loading,
   empty, error/retry, success), destructive-action confirmations, which
   endpoints each page uses.
8. **Client Portal** — the same for client pages; what `client_admin` vs
   `client_user` may see and do (enforced by the backend).
9. **Security, permissions and audit** — permission matrix (actor × action),
   tenant isolation (a client never sees another account's data), audit events
   for every state change (actor, target, action, result, no secrets),
   abuse/rate limits. Cross-contour access requires an ADR (see
   [ADR-0002](../adr/0002-admin-access-to-client-portal.md)).
10. **Operations and observability** — new settings (`OTC_*`) with prod
    validation, metrics with bounded labels, logs, background jobs, runbook
    changes.
11. **Migration and rollout** — migration chain position, backfill, downgrade
    policy, feature flags if any, deploy order.
12. **Tests and acceptance criteria** — required test levels per app (unit,
    API, PostgreSQL, migration, frontend component/route, browser journey),
    negative/concurrency/isolation cases, coverage per
    [engineering standards](engineering-standards.md); acceptance criteria as
    checkable statements.
13. **Slices and order of work** — backend first (contract + tests), then
    portals; each slice independently mergeable with green gates.
14. **Documentation updates** — exact docs to change (API index, architecture,
    routing, runbooks, product overview).
15. **Open questions** — unresolved items with owner; `approved` requires this
    section to be empty or explicitly deferred.

## Review checklist

- Every scenario maps to endpoints and UI states; every endpoint maps to tests.
- No business record is owned by an admin or a single client user.
- Statuses, transitions and money rules are unambiguous.
- Contour isolation, CSRF and idempotency are specified.
- Verification commands are listed: `bash backend/scripts/final_gate.sh`,
  `npm run lint && npm test && npm run build` per portal,
  `bash scripts/release_qa.sh` before release.

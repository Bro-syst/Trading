# Backend TZ Writing Rules

Status: `active_development_standard`

## Purpose

Implementation-facing TZ files must give an agent enough durable information to
produce production backend code without chat memory.

The required trace is:

```text
TZ -> code -> tests -> review -> acceptance
```

## Non-Negotiable Rules

1. Every TZ must reference `docs/architecture/README.md`.
2. Every requirement must have a stable ID.
3. Every requirement must list acceptance criteria.
4. Every requirement must list required tests or explain why tests are not
   applicable.
5. Every TZ must list explicit out-of-scope behavior.
6. Every TZ must include architecture alignment.
7. Every production-code TZ must require `>= 90%` changed-slice coverage.
8. Code cannot start if the TZ depends on chat-only decisions.
9. New API/data/security behavior requires review before implementation.
10. Unreviewed copied product or domain-specific scope is forbidden unless an
    OTC Desk TZ explicitly approves it.
11. A TZ that adds or changes an OTC business module must also complete the
    [business module section](#additional-requirements-for-otc-business-modules).
12. Product open questions (for example
    [ADR-0002](../../../docs/adr/0002-admin-access-to-client-portal.md)) are
    listed as blockers or explicit assumptions, never silently decided.

## Required TZ Sections

Use this section order for implementation-facing backend TZ files.

### 1. Header

Required fields:

```text
Title:
Status:
Module:
Module slug:
Scope ID:
Approved source:
Target code location:
Architecture baseline:
Review result:
```

Allowed implementation statuses:

- `draft`;
- `ready_for_independent_review`;
- `review_passed`;
- `requires_fixes`;
- `implementation_allowed`;
- `implemented_pending_review`;
- `implemented_accepted`;
- `blocked`.

### 2. Stop Rule

State what must not be implemented.

Example:

```text
No order or deal behavior is allowed in this quotes/RFQ TZ.
No Admin Portal routes beyond those listed in API Contract Impact.
No settlement, balance or external market-data integration.
No database schema changes outside the listed migration are allowed.
```

### 3. Source Traceability

Use a table:

| Source | Used for |
| --- | --- |
| `docs/START_HERE.md` |  |
| `docs/architecture/README.md` |  |
| `docs/product/otc-desk-overview.md` (repository root) |  |
| Selected product/feature doc or ADR |  |
| API contract |  |
| Existing code/tests |  |
| Review result / blocker |  |

If a requirement cannot trace to a durable source, mark it
`new_proposed_scope` and do not implement it until reviewed.

### 4. Goal

Explain the expected outcome in 3-7 sentences. Avoid broad goals like
"implement trading" or "fix backend".

### 5. Included Scope

List requirements with stable IDs:

```text
<MODULE>-<SCOPE>-FR-001
<MODULE>-<SCOPE>-ARCH-001
<MODULE>-<SCOPE>-DATA-001
<MODULE>-<SCOPE>-API-001
<MODULE>-<SCOPE>-SEC-001
<MODULE>-<SCOPE>-OPS-001
<MODULE>-<SCOPE>-TEST-001
```

Recommended table:

| ID | Requirement | Source | Acceptance criteria | Required tests |
| --- | --- | --- | --- | --- |
|  |  |  |  |  |

### 6. Explicit Out Of Scope

Use a table:

| Excluded behavior | Reason | Future owner/module |
| --- | --- | --- |
|  |  |  |

Code review must reject excluded behavior if it appears in implementation.

### 7. Architecture Alignment

Map the TZ to active architecture:

| Rule | Requirement | Acceptance |
| --- | --- | --- |
| Thin API |  |  |
| Module owner |  |  |
| Data/UoW |  |  |
| Security |  |  |
| DTO/model separation |  |  |
| Observability |  |  |
| Tests/coverage |  |  |

### 8. Data Model Impact

Required when persistence changes:

- owner module;
- tables/entities;
- source of truth;
- lifecycle/status fields;
- identifiers;
- migrations;
- indexes/constraints;
- rollback/downgrade policy;
- repository/UoW behavior;
- replay/idempotency implications.

If no data impact, state `no data model impact`.

### 9. API Contract Impact

Required when API changes:

- endpoint;
- actor/subject;
- request DTO;
- response DTO;
- errors;
- CSRF/same-origin policy;
- idempotency behavior;
- frontend compatibility.

If no API impact, state `no API impact`.

### 10. Security And Privacy

State:

- authentication/authorization requirements;
- sensitive fields;
- token/secret handling;
- audit requirements;
- anti-enumeration behavior;
- negative cases.

### 11. Operations And Observability

State:

- config changes;
- environment variables;
- health/readiness impact;
- logs/metrics/audit;
- runbook changes;
- management script changes.

### 12. Tests And Coverage

List exact commands and required test categories.

Required coverage block:

```text
Coverage:
- target: >= 90% changed production slice
- command:
- statements:
- branches:
- lines:
- verdict:
```

### 13. Acceptance Checklist

Include:

- all included requirements implemented;
- out-of-scope behavior absent;
- architecture alignment satisfied;
- tests and coverage passed;
- `scripts/final_gate.sh` passed or blocker recorded;
- docs/API/runbook sync complete.

## Additional Requirements For OTC Business Modules

Quotes/RFQ, orders, deals, settlement, balances and similar modules must state
each item below, or mark it `not applicable` with a reason. Follow the
[new business module guide](new-business-module-guide.md) for implementation
order.

| Topic | The TZ must state |
| --- | --- |
| Ownership | owner module and slug; every record owned by `client_account_id`; which actor ids are stored (`client_user_id`, `admin_id`). |
| Actors and contours | which operations the Client Portal performs (`/api/client/v1/<module>/*`) and which the Admin Portal performs (`/api/admin/v1/<module>/*`); per-role rules for `client_admin`/`client_user` if any (currently roles carry no permissions). |
| Tenant isolation | Client routes derive the account from the principal; cross-account access returns not-found; Admin access rules. |
| State machine | statuses, allowed transitions, who triggers each, terminal states, expiry/timeouts (e.g. quote validity), concurrency rule for simultaneous transitions. |
| Money and instruments | asset/currency codes, decimal precision/scale per field, rounding mode, units, which side (buy/sell) conventions apply; no floats. |
| Prices and time | price source and timestamp, validity window, clock (database time), time zone (UTC). |
| Idempotency | which commands require `Idempotency-Key`, intent fingerprint fields, replay window. |
| Audit | event names (`<module>.<entity>.<action>`), metadata fields (ids, statuses, amounts only if approved), what is forbidden. |
| Notifications | whether e-mail/outbox messages are sent; template purpose; none by default. |
| Limits and validation | min/max amounts, per-account limits, input validation errors with stable codes. |
| Integrations | external systems, timeouts, retries, readiness impact, fallback; none by default. |
| Data retention | whether records are append-only, soft-terminal, or prunable; reporting/export needs. |
| Frontend impact | screens/routes in `admin-portal/` and `client-portal/` and the API calls they make. |
| Out of scope | adjacent modules explicitly excluded (e.g. settlement in an orders TZ). |

Requirement IDs use the module slug, for example `QUOTES-RFQ-FR-001`,
`ORDERS-CORE-SEC-002`.

## Docs-Only TZ

Docs-only work must explicitly say:

```text
Production code impact: none.
Coverage: not applicable because no production code changes.
```

Docs-only work must not smuggle runtime changes.

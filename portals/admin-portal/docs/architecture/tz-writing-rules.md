# TZ Writing Rules

Status: `active_policy`.

This document defines how to write implementation-facing technical assignments
(TZ) for OTC Desk Admin Portal features, including future OTC modules. A TZ
that also changes the backend or the Client Portal references the matching
backend/Client Portal spec instead of duplicating it.

## Purpose

A TZ must be detailed enough that another engineer can implement, test and
review the feature without guessing product scope, backend behavior or
architecture boundaries.

It must also be precise enough that code can be checked against it.

## Required Structure

```text
# TZ-XXX <Title>

Status:
Owner app: admin-portal
Product refs: docs/product/otc-desk-overview.md, ADRs
Owner module:
Related docs:
Backend contracts:

## Goal
## Product Context
## User / Operator Scenario
## In Scope
## Out Of Scope
## Routes And Navigation
## Backend Contracts
## Data Model And Mapping
## Frontend Architecture
## UI States
## Terminology And i18n
## Security And Permissions
## Testing And Coverage
## Acceptance Criteria
## Verification Commands
## Documentation Updates
## Open Questions
```

## Goal

State the business outcome, not only the screen name.

Weak:

- "Make an admin page."

Strong:

- "Allow an administrator to review administrators and open an administrator
  detail page using the implemented `/api/admin/v1/admins` contracts."

## Product Context

Reference the [OTC Desk overview](../../../docs/product/otc-desk-overview.md)
and any affected ADR. State which application contour(s) the feature touches
([portal contours](../../../docs/architecture/portal-contours.md)). A feature
that depends on an open decision (for example
[ADR-0002](../../../docs/adr/0002-admin-access-to-client-portal.md)) is
`blocked` until the decision is accepted.

## Scope

`In Scope` must be concrete:

- routes;
- pages;
- API endpoints;
- components;
- states;
- tests.

`Out Of Scope` must prevent accidental expansion:

- future backend groups;
- command buttons;
- unrelated refactors;
- visual redesign outside the section;
- backend behavior not covered by ready contracts.

## Backend Contracts

Every endpoint must list:

- method;
- path;
- query params;
- request payload;
- response shape;
- readiness state;
- error states;
- source doc or backend reference.

If backend is not ready, the TZ must say whether work is planning-only,
mock-only or blocked.

Admin Portal features may use only `/api/admin/v1/*`. The `Clients` module is
the reference example: it lists every `/api/admin/v1/clients*` and
`/api/admin/v1/client-users*` endpoint, its routes, confirmation, secret
handling, pagination and all UI states.

## Data Model And Mapping

Define, per entity: transport fields (snake_case), frontend model fields
(camelCase), required vs optional, enums/statuses and their UI labels,
identifier format (for example UUID), timestamps and their timezone display,
pagination (offset/limit, page size, URL parameter names) and sorting.

For financial values (amounts, prices, rates, fees) the TZ must state the
transport representation (recommended: decimal strings), precision/scale,
currency or instrument codes, rounding rules and display format per locale.
Do not perform money arithmetic with JavaScript binary floats; the backend
remains the source of calculated values.

## Frontend Architecture

Define:

- owner module;
- folder structure;
- public exports;
- API functions;
- hooks/model responsibilities;
- page/component split;
- shared code impact.

The TZ must explain why any new shared abstraction is justified.

The TZ must also state how the implementation will satisfy SOLID:

- single responsibility for pages, components, hooks, API functions and
  mappers;
- open/closed extension through local module patterns;
- stable contracts for shared primitives;
- narrow interfaces for props, models and command inputs;
- dependency direction from UI/hooks to module API and frontend models.

## UI States

Every route/page must define:

- loading;
- empty;
- success;
- error;
- unauthorized/forbidden when relevant;
- not found for detail pages;
- disabled/read-only command states where relevant.

## Terminology And i18n

List new operator-facing terms (see the product language table in
[`architecture.md`](architecture.md)) and confirm that every new message key
is provided for `en`, `ru`, `es` and `zh`.

## Security And Permissions

Define:

- route guard;
- required auth state;
- visible permissions;
- backend enforcement assumption;
- CSRF/idempotency/reason/audit requirements for commands;
- confirmation UX for destructive or security-sensitive commands;
- forbidden data that must not be shown or stored (passwords, TOTP codes and
  secrets, tokens).

## Testing And Coverage

Every TZ must include a test plan with a mandatory 90% coverage gate for
changed production code.

List expected tests:

- API contract tests;
- mapper tests;
- hook/model tests;
- page/component tests;
- security/regression tests;
- `npm test`;
- accepted coverage command/evidence for the changed production slice;
- `npm run lint`;
- `npm run build`.

If a coverage waiver is needed, it must be written here before implementation
is accepted. Waivers are allowed only for non-production spike/planning work.
Production code cannot be accepted with coverage below 90% for the changed
slice.

## Acceptance Criteria

Acceptance criteria must be checkable.

Use concrete statements:

- "`/admins` is protected by `RequireAuth`."
- "Admin list calls only `GET /api/admin/v1/admins`."
- "An invalid admin row without `id` is rejected by the API mapper."
- "The page shows loading, empty, error and success states."
- "Changed production code has at least 90% coverage for statements, branches,
  functions and lines, or documented metric limitations are accepted."
- "`npm test`, `npm run lint` and `npm run build` pass from
  `admin-portal`."
- "SOLID review finds no unapproved broad responsibilities, dependency
  inversions, catch-all interfaces or premature shared abstractions."

Avoid vague criteria:

- "UI is nice."
- "Architecture is clean."
- "Tests are enough."

## Verification Against Code

During review, compare code to TZ:

1. Every in-scope item is implemented.
2. Every out-of-scope item is absent.
3. Every endpoint matches method/path/query/payload.
4. Every UI state exists or is explicitly deferred.
5. Every security/permission rule is implemented.
6. Tests cover the listed cases.
7. Coverage gate is satisfied for production code.
8. Docs are updated.

## Status Values

Recommended statuses:

- `draft`;
- `ready_for_review`;
- `ready_for_implementation`;
- `in_progress`;
- `implemented_pending_acceptance`;
- `accepted`;
- `superseded`.

Do not mark a TZ `ready_for_implementation` while backend readiness, owner
module, SOLID impact, security rules, coverage plan or acceptance criteria are
unclear.

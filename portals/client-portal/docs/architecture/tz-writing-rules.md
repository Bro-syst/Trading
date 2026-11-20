# Client Portal TZ Writing Rules

Status: `active_policy`

A TZ (implementation spec) must let an engineer build and review a Client
Portal change without chat history. Use it for every new OTC client feature
(quotes/RFQ, orders, deals, balances) and for non-trivial changes to auth,
routing or shared code.

## Required sections

```text
1. Goal and user scenarios (who: client_admin / client_user)
2. Traceability: product requirement, ADR or backlog item
3. In scope / out of scope
4. Routes and navigation (paths, guard, nav item, default redirect impact)
5. Backend contracts (per endpoint, see below) and readiness
6. Frontend ownership: module, files, public exports, query keys
7. DTO -> model mapping, including number/decimal/date handling
8. UI states: loading, empty, error, success, forbidden, not found,
   unauthorized/session expired, pending mutation
9. Business rules and validation (client-side hints vs backend authority)
10. Security: CSRF, idempotency, confirmation for irreversible actions,
    no secrets in storage/logs/URLs, tenant scope derived by backend
11. i18n: new catalog keys (en + ru), terminology
12. Tests and coverage (>= 90% statements, branches, functions, lines)
13. Acceptance criteria and verification commands
14. Documentation updates and open questions
```

## Endpoint description

For each endpoint: method and path under `/api/client/v1`; query/body/response
DTO with types and nullability; error codes with HTTP status and the UI
reaction; CSRF requirement; idempotency key (required for create/submit-type
commands); pagination/sorting/filter parameters; backend test reference. If the
endpoint is not implemented and tested, mark the frontend work blocked.

## OTC-specific requirements

- All data belongs to `client_account_id`; state who in the account may read
  and act (`client_admin` vs `client_user`).
- Amounts, prices and quantities: transport format (decimal string), precision,
  rounding and display rules per asset.
- Time-limited objects (quotes, RFQ responses): expiry source (server
  timestamp), countdown behavior, what happens on expiry during submission.
- Status lifecycles (e.g. order/deal states): the full state list, allowed
  transitions, which are terminal, and how the UI refreshes (polling interval or
  manual refresh).
- Irreversible actions (accept quote, submit/cancel order) require explicit
  confirmation showing the key terms and must be safe against double submit.

## Acceptance criteria

Criteria must be observable: a route, a visible state, an API call with a given
payload, a test name, or a command result. Always include:

```bash
npm run lint
npm run test:coverage
npm run build
```

Avoid vague items ("works correctly", "user-friendly"). State explicitly that
the change keeps the app boundary (`/api/client/v1/*` only, no Admin imports,
no secret persistence).

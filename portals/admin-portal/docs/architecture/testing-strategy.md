# Testing Strategy And Coverage Policy

Status: `active_policy`.

This document defines required tests and coverage gates for the OTC Desk
Admin Portal. Release-level verification also follows the workspace
[release QA](../../../docs/development/release-qa.md) and the
[production gap register](../../../docs/development/production-backlog.md).

## Tooling

- Vitest 2 with `jsdom`, globals enabled, setup in `src/setupTests.ts`
  (`@testing-library/jest-dom/vitest`);
- React Testing Library and `@testing-library/user-event`;
- coverage: `@vitest/coverage-v8`, reporters `text` and `json-summary`,
  output in `coverage/`;
- configured in `vite.config.ts` (`test` section): coverage includes
  `src/**/*.{ts,tsx}` minus tests, `src/setupTests.ts` and
  `src/vite-env.d.ts`, with global thresholds of 90% for statements,
  branches, functions and lines;
- browser journeys and Axe accessibility checks run from the workspace
  [`qa/`](../../../qa) package (Playwright, Chromium) against the production
  build.

Do not record test counts in docs; run `npm test` for the current number.

## Coverage Requirement

Changed production code must have at least 90% coverage for the changed slice.
`npm run test:coverage` additionally enforces at least 90% over the whole
configured source inventory; changed-slice evidence cannot replace that
whole-application gate.

The target applies to:

- statements;
- branches;
- functions;
- lines.

If current tooling cannot report all four metrics for a slice, the TZ/evidence
must state which metrics were measured and why the remaining metric is
unavailable.

Coverage evidence must use the command and report format accepted by the
selected TZ or workstream-local baseline. Acceptance evidence must identify the
changed production files and record the statements, branches, functions and
lines percentages for those files. If a changed slice spans several files,
aggregate only the changed production files, not the whole repository baseline.

Vitest uses the V8 provider and emits `text` plus `json-summary`, including
statements, branches, functions and lines. Select a changed production slice by
passing one or more coverage include globs, for example:

```bash
npm run test:coverage -- --coverage.include='src/modules/Foo/**/*.{ts,tsx}'
```

When the coverage command cannot produce a required metric because of tooling
or instrumentation limitations, treat that as a tooling blocker for production
acceptance unless the work is explicitly non-production. Do not treat a missing
metric as a coverage waiver for shippable code.

Temporary waivers are allowed only when:

- the work is explicitly marked as non-production, planning-only or spike work;
- the reason is documented;
- risk is low or mitigated by scenario tests;
- a follow-up task is created;
- reviewer explicitly accepts the waiver.

Production acceptance must not use a coverage waiver. If the code is intended
to ship, the 90% gate must be met or the implementation remains pending.

## Required Test Types

API contract tests:

- endpoint path;
- HTTP method;
- query params;
- request payload;
- path param encoding;
- response mapping;
- invalid required payload rejection.

Unit tests:

- pure helpers;
- validators;
- formatters;
- permission predicates;
- error mappers.

Hook/model tests:

- loading lifecycle;
- success path;
- error path;
- retry/reload behavior;
- navigation side effects where applicable.

Component tests:

- loading, empty, error and success states;
- important interactions;
- accessibility-relevant labels/roles;
- disabled/enabled command states.

Route/page tests:

- route guards;
- params;
- navigation links;
- scenario composition.

Security regression tests:

- auth bootstrap and logout behavior;
- auth refresh and unauthorized handling;
- CSRF-sensitive actions;
- forbidden/unauthorized states;
- no trusted ids or secrets in browser storage;
- safe error rendering.

Frontend-foundation tests also prove that query-owned requests receive and
honour cancellation signals, private cached data is removed on logout and
identity change, malformed production environment values fail before use,
request metadata is canonical and bounded, and application diagnostics cannot
accept an error/message/stack payload. Accessible confirmation tests cover
modal name/description, initial focus, Tab containment, Escape, pending-command
lock and focus restoration.

For `Clients`, tests prove Admin-only namespace use, exact DTO mapping, list/detail loading-empty-error-success
states, confirmation and safe failure for every command, URL pagination, no
password persistence or automatic retry, and absence of `/api/client/v1/*`
calls.

The pagination regression suite additionally proves the causal pagination
contract in real React Router composition: initial/direct navigation,
PUSH/POP/REPLACE, deliberate Previous/Next, identity changes, account creation
and add-user reset are explicit episodes; stale and out-of-order generations
cannot render or navigate; offset/limit echo mismatches require an explicit
retry; and each episode performs at most one automatic replacement. The exact
pending-navigation trace must show no bounce or old-offset request before the
matching new-offset response arrives, including StrictMode.

Global error hardening tests use hostile real Axios and non-Axios values across
HTTP, network and timeout shapes. They recursively assert that mapped and
intercepted errors contain only the closed safe projection, unknown codes and
body correlation values are dropped, request ids come only from the validated
response header, and presentation follows code to kind to call-site fallback.
Compatibility cases cover Admins, auth/login, password access, Settings,
AdminSecurity and Clients so no consumer restores raw-message behavior.

Successful-response boundary tests must drive each real adapter decoder with a
malformed HTTP-success payload and inspect both its direct rejection and the
final hook/page state. Assertions recursively include own, inherited,
non-enumerable and symbol-keyed carriers: only `kind`, valid `status`, approved
code and validated response-header request id may survive. A decoder contract
failure uses local code `api_response_contract_invalid` and is never an
ambiguous transport retry. The status matrix covers `100`, `200`, `599`,
`NaN`, both infinities, `99`, `600`, a fractional number, a numeric string and
`null` through the shared reader, mapper, projector and actual interceptor.

The `Clients` page suite also covers pending browser POP for both collections,
direct navigation under StrictMode for both collections, and successful account
creation mounting the real detail/users route. Any stale or mismatched
transition, or a second automatic replacement in one episode, is a defect.

The focused `Clients` gate is:

```bash
npm test -- src/modules/Clients src/core/router/RouterProvider.test.tsx src/shared/ui/AppShell/AppShell.test.tsx
```

Changed-slice coverage selects `src/modules/Clients/**/*.{ts,tsx}` together
with the route, AppShell and message files; all four metrics must remain at
least 90%. Always rerun the commands against the current source tree; earlier
results are not evidence.

## Test Placement

Place tests next to the code they cover:

```text
api/fooApi.ts
api/fooApi.test.ts

ui/FooPanel.tsx
ui/FooPanel.test.tsx

pages/FooPage.tsx
pages/FooPage.test.tsx
```

## Verification Commands

Targeted during implementation:

```bash
npm test -- <test-file-or-pattern>
```

Before acceptance:

```bash
npm run test:coverage
npm test
npm run lint
npm run build
```

The workspace release gate also runs the built Admin application in Chromium
(`qa/`). See [`release-qa.md`](../../../docs/development/release-qa.md) for its
journeys and accessibility contract. New user-visible flows add a journey
there.

Run commands from `admin-portal`.

## Quality Bar

Tests must assert behavior, not implementation trivia.

The minimum production test bar is:

- every new API endpoint has contract tests;
- every mapper rejects invalid required backend payloads;
- every route/page covers loading, empty, error and success states where
  applicable;
- every admin command covers confirmation, success and failure paths;
- every security-sensitive change has a regression test;
- coverage evidence is included in acceptance notes.

Good tests:

- prove the correct admin backend endpoint is called;
- prove DTO mapping is safe;
- prove user interaction changes state;
- prove forbidden states block actions;
- prove invalid backend payloads fail loudly.

Weak tests:

- render a component without assertions;
- assert snapshots only;
- duplicate TypeScript types without runtime behavior;
- mock everything so the scenario cannot fail.

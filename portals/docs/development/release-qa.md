# Release QA

Status: `active_release_gate`

This is the release-quality gate for the Backend, Admin Portal and Client
Portal. It verifies the approved product scope; it does not add or redefine
product workflows. Every new product module extends the gate with its own
tests and, for user-visible flows, browser journeys.

## Owned checks

- Backend full branch coverage with a 90% floor, Ruff, strict MyPy, Poetry lock
  consistency and the Alembic-head check;
- Admin and Client full Vitest coverage with 90% floors for statements,
  branches, functions and lines, plus lint and TypeScript production builds;
- offline package-lock consistency for both portals and this QA package;
- production Compose rendering and reproducible builds of all three images;
- deterministic Chromium journeys for Admin password/TOTP login and creation
  of a staff user (`Сотрудники`);
- deterministic Chromium journeys for Client password/TOTP login, Settings with
  the employee profile, accessible session confirmation, logout-all and
  fragment-only password setup;
- deterministic Chromium journeys for the Trading page
  (`qa/tests/client-trading.spec.ts`): page structure, focus containment/
  restoration and Escape in the new-offer and chat-management windows, focus-ring
  contrast, windows over the phone bottom navigation and Axe in both themes;
- WCAG 2.0/2.1 A and AA Axe checks, keyboard focus containment/restoration and
  assertions that challenges, capabilities and passwords are not persisted in
  browser storage.

The browser suite serves the real production Vite build output. Only the API
transport is replaced by controlled same-origin Playwright responses. No
production application module imports QA code, and the mocked requests are
asserted by method, path, body and security-sensitive headers. The controlled
auth response issues the contour-specific CSRF cookie, and protected mutations
are rejected unless the real application interceptor returns its exact token.

Passwords, TOTP values and capabilities are generated at runtime and compared
through non-serializing boolean predicates. Playwright screenshots, traces and
video are disabled because browser failure artifacts can retain field values,
DOM snapshots and pre-scrub capability URLs. This security rule takes priority
over richer browser debug artifacts; failures must be diagnosed from bounded,
non-secret route/state evidence.

Every browser test also owns an automatic security teardown. On success or
failure it clears form fields and browser storage, then moves the page to
`about:blank` before Playwright captures its automatic error-context snapshot.
The teardown is deliberately independent from scenario assertions so an early
failure cannot leave an entered password or pre-scrub URL in `error-context.md`.

## Prerequisites

Install exact locked dependencies and the pinned Playwright browser before the
gate. Dependency installation is preparation, not acceptance evidence.

```bash
cd backend && poetry install --no-interaction
cd ../admin-portal && npm ci
cd ../client-portal && npm ci
cd ../qa && npm ci && npm run install:chromium
```

Docker must be available for deployment-artifact checks. PostgreSQL and other
disposable dependencies required by Backend tests must be provided by the
independent verification environment described in the Backend runbooks.

## Commands

Browser acceptance only:

```bash
bash qa/scripts/run_browser_acceptance.sh
```

Complete workspace release gate:

```bash
bash scripts/release_qa.sh
```

Both scripts use a unique temporary directory and traps for `EXIT`, `INT`,
`TERM` and `HUP`. The browser script stops both preview processes. The complete
gate additionally removes only the three uniquely named images that it built.
Cleanup refuses a temporary path outside its exact generated prefix.

## Acceptance and recovery

Implementation work never self-certifies this gate. A release snapshot is
accepted only after two fresh independent results exist without skip or waiver:

1. release result: types, coverage, lint, locks, migrations, all application
   tests/builds, images and browser journeys pass;
2. security/accessibility result: mocks do not weaken the asserted contour,
   secrets are memory-only, Axe and keyboard contracts pass, no focused/skipped
   tests exist and both success/failure paths leave no disposable resources.

If either result fails, record the exact failing command and bounded cause in
the release notes or task, correct only that demonstrated defect, and rerun
both gates on the corrected tree. Deployment-specific promotion is governed by
the [production deployment contract](../deployment/production-deployment.md).

The full gate has not yet been run on the OTC Desk codebase (see the
[production backlog](production-backlog.md)). The upstream template's accepted
runs are kept for reference only in
[`docs/history/template-acceptance`](../history/template-acceptance/WORKLOG.md).

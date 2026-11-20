# Portal release scope and stop conditions

Recorded: `2026-08-28`

Status: `accepted_r1_r7_without_waiver`

## Release objective

Deliver one production-capable release candidate containing the Backend,
Admin Portal and Client Portal. The release must preserve the existing
architecture and all implemented behavior; it may not rely on a security,
transactional, migration or deployment workaround.

## A finding blocks this release when

At least one of the following is true:

- an agreed Admin or Client user journey is missing or does not work;
- an existing automated contract or regression test fails;
- the finding permits cross-contour access, secret disclosure, privilege
  escalation, session compromise or loss of audit integrity;
- a product mutation is not atomic or can leave inconsistent persistent state;
- production configuration, migration, startup, health checking or deployment
  cannot fail closed and be rehearsed deterministically;
- the application cannot be operated, diagnosed or recovered safely with the
  documented procedures;
- the implementation violates an established module boundary or introduces a
  compatibility-breaking shortcut.

## A finding is recorded for a later release when

The current implementation is correct, secure, tested and operable, and the
proposal only improves internal organization, adds a new product capability or
optimizes a measured non-blocking limitation. Deferral is not allowed for a
known correctness, security, data-integrity or deployment defect.

## Frozen acceptance surfaces

### Product behavior

- Admin authentication, inline TOTP, password setup/reset, session management,
  TOTP management, Admin management and Client account/user management.
- Client authentication, inline TOTP, password setup/reset, own profile,
  session management, TOTP management, Settings and logout.
- Trusted operator CLIs and protected password-delivery worker.

### Security and data integrity

- strict Admin/Client contour isolation and CSRF/origin/cookie boundaries;
- fail-closed production settings and canonical secret protection;
- atomic mutations plus redacted actor/target/result security audit;
- one reproducible Alembic head and rehearsed forward migration;
- no password, capability, session token, TOTP secret/code or cryptographic
  hash leakage through APIs, logs, audit, URLs, storage or DTO diagnostics.

### Operability and delivery

- deterministic production configuration and startup validation;
- bounded database connections/timeouts and usable health checks;
- non-root immutable Backend/Admin/Client deployment artifacts, SPA fallback
  and required security headers;
- safe structured request correlation and enough operational signals to detect
  authentication, delivery and dependency failures;
- current deployment, migration, rollback and recovery runbooks.

### Verification

- Backend Ruff, lock validation, full suite and PostgreSQL/Alembic gates;
- Admin and Client lint, full tests, coverage and production builds;
- focused security, contour-isolation, migration, delivery and audit gates;
- deterministic browser smoke/E2E and accessibility acceptance for the frozen
  critical user journeys;
- dependency and deployment-artifact checks at the documented thresholds.

## Change-control rule

The gap triage may add a release blocker only with a concrete requirement,
reproduction, failing check or demonstrated security/operations invariant.
After triage is frozen, verification may block acceptance for a failed frozen
criterion, but it must not silently expand the release into unrelated product
features or optional refactoring.

Each implementation slice must record changed paths, focused evidence and its
exact next step in `WORKLOG.md`. The final full gate runs once after all frozen
blockers are closed. A failure permits a bounded correction of that failure;
a second unexpected expansion stops the release for explicit re-triage.

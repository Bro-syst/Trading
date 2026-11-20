# OTC Desk engineering standards

Status: `active_product_standard`

## Scope and reference principles

These rules apply to Backend, Admin Portal and Client Portal. They are the
workspace-level requirements for development; each application refines them
in its own `docs/architecture/` (development standards/guide, testing
strategy, TZ rules, review checklist). Engineering principles were adopted from
the Billing project as read-only pattern references; Billing business modules,
legacy composition, response-body logging, legacy CLI and placeholder E2E code
are not copied.

Every change must trace to a product requirement, an approved TZ
([TZ rules](tz-writing-rules.md)), an ADR in [`docs/adr`](../adr/), a
reproduced defect or a [production backlog](production-backlog.md) item. Chat
history alone is not a durable specification.

## Architecture and module ownership

- Prefer feature-first modules with explicit API, application, domain/model and
  infrastructure boundaries.
- Keep route handlers thin: parse, authenticate, invoke one use case and map a
  typed result.
- Application services own orchestration and Unit-of-Work boundaries.
- Repositories never commit and do not decide business policy.
- Keep transport DTOs, application models and ORM rows separate.
- Add abstractions only for a real boundary or demonstrated duplication.
- Do not refactor unrelated modules as part of a scoped change.
- Cross-module dependencies use documented public interfaces; private imports
  and circular dependencies are rejected.

## Python and Backend rules

- Target Python 3.12+ and type public functions, services, repositories and
  DTOs.
- Prefer narrow protocols and explicit small functions over generic helpers or
  broad dictionaries.
- Normalize database/provider failures into stable safe application errors.
- External calls use explicit timeouts, bounded retries and idempotency where
  applicable.
- Configuration is typed, environment-specific and validated before serving.
- Production configuration rejects placeholder secrets, insecure cookies,
  unapproved HTTP origins, debug/SQL echo and invalid SameSite/Secure
  combinations.
- Database pool, statement/connect timeouts and shutdown behavior are explicit.
- Migrations keep one head, provide safe upgrade behavior and document/refuse
  unsafe downgrade conditions.

## React and frontend rules

- Admin Portal and Client Portal remain separate packages with separate API,
  auth, route, environment and storage boundaries.
- Feature modules own their API adapters, typed models, hooks, pages, UI and
  tests. Cross-cutting auth/API/router/i18n/theme services live in app-local
  core code.
- Validate backend success and error DTOs at the network edge; raw transport
  payloads and decoder exceptions do not enter UI state.
- Use a defined server-state policy with cancellation, stale-response guards
  and scoped cache cleanup on logout or user change.
- Route and menu metadata should have one source where practical.
- All async screens provide loading, empty, unavailable, error/retry and success
  states. Destructive actions require accessible confirmation and deterministic
  completion feedback.
- Locale keys are typed; dialogs and forms meet keyboard, focus and accessible
  naming requirements.
- UI error boundaries and telemetry accept only allow-listed safe metadata.
- Environment values fail fast; secrets and trusted identity headers never live
  in frontend configuration or storage.

## Security and privacy

- Authorization and tenant selection are always enforced by Backend.
- Passwords are hashed immediately and are never returned or logged.
- Opaque setup/reset/session/challenge tokens are stored only as hashes unless
  a reviewed, encrypted one-time delivery envelope is explicitly required.
- TOTP secrets use versioned authenticated encryption with rotation and a
  migration path; plaintext fallback is forbidden in production.
- Mutating cookie endpoints enforce CSRF and same-origin.
- Error envelopes expose stable codes, safe messages, HTTP status and a
  correlation/request ID only. Raw exception, database, request-body and
  decoder details are forbidden.
- Audit writes are atomic with security state changes and record actor, target,
  action and result without secrets.
- Delivery uses a transactional outbox, bounded retries, dead-letter handling,
  redacted diagnostics and contour-specific links.
- Structured logs and metrics are bounded; request/response bodies, cookies,
  authorization headers and secret-bearing query values are never logged.

## API and transaction contracts

Before changing an API, define request/response DTOs, status codes, stable error
codes, auth/CSRF policy, idempotency/retry semantics and side effects. API
compatibility is tested from generated OpenAPI or an equivalent contract.

Account creation, credential replacement, lifecycle transitions, session
revocation, audit/outbox writes and token/challenge consumption must be atomic.
Concurrency tests are required for refresh rotation, single-use tokens,
idempotency and other compare-and-set behavior.

## Testing and coverage

- Write or identify a meaningful regression that fails before a behavior fix.
- Backend changes use unit, application, API, persistence, migration and CLI
  tests in proportion to risk.
- Frontend changes use API mapper, hook/provider, route, component, error-state,
  accessibility and browser E2E tests in proportion to risk.
- Security changes include negative, abuse, expiry, replay, cross-contour,
  rollback and concurrency scenarios.
- Use real PostgreSQL for constraints, transactions, locking and migration
  behavior that mocks cannot prove.
- Changed production slices require at least 90% coverage. Auth/security,
  session, token, TOTP, repository, migration and idempotency lines target at
  least 95% plus behavioral tests.
- Backend records statements, branches and lines. Frontends record statements,
  branches, functions and lines.
- Do not weaken assertions, exclude changed production code, or add skip/only/
  todo markers to turn a failing gate green.
- Final verification of a feature is performed by a verifier independent from
  the implementation work (another engineer or a separate agent) and includes
  full suites, lint, type checking, builds, migrations, security boundaries and
  residual-reference scans.

## Operations and delivery

- Backend runs as a non-root process with health/readiness and graceful
  shutdown.
- Frontend images/assets are immutable, serve SPA fallback correctly and set
  security headers including an explicit referrer policy.
- Deployment has separate production settings for Admin and Client origins and
  cookies.
- Database migration rehearsal, rollback limitations, backup/restore and
  incident procedures are documented before release.
- Dependency and image vulnerability checks are recorded; unresolved findings
  have explicit risk ownership and remediation dates.

## Definition of done

A change is complete only when code, tests, migrations, API contracts,
architecture and runbooks agree; relevant targeted and full gates pass; coverage
meets policy; no secret or cross-contour regression exists; deployment impact is
documented; and a different verifier can reproduce the result from repository
instructions without chat context.

# Frozen release-gap triage

Recorded: `2026-08-29`

Status: `R7_accepted_release_candidate_complete`

Current slice: `complete — no active release slice`

This matrix classifies the former P1/P2 register against `RELEASE_SCOPE.md` and
the current source tree. It is the finite implementation authority for this
release. A new blocker requires the evidence described by the scope document;
optional review suggestions go to a later backlog.

## Classification

| Former gap | Current evidence | Classification | Owning slice |
| --- | --- | --- | --- |
| Fragment-only password capabilities and immediate URL cleanup | Both portals consume fragments, scrub the URL before use and have storage/console redaction tests | already implemented and accepted | — |
| Admin `anonymous` / `blocked` / `unavailable` auth states | `AuthProvider`, guards and focused tests preserve the three states | already implemented and accepted | — |
| Shared server-state, cancellation and scoped cache cleanup | App-owned Query clients, abortable adapters, stale-response protection and scoped auth cache cleanup passed both R4 gates | implemented and accepted | R4 |
| Typed Client i18n and accessible dialogs | Typed catalogs and the shared focus/Escape/restore confirmation primitive passed unit and browser acceptance | implemented and accepted | R4/R6 |
| UI error boundaries and safe telemetry adapter | Both portals own top-level boundaries and allow-listed diagnostics with safe fallback tests | implemented and accepted | R4 |
| Idle session limits, revocation reasons and scheduled pruning | Shared idle/absolute lifecycle, typed reasons and bounded retention CLI passed R2 gates | implemented and accepted | R2 |
| Request IDs, structured logs and bounded metrics | Safe JSON event messages, bounded process-local metrics and the restricted Prometheus route passed both independent R3 gates | implemented and accepted | R3 |
| Configurable DB pool/timeouts and migration rehearsal | Shared bounded engine settings/factory and migration separation passed independent release and security gates | implemented and accepted | R1 |
| Bounded QA, coverage, type and artifact checks | Strict Backend MyPy/branch coverage, four-metric portal floors, lock/migration/image/browser orchestration passed aggregate R6 | implemented and accepted | R6 |
| Non-root immutable deployment artifacts, SPA fallback, health and headers | Three immutable images, production Compose, process separation, health/proxy/fallback/header contracts passed R5 and R6 | implemented and accepted | R5/R6 |
| Deterministic browser E2E and accessibility acceptance | Locked Playwright/Axe journeys over both production builds passed `5/5` with security teardown and zero waiver | implemented and accepted | R6 |
| Current product/runbook documentation | README, architecture, deployment, migration, worker, recovery and release-QA truth passed the final independent R7 gates | implemented and accepted | R7 |
| Backend-authoritative password policy | Shared Backend policy and both UI projections passed independent release and security gates | implemented and accepted | R1 |
| Client request metadata and fail-fast frontend environment | Both portals own bounded request metadata and reject malformed production URL/timeout/version configuration before mount | implemented and accepted | R4 |
| Split large Client settings/security components | Current components are tested and the split alone changes organization, not correctness | later maintainability improvement; do opportunistically only when R4 requires it | backlog |
| Make Admin route/menu metadata single-source | Current route/menu entries align and route tests cover the active set; no demonstrated navigation defect | later maintainability improvement | backlog |
| Complete Admin RBAC or document one role | `backend/docs/architecture/admin_contour.md` explicitly defines peer Admins and forbids inventing a role hierarchy; Backend remains authoritative | already resolved by documented single-role model | — |

## Ordered mandatory slices

### R1 — Backend runtime configuration contracts

- one shared backend-authoritative password policy used by Admin and Client
  setup/reset/create/change paths and projected consistently to both portals;
- bounded production DB pool size, overflow, acquisition timeout, connect
  timeout and statement timeout with fail-closed settings tests;
- no changes to identity ownership, hashing or existing transaction boundaries.

Exit: focused password/config/engine tests, Ruff and independent review pass.

Implementation checkpoint:

- one pure password-policy owner now defines the 8–256/uppercase/lowercase/
  digit/NUL-CR-LF contract;
- Admin runtime, Admin operator management, Client IAM, Client auth and Admin
  Client-management services map that contract to their stable contour errors;
- both browser applications project the same policy for new passwords;
- API, password worker and trusted operator adapters use the shared bounded
  engine factory; test and one-shot adapters use `NullPool` while preserving
  connect/command/statement deadlines;
- focused policy, engine-setting, mapping and frontend projection regressions
  were added;
- the first independent pass found and the bounded correction closed Admin DTO
  repr/policy-authority, Client CLI production preflight, worker one-shot pool,
  import-order and test-environment defects.

Independent corrected evidence: Backend Ruff and `430/430` release-focused
tests; Admin `325/325` and Client `80/80` with lint/build; security/config
`498/498` plus adversarial and documentation checks. R1 is accepted without a
waiver.

### R2 — Session lifecycle and retention

- forward migration for idle expiry and bounded revocation reason;
- identical Admin/Client enforcement and refresh behavior;
- idempotent scheduled pruning command for expired/consumed/revoked temporary
  authentication records with dry-run/count-only safe output;
- migration, concurrency, contour and operator tests.

Exit: focused unit/PostgreSQL/migration gate passes independently.

Implementation checkpoint:

- migration `0015_session_lifecycle` adds non-null idle expiry, paired bounded
  revocation reason/timestamp, safe legacy backfill and terminal-outbox
  preservation when old password tokens are pruned;
- Admin and Client current-principal, refresh and list paths enforce the same
  absolute/idle lifecycle; refresh slides idle expiry without extending the
  login-time absolute expiry;
- every current Admin/Client lifecycle, password, TOTP and explicit session
  action writes one shared typed revocation reason;
- `scripts/auth_retention_cli.py` requires an explicit environment and exact
  schema head, supports count-only `--dry-run`, and deletes only terminal
  authentication records in bounded idempotent `SKIP LOCKED` batches;
- migration/backfill/constraint, concurrent pruning, outbox preservation,
  stable output, contour lifecycle and frontend contract regressions are
  present; the operations guide defines scheduling and recovery.

No local acceptance result is claimed. The exact recovery action is to hold the
tree stable and obtain one independent release/PostgreSQL/Alembic gate and one
independent session-security/retention-operations gate. R3 must not begin until
both R2 markers pass without waiver.

Independent release evidence is now `R2_INDEPENDENT_RELEASE_PASS`: Ruff, lock,
`488` focused tests, `75` affected PostgreSQL/migration tests, full Backend
`771/771`, singleton/fresh/upgrade/downgrade Alembic checks, Admin `325/325`
plus lint/build, Client `80/80` plus lint/build, diff hygiene and zero leaked
temporary databases. The separate security/operations gate is still required.

Independent security/operations evidence is
`R2_INDEPENDENT_SECURITY_PASS`: Backend focused `439/439`, PostgreSQL/migration
`25/25`, Admin/Client session projections `21/21` and `11/11`, Ruff,
adversarial CLI/fail-closed/redaction probes, lifecycle/CAS/reason/retention
review, `23/23` local links and zero residual databases. R2 is accepted without
a waiver. The next authorized slice is R3 only.

### R3 — Operational observability

- structured redacted logs correlated by request ID;
- bounded in-process or standards-compatible metrics for request outcomes,
  authentication security outcomes, delivery worker and dependency readiness;
- no request/response body, email, token, code, secret or hash logging;
- operations documentation and contract tests.

Exit: redaction/adversarial and operations tests pass independently.

Implementation checkpoint:

- one infrastructure-owned observability layer emits bounded JSON request,
  readiness, unhandled-failure and password-delivery batch events without raw
  paths, query strings, headers, bodies, identity values, secrets, hashes or
  exception text;
- every HTTP response keeps the established validated/generated request ID;
  request metrics and events use only fixed surface/method/status-class labels;
- `GET /api/v1/metrics` provides no-store Prometheus text outside OpenAPI and is
  documented as monitoring-network-only, not a browser contract;
- authentication outcome metrics derive from sanitized security-audit facts and
  publish only after the owning transaction commits; rollback and savepoint
  rollback cannot publish an outcome;
- readiness and password-delivery signals use fixed states or aggregate counts;
  documentation explicitly records per-process reset behavior and the separate
  worker log-collection boundary;
- settings fail closed on unsupported log levels and prohibit DEBUG in
  production; focused contract and adversarial regressions are present.

No implementation-side test result is claimed. Exact recovery action: keep the
R3 tree stable and obtain one independent release/regression gate plus one
independent security/operations gate. Correct only concrete R3 blockers, then
rerun the affected independent gate. Do not begin R4 until both explicit R3
PASS markers exist without waiver.

Independent corrected evidence is complete: `R3_CORRECTED_RELEASE_PASS`
covered Ruff, lock, `46` affected tests, full Backend `785/785`, preserved
Admin `325/325` and Client `80/80` lint/build evidence, diff hygiene and zero
database leaks. `R3_CORRECTED_SECURITY_PASS` covered `390` focused tests, `20`
PostgreSQL delivery/audit tests, an exact safe subprocess failure contract, the
structured worker failure event, 4,000-input bounded-cardinality probing,
commit/rollback/SAVEPOINT behavior, `26/26` links and zero database leaks. R3
is accepted without waiver; R4 is now the only authorized implementation slice.

### R4 — Frontend application foundation

- shared query/cache/cancellation owner in each portal and scoped clearing on
  logout or authenticated identity change;
- fail-fast typed production environment parsing and safe request metadata;
- application error boundary plus bounded diagnostic adapter;
- complete typed Client catalog and shared accessible confirmation dialog;
- migrate current server-owned screens without changing their product behavior.

Exit: both focused/full frontend suites, four-metric coverage, lint and builds
pass independently.

Implementation checkpoint (not acceptance): both portal roots now own one
private QueryClient; current server reads consume cancellation signals and auth
clears cached state on logout/unauthorized/identity change. Runtime env parsing,
canonical request metadata, safe application boundaries/diagnostics, the typed
Client locale catalog and accessible shared Client confirmation dialog are in
place with focused regression tests. R4 remains open until two independent
gates pass without waiver.

The first independent gates did not accept R4. They confirmed dependency
ownership, metadata replacement, cache isolation, typed locale coverage,
diagnostics safety and contour boundaries, but demonstrated bounded defects in
control-character environment rejection, modal initial/contained focus, one
Client build target, two hook-test lint names, stale Client copy/provider test
fixtures and cached Admin pagination behavior. The correction preserves the
same product routes and commands: parsers now reject the exact raw input,
dialogs own focus even with every command disabled, the Client catalog uses a
build-target-compatible interpolation, tests isolate persisted locale, and
paginated queries revalidate on revisits. Acceptance still requires corrected
PASS markers from both independent gates.

Final independent evidence is complete. `R4_FINAL_RELEASE_PASS` covers Admin
`352/352`, Client `111/111`, both lint/build and dependency gates, clean scoped
diff hygiene, and all four changed-slice coverage metrics above 90% in both
portals (Admin branches `90.29%`; Client branches `95.13%`).
`R4_FINAL_SECURITY_ACCESSIBILITY_PASS` independently covers raw environment
rejection, request metadata, cache/cancellation boundaries, diagnostics
redaction, complete typed copy, and modal focus/keyboard behavior. R4 is
accepted without waiver; R5 is the only authorized implementation slice.

### R5 — Deployment artifacts

- reproducible multi-stage non-root Backend image;
- immutable Admin and Client static images with SPA fallback, health endpoint
  and required browser security headers;
- explicit API and password-worker process definitions and production env
  contract; no embedded secrets or development servers.

Exit: image/config lint, container health and smoke checks pass independently.

Implementation checkpoint (not acceptance): exact-manifest multi-stage
Dockerfiles now produce one non-root Backend runtime and separate build-only
Admin/Client static runtimes. The production Compose contract selects explicit
API, password-worker and one-shot migration processes from digest-pinned
application images, runs them read-only with dropped capabilities, and injects
only a protected runtime environment. The shared Nginx runtime owns same-origin
`/api/`, `/health`, SPA fallback, query-free safe access logs and the required
browser security headers. A fail-closed environment template, ordered
deployment/rollback runbook and static artifact regressions are present. R5
remains open until two independent image/config/container gates pass.

The first independent gates built all three images and passed migrations,
runtime hardening, health/readiness, SPA/proxy/header behavior, worker execution,
secret absence and cleanup, but did not accept R5. Three bounded defects were
demonstrated: relocated virtualenv console-script shebangs, tag-only application
image references accepted by Compose, and raw denied-dotfile URI/Referer values
in the standard Nginx error log. The correction creates the virtualenv at its
final runtime path, constructs every application reference as
`repository@sha256:<required digest>`, uses Backend readiness as the image
healthcheck, and makes dotfile rejection quiet while restricting Nginx errors to
process-critical events. R5 remains open pending both corrected gates.

Final independent evidence is complete. `R5_CORRECTED_RELEASE_DEPLOYMENT_PASS`
and `R5_CORRECTED_SECURITY_CONTAINER_PASS` cover artifact tests `5/5`, Ruff and
lock, three image builds, direct console scripts and migrations `0001→0015`,
readiness, API/worker/static process behavior, enforced digest references,
non-root/read-only/capability controls, secret/tool/source absence, portal
health/SPA/proxy/dotfile/upstream-error behavior, all eight headers, zero hostile
markers in aggregate logs, `77/77` local documentation links and complete
cleanup. R5 is accepted without waiver; R6 is now the only authorized slice.

### R6 — Release QA

- deterministic browser E2E for the frozen critical Admin and Client journeys;
- automated keyboard/focus and accessibility acceptance;
- Backend type/coverage gate, Admin 90% four-metric threshold, existing Client
  threshold, dependency checks and deployment-artifact checks;
- bounded orchestration that always cleans disposable resources.

Exit: every frozen check passes with no required skip or waiver.

Implementation checkpoint (not acceptance): Backend now has a strict MyPy gate
over `src/app` and operator scripts plus a full branch-coverage floor of 90%.
Admin now enforces the same four 90% coverage metrics already required by the
Client Portal. A separate locked Playwright package serves the real built Admin
and Client SPAs, controls only their API transport and asserts the frozen
password/TOTP, account-scoped user, Settings, logout-all and fragment-password
journeys. Axe WCAG 2.0/2.1 A/AA, keyboard focus, no-browser-secret persistence,
offline lock checks, Compose rendering and all three image builds are owned by
one bounded runner with exact cleanup traps. Static product tests preserve this
contract and `docs/development/release-qa.md` records execution and recovery.

No implementation-side acceptance result is claimed. Exact recovery action:
hold this tree stable and obtain one complete independent release gate plus one
independent security/accessibility/cleanup gate. Correct only concrete R6
failures and rerun the affected gate. R7 remains unauthorized until both fresh
PASS markers exist without skip or waiver.

The first security/browser gate rejected the candidate: both Admin scenarios
used a label selector that also matched the password-visibility button, mocks
did not prove the real CSRF cookie/header loop, retained Playwright failure
traces contained a capability URL and entered password, and sensitive-state
assertions were incomplete. The bounded correction uses the Admin input's
stable id, issues and requires contour-specific CSRF tokens, generates secrets
only at runtime, compares request bodies without serializing them, disables all
secret-bearing browser media/trace artifacts and checks every password,
challenge, TOTP code and capability against URL/local/session storage. R6 is
still pending fresh independent reruns.

The latest aggregate run passed all Backend and Admin pre-coverage stages plus
Admin `352/352`, then enforced the global policy at statements/lines `92.88%`,
branches `87.50%` and functions `84.84%`. This is a current-scope R6 defect, not
an optional P1/P2 expansion: lowering thresholds or excluding production code
is forbidden. Interaction-level regressions for TOTP and Admin lifecycle/list
behavior are now awaiting an independent coverage rerun. A passing focused
coverage result is only permission to restart the complete R6 release gate; it
is not R6 acceptance by itself.

That focused admission now passes independently: Admin ESLint, TypeScript,
production build, `374/374` tests and all global floors (statements/lines
`95.01%`, branches `90.09%`, functions `90.50%`) without skip, waiver or
production exclusion. The subsequent complete markers are
`R6_AGGREGATE_RELEASE_PASS` and `R6_AGGREGATE_SECURITY_PASS`: Backend `795/795`,
Admin `374/374`, Client `111/111`, browser/Axe `5/5`, fresh migration
`0001→0015`, all three images, exact CSRF and runtime-secret probes, and zero
success/failure residue passed without waiver. R6 is accepted.

### R7 — Documentation and one final gate

- reconcile README, architecture, deployment, migration, worker, recovery and
  rollback instructions with the actual artifacts;
- run one complete Backend/Admin/Client/security/migration/deployment gate;
- record exact commands, counts, residual non-blocking backlog and recovery
  point; accept Wave 5 as part of this gate.

Exit: final independent release and security agents both pass without waiver.

Final checkpoint: R1–R7 and Wave 5 are accepted without waiver. The
documentation-reconciled tree passed `R7_FINAL_RELEASE_PASS` and
`R7_FINAL_SECURITY_DOCS_PASS`; exact counts and the handoff state are recorded
in `WORKLOG.md`. There is no active release slice.

Non-blocking backlog is limited to the two classified organization changes
above: opportunistic splitting of large Client settings/security components and
single-sourcing Admin route/menu metadata. Neither represents missing behavior,
security or operability in the frozen release. Dashboard, requests, files,
conversations and finance are future product scope, not backlog defects.

Environment release obligations are not repository shortcuts: before live
traffic, the release owner must pin the three accepted image digests, run the
organization's current dependency/SBOM/image vulnerability policy, inject and
verify protected production configuration, rehearse backup/restore, migrate,
and record TLS/origin/health/header smoke and rollback ownership as required by
`docs/deployment/production-deployment.md`.

## Reference-use decision

Billing remains read-only. Adopted principles are its explicit application
provider composition, query ownership, request correlation, idle-session model,
bounded DB pool and strict type gate. Its domain code and deployment files are
not copied: the reviewed Billing Dockerfile contains unresolved legacy content,
and its settings are less fail-closed than this project's current settings.

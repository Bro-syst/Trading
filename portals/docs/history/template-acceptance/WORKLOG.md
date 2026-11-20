# Portal production readiness — recovery worklog

This is a product-development journal, not an execution authority or runtime
dependency. Its purpose is to make the current state and the next safe step
recoverable after an application or agent interruption.

## Scope

- Deliver a production-ready Backend, Admin Portal and Client Portal.
- Preserve the implemented client-account and client-user functionality.
- Adopt relevant engineering principles from the read-only Billing references:
  - Python: `/Volumes/untitled/work/projects/Billing/back`
  - React: `/Volumes/untitled/work/projects/Billing/front`
- Remove Pipeline prompts, authority, ledger, receipts, executors and related
  tests from the product repository.
- Keep useful product requirements, architecture decisions and test evidence by
  migrating them into ordinary product documentation.
- Run final verification with agents independent from implementation work.

## Guardrails

- Billing repositories are read-only references; Billing domain code is not
  copied blindly.
- Existing dirty-worktree changes are presumed to belong to the user and are
  preserved unless an exact path is classified as a Pipeline remnant.
- No broad deletion of `docs/`, `backend/tests/` or source directories.
- Product runtime, migrations and tests are not removed as part of Pipeline
  cleanup.
- Every completed phase records changed paths, commands, results and the exact
  next step in this file.

## Recovery snapshot

Recorded at: `2026-08-29` (final R7 handoff checkpoint)

Current phase: `COMPLETE`

Current status: `PRODUCTION_CAPABLE_RELEASE_CANDIDATE_ACCEPTED`

Current independently accepted R6 baseline:

- Backend: `795/795`, branch coverage `92.62%`, Ruff and strict MyPy over `118`
  files, lock and singleton/fresh `0001→0015` migration gates passed.
- Admin Portal: `374/374`; S/B/F/L `95.01/90.09/90.50/95.01%`; lint and
  production build passed.
- Client Portal: `111/111`; S/B/F/L `98.74/95.36/98.46/98.74%`; lint and
  production build passed.
- Production builds/images, Playwright/Axe `5/5`, exact CSRF and runtime-secret
  probes, and success/failure cleanup passed independently without waiver.

Package snapshot SHA-256:

| Artifact | SHA-256 |
| --- | --- |
| `backend/pyproject.toml` | `90d16ae3021fd6f9f2172be473601010d38b54c374e9e489b2c4087cdbbbf0c0` |
| `backend/poetry.lock` | `d8b8a566346b334a6675989dd1182c8daf4eeef09ef16f563447ed3b0bfacd1d` |
| `frontend/package.json` | `3eacd67ebfc3914705d8a4597a2bf1f326bb02a6fc086aeaaaca6c93fe80caab` |
| `frontend/package-lock.json` | `e10f6b1cde88b5e512895cb6fb05a13e6846fbff33a0d5d1d3183860bca620f1` |
| `client-portal/package.json` | `0696f39eb454393a2942b54a2016a2e69f936e8d7587832bf3424f9bccd2a5fd` |
| `client-portal/package-lock.json` | `d335906bcfb55978153c43c15ba4fbe717337f9a90a1d45552b9f72d53d94e00` |

The initial scoped search found `3298` Pipeline-related textual matches. This
is only a discovery metric; deletion is permitted solely from the reviewed
path inventory.

## Work phases

| Phase | State | Exit condition |
| --- | --- | --- |
| PR-01 Inventory and Billing reference audit | COMPLETE | Reviewed keep/migrate/delete matrix and production-gap reports exist |
| PR-02 Pipeline cleanup and documentation migration | COMPLETE | Pipeline artifacts/references absent; product documentation preserved |
| PR-03 Backend production hardening | COMPLETE | Product gaps fixed; migrations, config, security and API docs aligned |
| PR-04 Admin and Client Portal hardening | COMPLETE | Product gaps fixed; routing, auth, errors, env and UX aligned |
| PR-05 Independent verification | COMPLETE | Backend/Admin/Client/security/migration gates independently pass |
| PR-06 Final handoff | COMPLETE | Runbooks, recovery state, residual risks and exact commands documented |

## Current actions

- Independent read-only audit of Billing Python patterns: complete.
- Independent read-only audit of Billing React patterns: complete.
- Independent read-only Pipeline removal inventory: complete.
- Reviewed removal matrix and production-gap register: recorded.
- Product documentation migration: complete.
- Product boundary assertions migration: complete.
- Product truth rewrite across README/architecture/runbooks: complete.
- Exact Pipeline path removal: complete and independently audited.
- Independent Pipeline absence audit: PASS, zero findings.
- Independent product-boundary tests: PASS (`6` Backend + `1` Client test).
- Independent migrated-documentation review: PASS, zero findings.
- P0 product hardening Waves 1-3: independently accepted.
- Wave 4 protected password delivery: independently accepted.
- Waves 1–5 and release slices R1–R5: independently accepted without waiver.
- R6 release QA: independently accepted by aggregate release and separate
  security/accessibility/cleanup gates without waiver.
- R7 documentation reconciliation and final independent gates: complete.

## Exact next safe step

No development or release-slice work remains in this plan. Hand off the
production-capable repository. A live environment deployment is a separate
controlled operation: pin and scan the three registry digests, inject protected
configuration, rehearse backup/restore, run migration-first startup and record
health/header/TLS/origin smoke plus rollback ownership. Future product behavior
requires a new explicit scope; do not reopen historical Pipeline or P1/P2 lists.

## Change log

### 2026-08-28 — PR-01 started

- Confirmed scope is product readiness, not Pipeline development.
- Confirmed Billing back/front are read-only architecture references.
- Recorded initial package hashes and historical test baseline.
- Started three independent read-only audits.
- No product source, migration, test or Pipeline artifact was deleted in this
  phase entry.

### 2026-08-28 — PR-01 completed / PR-02 started

- Independent Billing Backend audit completed; P0/P1/P2 product gaps recorded.
- Independent Billing Frontend audit completed; P0/P1/P2 product gaps recorded.
- Independent Pipeline inventory completed: 228 direct Pipeline files, with no
  runtime/build dependency from product manifests or imports.
- Recorded `PIPELINE_REMOVAL_MATRIX.md` and `PRODUCTION_GAPS.md`.
- Confirmed cleanup must preserve Client IAM, migrations, Admin Clients module,
  Client Portal source/tests and ordinary architecture/runbook documentation.
- No Pipeline artifact has been deleted yet.

### 2026-08-28 — product documentation migrated

- Created ordinary product requirements, contour architecture, engineering
  standards, baseline, test baseline and transfer provenance documents.
- Added `backend/tests/test_client_product_contract.py` to preserve Client API,
  package-script and security-boundary product assertions.
- Rewrote 33 existing README/architecture/runbook documents to the current
  three-application product truth.
- Kept the unresolved Admin TOTP login and password-delivery limitations visible
  as P0 blockers instead of claiming production readiness.
- No product runtime file or migration was changed in this documentation step.

### 2026-08-28 — Pipeline paths removed from the product tree

Moved the reviewed Pipeline-only paths to the recoverable external backup:

`/private/tmp/otc-pipeline-cleanup.3VXlvC`

Moved paths:

- `backend/docs/development/pipeline-prompts/`
- `frontend/docs/development/pipeline-prompts/`
- `docs/development/client-portal-foundation/`
- `backend/tests/test_pipeline_action_executor.py`
- `backend/tests/test_pipeline_phase_contract.py`
- `backend/tests/test_s6_documentation_propagation.py`
- `backend/tests/test_s7_owner_transition_readiness.py`

The operation is recoverable by moving those exact paths back until the backup
is intentionally discarded. Independent absence and product-boundary checks
have not yet run.

### 2026-08-28 — PR-02 independently accepted

- `PIPELINE_ABSENCE_PASS`, `finding_count=0` after moving seven exact stale
  Pipeline `.pyc` files into the same recoverable backup.
- `PRODUCT_BOUNDARY_PASS`: `6` focused Backend tests and the Client Portal
  security-boundary test passed independently.
- `MIGRATED_DOCS_PASS`, `finding_count=0` after correcting four wording
  overstatements found by the first documentation review.
- Pipeline is absent from product manifests, imports, docs links and test
  sources. The external backup remains available until final acceptance.
- PR-03 and PR-04 begin with the P0 gaps recorded in `PRODUCTION_GAPS.md`.

### 2026-08-28 — hardening Wave 1 implementation and verification

Implemented in bounded slices:

- Admin password login with atomic inline TOTP challenge and migration
  `0012_admin_totp_challenge`;
- common redacted Admin/Client validation and unhandled-error responses with
  `X-Request-ID` propagation;
- fragment-only password setup/reset capabilities with immediate URL cleanup and
  `Referrer-Policy: no-referrer` in both browser applications.

Independent frontend results:

- Admin focused `63/63`, full `303/303`, lint PASS, build PASS.
- Client focused `14/14`, full `71/71`, lint PASS, build PASS.

Independent Backend pre-final results:

- focused Wave 1 `205/205`;
- corrected contract tests `2/2`;
- isolated PostgreSQL migration/atomic suite `66/66`;
- Alembic head/check and Ruff passed;
- full suite initially exposed an Alembic `fileConfig` order-dependent logger
  disablement (`491/493`).

The logging cause was fixed narrowly with
`disable_existing_loggers=False` and a focused regression test. The subsequent
full and static Backend re-verification passed as recorded below.

### 2026-08-28 — hardening Wave 1 accepted

Final independent results:

- Backend Ruff: PASS.
- Backend focused Wave 1: `205/205`.
- Backend full: `494/494`.
- PostgreSQL migration/atomic groups: `66/66` and final focused `4/4`.
- Alembic: one head `0012_admin_totp_challenge`, upgrade/check PASS.
- Admin Portal focused `63/63`, full `303/303`, lint/build PASS.
- Client Portal focused `14/14`, full `71/71`, lint/build PASS.

Additional bounded fixes found by independent tests:

- aligned exact OpenAPI and safe-error test contracts;
- corrected Admin TOTP form focus, touched state and accessible label/error
  association;
- corrected fragment scrub test expectations for null browser history state;
- preserved application loggers across in-process Alembic configuration.

An import-order loop in the new Alembic logging test was stopped and diagnosed:
the local `backend/alembic/` namespace changes Ruff's first-party grouping. The
exact Ruff diff was applied; the final independent Ruff rerun passed.

Wave 1 is complete. Product blockers remaining include production settings,
AEAD TOTP storage, Admin audit/CLI, password-delivery worker and the P1/P2 items
in `PRODUCTION_GAPS.md`.

### 2026-08-28 — hardening Wave 2 acceptance in progress

Implemented as three bounded slices:

- fail-closed production settings and cross-contour cookie/CORS invariants;
- a safe Admin management CLI through application/UoW/audit boundaries;
- explicit Admin browser auth states for anonymous, blocked and unavailable.

Independent results recorded so far:

- production settings: `192/192`, Ruff PASS, adversarial environment-value and
  secret-redaction checks PASS (`WAVE2_SETTINGS_PASS`);
- Admin auth resilience: focused `36/36`, full `316/316`, lint/build PASS
  (`WAVE2_ADMIN_AUTH_RESILIENCE_PASS`).

The first Admin CLI verification found argument-abbreviation disclosure risk,
one Ruff import error and incorrect malformed-DB-URL exit classification. The
bounded correction disabled parser abbreviation, rejected both legacy password
argument forms without echoing their values, validated PostgreSQL URLs before
engine creation and removed the unused import.

Fresh independent Admin CLI re-verification passed:

- full Backend Ruff PASS;
- CLI/management unit `23/23`;
- Admin/PostgreSQL regressions `99/99`, total `122/122`;
- legacy password arguments, disabled abbreviations, strict stdin and stable
  exit classes `2/3/4` PASS;
- fresh PostgreSQL upgraded from base through the singleton head
  `0012_admin_totp_challenge`; current/heads/check PASS;
- temporary database cluster stopped cleanly (`WAVE2_ADMIN_CLI_PASS`).

A new read-only independent agent ran the combined full Backend, PostgreSQL and
migration gate. Wave 2 is accepted:

- full Backend Ruff PASS;
- full Backend suite against isolated PostgreSQL `589/589`;
- focused Alembic/Admin TOTP/Admin CLI atomicity/production-settings gate
  `174/174`;
- Alembic singleton head `0012_admin_totp_challenge`, base-to-head upgrade,
  current and check PASS;
- Backend/readiness `git diff --check` PASS;
- temporary PostgreSQL cluster stopped and removed
  (`WAVE2_BACKEND_FULL_PASS`).

The initial full-suite attempt without PostgreSQL recorded `541` passes and 48
connection-refused setup errors. This was an execution-environment precondition,
not a product failure; the complete `589/589` run passed against the isolated
database and showed no loop.

Wave 2 is complete. The exact next slice is standard versioned AEAD protection
for TOTP secrets with fail-closed key rotation and a forward data migration.

### 2026-08-28 — hardening Wave 3 implementation checkpoint

Implemented, not yet accepted:

- added the standard `cryptography` dependency with a minimal Poetry lock
  update; the pre-change lock was recovered and verified by its recorded
  `c1020589...` SHA before `poetry lock --no-update`, so unrelated dependency
  versions were preserved;
- replaced the custom XOR/HMAC protector with versioned AES-256-GCM `sp2`
  envelopes, HKDF-derived keys, authenticated key IDs and strict runtime
  rejection of plaintext, `tp1`, tampering and unavailable keys;
- added fail-closed active/previous TOTP wrap-key settings for bounded rotation;
- added data migration `0013_totp_secret_aead`, which atomically converts all
  four Admin/Client user/enrollment secret locations and aborts on malformed
  legacy data; downgrade is blocked while secrets exist;
- centralized the expected schema revision and moved both existing operator
  CLIs to head `0013_totp_secret_aead`;
- added a commit-free cross-contour rotation service and safe
  `scripts/totp_secret_key_cli.py` status/rotate command with exact schema
  preflight, redacted errors and same-transaction security audit;
- added unit/PostgreSQL migration, rotation, configuration and CLI tests;
- documented the exact upgrade/key-rotation/rollback procedure and updated
  current-head architecture/runbook references while preserving historical
  Wave 1/2 evidence in this journal.

No implementation-side test result is claimed. The next action is the fresh
read-only independent Wave 3 gate described above.

### 2026-08-28 — Wave 3 independent findings and bounded correction

The first independent test gate passed lock validation, `319/319` unit tests,
`71/71` PostgreSQL regressions, base-to-head/current/check, adversarial crypto,
four-location migration/rollback, rotation `4 -> 0` and diff checks. It rejected
the slice because full Ruff found `F841`/`B904` in the `InvalidTag` boundary.

A separate security reviewer confirmed the crypto construction but found a
release-critical deployment race: row locks alone could not prevent an old
runtime from inserting a legacy value after a table scan, and the database did
not enforce the post-migration envelope invariant. It also found unsafe default
argparse echo for unknown key-like arguments, an accidental Alembic offline
traceback, missing explicit migration-environment confirmation, missing real
CLI/audit rollback/concurrency evidence and stale head/TOTP documentation.

The correction is implemented, pending two fresh independent reruns:

- migration `0013` now requires online execution, obtains deterministic
  `ACCESS EXCLUSIVE` locks on all four secret tables before scanning, verifies
  a zero non-`sp2` postcondition and installs matching DB/model CHECK
  constraints that reject later plaintext or `tp1` writes;
- Alembic requires exact explicit
  `OTC_MIGRATION_ENVIRONMENT=dev|test|prod` matching `APP_ENV`; offline
  SQL fails with the documented stable online-only error because keys must not
  enter generated SQL artifacts;
- TOTP rotation CLI uses a safe parser that never serializes unknown argv, and
  negative key-like argument tests were added;
- previous-key configuration is bounded to four retired keys;
- PostgreSQL tests now cover all four DB constraints, real CLI plus audit in one
  transaction, forced-audit rollback, concurrent `4 -> 0` rotation and
  removed-key no-mutation/no-audit behavior;
- README, security architecture and rotation/rollback/maintenance-fence docs
  now reflect head `0013` and the already enforced Admin TOTP login.

Exact recovery action: wait for both running fresh final agents. Do not accept
Wave 3 unless both report PASS; fix only new evidence-backed findings.

The first final rerun was correctly rejected despite the dedicated Wave 3
PostgreSQL suite passing `8/8`: one test missed `import pytest`, one older
management regression still wrote marker strings that the new DB constraint
correctly rejects, and the root README retained an unsafe legacy password argv
example. The security rerun also required deterministic evidence for the exact
old-writer migration race rather than accepting constraint-only coverage.

Those bounded test/document fixes are now applied. The new PostgreSQL race test
coordinates a writer committed before the migration scan and another writer
blocked behind the granted `ACCESS EXCLUSIVE` lock. It requires the first row
to be converted and the second legacy write to fail under the post-migration
CHECK. Wave 3 is still not accepted; the next action is another fresh
independent Ruff/unit/PostgreSQL/security rerun.

### 2026-08-28 — Wave 3 final-gate recovery checkpoint

The release-gate agent completed the pre-correction tree successfully:

- full Backend Ruff and Poetry lock checks PASS;
- full isolated-PostgreSQL Backend suite `632/632`;
- focused AEAD/configuration/CLI unit suite `180/180`;
- relevant PostgreSQL TOTP/AEAD/Admin/Client suite `19/19` and the dedicated
  AEAD file `9/9`;
- deterministic old-writer race, base-to-`0013` migration, singleton head,
  `alembic check`, offline rejection, reset safety and adversarial TOTP CLI
  checks PASS;
- final diff check PASS and all disposable resources removed
  (`WAVE3_FINAL_RELEASE_PASS`).

The concurrent documentation/security gate correctly withheld acceptance for
four bounded findings:

- `frontend/README.md` still showed Admin passwords in process arguments and
  omitted the required environment selector;
- Client CLI argparse abbreviation allowed `--password=<secret>` to be treated
  as `--password-stdin` and reflected the value to stderr;
- two Client Portal architecture pages still named migration `0011` as head;
- three operator CLIs omitted the mandatory migration-environment confirmation
  from schema-remediation text.

All four findings are corrected without changing product services or database
contracts. Client CLI now uses a non-abbreviating, redacting parser, rejects
both legacy password forms before execution and has negative parser/main tests.
The Admin example now uses `--env dev` and a masked prompt; Client architecture
documents name singleton head `0013_totp_secret_aead`; every CLI remediation
requires `OTC_MIGRATION_ENVIRONMENT` to match `--env`.

Implementation-side smoke evidence only (not acceptance): CLI suites `43/43`,
focused Ruff PASS, bounded diff check PASS and no remaining unsafe password-argv
or stale current-head documentation match. Exact recovery action: run two new
read-only independent agents over the corrected tree. Wave 3 remains unaccepted
until both the release and security/documentation gates explicitly pass.

The corrected release gate then passed the complete independent backend,
PostgreSQL, Alembic, adversarial CLI and diff suite
(`WAVE3_CORRECTED_RELEASE_PASS`). The concurrent documentation gate found one
additional current-tense Admin architecture statement that still called
`0012_admin_totp_challenge` the singleton head. This is a distinct bounded
documentation finding, not a repeated execution loop. The statement now names
`0013_totp_secret_aead`. Exact recovery action: rerun the independent
security/documentation gate over this final one-line correction; do not rerun
the already-green full release gate unless the correction expands beyond docs.

### 2026-08-28 — Wave 3 independently accepted

The final one-line current-head correction passed the complete repeated
security/documentation gate (`WAVE3_CORRECTED_SECURITY_DOCS_PASS`). Combined
acceptance evidence is therefore:

- corrected full release gate: `WAVE3_CORRECTED_RELEASE_PASS`;
- corrected security/documentation gate:
  `WAVE3_CORRECTED_SECURITY_DOCS_PASS`;
- no waivers, no skipped required checks and no unresolved loop;
- one singleton migration head, `0013_totp_secret_aead`.

Wave 3 is complete. The exact next bounded P0 slice is the shared protected
password-delivery contour for Admin and Client: transactional token/outbox
enqueue, encrypted capability envelope, contour-specific fragment links,
leased provider worker, bounded retry/dead-letter handling, redacted
observability and independent PostgreSQL/provider/security verification.

### 2026-08-28 — hardening Wave 4 implementation checkpoint

Implemented, not yet independently accepted:

- migration `0014_password_delivery` adds explicit setup/reset purpose,
  protected delivery fields, FK, database-time lease/CAS fields, retry/dead
  state and strict deliverable/lease/status/envelope constraints; legacy
  non-terminal rows become `LEGACY_CAPABILITY_UNAVAILABLE`, and downgrade is
  blocked while protected deliveries exist;
- Admin and Client reset issuance now creates token plus outbox atomically and
  persists only the hash, a versioned AES-256-GCM `pd1` envelope and safe
  template metadata; AEAD associated data binds outbox/token ids, contour,
  purpose and template;
- the shared repository claims with PostgreSQL `FOR UPDATE SKIP LOCKED`, DB
  time and bounded leases, validates token/outbox recipient/contour/purpose,
  uses claim-token compare-and-set for results and terminalizes expired,
  consumed or inconsistent tokens;
- the runner decrypts only immediately before provider delivery, verifies the
  recipient and token hash, builds contour-specific fragment links in memory,
  sends outside DB transactions and writes only fixed safe result classes;
- the SMTP adapter enforces configured TLS modes and deterministic
  `Message-ID`/`X-Idempotency-Key`; the safe non-abbreviating worker CLI has
  `run-once` and supervised `run` modes, exact-head preflight, fixed exit/error
  classes and count-only output;
- production settings require a distinct deployment delivery key, complete
  authenticated SMTP with TLS/STARTTLS, valid timeout/lease and retry bounds;
  previous keys support a bounded drain-based rotation;
- added the operations guide with deployment order, at-least-once semantics,
  monitoring, dead-letter recovery and key rotation; current-head docs now
  identify `0014_password_delivery`.

Evidence from the implementation side only:

- focused password-delivery unit/CLI/PostgreSQL gate: `27/27`;
- migration/atomic regression correction: `7/7`;
- full Backend: `677/677` against local PostgreSQL;
- full Ruff PASS, `poetry check --lock` PASS;
- initial sandboxed full run recorded `617` passes and 60 identical
  PostgreSQL setup errors caused by denied local TCP access. The unchanged tree
  passed `677/677` when rerun with authorized local PostgreSQL access; this was
  an execution precondition, not a product fix;
- three overlength disposable test databases left by the first new test
  teardown were exactly identified and removed; the shortened fixture name
  then passed `3/3` including automatic cleanup.

No loop is active. Exact recovery action: run two fresh read-only independent
agents over the current tree. One owns the complete release/PostgreSQL/Alembic
gate; the other owns crypto, SMTP/worker failure behavior, secret redaction,
settings, documentation and operations review. Do not mark Wave 4 accepted
until both report explicit PASS without waivers.

### 2026-08-28 — Wave 4 independent findings and bounded correction

The first independent release gate passed Ruff, lock, diff, focused delivery
`27/27`, full Backend `695/695`, singleton/fresh base-to-0014/current/check and
the populated 0013-to-0014 PostgreSQL scenarios. It withheld acceptance because
seven stale `otc_cpf_s6_*` test databases remained from an earlier
failed fixture setup. Root cause: migration/actor setup ran before the fixture
entered its cleanup `try/finally`.

The independent security/operations gate passed the official focused tests,
extended settings/security/auth `240/240`, crypto/AAD/tamper/keyring review,
SMTP failure mapping, PostgreSQL state transitions, Markdown links and
current-head scan. It withheld acceptance for three evidence-backed issues:

- `OutgoingEmail.body_text` exposed the fragment capability through dataclass
  `repr`;
- a claimed batch was sent sequentially under one lease, so a slow provider
  could let later items expire/reclaim before their send; captured token expiry
  was also not rechecked immediately before provider delivery;
- the operations guide did not state that the breaking 0014 schema requires a
  maintenance fence, verified absence of pre-0014 writers, backup/restore
  rehearsal and a forward-only application rollback after protected writes.

One bounded correction closes those causes:

- recipient and body fields are `repr=False` across capability/claim/outgoing
  delivery DTOs, with raw-token and recipient repr assertions;
- every claimed batch item starts concurrently and all outcomes are awaited;
  the runner rechecks token expiry before decrypt/link/provider work, and a
  barrier test proves the whole batch reaches the provider within one lease
  window while an expired claim is terminalized without send;
- the 0014 guide now requires stop/verify of all old writers, legacy queue
  inspection, backup restore rehearsal, compatible API/worker smoke checks and
  forward-only roll-forward; catastrophic pre-0014 rollback requires the
  separately authorized database restore incident path;
- the PostgreSQL fixture enters cleanup immediately after creation and has a
  behavioral regression test for actor-setup failure. The seven exact inactive
  temporary databases were removed; product databases were not touched.

Corrected implementation-side evidence: focused correction/settings gate
`220/220`, full Backend `697/697`, full Ruff PASS, Poetry lock PASS, scoped diff
PASS and zero remaining `otc_cpf_s6_*`/`otc_pd_*` test
databases. Wave 4 remains unaccepted. Exact recovery action: rerun fresh
read-only release and security/operations agents over this corrected tree; both
must explicitly PASS.

### 2026-08-28 — Wave 4 final-verification correction

The corrected independent release rerun passed its complete gate as
`WAVE4_CORRECTED_RELEASE_PASS`: focused delivery `28/28`, full Backend
`697/697`, Ruff, lock, singleton `0014` migration rehearsal/check, cleanup
regression and zero disposable databases.

The concurrent security/operations rerun first found four current documents
that still described password delivery as future work. They now state the
implemented transactional outbox, protected `pd1` capability, shared SMTP
worker and fragment-only contour links. Its next run found one deeper product
issue: Python's strict Base64 decoder still accepts alternate noncanonical tail
characters which decode to identical ciphertext, so the existing last-character
tamper assertion was probabilistic. `PasswordDeliveryCapabilityProtector`
now requires decoded bytes to round-trip to the exact canonical unpadded
Base64URL representation, and a deterministic same-bytes/different-string
regression test requires rejection.

Wave 4 remains unaccepted while two fresh agents rerun the release and
security/operations gates over this final code change. Exact recovery action:
wait for both markers named in the current `Exact next safe step`; do not start
the Admin audit slice or claim acceptance before both are present.

### 2026-08-28 — Wave 4 independently accepted

The final corrected tree passed both mandatory independent gates without a
waiver:

- `WAVE4_CORRECTED_RELEASE_PASS`: focused password delivery and cleanup
  `29/29`, full Backend `697/697`, Ruff, Poetry lock, singleton/fresh/populated
  Alembic 0014 checks, downgrade guard, diff check and zero disposable test
  databases;
- `WAVE4_CORRECTED_SECURITY_OPS_PASS`: canonical and adversarial capability
  protection, SMTP/provider failures, concurrent lease behavior, expiry/CAS,
  secret redaction, production settings, operations/runbook and current
  documentation passed.

Wave 4 is complete. The exact next P0 slice is Wave 5: build an exhaustive
Admin-operation/audit matrix, then close only proven atomicity, outcome,
actor/target or redaction gaps with rollback and concurrency regressions before
independent acceptance.

### 2026-08-28 — Wave 5 final-verification checkpoint

The exhaustive Admin mutation matrix identified missing runtime audit events,
loss of the authenticated actor on internal Admin creation, and missing trusted
operator identity in the two operator CLIs. The bounded implementation now:

- injects one Admin audit port backed by the existing security-event writer and
  records login, TOTP challenge, session, password, factor and internal Admin
  management outcomes inside the same Unit of Work as each mutation;
- preserves explicit committed-failure states for bounded TOTP attempts and
  refresh reuse while rolling back audit/commit failures;
- passes the authenticated principal into internal Admin creation and locks
  lifecycle/TOTP targets while deriving and mutating their state;
- requires `OTC_OPERATOR_ACTOR_REF` from the trusted environment for
  Platform Admin management and cross-contour TOTP rotation events;
- removes password, token, TOTP secret and hash material from authentication
  DTO representations and adds exact regression coverage.

The first independent PostgreSQL/security review found two blockers: a missing
rollback when the failed-login audit itself raised, and secret/hash exposure in
DTO `repr`. Both causes were corrected and converted to regressions.

Corrected independent evidence:

- `WAVE5_CORRECTED_UNIT_PASS`: Ruff PASS, focused unit `83/83`, dedicated new
  rollback/redaction tests `2/2`;
- `WAVE5_CORRECTED_PG_SECURITY_PASS`: PostgreSQL audit/atomicity `16/16`,
  focused security `73/73`, forced failure `commit=0`/`rollback=1`, 12 markers
  across eight DTOs with zero leaks, and zero disposable databases.

Wave 5 is not accepted yet. Exact recovery action: run the complete Backend,
Ruff/lock/Alembic/PostgreSQL gate and a separate exhaustive Admin-audit,
operator-identity, rollback and redaction gate. Both must pass without waivers.

### 2026-08-28 — process-loop stop and release-scope freeze

Development was deliberately stopped before the Wave 5 final agents were
started. The review showed a process loop rather than a repeated code failure:
each broad verification expanded the acceptance surface with a new improvement,
while all Waves and unrelated release-readiness work remained in one large
uncommitted shared-repository tree.

`RELEASE_SCOPE.md` now defines the finite current release, mandatory blocker
criteria, later-enhancement criteria, frozen verification surfaces and the
condition that prevents review-driven scope expansion. Known correctness,
security, data-integrity and deployment problems remain mandatory; only
non-blocking new capabilities and optional refactoring may be deferred.

The earlier statement that Wave 5 final agents were running is superseded: no
such gate was launched. Exact recovery action is a read-only classification of
the remaining P1/P2 register against the frozen release criteria, followed by
recording one finite blocker list before any further product edit.

### 2026-08-28 — release-gap triage frozen

`RELEASE_GAP_TRIAGE.md` classifies every former P1/P2 item from current source
evidence. Fragment password capabilities, resilient Admin auth states and the
documented single Admin role are complete. Component splitting and route/menu
deduplication have no demonstrated correctness defect and are retained as
later maintainability work.

Seven mandatory bounded slices remain: R1 runtime configuration, R2 session
lifecycle/retention, R3 observability, R4 frontend foundation, R5 deployment,
R6 release QA and R7 documentation/final gate. The list is frozen; new blockers
require a concrete failed criterion or demonstrated security/operations issue.

Billing was used only as a read-only principle source. Its query/provider,
request-correlation, idle-session, bounded-pool and strict-type patterns are
relevant; its domain code and legacy deployment/settings files will not be
copied.

Exact recovery action: implement only R1, then stop production edits and obtain
an independent focused test/review result before starting R2.

### 2026-08-28 — R1 implementation checkpoint

Implemented without changing identity ownership, password hashing or Unit of
Work boundaries:

- `infrastructure/security/password_policy.py` is the single Backend rule for
  all new/replacement Admin and Client passwords;
- every Admin runtime/operator and Client auth/IAM/management mutation maps a
  policy violation to its existing stable error before hashing or mutation;
- Admin and Client Portal new-password forms project the same rule and have
  focused boundary tests;
- settings now bound pool size, overflow, acquisition, connect and PostgreSQL
  statement deadlines;
- API, password worker, Admin/Client operator CLIs and TOTP rotation use the
  shared engine factory; tests and one-shot adapters select `NullPool` without
  losing deadlines;
- `.env.example`, persistence/security architecture and local runbook describe
  the exact settings and authority boundary.

No implementation-side test result is claimed. Exact recovery action: keep the
tree stable and obtain one independent R1 Ruff/Backend/frontend focused gate.

### 2026-08-28 — R1 independent findings and bounded correction

The first independent release pass confirmed both portal lint/build surfaces
and all but one Backend check. It withheld acceptance for an import-order issue
and a pooled-engine test that inherited the suite's forced `app_env=test`, so
the test selected `NullPool` instead of the production pool it intended to
inspect.

The independent security/operations pass confirmed the central policy and
legacy-login compatibility, then identified three release-relevant boundary
gaps: Admin request schemas duplicated policy length constraints and exposed
password/token fields through model `repr`; Client operator CLI lacked an
exact production environment mapping and database-URL preflight; password
worker `run-once` did not explicitly choose its one-shot pool behavior.

One bounded correction now:

- keeps only a transport-size cap in Admin schemas, leaving composition and
  policy bounds to the shared application policy and its stable errors;
- marks Admin login/setup/reset/create password and token inputs `repr=False`
  and adds adversarial request-model regressions;
- maps Client CLI `prod` exactly to `.env.prod`, validates a complete
  `postgresql+asyncpg` URL before engine creation and always uses a disposable
  one-shot engine;
- makes password-worker `run-once` explicitly non-pooled while supervised
  `run` retains the centrally bounded runtime pool;
- fixes the pooled-engine test to request `app_env=dev` explicitly and fixes
  import ordering.

No corrected test result is claimed yet. Exact recovery action: hold the source
tree stable and rerun fresh independent R1 release and security/operations
checks. R1 may be accepted only with both `R1_CORRECTED_RELEASE_PASS` and
`R1_CORRECTED_SECURITY_PASS`; do not begin R2 before both markers exist.

### 2026-08-28 — R1 second independent findings and final bounded correction

The corrected release and security/operations agents both withheld acceptance.
They agreed that six Backend failures came solely from new engine-wiring tests
constructing intentionally incomplete production settings; production
fail-closed validation was behaving correctly. Ruff also rejected one constant
attribute `getattr` in a new schema test. Both test defects are corrected
without changing production settings.

The security review found one remaining product boundary defect: Platform
Admin CLI duplicated the shared policy's 256-character/control checks, so some
invalid candidates never reached the application service and its stable
`platform_admin_password_policy_failed` error. The CLI now enforces only an
independent 1024-character transport bound and one-line input framing. The
shared application policy remains the sole owner of the 8–256/composition/
control-character decision, with regressions proving invalid candidates cause
no hash or repository mutation.

Incorrect `DB_*` abbreviations, stale Client CLI dev/test-only wording and two
pre-R1 evidence cells in the release matrix were reconciled with current code.

No final result is claimed. Exact recovery action: keep the tree frozen and
obtain one final independent R1 release rerun plus one final independent R1
security/operations rerun. Do not begin R2 unless both return their exact PASS
markers without waiver.

### 2026-08-28 — R1 independently accepted

The final corrected tree passed both required independent gates without a
waiver:

- `R1_CORRECTED_RELEASE_PASS`: Backend Ruff and `430/430` focused tests; Admin
  `325/325` plus lint/build; Client `80/80` plus lint/build; scoped diff check;
- `R1_CORRECTED_SECURITY_PASS`: Backend security/config `498/498`, both UI
  projections, adversarial policy/repr/URL/engine/worker probes, runtime
  side-engine separation, documentation scan and `21/21` local links.

R1 is complete. Exact recovery action: begin only R2 from the frozen release
matrix. Preserve the shared Auth Hub ownership and existing transaction
boundaries while adding idle expiry, bounded revocation reasons and an
idempotent temporary-auth pruning operator command; obtain independent
unit/PostgreSQL/migration and security/operations acceptance before R3.

### 2026-08-28 — R2 implementation checkpoint

R2 is implemented on the existing shared session ownership; no separate Admin
or Client session subsystem was introduced:

- `0015_session_lifecycle` adds required `idle_expires_at`, required
  `last_seen_at`, paired `revoked_at`/`revocation_reason` and supporting indexes;
  existing sessions retain their former absolute deadline and historical
  revoked rows receive the migration-only `legacy_revoked` reason;
- the password-token/outbox FK becomes `ON DELETE SET NULL`, preserving
  terminal delivery history while non-terminal outbox rows block token pruning;
- Admin and Client current-principal, refresh and session-list paths reject
  absolute and idle expiry identically; a successful refresh advances only the
  idle deadline and never extends the original absolute deadline;
- logout, logout-all, manual/lifecycle revocation, password replacement, TOTP
  reset and refresh reuse persist one shared typed reason code;
- `scripts/auth_retention_cli.py` has explicit environment and dry-run/apply
  modes, exact-head and URL preflight, database-time cutoff, count-only output,
  per-transaction batch bounds, an invocation bound and idempotent concurrent
  `SKIP LOCKED` behavior;
- Backend/API/Admin/Client projections now expose real last-seen, idle and
  absolute deadlines; focused migration, concurrency, reason, pruning and
  operator-safety regressions plus the production operations guide were added.

No tests or checks were run by the implementation agent, in accordance with
the independent-verification rule. Exact recovery action: keep R2 source and
documentation frozen, run the independent release/PostgreSQL/Alembic agent and
the independent session-security/retention-operations agent, then perform only
one bounded correction if either reports a concrete release blocker. Do not
start R3 before both gates pass without waiver.

### 2026-08-28 — R2 first independent findings and bounded correction

The independent release agent passed `488` focused unit/API/CLI tests, `75`
focused PostgreSQL/migration tests, lock/head/fresh-migration checks, Admin
`325` tests plus lint/build, Client `80` tests plus lint/build, diff hygiene and
resource cleanup. It withheld acceptance for one Ruff import-order finding and
four failures in the old Client-contour migration suite.

All four failures had one test-fixture cause: two raw SQL session helpers still
inserted the pre-0015 column set and therefore violated the new required
`last_seen_at`/`idle_expires_at` fields. The bounded correction updates every
raw session insert in that migration test to the current lifecycle contract,
removes the extra import-block separator and asserts that the real concurrent
refresh loser persists `refresh_reuse`.

Production code and schema behavior were not changed. Exact recovery action:
rerun the independent release gate over the corrected test tree. Only after it
passes, run the separate security/operations gate; do not start R3.

### 2026-08-28 — R2 independent release gate passed

The same test-fixture correction was completed with an explicit switch between
the pre-0015 and current session insert contracts. The independent corrected
rerun passed as `R2_INDEPENDENT_RELEASE_PASS` without a skip or waiver:

- Ruff and Poetry lock PASS;
- Client-contour historical migration suite `5/5`;
- focused R2 unit/API/CLI `488/488`;
- focused PostgreSQL/Alembic/affected suites `75/75`;
- full Backend `771/771`;
- singleton head, fresh `0001` through `0015`, current/check, populated
  `0014` to `0015` and downgrade scenarios PASS;
- Admin `325/325` and Client `80/80`, with both lint/build gates PASS;
- diff hygiene PASS and zero residual disposable PostgreSQL databases.

One initial manual command omitted the mandatory migration-environment variable
and was correctly rejected; the corrected explicit `dev` invocation passed.
This was command setup evidence, not a product defect. Exact recovery action:
run the separate R2 session-security/retention-operations agent over the frozen
tree. Do not accept R2 or start R3 before its explicit PASS marker.

### 2026-08-28 — R2 independently accepted

The separate security/operations gate passed as
`R2_INDEPENDENT_SECURITY_PASS` without a skip or waiver:

- Backend security/settings/service/repository/CLI/API `439/439`;
- independent PostgreSQL/migration `25/25` and zero residual databases;
- Admin session projection `21/21`, Client session projection `11/11`;
- Ruff, invalid URL/environment preflight, one-shot `NullPool`, fixed safe
  error/output, dry-run non-mutation, exact-head and bounded-loop probes PASS;
- identical contour enforcement, fixed absolute/sliding idle lifecycle, CAS and
  reuse behavior, typed reason writes, 0015 migration/FK behavior, safe
  eligibility, concurrent pruning and outbox preservation confirmed;
- configuration/documentation/current-head scans and `23/23` links PASS.

Together with `R2_INDEPENDENT_RELEASE_PASS`, R2 is complete. There is no active
verification loop and no known R2 defect. Exact recovery action: begin only R3
from the frozen matrix—structured redacted logging and bounded operational
metrics—then stop for its own two independent gates before R4.

### 2026-08-28 — R3 implementation checkpoint

R3 is implemented as an infrastructure concern without changing identity,
authorization, application-service or transaction ownership:

- the HTTP middleware records a bounded surface, normalized method, status and
  capped duration, and emits a JSON completion event correlated by the existing
  validated/generated request ID; it never serializes a raw path, query,
  header, cookie, body or exception;
- unhandled Portal failures retain the safe response contract and now emit a
  fixed structured failure event; readiness emits only its bounded reason;
- the no-store `/api/v1/metrics` route exports bounded Prometheus HTTP,
  committed authentication-security and dependency-readiness series and is
  excluded from OpenAPI;
- security outcome counters are queued with sanitized audit facts and published
  only on the outer database commit. Rollback and savepoint rollback discard
  pending outcomes;
- the password-delivery process records bounded batch/message counters and
  emits aggregate JSON events. Documentation states that its registry belongs
  to the separate worker process and that cross-process monitoring must collect
  those safe batch events rather than mistake API-process counters for worker
  state;
- `OTC_LOG_LEVEL` is bounded and production rejects DEBUG;
  architecture, API index, runbook, environment example and focused/adversarial
  contract tests are synchronized;
- a static implementation review caught and corrected category precedence so
  `password_delivery.*` cannot be mislabeled as a general password event, and
  added a nested-transaction regression to prevent SAVEPOINT release from being
  treated as durable commit.

No tests or checks were run by the implementation agent. Exact recovery action:
freeze the R3 code/docs and run two independent agents: (1) release regression
for Ruff/lock/focused and full Backend plus both existing portal regressions;
(2) security/operations adversarial review for redaction, bounded cardinality,
commit/rollback behavior, readiness/worker signals and documentation. R4 is not
authorized until both gates return explicit PASS markers without waiver.

### 2026-08-28 — R3 independent findings and bounded corrections

The first independent release gate passed the lock, focused `265`, PostgreSQL
`3`, full Backend `783`, Admin `325`, Client `80`, both lint/build gates,
runtime/OpenAPI inspection, diff hygiene and database cleanup. It withheld PASS
only because Ruff found one unused response assignment in the new observability
test. Removing that assignment changed no behavior; the corrected rerun passed
as `R3_INDEPENDENT_RELEASE_PASS` with Ruff, the focused `7/7` observability tests
and diff hygiene clean.

The separate security/operations gate passed Ruff, `388` focused Backend tests,
`20` PostgreSQL delivery/audit tests, all five structured event probes across
twelve secret-marker classes, a 4,000-input bounded-cardinality probe, durable
commit/rollback/SAVEPOINT behavior, `26/26` links and database cleanup. It
withheld acceptance for two concrete blockers:

- the root README still claimed the already implemented SMTP worker was absent;
- an unexpected worker exception could cross the top-level process boundary as
  a traceback containing provider/message data.

The bounded correction reconciles the README, converts unexpected batch
failures to one fixed safe application exception, and adds a final CLI process
boundary that emits only `error_code=internal_error`. Tests now require both
the runner exception and stderr mapping to exclude the original marker; the
operations contract and worker guide state the same rule.

No corrected result is claimed. Exact recovery action: rerun the independent
R3 release gate over Ruff and affected delivery/worker/observability regressions,
then rerun the independent adversarial security/operations gate. Do not accept
R3 or begin R4 until both corrected markers pass without waiver.

### 2026-08-28 — R3 independently accepted

Both corrected independent gates passed without skip or waiver:

- `R3_CORRECTED_RELEASE_PASS`: Ruff, Poetry lock, `46/46` affected
  delivery/worker/observability/security tests, full Backend `785/785`, scoped
  diff hygiene and zero leaked PostgreSQL databases; unchanged frontend source
  retains the immediately preceding Admin `325/325` and Client `80/80`
  test/lint/build evidence;
- `R3_CORRECTED_SECURITY_PASS`: exact unexpected-exception subprocess output,
  one safe structured batch-failure event, bounded failure metric, `390/390`
  focused tests, `20/20` PostgreSQL delivery/audit tests, Ruff, redaction,
  production log-level, durable commit/rollback/SAVEPOINT, readiness and
  no-store/OpenAPI-exclusion checks, 4,000 attacker inputs collapsed to nine
  bounded samples, `26/26` links and zero residual databases.

R3 is complete and there is no active verification loop. Exact recovery action:
begin only R4 from the frozen matrix. Preserve current route/product behavior
while adding per-portal query/cancellation ownership, fail-fast environment and
request metadata, bounded frontend diagnostics/error boundaries, complete typed
Client copy and an accessible shared confirmation-dialog primitive. Stop for
two independent R4 gates before R5.

### 2026-08-28 — R4 implementation checkpoint; independent verification pending

The bounded R4 frontend-foundation implementation is complete as a candidate:

- Admin and Client provider roots each own one stable TanStack Query client;
  current Admin lists/details/sessions/TOTP and Client sessions/TOTP status use
  namespaced keys and query-owned `AbortSignal` cancellation;
- both auth boundaries clear all portal-scoped private server state on logout,
  confirmed unauthorized state and authenticated user identity change. Client
  TOTP provisioning material remains component-local and never enters shared
  cache;
- both runtimes fail before application use on malformed API origins, timeouts
  or release identifiers. Requests carry a canonical UUID request ID, supported
  locale and bounded application version; hostile supplied IDs are replaced;
- both apps have localized application error boundaries and fixed-schema
  diagnostics which accept no error/message/stack/URL input;
- Client Portal UI copy is owned by a complete typed English/Russian catalog.
  Settings session commands and TOTP disable share the tested modal primitive
  with labelling, focus containment, Escape/pending policy and focus restore;
- architecture, backend-boundary, testing, environment and production-status
  documentation now records these invariants. Product routes and capability
  scope are unchanged.

Focused regression additions cover strict env rejection, metadata replacement,
query cancellation, private-cache clearing, error-boundary/diagnostic safety and
dialog accessibility. No verification result is claimed by the implementation
agent and R4 is not accepted yet.

Exact recovery action: run an independent R4 release gate for both portals
(focused and full tests, all four changed-slice coverage metrics, lint, builds,
package-lock integrity and scoped diff hygiene), plus a separate adversarial
security/accessibility gate for cache isolation/cancellation, env and metadata
inputs, diagnostics redaction, typed copy and modal keyboard/focus behavior. A
failure authorizes only a bounded correction of the demonstrated R4 defect and
rerun of the affected gate. Do not begin R5 until both gates report explicit
PASS without skip or waiver.

### 2026-08-28 — R4 first independent findings and bounded correction

Neither first-pass gate accepted R4. The release gate found Admin `14/211`
focused and `14/345` full failures, Client `5/72` focused and `12/104` full
failures, two Admin hook-name lint errors, a Client `String.replaceAll` build
target error, and Admin changed-slice branch coverage at `89.97%`. The separate
security/accessibility gate reproduced exact control-character parser bypasses
and two focus-containment defects. Both gates nevertheless passed dependency
ownership, canonical request metadata, safe diagnostics, cache isolation,
typed locale/contour checks, the Admin build and Client lint.

The bounded correction rejects whitespace/control characters before URL
normalization and accepts only exact decimal timeout strings; makes both modal
primitives focus their explicit field, cancel action or dialog container and
recapture outside focus even when all controls are disabled; passes the real
Admin password input as the requested initial target; replaces unsupported
`replaceAll` interpolation with equivalent `split`/`join`; fixes the two test
hook component names; isolates persisted locale in affected Client tests; wraps
public password-page tests in the real locale provider and reconciles their
anti-enumeration copy with the implemented delivery capability; waits for the
actual asynchronous session/TOTP/focus state; and makes paginated Admin queries
revalidate cached offsets. New regressions cover raw TAB/CR/LF input, zero-action
focus containment, outside-focus recapture, actual password-dialog focus and
catalog interpolation.

No corrected test or coverage result is claimed by the implementation agent.
Exact recovery action: hold this snapshot stable, rerun the independent R4
release gate in full, and rerun the independent adversarial
security/accessibility gate. A remaining failure permits only correction of its
demonstrated R4 cause; R5 remains unauthorized until both explicit PASS markers
exist without skip or waiver.

### 2026-08-29 — R4 independently accepted

The last failure was test-only: the Settings fixture allowed its sessions mock
to succeed during the required private-cache clear on authenticated identity
transition. Keeping the mock rejected until the visible error, then resolving it
immediately before the user's explicit Retry, restored the intended test
contract without changing production code.

Both final independent gates passed without skip or waiver:

- `R4_FINAL_RELEASE_PASS`: Client Settings `4/4`, focused `86/86`, full
  `111/111`, lint/build, and changed-slice coverage statements `98.79%`,
  branches `95.13%`, functions `98.23%`, lines `98.79%`; unchanged Admin
  focused `202/202`, full `352/352`, lint/build and coverage statements
  `95.58%`, branches `90.29%`, functions `94.73%`, lines `95.58%`; both
  dependency/lock gates and scoped diff hygiene passed;
- `R4_FINAL_SECURITY_ACCESSIBILITY_PASS`: independent raw environment,
  metadata, cache isolation/cancellation, diagnostics redaction, typed catalog
  and modal focus/keyboard evidence remained green, with the corrected Client
  full suite at `111/111` and no residual generated artifacts.

R4 is accepted. Exact recovery action: begin only R5 from the frozen matrix.
Create reproducible non-root Backend and immutable Admin/Client static images,
define API and password-worker processes plus the production environment
contract, and provide SPA fallback, health and browser security headers. Stop
for independent image/config/container gates before starting R6.

### 2026-08-29 — R5 implementation checkpoint; independent verification pending

The bounded deployment candidate is implemented:

- exact multi-platform manifest digests pin Python, Node and Nginx base images;
  Poetry/npm lock installs occur only in multi-stage builders;
- one Backend runtime contains application, Alembic and operator/worker scripts,
  runs as UID/GID `10001`, has no development dependency install, populated
  environment or reload server, and exposes a liveness healthcheck;
- Admin and Client builders compile their independent Vite applications, while
  runtime stages contain only `dist/`, the shared Nginx policy and a non-root
  UID/GID `101` process;
- Nginx provides `/health`, SPA fallback and the internal same-origin `/api/`
  route, omits URL/query/Referer/cookie/body data from access logs, and emits
  CSP, HSTS, no-referrer, no-sniff, deny-frame, permissions, COOP and CORP
  headers;
- production Compose references only digest-pinned released application images,
  defines separate API, password-worker and one-shot Alembic processes, mounts
  no source, and applies read-only filesystems, bounded tmpfs, all-capability
  drop and `no-new-privileges`;
- the production environment template intentionally leaves database,
  cryptographic and SMTP values blank so startup fails until the protected
  external configuration is complete;
- the deployment guide records build/publish, secret/config injection,
  migration-first startup, health/header smoke checks, digest-level rollback
  and database recovery order. The reviewed Billing Dockerfile was not copied
  because it contains conflicting stages and unfinished legacy content.

Static artifact regressions cover digest locks, build/runtime separation,
non-root users, absence of `.env`/development servers, process commands,
hardening settings, SPA/health/security-header policy and fail-closed template
values. No implementation-side test, image build or runtime smoke result is
claimed.

Exact recovery action: hold the R5 snapshot stable. Run one independent
release/deployment gate covering the static tests, Ruff/lock regressions,
Compose rendering and all three image builds, plus a separate adversarial
container gate that inspects runtime users/filesystems/capabilities, secret
absence, API/worker process separation, static health/SPA/proxy/header behavior
and cleanup. Correct only a demonstrated R5 defect and rerun its affected gate.
Do not begin R6 until both explicit PASS markers exist without skip or waiver.

### 2026-08-29 — R5 first independent findings and bounded correction

The release/deployment gate built all three images and passed deployment tests
`5/5`, Poetry lock, Compose rendering, PostgreSQL migrations `0001→0015`, API
liveness/readiness, both SPA health/fallback/proxy/header checks, the worker
run-once and continuous commands, safe access logs and complete cleanup. It
withheld acceptance because Ruff found one import-block blank line and the
Backend virtualenv had been created at `/build/.venv` then copied to
`/app/.venv`, leaving `uvicorn` and `alembic` shebangs pointing at a path absent
from the runtime image.

The adversarial container gate independently passed effective UID/GID,
`CapEff=0`, `NoNewPrivs=1`, read-only root filesystems, bounded hardened tmpfs,
runtime secret/tool/source absence, portal health/fallback/proxy and headers on
success/error responses, base-manifest validity, `59/59` local links and full
cleanup. It confirmed the virtualenv defect and demonstrated two further
blockers: tag-only application images satisfied the non-empty Compose variables,
and Nginx's standard denied-dotfile error record exposed the full hostile query
and Referer even though the custom access format was safe.

The bounded correction removes the Ruff-only blank line, creates the dependency
virtualenv directly at its final `/app/.venv` path so all console scripts remain
relocatable by identity, and makes readiness—not only liveness—the Backend image
health contract. Compose now constructs each reference from a required registry
repository plus the literal `@sha256:` and a required digest, so a tag alone can
never render a deployable reference. Nginx returns a quiet `404` for dotfiles
and emits only process-critical errors; standard request errors are intentionally
suppressed because they include raw attacker-controlled URI/Referer data, while
bounded health, metrics and application events retain operational detection.
Static regressions and the deployment guide now assert/document these exact
invariants.

No corrected result is claimed. Exact recovery action: hold this snapshot
stable and rerun the full independent R5 release/deployment gate and independent
adversarial container/config gate. Rebuild the Backend image rather than using
the earlier diagnostic `python -m` override, prove default API/Alembic commands,
and probe aggregate access plus error logs for all hostile markers. R6 remains
unauthorized until both corrected markers pass without skip or waiver.

### 2026-08-29 — R5 independently accepted

Both corrected independent gates passed without skip or waiver:

- `R5_CORRECTED_RELEASE_DEPLOYMENT_PASS`: deployment tests `5/5`, Ruff and
  Poetry lock; three root-context image builds; direct `/app/.venv` Uvicorn and
  Alembic console scripts; fresh migrations `0001→0015`; default API readiness;
  exact worker commands; both static health/SPA/proxy/header contracts; safe
  logs, clean diff and complete resource cleanup;
- `R5_CORRECTED_SECURITY_CONTAINER_PASS`: tag-only configuration rejected,
  every rendered image reference structurally digest-pinned, invalid digest
  rejected before container creation, effective non-root/read-only/tmpfs/
  `CapEff=0`/`NoNewPrivs=1` controls on all runtimes, no populated secrets or
  development/source tooling, fail-closed worker template behavior, sixteen
  live plus two upstream-error response probes with all eight headers, raw and
  encoded dotfile denial, zero hostile markers in aggregate stdout/stderr,
  `77/77` documentation links and zero residual test resources.

R5 is accepted. Exact recovery action: begin only R6 from the frozen matrix.
Add deterministic browser acceptance for the existing critical Admin and
Client flows, automated keyboard/focus/accessibility checks, Backend type and
coverage policy, Admin four-metric 90% thresholds, dependency/deployment checks,
and one bounded orchestration entrypoint whose cleanup executes on every exit.
Stop for independent R6 gates before starting R7.

### 2026-08-29 — R6 implementation checkpoint

Implemented without changing the frozen product routes or commands:

- Backend full branch coverage now fails below 90%; the final gate also owns a
  strict MyPy pass over application and operator-script code;
- Admin and Client both enforce 90% floors for statements, branches, functions
  and lines over their configured complete production inventories;
- the locked `qa/` Playwright package serves real Admin/Client production builds
  and drives the critical password/TOTP, protected navigation, account-scoped
  client creation, Client Settings/session and fragment-password journeys;
- Axe WCAG A/AA, focus trap/Escape/restoration and browser-storage security are
  executable assertions with no disabled accessibility rule;
- `scripts/release_qa.sh` composes Backend, portal, dependency, production
  Compose, three-image and browser gates under unique image/temp names;
- both orchestration scripts trap normal, failure and signal exits, terminate
  preview processes, remove only exact disposable images/paths and refuse an
  unexpected cleanup target;
- static tests and `docs/development/release-qa.md` preserve the gate contract
  and exact recovery procedure.

Dependency lock preparation and the pinned Playwright Chromium runtime are
present, but are not acceptance evidence. No implementation-side test result is
claimed. Exact recovery action: keep R6 frozen and wait for the independent
release and security/accessibility/cleanup gates. Fix only their concrete
findings; R7 must not begin before both explicit PASS markers.

### 2026-08-29 — R6 first release-gate finding corrected

The first independent complete runner reached Backend coverage successfully:
`795/795`, no skips/xfails, branch coverage `92.74%` against the 90% floor and
the new release-QA contract `5/5`. It then stopped correctly at Ruff `I001` in
that new static contract, before MyPy and all later stages. The exact Ruff diff
removed one extra blank line after the imports; no product code or policy was
changed. The failed run left zero test databases, QA temp directories,
preview/Playwright processes, QA images, containers or generated artifacts.

Exact recovery action: rerun the full independent release gate from its first
step and keep the separate security/accessibility/cleanup agent running. R6 is
not accepted until both final PASS markers exist.

### 2026-08-29 — R6 browser/security findings corrected

The first independent security/browser gate passed Client `3/3`, QA TypeScript,
test-inventory, no-skip/no-Axe-waiver review and both full-failure and injected
occupied-port cleanup. It rejected R6 for four concrete reasons:

- the Admin password label matched both its input and visibility button, so
  Admin `0/2` scenarios never reached TOTP/protected/Axe states;
- controlled API responses did not issue a CSRF cookie and mutation handlers
  did not require the real interceptor's `X-CSRF-Token`;
- retained failure screenshots/traces and source-context literals could expose
  capability URLs and entered passwords before cleanup;
- URL/local/session assertions did not cover every password, TOTP code and
  capability.

The correction changes only the QA contour. It selects the stable Admin input,
generates passwords/TOTP challenges/capabilities at runtime, uses safe boolean
body predicates, issues contour-specific CSRF cookies and rejects protected
mutations without the exact header. Screenshots, traces and video are all off,
and every sensitive runtime value is checked against URL and browser storage.
The static contract and release-QA guide now preserve these invariants.

No corrected result is claimed. Exact recovery action: rerun both independent
R6 gates from the start, including adversarial artifact-content and success/
failure cleanup checks. R7 remains blocked.

The corrected security rerun stopped before Playwright because QA inherits the
project's older TypeScript target and `String.replaceAll` requires ES2021. Both
portal builds completed, but QA TypeScript returned `TS2550`; the runner still
left zero preview processes, listeners, temporary directories and artifacts.
The exact compatibility fix replaces `replaceAll('-', '')` with the equivalent
global regular expression and does not change generated password semantics.
Both independent R6 gates must restart from the beginning.

The next fresh browser run passed QA TypeScript, all three Client scenarios,
runtime-marker log scanning and failure cleanup. It exposed one remaining
ambiguous Admin email text locator and one real WCAG AA product defect: the
current-admin summary label measured `4.39:1` against its light muted surface,
below the required `4.5:1`. The locator now identifies the semantic Admin link,
and the summary label uses the existing primary text token instead of weakening
Axe or globally changing theme tokens. Both gates must restart from zero; no
corrected PASS is claimed.

All five corrected browser/Axe scenarios and both negative CSRF probes then
passed, with zero runtime markers in the main output and clean success teardown.
The adversarial failure probe nevertheless showed that Playwright 1.62 creates
an automatic `error-context.md` even when trace, screenshot and video are off;
its accessibility snapshot retained an entered password. The QA test fixture
now has an automatic finally-teardown that clears form/storage state and moves
the page to `about:blank` before Playwright's failure snapshot. This uses the
public fixture/page lifecycle instead of patching Playwright internals and must
be independently re-probed before R6 acceptance.

The independent release gate separately passed Backend `795/795`, branch
coverage `92.74%` and Ruff, then exposed `106` strict MyPy errors across `25`
files. The bounded type correction did not narrow the gate or add broad ignores:
it introduced a shared typed SQLAlchemy command-result adapter, explicit
Pydantic and narrow untyped-`asyncpg` integration configuration, literal cookie
and API adapter types, overloads for nullable secret protection, explicit
session-cache ownership, typed CLI/parser/operator boundaries, and complete
TOTP repository/service signatures. Reused CLI variables now represent one
result type per branch.

A fresh independent MyPy inventory reduced the result to three redundant casts
in the TOTP adapter (`3 errors in 1 file`, `118` checked); those obsolete casts
were removed. Exact recovery action: rerun strict MyPy once more, then restart
both complete R6 gates from the first step. No type or R6 PASS is claimed yet.

The next strict MyPy proof passed with `Success: no issues found in 118 source
files`. The corrected secure-browser proof also passed: QA TypeScript, browser/
Axe `5/5`, exact positive CSRF and missing-header `403 csrf_failed` probes `2/2`,
zero markers across injected-failure stdout/stderr/`error-context.md`/artifacts,
and zero success or occupied-port failure residue. Its independent marker is
`R6_SECURE_BROWSER_ARTIFACT_PASS`.

These are focused proofs, not aggregate R6 acceptance. Exact recovery action:
run the complete independent release orchestrator from its first Backend step;
after any correction, require a final fresh security/accessibility/cleanup
marker on the same tree before authorizing R7.

The next complete release runner reached Backend `794 passed, 1 failed` with
branch coverage `92.62%`. The only failure was a stale test fixture: production
`reset_db` now calls the explicit typed `clear_session_factory`, while
`test_management_scripts.py` still monkeypatched the removed dynamic
`get_session_factory.cache_clear` attribute. The fixture now patches the actual
public helper. The failed run left zero databases, processes, temporary paths,
containers, images or generated artifacts. Exact recovery action: restart the
complete release runner from the first step; no partial evidence is promoted.

That rerun passed Backend `795/795` at `92.62%` branch coverage and then stopped
at two Ruff `I001` import-order findings introduced by the typed TOTP changes.
The exact independent Ruff diff only reordered one DTO name and one module
import; behavior is unchanged. Cleanup was again complete. Exact recovery
action remains a full restart, not continuation after Ruff.

The next full runner passed Backend `795/795`, branch coverage `92.62%`, Ruff,
strict MyPy over `118` files, Poetry lock, Alembic singleton head, all three
offline dependency trees and Admin lint. Admin coverage then failed before test
collection because `npm --prefix ... exec` kept Vitest's execution root at the
workspace while its coverage provider belongs to `frontend/node_modules`.
Dependencies were present and version-aligned. The orchestrator now enters each
portal directory and invokes its exact locked local Vitest binary, including the
temporary coverage report path. Client uses the same corrected pattern. Exact
recovery action: restart the whole release runner; later stages remain unproven.

The corrected runner then passed Backend `795/795`, branch coverage `92.62%`,
Ruff, strict MyPy over `118` files, lock/migration/dependency preflights, Admin
lint and all `352/352` Admin tests. Its global Admin coverage correctly rejected
the candidate because branches were `87.50%` and functions `84.84%` despite
statements/lines at `92.88%`. The 90% four-metric policy was not weakened and no
production file was excluded. File-level evidence identified missing behavior
coverage in TOTP enrollment/disable and Admin lifecycle controls. The bounded
candidate adds interaction tests for TOTP normalization, invalid/valid confirm
and disable, retry and QR reissue; Admin block/archive/revoke confirm/cancel,
self/archived/pending restrictions; pending-action routing and forward-compatible
role/status rendering; and Create Admin cancellation. Exact recovery action:
wait for the independent Admin lint/type/full-coverage result. If all four
metrics pass, restart the complete release runner from Backend; R6 and R7 remain
unaccepted until the required aggregate gates pass.

The independent focused admission now passes: Admin ESLint, TypeScript and the
production build; `43/43` files and `374/374` tests; statements/lines `95.01%`
(`6381/6716`), branches `90.09%` (`1410/1565`) and functions `90.50%`
(`343/379`). No `.only`, `.skip`, `.fixme`, inline coverage waiver or production
coverage exclusion exists. Exact recovery action: do not change the tree; wait
for the complete independent aggregate release and security/accessibility/
artifact/cleanup runners now executing from their first steps. If either finds
a concrete defect, correct only that defect and restart both aggregate gates.
R7 remains unauthorized until both fresh aggregate PASS markers exist.

### 2026-08-29 — R6 accepted / R7 started

Both complete independent markers passed on the same tree without skip or
waiver:

- `R6_AGGREGATE_RELEASE_PASS`: `scripts/release_qa.sh` exited `0`; Backend
  `795/795` at `92.62%` branch coverage, Ruff, strict MyPy `118` files, lock,
  singleton head and fresh PostgreSQL `0001→0015`; Admin `374/374` at
  `95.01/90.09/90.50/95.01%`; Client `111/111` at
  `98.74/95.36/98.46/98.74%`; all dependency trees, Compose rendering, three
  production images and Playwright/Axe `5/5` passed.
- `R6_AGGREGATE_SECURITY_PASS`: QA TypeScript and production-build browser
  `5/5`; Axe WCAG A/AA, keyboard/focus/Escape/restore, exact Admin/Client CSRF
  positive and `403 csrf_failed` negative probes, runtime-secret non-retention
  across URL/storage/logs/error-context/artifacts, static security contracts and
  success/injected-failure cleanup all passed.

Both agents reported zero preview/Playwright process, listener, container,
image, disposable database, temporary directory or repository artifact residue.
R6 and Wave 5 are accepted. R7 is now authorized and product behavior remains
frozen. README, architecture, deployment, migration, worker, recovery and
release-QA documents are being reconciled with this evidence.

Exact recovery action: complete only the R7 documentation candidate, then run
the final independent aggregate release gate and a separate documentation/
security/residue review. Do not add new product scope.

### 2026-08-29 — R7 accepted / final handoff

The documentation candidate first passed the independent
`R7_DOC_CANDIDATE_PASS`: the four stale facts were corrected, all `12/12`
recorded package hashes matched, local Markdown links passed `79/79`, static
documentation/release contracts passed `8/8`, singleton head remained
`0015_session_lifecycle`, Pipeline runtime/manifests/imports were zero and diff
hygiene passed.

The frozen tree then passed both final independent gates without waiver:

- `R7_FINAL_RELEASE_PASS`: `scripts/release_qa.sh` exited `0`; Backend
  `795/795`, branch coverage `92.62%`, Ruff, strict MyPy over `118` files, lock,
  singleton head, fresh `0001→0015` and clean Alembic check; Admin `43/43` files,
  `374/374`, S/B/F/L `95.01/90.09/90.50/95.01%`, build `239` modules; Client
  `19/19` files, `111/111`, S/B/F/L `98.74/95.36/98.46/98.74%`, build `174`
  modules; release-QA contracts `5/5`, deployment contracts `5/5`, three images
  and Chromium/Axe `5/5` passed. Required skip/xfail/only/fixme/coverage waivers
  were zero.
- `R7_FINAL_SECURITY_DOCS_PASS`: production-build Playwright/Axe `5/5`; WCAG
  A/AA, TOTP/protected/account-scoped/keyboard/logout/fragment flows; exact
  positive CSRF and missing-header `403 csrf_failed` probes `2/2`; zero runtime
  secret markers across URL/storage/stdout/stderr/`.last-run.json`/
  `error-context.md`; QA TypeScript and no-bypass/import checks; `64` Markdown
  files, links `79/79`, static contracts `8/8`, hashes `12/12`, head `0015`,
  Pipeline runtime/manifests/imports zero and diff hygiene all passed.

Both final agents reported zero disposable databases, containers, QA images,
listeners/processes, temporary directories and generated repository artifacts
after success and injected-failure paths. PR-06 and R7 are complete. The two
remaining organization proposals in `RELEASE_GAP_TRIAGE.md` are non-blocking
future refactors; business modules such as requests, files, conversations and
finance require a new product brief.

Final recovery/handoff action: no further change is required for this release
candidate. Use `bash scripts/release_qa.sh` to reproduce repository acceptance.
For an actual production environment, follow
`docs/deployment/production-deployment.md` and record immutable digests,
vulnerability-policy output, protected configuration, migration, restore and
rollback evidence.

### 2026-08-29 — real local browser acceptance started

The release candidate is now running against the user-provided local
PostgreSQL database `portal_t`: the dev configuration files are local/ignored
and mode `0600`, migrations reached the singleton head
`0015_session_lifecycle`, and Backend/Admin/Client listeners are live on
`8011/5173/5174`. Independent preflight and post-migration checks passed.

The durable plan and per-function recovery state are in
`BROWSER_FUNCTIONAL_MATRIX.md`. Checkpoint `CP-0` is complete and `CP-1` is in
progress. The supported audited Platform Admin CLI created the dedicated active
test identity `browser.qa.admin.20260829@example.test`; its generated password
was entered through the masked TTY and is not persisted in the repository or
documentation.

Primary in-app Browser observations so far:

- anonymous Admin and Client protected routes redirect to their Login pages;
- all public setup/reset aliases render and scrub fake setup/reset fragments;
- both not-found routes are accessible and safe;
- Admin login validation, mobile width and EN/ES/RU/ZH public rendering pass;
- Client public mobile/tablet rendering and native invalid-email blocking pass.

The Client dev console exposed the two React Router v7 transition/splat future
warnings. `client-portal/src/app/App.tsx` now passes the same typed future
configuration already used by Admin. A fresh Client tab has zero warnings;
independent lint/type/test/build verification is pending before this correction
is accepted.

Both requested independent Browser agents were blocked before any interaction:
their Browser registries were empty. They changed neither code nor database.
The root Browser is available, so the primary real-UI pass continues, but a true
independent Browser rerun remains `BLOCKED_ENV` and must not be reported as
`PASS`. Exact recovery action: continue with authenticated `CP-2`; if the test
credential is unavailable after interruption, use the supported Platform Admin
CLI `set-password` command for this test identity and never put a password in
argv, files or documentation.

### 2026-08-29 — real Browser CP-1..CP-4 complete / CP-5 gated finals

The primary in-app Browser completed the public, Admin authentication/settings,
Admin management foundation and Client authentication/settings contours against
the real `portal_t` database. Synthetic state now contains a primary and
secondary Platform Admin plus one Client Account with account-scoped
`client_admin` and `client_user` identities. No password, TOTP seed/code or
capability was persisted in this worklog.

Observed end-to-end PASS evidence includes Admin and Client password/TOTP login,
enrollment/invalid/current-code/disable, destination restoration, settings and
preference reload, current-session rendering, normal/logout-all flows, account
and user creation, user/account block-unblock, user/account session revocation,
Admin-side Client TOTP reset, safe invalid/not-found responses, console hygiene,
dialog focus behavior, and protected 360/768 px rendering. The current per-row
state is authoritative in `BROWSER_FUNCTIONAL_MATRIX.md`.

Four real integration defects were corrected without weakening the contracts:

- Admin Login now preserves the protected route when authenticated bootstrap
  wins the Login render race; its regression test uses real route unmounting.
- Admin authentication returns and renders the authoritative updated
  `last_login_at` value instead of a hard-coded empty value.
- Client TOTP login returns the retryable `totp_code_invalid` contract before
  the attempt threshold, preserving the live challenge; exhaustion remains
  terminal.
- The missing Admin `common.back` key and accessible live-feedback roles were
  completed in all supported locales/components; Client Router future warnings
  were removed with typed configuration.

Independent corrected-tree verification passed: Backend Ruff, strict MyPy over
118 files and `795/795` tests at `92.62%` branch coverage; Admin lint,
`375/375` tests at S/L `94.99%`, B `90.06%`, F `90.52%` and a 239-module
production build; Client lint, `111/111` tests at S/L `98.75%`, B `95.18%`, F
`98.46%` and a 174-module production build. The fresh independent corrected-tree
production Browser security gate also passed: Playwright/Axe `5/5`, zero WCAG
2/2.1 A/AA violations, both contours' keyboard/focus contracts, two exact CSRF
assertions and eight runtime-secret storage/URL checks; no exclusions, waivers,
processes, listeners or generated artifact residue remained.

Current recovery marker is `REAL_BROWSER_CP5_SENSITIVE_FINALS_BLOCKED`. Resume
with read-only verification of the final independent security gate, then
execute only the explicitly approved final actions: synthetic Client password
replacement, secondary Admin block/archive, Client User archive and Client
Account archive. The Browser safety contract requires user hand-off for final
password submit and action-time authorization for destructive/access-changing
confirmations. Non-current session revocation and independent in-app Browser
replay remain `BLOCKED_ENV` because no second isolated Browser backend is
exposed. Email delivery also remains `BLOCKED_ENV` in the intentionally
provider-disabled local profile.

### 2026-08-29 — safe CP-5/CP-6 extension

The remaining non-destructive Browser scenarios were extended without touching
the gated archive/password finals. Admin TOTP reissue and component-state
cleanup passed. Duplicate Admin creation failed safely; its visual API error was
not initially announced, so `CreateAdminForm` now exposes it as `role="alert"`
with a regression assertion and real Browser confirmation.

Client Account weak/mismatch/duplicate validation exposed the same semantic
gap. `CreateClientAccountForm` and `AddClientUserForm` now track each touched
field independently, announce field and submit errors, and reset secret-field
validation state when secret values are cleared. This avoids both silent errors
and misleading empty-password warnings after a failed remote submit. Focused
`ClientsUi` QA passes `13/13`; the corrected duplicate UI shows exactly one safe
alert after its password fields are cleared.

A second synthetic Client Account was created through the real Admin UI solely
for account-isolation proof. Its Admin detail excluded the first account's
users; its Client login exposed only its own distinct account ID. The test
session was logged out and its generated password was discarded from Browser
memory. Oversized account/user offsets canonicalized once to zero and remained
stable.

Finally, Backend was stopped in a controlled window. Both protected portals
rendered accessible fail-closed retry states without protected content. Backend
was restarted on `127.0.0.1:8011`; Admin recovered the authoritative detail and
the anonymous Client contour recovered safely to Login. Current Backend runtime
session is `38492`. Exact recovery action remains the gated final actions plus a
fresh independent Admin full gate and production Browser/Axe run after the last
Client-form semantic correction.

The final independent UI candidate gate has now passed: Admin lint, `375/375`
tests at S/L `95.04%`, B `90.36%`, F `90.67%`, 239-module production build;
production Browser Playwright/Axe `5/5` with zero WCAG A/AA violations and clean
keyboard/focus, CSRF and runtime-secret checks. No preview process, listener,
temporary directory or generated repository artifact remained.

Current marker is `REAL_BROWSER_WAITING_USER_FINAL_ACTIONS`. No code defect is
open. Remaining executable P0 rows are intentionally gated: user-performed
synthetic Client password replacement, synthetic secondary Admin block/archive,
synthetic member archive, and both synthetic Client Account archives. Separate
session revocation, email delivery, exact post-command transport failure and the
last protected ES/ZH exact-width replay are recorded as environment limitations,
not silently accepted.

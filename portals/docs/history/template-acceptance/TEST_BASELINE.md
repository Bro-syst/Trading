# Historical product test baseline

Recorded: `2026-08-28`

Status: `historical_results_superseded_by_final_r7_acceptance`

## Interpretation

These results preserve previously reproduced product checkpoints while the old
development records are removed. They are not the current release verdict; the
current independent aggregate evidence is recorded below and in `WORKLOG.md`.

## Current independent aggregate evidence

On `2026-08-29`, `R6_AGGREGATE_RELEASE_PASS` and
`R6_AGGREGATE_SECURITY_PASS` accepted the same tree without skip or waiver:
Backend `795/795` with `92.62%` branch coverage; Admin `374/374` with S/B/F/L
`95.01/90.09/90.50/95.01%`; Client `111/111` with
`98.74/95.36/98.46/98.74%`; browser/Axe `5/5`; strict types/lint/locks;
PostgreSQL migration `0001→0015`; three production images; exact CSRF,
secret-retention and cleanup probes.

The documentation-reconciled final snapshot then passed
`R7_FINAL_RELEASE_PASS` and `R7_FINAL_SECURITY_DOCS_PASS` with the same product
counts and thresholds, documentation/static contracts, links/hashes, security
probes and zero-residue requirements. `WORKLOG.md` is the final evidence record.

## Independently reviewed Backend and Admin checkpoints

| Review identifier | Main reproduced results | Coverage facts |
| --- | --- | --- |
| `cpf001-REVIEW-S1-code-r3` | Backend final gate `63/63`; Admin `74/74`; Ruff, lock, Alembic, Admin lint/build passed | existing Admin whole S/B/F/L `72.66/75.07/70.83/72.66%`; no changed production frontend slice |
| `cpf001-REVIEW-S2-code-r4` | focused `141/141`; PostgreSQL `5/5`; Backend final gate `176/176` | selected statements/lines `430/432 = 99.54%`; branches `94/96 = 97.92%`; changed executable lines `143/143` |
| `cpf001-REVIEW-S3-code-r3` | targeted `78/78`; PostgreSQL repository `25/25`; Backend final gate `254/254` | Client IAM `442/447 = 98.88%`; service `221/221`; repository lines `113/118 = 95.76%`; CLI `149/160 = 93.13%` |
| `cpf001-REVIEW-S4-code-r2` | targeted `95/95`; connected Client auth selection `86/86`; security regressions `73/73`; Backend final gate `341/341` | focused statements/lines `590/601 = 98.17%`; auth service `97.54%` lines; repository `97.44%`; refresh adapter `97.92%`; Client API `100%` |
| `cpf001-REVIEW-S5-code-r3` | targeted `62/62`; PostgreSQL `6/6`; connected S4 `86/86`; Admin/shared `89/89`; Backend final gate `392/392` | TOTP slice lines `382/397 = 96.22%`; shared TOTP `100%`; service `95.59%`; repository `96.15%` |
| `cpf001-REVIEW-S6-code-r3` | docs `5/5`; affected `88/88`; targeted `80/80`; PostgreSQL `9/9`; predecessor `289/289`; Backend final gate `470/470` | S6 slice `139/139`, `97.65%` branch-aware; bugfix slice `92/92`, `95.32%`; whole Backend `91%` |
| `cpf001-REVIEW-S7-code-r4` | affected `270/270`; historical targeted `191/191`; historical regression `151/151`; hostile-selected `30`; full Admin `295/295`; lint/build passed | selected S/B/F/L `98.89/92.78/97.91/98.89%`; whole Admin `92.69/86.42/84.48/92.69%` |

All listed reviews ended green without a coverage waiver. Their counts are
useful regression anchors, not guarantees about the current tree.

## Client Portal implementation checkpoint

The standalone Client Portal recorded:

| Command/scope | Historical result |
| --- | --- |
| focused auth/API/router/pages/Settings/security selection | `64/64` passed |
| full Client Portal suite | `14` files, `70/70` passed |
| production coverage S/B/F/L | `98.78/94.81/99.10/98.78%` |
| Client Portal lint | passed with zero errors/warnings |
| Client Portal production build | passed; `122` modules transformed |
| Backend Client auth/TOTP regression selection | `136/136` passed |
| Admin Portal regression | `37` files, `295/295` passed; lint/build passed |

Every executable Client Portal production file was reported at or above 90% in
all four metrics. Auth/security line coverage ranged from 95% to 100%. The
dependency audit reported no high/critical production advisories at the
configured threshold; two moderate React Router advisories remained for a
future breaking upgrade.

These historical Client Portal results were recorded by implementation work;
their required independent reproduction is now superseded by the current R6
aggregate evidence at the top of this document.

## Wave 4 independent acceptance evidence

Two independent agents accepted the final corrected tree without waivers:

| Scope | Current implementation-side result |
| --- | --- |
| full Backend against local PostgreSQL | `697/697` passed |
| focused password delivery and cleanup | `29/29` passed |
| Ruff | passed |
| Poetry lock validation | passed |
| singleton migration head | `0015_session_lifecycle` |

The release marker is `WAVE4_CORRECTED_RELEASE_PASS`; the separate crypto,
SMTP, redaction, settings and documentation marker is
`WAVE4_CORRECTED_SECURITY_OPS_PASS`. Fresh/populated migration checks and
before/after disposable-resource queries also passed.

## Component reproduction commands

The authoritative complete command is `bash scripts/release_qa.sh` from the
workspace root. The commands below are useful for bounded component diagnosis;
they do not replace the complete independent release and security gates.

### Backend

From `backend`:

```bash
poetry run ruff check .
poetry check --lock
poetry run alembic heads
poetry run alembic check
bash scripts/final_gate.sh
```

Also run focused Client identity/auth/TOTP/Admin-management/CLI coverage,
disposable PostgreSQL migration and concurrency tests, OpenAPI contract checks,
bidirectional contour isolation, secret-redaction and production-settings tests.

### Admin Portal

From `frontend`:

```bash
npm test -- --run
npm run test:coverage
npm run lint
npm run build
npm audit --omit=dev --audit-level=high
```

Admin TOTP-login, common safe-error, production-environment, browser E2E and
accessibility checks are implemented and independently green.

### Client Portal

From `client-portal`:

```bash
npm test -- --run
npm run test:coverage
npm run lint
npm run build
npm audit --omit=dev --audit-level=high
```

Password-delivery integration, deterministic browser E2E, accessibility, URL
secret cleanup, security-header and production-environment checks are
implemented and independently green.

## Release thresholds

- zero required failing, skipped, focused-only or todo tests;
- one Alembic head and successful production migration rehearsal;
- at least 90% coverage for every changed production slice;
- at least 95% lines plus negative scenarios for auth/security-critical slices;
- zero cross-contour authentication or CSRF bypass;
- zero secret leakage through errors, logs, audit, outbox, URLs or browser
  storage;
- green type checking, lint, package builds, dependency checks and deployment
  artifact checks;
- independent verification results recorded in `WORKLOG.md`.

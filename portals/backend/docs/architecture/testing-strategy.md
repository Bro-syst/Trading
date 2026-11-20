# Backend Testing Strategy

Status: `active_architecture_rule`

## Purpose

This document defines required backend tests and coverage gates.

## Baseline Commands

From `backend`:

```bash
bash scripts/final_gate.sh
```

which runs:

```bash
poetry run pytest -p no:cacheprovider --cov=app --cov-branch --cov-report=term-missing
poetry run ruff check .
poetry run mypy src/app scripts
poetry check --lock
poetry run alembic heads
```

Focused runs: `poetry run pytest -q tests/test_<area>.py` or `-k <expr>`.

## Test Environment

- `tests/conftest.py` forces `OTC_APP_ENV=test` and
  `OTC_MIGRATION_ENVIRONMENT=test`.
- `*_postgres.py` suites and migration tests read `OTC_DATABASE_URL` from
  `backend/.env`, create a temporary `otc_*` database through the `postgres`
  maintenance database, run Alembic and drop it afterwards. The configured
  user needs `CREATEDB`; without a reachable PostgreSQL these suites fail rather
  than skip.
- Do not record fixed test counts in docs; the gate output is the evidence.

## Coverage Requirement

New or changed production code must have `>= 90%` changed-slice coverage. The
whole suite also fails below 90% (`[tool.coverage.report] fail_under = 90`).

Critical auth, security, token, session, TOTP, repository, migration and
idempotency paths should target `>= 95%` line coverage and explicit scenario
tests.

Coverage is measured with `pytest-cov` (`coverage.py`), which reports statements,
branches and lines. There is no per-function coverage metric in this toolchain;
do not record a `functions` percentage.

Coverage evidence must include:

```text
Coverage:
- command:
- statements:
- branches:
- lines:
- verdict:
```

If project-wide coverage tooling is not configured for a small docs-only task,
the implementation evidence must state why coverage is not applicable. A
production-code waiver is not allowed without reviewed blocker evidence.

## Required Test Types

Use the risk of the change to select tests. For production code, at least one
meaningful test must fail before the fix or would fail on regression.

### Unit Tests

Required for:

- pure business rules;
- token/password/TOTP helpers;
- DTO mappers;
- error mapping;
- validation logic.

### Application Service Tests

Required for:

- orchestration;
- transaction boundaries;
- security decisions;
- lifecycle state transitions;
- audit/outbox behavior.

### API Tests

Required for:

- new or changed endpoints;
- auth/session behavior;
- CSRF/same-origin behavior;
- stable error codes;
- response DTO compatibility.

### Repository/Persistence Tests

Required for:

- query behavior;
- atomic token/session updates;
- constraints/index assumptions;
- repository mapping;
- no commit-in-repository invariants where practical.

### Migration Tests

Required when:

- adding/changing tables;
- adding/changing constraints or indexes;
- changing columns used by security/session/token flows.

At minimum, Alembic heads must remain valid.

### Business Module Tests

Required for every OTC business module (see the
[new business module guide](new-business-module-guide.md)):

- tenant isolation: a Client principal of account A gets the not-found error
  for records of account B on every read and write route;
- contour isolation: Client credentials fail on the module's Admin routes and
  vice versa;
- state machine: every allowed transition and representative forbidden ones,
  including concurrent transitions (one winner);
- money/precision: `Decimal` round-trip without float conversion and boundary
  values;
- idempotent create/submit: same key + same intent replays, changed intent
  conflicts;
- audit: one sanitized event per state-changing command, committed or rolled
  back together with the change;
- migration: upgrade from the previous head, constraints, and the documented
  downgrade policy.

### Script Tests

Required when management scripts change:

- CLI parsing;
- success/failure behavior;
- safe handling of secrets;
- database side effects where practical.

## Forbidden Test Shortcuts

Do not:

- remove assertions to make tests pass;
- mark failing tests skipped without reviewed blocker;
- replace behavior tests with shallow import tests;
- mock the code under test so heavily that no production behavior is verified;
- ignore security/negative cases for auth/token/session changes.

## Acceptance Rule

Implementation is not accepted until:

- selected tests pass;
- final local gate passes or blocker evidence is recorded;
- coverage evidence satisfies `>= 90%` changed-slice requirement;
- docs and API contract updates are complete.

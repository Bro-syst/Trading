# Backend Architecture Review Checklist

Status: `active_review_checklist`

Use this checklist for independent review of TZ, implementation, bugfix and
finalization work.

## Review Inputs

The reviewer must read:

- selected TZ;
- `docs/START_HERE.md`;
- `docs/architecture/README.md`;
- all active architecture documents relevant to the change;
- actual diff and changed files;
- tests and evidence;
- API docs/runbooks when touched.

Do not accept work based only on summaries or chat memory.

## Blocking Findings

Reject or block when:

- selected TZ is missing or ambiguous;
- code implements behavior outside selected scope;
- template or reference-project scope (partner, cashdesk, PSP, ...) appears
  without an OTC Desk TZ;
- client business data is not owned by `client_account_id` or a client route
  can reach another account's records;
- route handlers contain business workflows;
- repositories commit transactions;
- ORM models are returned as API DTOs;
- secrets/raw tokens are logged, stored or exposed;
- CSRF/same-origin is missing for mutating cookie endpoints;
- stable error codes are missing for new API errors;
- tests are missing or weakened;
- coverage is below `>= 90%` for changed production slice;
- migrations are missing for schema changes;
- docs/API/runbook sync is missing;
- final gate was not run and no blocker exists.

## Architecture Checks

Verify:

- module owner is correct;
- dependency direction is preserved;
- SOLID principles are followed;
- API/application/infrastructure layers remain separated;
- domain/ORM/API/integration/audit payloads remain separated;
- shared infrastructure stays generic;
- frontend compatibility is explicit;
- out-of-scope behavior remains absent.

## Security Checks

Verify:

- auth subject is derived server-side;
- token/session/TOTP flows store only safe values;
- password reset/setup behavior is anti-enumeration safe where required;
- audit metadata and email outbox do not include raw secrets;
- negative tests cover changed security paths.

## Data Checks

Verify:

- migrations match model changes;
- constraints/indexes are intentional;
- transaction boundaries are explicit;
- idempotency/concurrency is tested where needed;
- repository methods are narrow and commit-free.

## Business Module Checks

For OTC business modules verify (see
[new-business-module-guide.md](new-business-module-guide.md)):

- the TZ completes the business-module section of
  [tz-writing-rules.md](tz-writing-rules.md);
- state machine transitions are server-side, concurrent-safe and audited;
- money uses `Decimal`/`Numeric`, never float;
- Client and Admin routes live in the owning module, not in `admin` or
  `client_iam`;
- the API contract index, `EXPECTED_SCHEMA_REVISION` and head-pinned docs are
  updated.

## Test And Coverage Checks

Verify:

- tests map to requirements;
- at least one test would fail on the changed behavior;
- final gate commands passed or blocker is durable;
- changed-slice coverage is `>= 90%`;
- critical paths have scenario tests.

## Acceptance Verdict

Use:

- `accepted` only when all required checks pass;
- `requires_changes` for fixable implementation/TZ/doc/test gaps;
- `blocked` when an external product/architecture/source decision is required.

Accepted review must include a short trace:

```text
requirement -> files inspected -> tests/evidence -> verdict
```

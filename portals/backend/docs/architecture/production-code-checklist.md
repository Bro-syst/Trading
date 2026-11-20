# Backend Production Code Checklist

Status: `active_checklist`

Use this checklist before handing code to review or accepting agent output.

## Scope And Traceability

- [ ] Code references selected TZ and scope IDs.
- [ ] Code implements only included scope.
- [ ] Explicit out-of-scope behavior is absent.
- [ ] Every new behavior traces to durable docs or approved decision.
- [ ] No requirement is implemented only from chat memory.

## Architecture

- [ ] FastAPI routes are thin.
- [ ] Business logic lives in application services/use cases.
- [ ] Repositories own persistence access only.
- [ ] Domain/application, ORM, API DTO, integration DTO and audit/event payloads
      are separate.
- [ ] Shared infrastructure contains no module-specific business rules.
- [ ] Dependency direction follows API -> application -> infrastructure.
- [ ] SOLID principles are preserved.

## Data And Transactions

- [ ] Tables/entities are owned by the selected module.
- [ ] Schema changes have Alembic migrations; `EXPECTED_SCHEMA_REVISION` and
      head-pinned tests/docs are updated.
- [ ] Money/price fields use `Numeric`/`Decimal` with explicit precision.
- [ ] Write use cases have explicit transaction boundaries.
- [ ] Repositories do not commit.
- [ ] External calls do not run inside open DB transactions unless reviewed.
- [ ] Idempotency/concurrency behavior is defined for retryable commands.
- [ ] Migration/repository tests cover persistence behavior where applicable.

## API Contracts

- [ ] Route prefix/version is correct.
- [ ] Request and response schemas are frontend-safe.
- [ ] Stable error codes are used.
- [ ] Sensitive/internal fields are not exposed.
- [ ] API docs/tests are updated, including the API contract index.
- [ ] Frontend compatibility impact is documented.

## Security And Privacy

- [ ] Authentication/authorization is enforced server-side.
- [ ] Client-facing business data is scoped to the principal's
      `client_account_id`; cross-account access is tested.
- [ ] Mutating cookie-authenticated endpoints enforce CSRF and same-origin.
- [ ] Raw passwords, tokens, recovery codes and TOTP secrets are not persisted
      or logged.
- [ ] Sensitive errors are redacted.
- [ ] Audit evidence exists for sensitive actions.
- [ ] Negative security tests are present for changed security behavior.

## Observability And Operations

- [ ] Logs include request/correlation context where applicable.
- [ ] Health/readiness impact is documented.
- [ ] Config is environment-based.
- [ ] No secrets are hardcoded.
- [ ] Runbook/scripts are updated for operational changes.

## Tests

- [ ] Unit tests cover business/security helpers.
- [ ] Application service tests cover orchestration.
- [ ] API tests cover endpoint behavior and errors.
- [ ] Repository/migration tests cover persistence changes.
- [ ] Script tests cover management scripts when changed.
- [ ] Regression tests cover previously working auth/session/security paths.

## Coverage

- [ ] New/changed production code has `>= 90%` changed-slice coverage.
- [ ] Critical auth/security/session/token/TOTP/persistence paths have explicit
      scenario tests.
- [ ] Coverage evidence is recorded in implementation/review output.

## Final Gate

- [ ] `bash scripts/final_gate.sh` passes, or a durable blocker explains why it
      cannot run.
- [ ] Docs/API/runbook changes are synchronized.
- [ ] Review can verify state without chat memory.

Code may be accepted only when all applicable items pass.

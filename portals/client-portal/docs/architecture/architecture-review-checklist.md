# Client Portal Architecture Review Checklist

Status: `active_policy`

Use for reviewing TZs, pull requests and acceptance of Client Portal changes.

## TZ review

- [ ] Owner module, routes and roles are named.
- [ ] Traces to a product requirement, ADR or backlog item.
- [ ] Every endpoint is specified (method, path, DTOs, error codes, CSRF,
      idempotency) and exists in the backend with tests.
- [ ] Data ownership by `client_account_id` is explicit; no tenant ID chosen by
      the browser.
- [ ] All UI states and acceptance criteria are concrete and testable.
- [ ] OTC specifics (decimal handling, expiry, status lifecycle, confirmation)
      are covered where relevant.

Return the TZ if it depends on undefined backend behavior, asks the frontend
to call outside `/api/client/v1/*`, or has no test plan.

## Code review

- [ ] Only `/api/client/v1/*` is called; no imports from `admin-portal`.
- [ ] Pages/components do not call axios or parse DTOs; API functions decode
      with strict Zod schemas and map to camelCase models.
- [ ] Modules are imported only through their `index.ts`.
- [ ] Query reads pass `signal`; query keys are module-owned and secret-free.
- [ ] Errors are shown only through `safeErrorMessage`; new backend codes are in
      `backendCodes`.
- [ ] Loading, empty, error, success and pending states are rendered.
- [ ] Destructive/irreversible actions use `ConfirmDialog` and block double
      submit (Trading: confirmation by the form, see development-guide).
- [ ] No secrets in `localStorage`, `sessionStorage`, IndexedDB, URLs or logs.
- [ ] All copy is in the catalog for `en` and `ru` (Trading is Russian-only by decision, see development-guide).
- [ ] Role-based UI hiding is backed by backend enforcement and `forbidden`
      handling.
- [ ] Auth, interceptors, guard or router changes are intentional and covered
      by the TZ.
- [ ] No unrelated refactors or unexplained dependencies.

## Acceptance

- [ ] `npm run lint` passes.
- [ ] `npm run test:coverage` passes (90% on all four metrics).
- [ ] `npm run build` passes.
- [ ] Backend tests for the consumed contracts pass.
- [ ] Docs updated: `backend-contracts.md`, `routing-rules.md`,
      `package-structure.md`, client README as applicable.
- [ ] Open questions are recorded in the
      [production backlog](../../../docs/development/production-backlog.md) or
      an ADR.

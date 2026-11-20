# Architecture Review Checklist

Status: `active_policy`.

Use this checklist for reviewing TZ files, implementation branches and final
acceptance evidence for the OTC Desk Admin Portal.

## TZ Review

Check:

- owner module is clear;
- business goal is clear and consistent with the
  [OTC Desk overview](../../../docs/product/otc-desk-overview.md) and accepted
  ADRs (no dependency on an open ADR such as ADR-0002);
- backend contract readiness is stated;
- routes/navigation are listed;
- scope and out-of-scope are concrete;
- UI terminology follows product language rules;
- API/data mapping is specified, including financial value representation
  and rounding where relevant;
- SOLID impact is specified;
- security/permission rules are specified;
- tests and mandatory 90% production coverage gate are specified;
- acceptance criteria are measurable.

Reject or return for revision when:

- the TZ depends on undefined backend behavior;
- commands are proposed without permission/audit/idempotency rules;
- test plan is missing or vague;
- SOLID responsibilities and dependency direction are unclear;
- the Admin Portal is expected to call outside `/api/admin/v1/*` (in
  particular `/api/client/v1/*`);
- the feature implies self-registration or an own-password change form,
  which the product does not have;
- shared abstractions are proposed without multiple real consumers.

## Code Review

Check:

- implementation matches TZ scope;
- layer and module boundaries are respected;
- no cross-app or unrelated runtime imports were introduced;
- no direct HTTP calls from pages/components;
- routes are lazy, imported via module `index.ts`, wrapped in `RequireAuth`
  where protected, and `*` stays last;
- server reads use namespaced query keys and pass the `AbortSignal`;
- responses are decoded through the shared decoder; errors use the closed
  safe projection (no `error.message` in UI);
- every new message key exists in `en`, `ru`, `es` and `zh`;
- secrets (passwords, TOTP codes, tokens) never reach storage, query cache,
  logs or URLs;
- DTO mapping happens at the API/module boundary;
- SOLID rules are followed or exceptions are explicitly accepted;
- shared code is justified;
- UI covers loading/empty/error/success states;
- admin commands have confirmation and safe error handling;
- tests assert behavior and failure paths;
- coverage gate is met for production code.

## Acceptance Review

Check:

- targeted tests passed;
- `npm test` passed or failures are documented and accepted;
- changed-slice coverage command/evidence is recorded when production code
  changed;
- `npm run lint` passed;
- `npm run build` passed;
- coverage evidence proves at least 90% for changed production code;
- backend verification passed when integration changed;
- docs were updated (route table, module table, endpoint registry, README);
- known gaps are documented as future work;
- out-of-scope items were not silently shipped.

## Red Flags

- broad refactor bundled with one feature;
- app-local business logic moved to `shared`;
- backend ids invented in frontend;
- route uses endpoint not listed in TZ;
- UI shows internal backend terms without product approval;
- only happy-path tests;
- no error/empty/forbidden state tests;
- coverage requirement ignored;
- SOLID used as a slogan but not reflected in component/hook/API boundaries;
- auth/CSRF/interceptor behavior changed without explicit TZ scope.

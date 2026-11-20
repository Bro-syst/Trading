# Client Portal Development Guide

Status: `active_policy`

Workspace rules: [engineering standards](../../../docs/development/engineering-standards.md).
This guide adds the Client Portal specifics.

## Before implementation

Confirm and write down (in the TZ, see [tz-writing-rules.md](tz-writing-rules.md)):

- owner module and route(s);
- product requirement or ADR the change traces to;
- backend endpoints exist and are tested (see
  [backend-contracts.md](backend-contracts.md));
- which roles (`client_admin`, `client_user`) may see and do what;
- states the UI must cover and the tests that prove them.

If the backend contract is missing, the first task is the backend/TZ work, not
a mocked frontend.

## Code rules

- TypeScript strict; import via the `@/` alias.
- Components are small, typed, accessible (labels, `role="alert"` for errors,
  `role="status"` for progress) and contain no HTTP calls or DTO parsing.
- Server state lives in TanStack Query (`useQuery` with `signal`); keys start
  with the module name, e.g. `['orders', 'list', filters]`. No secrets in keys.
- Mutations: disable the trigger while pending, show safe errors via
  `safeErrorMessage`, refresh affected queries (`invalidateQueries` or
  `setQueryData`). Mutations have no automatic retry.
- Destructive or irreversible commands use `shared/ConfirmDialog`.
- All copy goes into `core/i18n/i18nContext.ts` in both `en` and `ru`.
- Never store secrets in `localStorage`/`sessionStorage`/IndexedDB; use
  `core/preferences.ts` only for non-sensitive UI preferences.
- Do not change interceptors, `AuthProvider` or the router guard as a side
  effect of a feature; such changes need their own TZ.
- No new dependencies without a stated reason.

## Adding a feature module (example: Orders)

1. **Backend first**: endpoints under `/api/client/v1/orders`, scoped to the
   session's `client_account_id`, with error codes and tests.
2. **Module skeleton** in `src/modules/Orders/` (`api/`, `model/`, `hooks/`,
   `pages/`, `ui/`, `index.ts`) — see
   [package-structure.md](package-structure.md).
3. **API**: in `api/ordersApi.ts` use `apiClient` and `decodeApiResponse` with
   strict Zod schemas; map DTOs to models in `model/types.ts`. Transport
   amounts as decimal strings.
4. **Errors**: add new backend codes to `backendCodes` in
   `core/api/errors.ts`; add catalog keys if the UI shows a specific message.
5. **Hooks**: `useOrders(filters)` with a module-owned query key; mutation
   hooks invalidate it.
6. **Page and UI**: loading/empty/error/success states, role-aware actions
   (`useAuth().user.roleCode`), confirmation for cancel/submit-type commands.
7. **Route and nav**: follow
   [routing-rules.md](routing-rules.md#adding-a-protected-page-future-otc-modules).
8. **Tests**: per [testing-strategy.md](testing-strategy.md).
9. **Docs**: update `backend-contracts.md`, `routing-rules.md`,
   `package-structure.md` and the client README feature list.
10. **Verify**: `npm run lint && npm run test:coverage && npm run build`.

## Local development tips

- Run the backend on `127.0.0.1:8011` and open `http://localhost:5174` (the
  backend's default Client origin). See the [client README](../../README.md).
- Create test users through the Admin Portal or the backend Client User CLI.
- Password reset emails need the backend SMTP password-delivery worker.

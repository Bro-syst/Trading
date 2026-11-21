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
  `safeErrorMessage`, refresh affected queries (`invalidateQueries`, `resetQueries` when
  a clean state without the old data and error is needed, or `setQueryData`). Mutations have no automatic retry.
- Destructive or irreversible commands use `shared/ConfirmDialog`.
- All copy goes into `core/i18n/i18nContext.ts` in both `en` and `ru`.
- Never store secrets in `localStorage`/`sessionStorage`/IndexedDB; use
  `core/preferences.ts` only for non-sensitive UI preferences.
- Do not change interceptors, `AuthProvider` or the router guard as a side
  effect of a feature; such changes need their own TZ.
- No new dependencies without a stated reason.

## Conventions (keep it simple)

- **Routing:** pages are children of `ProtectedLayout`; never wrap a page in the
  guard or shell yourself. Shared paths live in `core/router/paths.ts`.
- **Navigation:** one menu definition (`shared/navigation.tsx`), one `<nav>`;
  responsive layout is CSS, not duplicated markup or viewport hooks.
- **State:** server data in TanStack Query; UI state local to the component;
  context only for app-wide concerns (auth, i18n). No global store.
- **Styling:** design tokens only; add a token before adding a colour.
- **Formatting:** Prettier (`npm run format`, checked by `npm run format:check`);
  do not hand-wrap or write one-line components.
- **Size:** split a component when it mixes data loading, state machines and
  markup, or grows beyond a screenful. `modules/Trading` still has large
  component files (`TradingPage`, `RecipientQueue`, `CardEditor`,
  `TransferPreparation`); new code there should extract hooks/components
  instead of extending them. How the module was split and what was left on
  purpose: [trading-audit.md](trading-audit.md).
- **Trading module:** HTTP only in `modules/Trading/api/`. State that several
  components share through `sessionStorage` (draft and pending-operation keys)
  is announced through `model/persistedState.ts` (keys from
  `model/storageKeys.ts`), not through `window` events: a component writes the
  key (`setPersisted`, or `sessionStorage.setItem` followed by an announcement
  where the order of writes and the in-flight set matters) and readers subscribe
  with the `usePersisted*` hooks. Modal windows use
  `ui/useModalFocus.ts` (focus trap, Escape and backdrop close through the same
  close check as the close button, focus return). The per-form busy/lock/message
  code stays inside the components. The strings of the `sessionStorage` keys are
  part of the contract (an unfinished operation is restored after a reload) and
  do not change. The history window keeps its own owner part on purpose: a
  repeat of a transfer is a separate snapshot from the first record in the
  queue. On explicit sign-out the drafts are removed and the markers of sent
  requests are kept ([tz-trading-refactor.md](tz-trading-refactor.md#15-доработки-перед-тестированием-21112026)).
- **Copy:** `Trading` UI text is Russian-only by decision (the TZ requires a
  Russian interface); the rest of the app uses the typed `en`/`ru` catalog.
  Trading is an accepted exception to the `ConfirmDialog` rule: transfer facts,
  corrections and offer withdrawal are confirmed by the form itself (required
  reason, explicit checkboxes for a repeat, a stale block or an unchecked file,
  a separate record button). The checkboxes are request data, records are only
  appended (no DELETE), withdrawal is reversible, and the legacy cabinet did the
  same ([tz-trading-refactor.md](tz-trading-refactor.md#14-документы-и-открытые-вопросы)).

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
10. **Verify**: `npm run format:check && npm run lint && npm run test:coverage && npm run build`.

## Local development tips

- Run the backend on `127.0.0.1:8011` and open `http://localhost:5174` (the
  backend's default Client origin). See the [client README](../../README.md).
- Create test users through the Admin Portal or the backend Client User CLI.
- Password reset emails need the backend SMTP password-delivery worker.

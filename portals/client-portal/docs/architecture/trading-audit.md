# Trading Module Audit and Rework Plan

Status: `active_plan` (measured 2026-11-21, after the Trading UI was ported from
the legacy SQLite cabinet).

The application shell is in good shape: one route table, one layout route
(guard + shell + page error boundary), one menu, TanStack Query, strict Zod
decoding at the API edge, tokenised theming, formatted code. `modules/Trading`
is the exception. It works and is covered by 525+ tests, but it breaks several
rules from [development-guide.md](development-guide.md#code-rules) and is hard to
extend. This file records what was measured and the order in which to fix it
while the forms are reworked. It is not a rewrite proposal: every step keeps the
existing tests green.

## What was measured

| Finding | Where | Why it hurts |
| --- | --- | --- |
| Components call `apiClient` and parse DTOs themselves (about 55 calls) | 14 of 16 Trading components | Rule "no HTTP calls or DTO parsing in components" is broken; the 35 backend routes ([матрица](../../../МАТРИЦА-ТОРГОВЫХ-МАРШРУТОВ.md)) are not visible in one place; every form re-implements request, error and busy handling. |
| Components talk through `window` custom events and `sessionStorage` flags (14 event/storage channels such as `trading-confirm-state`, `trading-upload-state-changed`, `trading-card-draft-changed`) | 11 components | Hidden coupling: a component re-renders because something in another file dispatched an event. Order of effects matters. Impossible to follow from the component tree. |
| Each form owns 5-9 `useState` fields plus `useRef` locks | `CreateOffer`, `CardEditor`, `ChatManagement`, `TransferPreparation` | Validation is scattered in submit handlers; the same "busy + message + lock" triple is copied in every form. |
| Overlay windows are `position: fixed` + CSS, not real dialogs | create offer, withdrawn list, chat management, general text | No focus trap, no Escape, no `aria-modal`, background stays tabbable. `shared/ConfirmDialog` has these but is not used by them. |
| Two `react-hooks/exhaustive-deps` warnings | `ChatManagement` (`load`), `DocumentUpload` (`autoUpload`, `upload`, `storageKey`) | Effects may run with stale closures. Currently masked by tests. |
| UI copy is Russian-only and bypasses the typed `en`/`ru` catalog | all Trading files | Locale switch does not affect the main workspace. |
| Flat folder: 16 components, 40 test files, helpers and CSS in one directory | `modules/Trading/` | Does not follow `api/ model/ ui/ pages/` from [package-structure.md](package-structure.md). |

What is **not** a problem and should be kept: the sessionStorage-backed
"pending operation" recovery (it prevents double submission after a reload),
Zod strict decoding, backend-owned business rules, the per-user storage key
namespace.

## Decisions already taken (no new dependencies)

- Router stays `BrowserRouter` + `useRoutes` (see [routing-rules.md](routing-rules.md)).
- No global store library. A single small module-level store (see step 2) is enough.
- Forms stay native `<form>` + Zod + `useMutation`. A form library
  (`react-hook-form`) is worth adding only if step 3 still leaves heavy
  per-field boilerplate; decide then, not in advance.

## Order of work

Each step is its own change, ends green (`format:check`, `lint`, tests, build)
and does not mix with the next.

1. **API layer.** Create `modules/Trading/api/` with one typed function per
   backend route (Zod schema + mapper next to it), grouped by resource: offers,
   chats and queue, transfers, files. Components import these functions and
   `useMutation`/`useQuery` only. Tests keep mocking `apiClient`, so they do not
   change.
2. **One state channel.** Replace the `window` events with a tiny store
   (`useSyncExternalStore` over the existing sessionStorage keys) exposing
   `usePendingOperation(kind)`. The storage keys and their semantics stay; only
   the notification mechanism changes. Remove the events.
3. **Forms.** One `useCommandForm` hook (busy, lock, error, success) and shared
   field components (`Field`, `FormError`). Move validation into Zod schemas
   per form. Rework forms one by one, starting with the smallest
   (`ChatManagement` create, `Lifecycle` reason), ending with `CardEditor` and
   `CreateOffer`.
4. **Windows.** One `Modal` primitive on the native `<dialog>` element (focus
   trap, Escape, `aria-modal`, restore focus), used by all overlay windows and
   by `ConfirmDialog`. Verify jsdom support first; fall back to the existing
   focus logic of `ConfirmDialog` if `showModal` is unavailable in tests.
5. **Structure and copy.** Split the folder into `api/ model/ ui/ pages/`, move
   the Russian strings into the catalog, fix the two hook warnings (they are
   resolved naturally by steps 1 and 3).

## Acceptance for every step

- Behaviour unchanged unless the step says otherwise; existing tests pass without
  being weakened.
- `npm run format:check && npm run lint && npm run test:coverage && npm run build`.
- Axe scan of the touched screens in light and dark (see the QA project).
- Docs: this file and [backend-contracts.md](backend-contracts.md) updated.

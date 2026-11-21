# Trading Module Audit and Rework Plan

Status: `active_plan` (measured 2026-11-21, after the Trading UI was ported from
the legacy SQLite cabinet).

The application shell is in good shape: one route table, one layout route
(guard + shell + page error boundary), one menu, TanStack Query, strict Zod
decoding at the API edge, tokenised theming, formatted code. `modules/Trading`
is the exception. It works and is covered by about 320 tests (527 in the whole portal), but it breaks several
rules from [development-guide.md](development-guide.md#code-rules) and is hard to
extend. This file records what was measured and the order in which to fix it
while the forms are reworked. It is not a rewrite proposal: every step keeps the
existing tests green.

## What was measured

| Finding | Where | Why it hurts |
| --- | --- | --- |
| Components call `apiClient` and parse DTOs themselves (44 calls) | 14 of 16 Trading components | Rule "no HTTP calls or DTO parsing in components" is broken; the 35 backend routes ([матрица](../../../МАТРИЦА-ТОРГОВЫХ-МАРШРУТОВ.md)) are not visible in one place; every form re-implements request, error and busy handling. |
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

## Plan

The corrected, independently reviewed plan is the TZ
[tz-trading-refactor.md](tz-trading-refactor.md). Corrections against the first
draft of this file: no native `<dialog>` (jsdom 24 has no `showModal`), no move of
Russian copy into the `en`/`ru` catalog (Russian UI is required by the TZ), the
window events are replaced by one small store (`persistedState.ts`); the per-form
lock/in-flight/alive code stays in the components on purpose (a shared command
hook would need about six options for nine write commands — see the TZ), API
functions only for routes in use, characterization tests come first, and the two
`exhaustive-deps` warnings are intentional mount-only effects (the disable
comment is on the wrong line), not bugs to fix by adding dependencies.

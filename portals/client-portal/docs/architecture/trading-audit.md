# Trading Module Audit and Rework Plan

Status: `done` (measured 2026-11-21, after the Trading UI was ported from
the legacy SQLite cabinet; the findings were handled on branch
`refactor/client-trading`, merged into `main` on 2026-11-21 (`f685a32`; the pre-testing
changes followed in `bf07e25`) — see the Result column and
[tz-trading-refactor.md](tz-trading-refactor.md)).

The application shell is in good shape: one route table, one layout route
(guard + shell + page error boundary), one menu, TanStack Query, strict Zod
decoding at the API edge, tokenised theming, formatted code. `modules/Trading`
is the exception. At measurement time it worked and was covered by 402 tests in 41 files (527 in the whole portal), but it broke several
rules from [development-guide.md](development-guide.md#code-rules) and is hard to
extend. This file records what was measured and the order in which to fix it
while the forms are reworked. It is not a rewrite proposal: every step keeps the
existing tests green.

## What was measured

"Result" says what the refactor did. Nothing here changed user-visible behaviour, except the keyboard and focus of the create-offer and chat-management windows (step 5: focus inside, Tab trap, Escape and backdrop close).

| Finding | Where | Why it hurts | Result |
| --- | --- | --- | --- |
| Components call `apiClient` and parse DTOs themselves (44 calls) | 14 of 16 Trading components | Rule "no HTTP calls or DTO parsing in components" is broken; the 35 backend routes ([матрица](../../../МАТРИЦА-ТОРГОВЫХ-МАРШРУТОВ.md)) are not visible in one place; every form re-implements request, error and busy handling. | **Closed.** `apiClient` is imported only by `api/tradingApi.ts`, `api/tradingTransferApi.ts` and `api/tradingFilesApi.ts`; `ui/` and `pages/` do not touch it. Paths, parameters and strict Zod schemas are unchanged; the 28 routes React uses are listed in [backend-contracts.md](backend-contracts.md#trading-routes). Per-form busy/error handling stays (see the "busy/lock/message" row). |
| Components talk through `window` custom events and `sessionStorage` flags (14 event/storage channels such as `trading-confirm-state`, `trading-upload-state-changed`, `trading-card-draft-changed`) | 11 components | Hidden coupling: a component re-renders because something in another file dispatched an event. Order of effects matters. Impossible to follow from the component tree. | **Closed.** All `sessionStorage` keys are built in `model/storageKeys.ts` (strings unchanged, checked by exact-value tests). `model/persistedState.ts` writes a key and notifies subscribers; components read through `useSyncExternalStore` hooks. The module source has no `window.dispatchEvent`. The store works within one tab only, as the events did. |
| Each form owns 5-9 `useState` fields plus `useRef` locks | `CreateOffer`, `CardEditor`, `ChatManagement`, `TransferPreparation` | Validation is scattered in submit handlers; the same "busy + message + lock" triple is copied in every form. | **Left on purpose.** The `useRef` lock, the module-level "in flight" sets and the `alive` flag differ by order of checks and writes between the nine write commands; a shared hook would need about six options. Synchronous locks are kept as they are (not replaced by `isPending`). |
| Overlay windows are `position: fixed` + CSS, not real dialogs | create offer, withdrawn list, chat management, general text | No focus trap, no Escape, no `aria-modal`, background stays tabbable. `shared/ConfirmDialog` has these but is not used by them. | **Closed for the three modal windows** (create offer, chat management, general text): `role="dialog"`, `aria-modal`, `ui/useModalFocus.ts` (Tab stays inside, Escape and backdrop click go through the same close check as the close button, focus returns). Covered by `Characterization.windows.test.tsx` and `useModalFocus.test.tsx` (all three windows, backdrop included); `portals/qa/tests/client-trading.spec.ts` covers the create-offer and chat-management windows in a real browser. The withdrawn-offers window stays non-modal by design. The windows do not use `shared/ConfirmDialog` (they are forms, no native `<dialog>`: jsdom 24 lacks `showModal`). |
| Two `react-hooks/exhaustive-deps` warnings | `ChatManagement` (`load`), `DocumentUpload` (`autoUpload`, `upload`, `storageKey`) | Effects may run with stale closures. Currently masked by tests. | **Closed as intentional.** Both are mount-only effects (one load, one automatic upload). The disable comment now sits on the dependency line with the reason; `npm run lint` prints no warnings. |
| UI copy is Russian-only and bypasses the typed `en`/`ru` catalog | all Trading files | Locale switch does not affect the main workspace. | **Left on purpose.** The TZ requires a Russian interface for Trading. |
| Flat folder: 16 components, 41 test files, helpers and CSS in one directory | `modules/Trading/` | Does not follow `api/ model/ ui/ pages/` from [package-structure.md](package-structure.md). | **Closed.** Layout `api/ model/ ui/ pages/` plus `index.ts`; see [package-structure.md](package-structure.md). |

Found during the refactor and left for the product owner; decided on 21.11.2026
([tz-trading-refactor.md](tz-trading-refactor.md) §14–§15):

- the `owner` part of the keys comes in three forms: `TradingPage` passes
  `trading-create-draft-v2:OWNER` to the history window and the sources panel (`SourcePreview`), while the queue uses the plain `OWNER`. A repeat confirmation started from
  the history is not visible in the queue (the keys differ). **Kept on purpose**: a repeat is its own snapshot;
  the hand-written owner formulas now use `storageOwner()`;
- by code reading, `DocumentUpload.upload()` returns silently while a lifecycle operation is
  unfinished, but the "upload files" button is not disabled for that case. **Fixed**: disabled with a status;
- Trading drafts are not cleared on logout. **Fixed**: drafts are removed on explicit sign-out, markers of sent
  requests are kept;
- irreversible actions are confirmed with checkboxes, not `shared/ConfirmDialog`. **Accepted exception**.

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

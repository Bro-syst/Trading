# Client Portal Testing Strategy

Status: `active_policy`

## Tools

- **Vitest 2** (`globals`, `jsdom` environment), configured in `vite.config.ts`.
- **Testing Library**: `@testing-library/react`, `user-event`, `jest-dom`.
- `src/setupTests.ts` runs `cleanup()`, clears `localStorage` and cookies, and
  restores mocks after every test.
- Network is mocked at the `clientApi` / axios boundary; tests never hit a real
  backend.

## Commands

```bash
npm test                              # all tests
npx vitest run src/core/api           # one folder
npx vitest run -t "TOTP"              # by test name
npm run test:coverage                 # tests + coverage thresholds
npm run lint
npm run build
```

## Coverage gate

`npm run test:coverage` (V8 provider, `text` + `json-summary` reporters, output
in `coverage/`) fails below **90%** for each of statements, branches, functions
and lines over `src/**/*.{ts,tsx}`, excluding tests, `setupTests.ts`,
`main.tsx`, `vite-env.d.ts`, `index.ts` barrels and `types.ts` files.

Every change keeps the whole-app gate green. New or changed production files
should individually reach 90% on all four metrics; auth and security code
should also include negative scenarios. No waivers.

## What is covered today

| Area | Test files |
| --- | --- |
| API contracts, DTO decoding, invalid payload rejection | `core/api/clientApi.test.ts` |
| Error mapping and safe messages | `core/api/errors.test.ts` |
| Request ID/locale/version, CSRF, refresh, unauthorized | `core/api/interceptors.test.ts` |
| Auth bootstrap, login, TOTP, logout, identity/cache clearing, sign-out notification | `core/auth/AuthProvider.test.tsx`, `useAuth.test.tsx`, `authRuntime.test.ts` |
| Login + TOTP challenge states | `app/pages/LoginPage.test.tsx` |
| Password links, scrubbing, policy, reset request | `app/pages/PasswordPages.test.tsx`, `core/security/passwordPolicy.test.ts` |
| Routes, guards, redirects, not found | `core/router/routes.test.tsx`, `app/App.test.tsx` |
| Settings, sessions, TOTP panel | `modules/Settings/SettingsPage.test.tsx`, `modules/ClientSecurity/ClientTotpPanel.test.tsx` |
| Config parsing | `core/config/env.test.ts` |
| i18n, preferences, theme | `core/i18n/I18nProvider.test.tsx`, `core/preferences.test.ts`, `core/theme.test.ts`, `shared/ThemeSelect.test.tsx` |
| Error boundary, diagnostics | `core/errors/AppErrorBoundary.test.tsx`, `core/diagnostics/frontendDiagnostics.test.ts` |
| Dialog focus trap, Escape, focus restore | `shared/ConfirmDialog.test.tsx` |
| No admin API/import, no secret persistence | `securityBoundary.test.ts` |
| Trading components, API adapters, the persisted-state store and the sign-out draft cleanup | `modules/Trading/{api,model,ui,pages}/*.test.ts(x)` (cleanup: `model/signOutCleanup.test.ts`) |
| Trading behaviour that must not change (see below) | `modules/Trading/Characterization.*.test.tsx` |

## Trading characterization tests and browser scenario

`modules/Trading/Characterization.*.test.tsx` pin the behaviour that the module refactor must
keep: exact `sessionStorage` key strings, restoring an unfinished operation after a reload,
a double click, reconciliation after a lost answer, a draft kept on `409`, Escape and focus in the
windows, and blocked closing while files are being processed. They span several components and
therefore stay at the module root; they are not weakened to make a change pass. A test may be
changed only when it checked a mechanism rather than behaviour, and then the change is stated.
Mock paths (`vi.mock('./X')`) must follow the file when it moves, otherwise the mock stops
working silently.

`portals/qa/tests/client-trading.spec.ts` (Playwright, mocked `/api/client/v1`) covers the
Trading page, keyboard behaviour of the create-offer and chat-management windows (focus stays
inside, Escape closes, focus returns), the focus-ring contrast (3:1) in both themes, the open
windows covering the floating bottom navigation on a phone, and an axe scan of the page and both
windows in the light and dark themes at 1280 px and 390 px.

## Required tests for a new feature module

- **API**: method, path, params/body, DTO → model mapping, rejection of an
  invalid payload (`api_response_contract_invalid`), error mapping of each
  new backend code.
- **Hooks/pages**: loading, empty, error (with retry), success; forbidden for
  role-restricted actions; pending/disabled state of mutation buttons;
  confirmation for destructive or irreversible actions.
- **Routing**: anonymous redirect to `/login`, authenticated render, nav link.
- **Cache**: query keys are cleared on logout/identity change (covered by the
  provider; add a test if the module keeps state outside TanStack Query).
- **i18n**: no hard-coded copy; new keys exist in `en` and `ru` (enforced by
  the type check in `npm run build`).
- Update `securityBoundary.test.ts` patterns only with a stated reason (for
  example, its `dashboard` ban must be revisited if a dashboard is approved).

## Release QA

Workspace-level checks (backend, both portals, container image, browser
journeys) are described in [release QA](../../../docs/development/release-qa.md)
and run by `scripts/release_qa.sh` in `portals/`.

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
| Auth bootstrap, login, TOTP, logout, identity/cache clearing | `core/auth/AuthProvider.test.tsx`, `useAuth.test.tsx` |
| Login + TOTP challenge states | `app/pages/LoginPage.test.tsx` |
| Password links, scrubbing, policy, reset request | `app/pages/PasswordPages.test.tsx`, `core/security/passwordPolicy.test.ts` |
| Routes, guards, redirects, not found | `core/router/routes.test.tsx`, `app/App.test.tsx` |
| Settings, sessions, TOTP panel | `modules/Settings/SettingsPage.test.tsx`, `modules/ClientSecurity/ClientTotpPanel.test.tsx` |
| Config parsing | `core/config/env.test.ts` |
| i18n, preferences | `core/i18n/I18nProvider.test.tsx`, `core/preferences.test.ts` |
| Error boundary, diagnostics | `core/errors/AppErrorBoundary.test.tsx`, `core/diagnostics/frontendDiagnostics.test.ts` |
| Dialog focus trap, Escape, focus restore | `shared/ConfirmDialog.test.tsx` |
| No admin API/import, no secret persistence | `securityBoundary.test.ts` |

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
and run by `scripts/release_qa.sh` at the repository root.

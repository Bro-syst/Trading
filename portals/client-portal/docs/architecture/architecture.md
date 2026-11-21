# Client Portal Architecture

Status: `active_policy`

## Boundary

Client Portal is a separate browser application for members of one client
account. It owns its route tree, session state, UI copy, frontend models and
Client API adapters. It must not import Admin Portal code, routes, auth state,
storage keys or cookies. Its only backend namespace is `/api/client/v1/*`;
the backend is the sole authority for authentication, authorization and tenant
scope (`client_account_id` is derived server-side, never chosen by the browser).

## Layers

```text
pages / module UI  ->  module API or core/api/clientApi  ->  core/api/apiClient (axios)
        |                                                        |
        +-> core/auth (useAuth), core/i18n (useI18n), shared/*   +-> interceptors, error mapping
```

- **`src/app`** — root composition (`App.tsx`) and public auth pages.
- **`src/core`** — cross-cutting runtime: config, API transport and DTO
  decoding, auth state, query client, router/guards, i18n, preferences,
  password policy, error boundary, diagnostics.
- **`src/modules/<Name>`** — feature modules with a public `index.ts`
  (`Trading`, `Settings`, `ClientSecurity`).
- **`src/shared`** — domain-neutral UI: `AppShell`, `PublicShell`,
  `ConfirmDialog`, `NotFoundPage`.

Dependencies point downward: UI → API functions → transport. Core never
imports from modules; modules import other modules only through `index.ts`.

## Provider tree

`src/main.tsx` applies the theme to `<html data-theme>` (`core/theme.ts`) and
renders `App`:

```text
QueryClientProvider (createPortalQueryClient)
  BrowserRouter (v7_startTransition, v7_relativeSplatPath)
    I18nProvider
      AppErrorBoundary
        AuthProvider
          AppRoutes
```

`App` also runs `registerSignOutCleanup` (`app/registerSignOutCleanup.ts`) once
in an effect; it subscribes the Trading draft cleanup to the explicit sign-out
of `core/auth` (see Storage policy).

The query client disables retries for queries and mutations, disables refetch
on window focus, and uses `staleTime` 30 s / `gcTime` 5 min.

## Auth and session flow (summary)

Authentication is a backend cookie session (`otc_client_at` access cookie,
`otc_client_rt` refresh cookie, `otc_client_csrf` CSRF cookie; names come from
backend settings and the CSRF name is also returned in every auth response).
`AuthProvider` bootstraps with `GET /users/me`; a 401 triggers one refresh via
the interceptor; login may return a TOTP challenge that must be verified
before any session exists. An explicit sign-out (the logout button, "end all
sessions") is announced through `subscribeSignedOut` in `authRuntime.ts`, so
modules that keep unsent browser-side input can clean it up without `core`
importing them. Details: [login-app-architecture.md](login-app-architecture.md).

## Error handling

- The error interceptor converts every Axios failure into a safe `ApiError`
  `{ kind, status?, code?, requestId? }` (`src/core/api/errors.ts`). Only
  known backend codes are kept; messages and bodies are discarded.
- DTOs are decoded with strict Zod schemas; a mismatch becomes
  `code: 'api_response_contract_invalid'`.
- UI shows text only through `safeErrorMessage(error, context, t)`, which maps
  kind/code to localized catalog keys.
- `AppErrorBoundary` catches render failures, shows localized reload copy and
  logs only the fixed `ui.error_boundary.caught` event (no error data).

## i18n

`I18nProvider` exposes `locale`, `setLocale` and `t(key, values)`. Messages are
a typed app-local catalog (`src/core/i18n/i18nContext.ts`) with `en` and `ru`;
`ru` must define every `en` key (enforced by the type
`Record<ClientLocale, Record<MessageKey, string>>`). All UI copy goes through
`t`, except the Trading workspace, whose copy is Russian-only by decision (it
does not use the catalog; see [development-guide.md](development-guide.md)).
The locale is also sent to the backend as `X-Locale`.

## Theme and styling

- Two palettes (PyCharm New UI Light / Dark) are CSS custom properties in
  `src/index.css`; `<html data-theme="light|dark">` selects one. Components use
  tokens (`var(--surface)`, `var(--link)`, `--tl-*` for the traffic light), never
  raw colours.
- The user picks `system` (default), `light` or `dark` in the header
  (`ThemeSelect`); `/settings` has a light/dark switch. `core/theme.ts` resolves `system` through
  `prefers-color-scheme` and follows OS changes while the choice is `system`.
- Plain CSS, no CSS-in-JS or utility framework. Shell/base rules are in
  `index.css`; the Trading workspace has its own `modules/Trading/pages/trading.css`.
  Responsive behaviour is CSS-only (`index.css` has one breakpoint, 900 px, for the shell;
  `trading.css` adds its own at 900, 700 and 600 px).

## Storage policy

| Data | Where |
| --- | --- |
| Theme choice (`system`/`light`/`dark`), locale, last login email | `localStorage`, keys prefixed `otc_client_portal:` (`src/core/preferences.ts`) |
| Access / refresh / CSRF tokens | Browser-managed cookies set by the backend |
| CSRF cookie name | Module memory (`authRuntime.ts`) |
| Server data (sessions, TOTP status) | TanStack Query cache, cleared on logout, unauthorized and identity change |
| Passwords, TOTP challenge token, TOTP provisioning URI/key, setup/reset tokens | Component state only |
| Trading drafts and markers of sent requests with an unknown outcome | `sessionStorage` of the tab, keys `trading-*` with `account:user` (`modules/Trading/model/storageKeys.ts`); drafts removed on explicit sign-out, markers kept until reconciled or the tab is closed ([tz-trading-refactor.md](tz-trading-refactor.md) §15) |

Nothing secret is written to `localStorage`, `sessionStorage` or IndexedDB;
`src/securityBoundary.test.ts` guards the `localStorage` sink and the absence of
Admin namespaces. Frontend guards are UX only.

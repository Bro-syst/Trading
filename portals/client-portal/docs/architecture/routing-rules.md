# Client Portal Routing

Status: `active_policy`

All routes are declared in one table, `appRoutes` in
`src/core/router/routes.tsx` (a plain `RouteObject[]`). The `AppRoutes`
component (`AppRoutes.tsx`) renders it with `useRoutes` inside one `Suspense`
with a localized loading status. Every routed page is `lazy()`-loaded through a
public export.

The portal intentionally stays on `BrowserRouter` + `useRoutes`: it has no
route loaders or actions (server state lives in TanStack Query). Move to
`createBrowserRouter` only if a feature needs `useBlocker` (unsaved-changes
prompt) or route-level `errorElement`/`lazy`.

## Current routes

| Path | Access | Element | Notes |
| --- | --- | --- | --- |
| `/login` | public | `LoginPage` | Redirects an authenticated user to `state.from` or `HOME_PATH` (`/trading`). TOTP is an inline second step, not a route. |
| `/password/reset` | public | `PasswordResetRequestPage` | Email form; neutral "if the account exists" response. Not linked from the login page. |
| `/password/reset/confirm` | public | `PasswordResetConfirmPage` | Reads `#reset_token=`. |
| `/password/setup` | public | `PasswordSetupPage` | Reads `#setup_token=`. Links are not issued on client creation today. |
| `/` | protected | redirect | → `HOME_PATH` (`/trading`). |
| `/trading` | protected | `TradingPage` | Offers workspace (sources, recipient chats and queue, file review, transfer history). |
| `/settings` | protected | `SettingsPage` | Profile, sessions, TOTP, theme and locale. |
| `*` | public | `NotFoundPage` | Link back to `/login`. |

Route paths used by more than one file (`TRADING_PATH`, `SETTINGS_PATH`,
`HOME_PATH`) live in `src/core/router/paths.ts`.

## Layout route

All protected pages are children of one pathless layout route,
`ProtectedLayout` = `RequireAuth` + `AppShell` + `PageErrorBoundary` +
`<Outlet />`. A page never wraps itself in the guard or the shell, so the guard
cannot be forgotten and the shell stays mounted while navigating between
protected pages.

`PageErrorBoundary` is keyed by the pathname: a crashing page shows a localized
error **inside** the shell (navigation stays usable) and the next navigation
mounts a clean boundary. The outer `AppErrorBoundary` remains the last resort
for failures outside a page (providers, shell).

`AppShell` also sets `document.title` (`<section> · <brand>`) from the menu
entry that matches the current path; `I18nProvider` keeps `<html lang>` equal
to the selected locale.

Password pages do not redirect authenticated users.

## Guard

`RequireAuth` reads `useAuth().status`:

| Status | Rendered |
| --- | --- |
| `loading` | "Loading session" status |
| `unavailable` (network/timeout/5xx on bootstrap) | alert + "Retry" → `retryBootstrap()` |
| `blocked` (423, inactive account or user) | alert, no retry |
| `anonymous` | `<Navigate to="/login" replace state={{ from }} />` |
| `authenticated` | children |

Guards never read browser storage; status comes only from the backend session.

## Password links

Canonical links are `/password/setup#setup_token=<token>` and
`/password/reset/confirm#reset_token=<token>`. The page reads only its own key,
removes the fragment with `history.replaceState` in a layout effect before
interaction, keeps the token in memory and sends it only in the POST body.
Tokens in the query string (`token`, `setup_token`, `reset_token`) are ignored
and scrubbed. `index.html` sets `referrer` to `no-referrer`.

## Navigation

The authenticated menu is defined once, in `src/shared/navigation.tsx`
(`navRoutes`: path, catalog key, icon). `AppShell` renders it as **one**
`<nav aria-label>` landmark plus a logout button; CSS decides the presentation:

| Viewport | Presentation |
| --- | --- |
| > 900 px | Sticky left sidebar (icon + label rows) below the header. |
| ≤ 900 px | Floating bottom bar (icon above label), fixed, safe-area aware; `.app-main` reserves bottom padding so content is never covered. |

One markup for both layouts means no duplicated landmarks, no duplicated tests
and no JS viewport detection. The active item uses `NavLink`'s `isActive`
(`.app-nav-item.active`). The header carries the brand and the theme selector
(`system` / `light` / `dark`).

## Adding a protected page

1. Create the module (`src/modules/<Feature>`) and export the page from its
   `index.ts`.
2. Lazy-import it in `routes.tsx` with `lazyPage(...)` and add one child to the
   `ProtectedLayout` route. Do not wrap the page in `RequireAuth` or `AppShell`.
3. Use resource-oriented paths: `/quotes`, `/orders`, `/orders/:orderId`,
   `/deals`, `/balances`. IDs in paths are opaque; tenant scope is never in the
   URL — the backend derives it from the session.
4. Add one entry to `navRoutes` with a catalog key in both `en` and `ru`. Keep
   the bottom bar to at most 5 items; move secondary links into the page.
5. If the new page becomes the primary one, change `HOME_PATH`; the root
   redirect and the post-login default follow it.
6. If the page is role-specific (`client_admin` only), hide the link via
   `useAuth().user.roleCode`, but rely on the backend for enforcement and
   handle `forbidden` errors in the page.
7. Extend `routes.test.tsx` (anonymous redirect, authenticated render, active
   nav item) and update this document.

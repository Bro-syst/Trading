# Client Portal Routing

Status: `active_policy`

All routes are declared in one table, `src/core/router/routes.tsx`
(`useRoutes`). Every routed page is `lazy()`-loaded through a public export and
rendered inside one `Suspense` with a localized loading status.

## Current routes

| Path | Access | Element | Notes |
| --- | --- | --- | --- |
| `/login` | public | `LoginPage` | Redirects an authenticated user to `state.from` or `/settings`. TOTP is an inline second step, not a route. |
| `/password/reset` | public | `PasswordResetRequestPage` | Email form; neutral "if the account exists" response. Not linked from the login page. |
| `/password/reset/confirm` | public | `PasswordResetConfirmPage` | Reads `#reset_token=`. |
| `/password/setup` | public | `PasswordSetupPage` | Reads `#setup_token=`. Links are not issued on client creation today. |
| `/` | protected | redirect | → `/settings`. |
| `/settings` | protected | `AppShell` + `SettingsPage` | The only protected page. |
| `*` | public | `NotFoundPage` | Link back to `/login`. |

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

`AppShell` renders the brand header and a nav with a `Settings` link and a
`Logout` button (logout → `/login`). It is the layout for every protected page.

## Adding a protected page (future OTC modules)

1. Create the module (`src/modules/<Feature>`) and export the page from its
   `index.ts`.
2. Lazy-import it in `routes.tsx` and add a route wrapped as
   `<RequireAuth><AppShell><FeaturePage /></AppShell></RequireAuth>`. Prefer a
   small helper (e.g. `protectedPage(element)`) over copying
   `ProtectedSettings` per page.
3. Use resource-oriented paths: `/quotes`, `/orders`, `/orders/:orderId`,
   `/deals`, `/balances`. IDs in paths are opaque; tenant scope is never in the
   URL — the backend derives it from the session.
4. Add a `NavLink` to `AppShell` with a catalog key in both `en` and `ru`.
5. Decide whether `/` should still redirect to `/settings` or to the new
   primary page; update `RootRedirect` and the login default destination
   together.
6. If the page is role-specific (`client_admin` only), hide the link via
   `useAuth().user.roleCode`, but rely on the backend for enforcement and
   handle `forbidden` errors in the page.
7. Extend `routes.test.tsx` (anonymous redirect, authenticated render, nav
   link) and update this document.

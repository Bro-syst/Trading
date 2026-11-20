# Routing And Navigation Rules

Status: `active_policy`.

This document describes the Admin Portal route tree and how routes are added
or changed. Authentication-flow specifics live in
[`login-app-architecture.md`](login-app-architecture.md). Client browser
routes belong exclusively to the separate `client-portal` package.

## Current Route Table

Source: [`src/core/router/routes.tsx`](../../src/core/router/routes.tsx).

| Path | Page (owner) | Guard | Notes |
|---|---|---|---|
| `/login` | `LoginPage` (`src/app/pages`) | public | password step, then inline TOTP step when required |
| `/password-setup` | `PasswordSetupPage` (`src/app/pages`) | public | canonical; `#setup_token=` fragment |
| `/auth/password-setup` | `PasswordSetupPage` | public | compatibility alias |
| `/admin/password-setup` | `PasswordSetupPage` | public | compatibility alias |
| `/password-reset/request` | `PasswordResetRequestPage` (`src/app/pages`) | public | canonical |
| `/password-reset/confirm` | `PasswordResetConfirmPage` (`src/app/pages`) | public | canonical; `#reset_token=` fragment |
| `/admin/password-reset` | `PasswordResetConfirmPage` | public | compatibility alias |
| `/` | redirect to `/admins` | `RequireAuth` | default landing route |
| `/admins` | `AdminsPage` (`Admins`) | `RequireAuth` | list + create form |
| `/admins/:adminId` | `AdminDetailPage` (`Admins`) | `RequireAuth` | detail + lifecycle commands |
| `/clients` | `ClientsPage` (`Clients`) | `RequireAuth` | `?offset=` URL-owned pagination |
| `/clients/:clientAccountId` | `ClientDetailPage` (`Clients`) | `RequireAuth` | UUID param; `?accountOffset=`, `?userOffset=` |
| `/settings` | `SettingsPage` (`Settings`) | `RequireAuth` | `?tab=security` selects the security tab |
| `*` | `NotFoundPage` (`src/shared/pages`) | public | must stay last |

Shell navigation (`src/shared/ui/AppShell/AppShell.tsx`, desktop and mobile)
links to `/settings`, `/admins` and `/clients`.

## Route Ownership

The single route table lives in
[`src/core/router/routes.tsx`](../../src/core/router/routes.tsx). Route guards
live in [`src/core/router/routeGuards.tsx`](../../src/core/router/routeGuards.tsx).

- there is one route tree for the whole app;
- modules do not define their own router instances;
- a module exposes page components through its `index.ts`; the route table
  imports those public exports and binds them to paths;
- pages stay inside the owning module (`src/modules/<Domain>/pages`) or, for
  app-level public flows, inside `src/app/pages`.

## Adding A Route

To add a route:

1. confirm the owner module and an accepted TZ that lists the route;
2. implement the page under the owning module's `pages/` (or `src/app/pages`
   for public auth flows);
3. export the page from the module `index.ts`;
4. register the path in `routes.tsx` following the conventions below;
5. wrap the route in the correct guard;
6. add route/page tests (loading, empty, error, success, guard behavior).

Do not register a route to a component imported from a module's internal path.
Import only through the module public boundary.

## Code-Splitting Convention

Every routed page is lazy-loaded so each route is its own chunk:

```ts
const FooPage = lazy(() =>
  import('@/modules/Foo').then((m) => ({ default: m.FooPage })),
)
```

- always go through the module public export, not an internal file path;
- the named-export-to-`default` mapping above is the required form because
  modules expose named exports;
- a top-level `Suspense` boundary renders the loading fallback; do not add ad
  hoc per-route fallbacks unless a TZ requires a distinct one.

## Route Guards

Authenticated routes must be wrapped by `RequireAuth`:

```tsx
{
  path: '/foo',
  element: (
    <RequireAuth>
      <FooPage />
    </RequireAuth>
  ),
}
```

Rules:

- public routes (`/login`, password setup/reset) must not be wrapped by
  `RequireAuth`;
- the root path `/` is an authenticated redirect to the default landing route
  (`/admins`);
- the catch-all `*` route renders `NotFoundPage` and stays last in the table;
- guards are the only authorization boundary the browser enforces for
  navigation; backend remains the real enforcement (see
  [`backend-contracts.md`](backend-contracts.md)).
- protected routes render an accessible loading state while auth bootstrap is
  pending, a non-redirecting blocked state for inactive access, and a generic
  unavailable state with retry for transient or invalid bootstrap failures;
  only a confirmed anonymous state redirects to `/login`.

## Permission-Gated Routes

`RequireAuth` only proves an authenticated session. When a route or action must
also depend on an administrator permission, use the display-guard mechanism
documented in [`package-structure.md`](package-structure.md) (the `Can`
component and `abilities`), driven by `adminUser.permissions`.

Rules:

- permission gating is a display guard only; the backend must still reject
  unauthorized requests;
- a permission-gated route must still render a safe state (redirect, not-found
  or forbidden) for an authenticated administrator who lacks the permission, as
  defined by its TZ;
- the required permission for a route must be listed in the route's TZ before
  implementation;
- never invent permission strings in the UI; use values the backend supplies in
  `adminUser.permissions`.

## Path Conventions

- use lowercase, hyphenated, resource-oriented paths (`/admins`,
  `/password-reset/request`);
- detail routes use a typed param segment (`/admins/:adminId`); read params
  through router hooks, never by parsing `window.location`;
- list-then-detail navigation goes through router navigation, not full page
  reloads;
- product-facing path names follow the terminology rules in
  [`architecture.md`](architecture.md); do not name paths after internal
  backend services.

Pagination and tab state that must survive reload or back/forward navigation
lives in the URL query string, is normalized on read and is written with
router navigation.

## Canonical Routes And Compatibility Aliases

Some flows expose a canonical path plus legacy aliases (for example
`/password-setup` with `/auth/password-setup` and `/admin/password-setup`).

- new UI links and backend-generated links must use the canonical path;
- existing aliases may remain for already-issued links;
- a new alias must not be added without a TZ that records why it is needed and
  its removal/migration plan;
- do not rename or remove a public route (canonical or alias) without TZ
  approval, because external links may depend on it.

## Required Tests

Route and navigation changes require tests proving:

- the guard wraps protected routes and blocks unauthenticated access;
- authenticated users are redirected away from public auth routes when relevant;
- the root redirect resolves to the default landing route;
- route params reach the page and drive the correct request;
- unknown paths render `NotFoundPage`;
- permission-gated routes render a safe state when the permission is absent.

Paginated list/detail routes (such as `Clients`) additionally prove loading,
empty, error, success, not-found, normalized pagination and post-command
refresh/navigation behavior.

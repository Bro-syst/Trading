# Package And Module Structure

Status: `active_policy`.

This document defines the structure of the OTC Desk Admin Portal. The
client-facing runtime is isolated in the sibling `client-portal` package.

## App Structure

```text
admin-portal/
  docs/architecture/     architecture policy (this folder)
  src/
    app/                 App, providers, public auth pages
    core/                cross-cutting runtime
    modules/             domain modules (Admins, AdminSecurity, Clients, Settings)
    shared/              domain-neutral UI, shell, icons, storage keys
    theme/tokens.css     CSS tokens
    main.tsx             entrypoint (StrictMode + AppProviders + App)
    index.css
    setupTests.ts        Vitest setup (jest-dom)
  .env.example           VITE_* defaults
  .eslintrc.cjs
  Dockerfile             production image (build context: portals/)
  index.html             title "OTC Desk Admin", Referrer-Policy no-referrer
  package.json           @otc/admin-panel
  postcss.config.cjs
  tailwind.config.cjs
  tsconfig.json          extends ../tsconfig.base.json, alias @/* -> src/*
  vite.config.ts         dev proxy, alias, Vitest + coverage thresholds
```

## Layer Ownership

`src/app`:

- root `App`;
- global provider composition;
- app-level public pages such as login and password access flows.

`src/core`:

- API client and interceptors;
- auth service, context and auth events;
- authorization display guards (`auth/rbac`);
- router, routes and route guards;
- i18n provider and message dictionaries;
- theme provider;
- app settings provider;
- environment/config access (`config/env.ts`);
- password policy projection (`security/passwordPolicy.ts`);
- portal-scoped query client ownership (`query/`);
- bounded frontend diagnostics and the application error boundary
  (`diagnostics/`, `errors/`).

`src/modules`:

- administrator business modules;
- module-owned API functions, models, pages, UI and tests.

`src/shared`:

- app-local, domain-neutral UI primitives;
- app shell/public shell;
- icons, brand constants, storage key helpers;
- shared pages such as `NotFoundPage`.

`src/theme`:

- app-owned CSS tokens and theme variables.

## Module Structure

New modules should follow this shape:

```text
src/modules/<Domain>/
  index.ts
  api/
    <domain>Api.ts
    <domain>Api.test.ts
  model/
  pages/
  ui/
  lib/
  types/
```

Small modules do not need every folder on day one. Add folders only when there
is a real file to put there.

## Current Modules

| Module | Responsibility | Public exports (`index.ts`) |
|---|---|---|
| `Admins` | administrator list, detail, creation and lifecycle commands | `AdminsPage`, `AdminDetailPage` |
| `Clients` | staff (client users of the single Trading workspace account): paged list, add user, lifecycle/security commands over `/api/admin/v1/staff` and `/api/admin/v1/client-users/*` | `StaffPage` |
| `Settings` | own account summary, theme/locale, own sessions | `SettingsPage` |
| `AdminSecurity` | own TOTP enrollment, confirmation and disabling | `AdminTotpPanel` (used by `Settings`) |

Each module keeps transport DTOs, frontend models, mappers, hooks, pages and UI
states module-local. No module imports Client Portal code or backend models.

App-level public pages live in `src/app/pages`: `LoginPage` (password + TOTP
step) and `PasswordAccessPages` (setup, reset request, reset confirm).

## Public Exports

`index.ts` is the module boundary for production imports from outside the
module.

Allowed:

```ts
import { AdminsPage } from '@/modules/Admins'
```

Avoid in production code outside the owning module:

```ts
import { mapAdminListItem } from '@/modules/Admins/api/adminsApi'
```

Exception: tests may import local internals from the unit they test when that
keeps the test focused and does not create production coupling.

## Authorization Display Guards (RBAC)

Authorization display guards live in
[`src/core/auth/rbac`](../../src/core/auth/rbac):

- `Can.tsx` renders its children only when the signed-in administrator holds the
  required ability;
- `abilities.ts` defines the `Ability` type used by `Can`.

Rules:

- abilities are read from `adminUser.permissions`, which the backend supplies
  during auth bootstrap/login; the frontend never invents permission strings;
- `Can` and route-level permission checks are display guards only. The backend
  remains the enforcement boundary (see
  [`backend-contracts.md`](backend-contracts.md) security rules);
- use this mechanism for permission-gated UI and for permission-gated routes
  (see [`routing-rules.md`](routing-rules.md));
- a module that introduces a permission-gated action or route must list the
  required ability in its TZ before implementation.

Current status: this layer is scaffolding. `Can` is implemented and reads real
permissions, but it is not yet wired into any module or route, and `Ability` is
still an open `string` type. When the first permission-gated feature is built,
its TZ should tighten `Ability` to the accepted permission set and add the
required guard tests. Until then, do not delete this layer; extend it.

## Browser Storage

All keys go through `getStorageKey()` in `src/shared/storage/storageKeys.ts`
(namespace prefix `otc_admin_portal:`). Current
keys: `last_login_email`, `locale_v1`, `theme_mode_v1`, `app_preferences_v1`,
`sidebar.collapsed`. `public/theme-init.js` reads `theme_mode_v1` directly (it
runs before the bundle) and must stay in sync with `ThemeProvider`. Only non-secret convenience data may be stored; see
[`login-app-architecture.md`](login-app-architecture.md).

## Shared Code

Use `src/shared` for app-local, domain-neutral primitives only.

Before moving code to `shared`, confirm:

- at least two real app-local consumers exist;
- the API is neutral and not tied to one module's terminology;
- accessibility and behavior contracts are documented by tests;
- the move does not force broad refactors in unrelated modules.

## Naming

Use domain names administrators understand and the current OTC Desk
ownership model:

- `Admins`;
- `Settings`;
- `AdminSecurity`;
- `Clients`.

`<Domain>` in these docs is a placeholder. A new module's TZ names the exact
OTC Desk domain (PascalCase folder, for example `src/modules/Quotes`) before
the folder is created.

Avoid naming UI modules after internal backend services unless the module is
strictly diagnostic/operator tooling and the TZ explicitly approves the term.

## File Size Guidance

There is no hard line-count rule, but large files must trigger review.

Consider splitting when:

- a component mixes data fetching, mapping, layout and form logic;
- a test file becomes hard to navigate;
- a module API file contains unrelated endpoint families;
- a hook contains multiple independent scenarios;
- a page owns command orchestration that belongs in a model hook.

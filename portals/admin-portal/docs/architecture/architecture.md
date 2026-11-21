# Admin Portal Architecture Overview

Status: `active_policy`.

This document defines the architecture principles of the OTC Desk Admin
Portal. Folder and module rules are in
[`package-structure.md`](package-structure.md).

## Product Architecture

The Admin Portal is the internal operator workspace of OTC Desk. Current
product scope (see [OTC Desk overview](../../../docs/product/otc-desk-overview.md)):

- administrator sign-in (password + optional TOTP), password reset by email
  link, password setup link confirmation; no self-registration and no
  "change own password" form;
- administrator management (`Admins`): list, detail, create with email +
  initial password, block, archive, revoke sessions;
- staff management (`Clients` module, route `/staff`): the users of the single
  Trading workspace account (resolved by the server, no account id in the UI),
  adding a user, lifecycle commands, session revocation, TOTP reset and
  password replacement;
- own settings (`Settings`, `AdminSecurity`): account summary, theme, locale,
  own TOTP, own sessions.

`Clients` is an administrator-only view of Client IAM users. It uses only
`/api/admin/v1/staff` and `/api/admin/v1/client-users/*` and never calls the
Client Portal namespace `/api/client/v1/*`. Whether administrators may act in
the Client Portal is an open decision
([ADR-0002](../../../docs/adr/0002-admin-access-to-client-portal.md)); until it
is accepted, nothing in this app may depend on it.

Future OTC Desk modules (for example trading or reporting areas) are added as
new domain modules under the same rules; see
[`development-guide.md`](development-guide.md#adding-a-new-module-or-page).

The app has one runtime, one route tree and one browser-facing backend
namespace:

- runtime: React 18 + Vite 5 + TypeScript;
- routing: `react-router-dom` v6 (`BrowserRouter`, lazy route table);
- server state: TanStack Query (one portal-scoped `QueryClient`);
- runtime validation: Zod (environment, forms, response decoding);
- API transport: one Axios instance (`src/core/api/apiClient.ts`) with
  interceptors;
- API boundary: `/api/admin/v1/*`;
- authentication: backend-driven cookie session (`otc_admin_*` cookies) with
  CSRF double-submit (`otc_admin_csrf` cookie -> `X-CSRF-Token` header);
- i18n: app-owned dictionaries in `src/core/i18n` (`en`, `ru`, `es`, `zh`);
- styling: Tailwind CSS with app-owned CSS tokens (`src/theme/tokens.css`),
  light/dark theme (`.dark` class on `<html>`). Tokens that need transparency
  are Tailwind colors built with `color-mix()` (`bg-primary/20`,
  `bg-surface/95`); `bg-[var(--x)]/20` produces no CSS in Tailwind 3. The saved
  or system theme is applied before first paint by `public/theme-init.js`
  (external file because CSP allows only `script-src 'self'`).
- color scheme: based on JetBrains PyCharm New UI themes (Int UI Light /
  Int UI Dark). Surface tokens are in `tokens.css`; status colors are the
  semantic Tailwind palettes `success`, `danger`, `warning`, `neutral`, `info`
  in `tailwind.config.cjs`. Default Tailwind hues are removed from the theme,
  so only project colors can be used.

Provider order (`src/app/providers/AppProviders.tsx`):
`QueryClientProvider` -> `ThemeProvider` -> `I18nProvider` ->
`AppErrorBoundary` -> `AppSettingsProvider` -> `BrowserRouter` ->
`AuthProvider` -> `App`.

## Core Principles

### 1. App Boundary

`admin-portal` owns its navigation, routes, session state, product language and
admin backend contracts. It must not import runtime internals from other
frontends or call non-admin browser APIs.

### 2. Backend API As Browser Boundary

Browser code calls only OTC Desk admin backend routes under `/api/admin/v1/*`.
Raw internal services, database endpoints and provider APIs must never become
browser-facing dependencies.

### 3. Module-First Growth

New functionality grows through a domain module under `src/modules/<Domain>`.
A module may contain `api`, `model`, `pages`, `ui`, `lib`, `types` and tests.
Move code to `src/shared` only after real app-local reuse exists.

Example: in `src/modules/Clients` the list/form/command models stay
distinct from transport DTOs; client persistence and lifecycle decisions
remain backend-owned.

### 4. Contract At The Edge

Backend DTOs are parsed and mapped at the module API boundary. UI components
receive frontend models in camelCase, not raw transport payloads.

### 5. Infrastructure In Core

Cross-cutting runtime concerns belong in `src/core`:

- API client and interceptors;
- auth context and auth events;
- shared private server-state/query ownership and cancellation;
- fail-fast runtime configuration and bounded diagnostics;
- router and route guards;
- i18n;
- theme;
- app settings.

Feature modules consume these services through public hooks/functions and must
not duplicate core behavior.

### 6. Server State And Application Failure Boundary

The root provider owns one `QueryClient` for the lifetime of the Admin Portal.
Server-owned reads use namespaced query keys and consume the query function's
`AbortSignal`; components do not create independent caches or retain raw
transport errors. The auth provider clears the portal-scoped cache on logout,
confirmed unauthorized state and authenticated administrator identity change.
TOTP provisioning material, password values and login challenges never enter
the shared cache.

Environment configuration is parsed once before application use and fails
closed on malformed URLs, timeouts or release identifiers. Every request gets
a canonical UUID request ID, supported locale and bounded application version.
The application error boundary renders only localized safe copy and sends one
fixed-schema diagnostic event; errors, stacks, URLs and user-controlled values
are not diagnostic fields.

### 7. Testability By Design

API mappers, hooks, route guards, UI states and security-sensitive behavior must
be directly testable. Keep components, hooks and API functions small enough that
tests can prove both success and failure paths.

### 8. Product Language Discipline

UI text must use administrator-facing product language. Internal backend names
may appear only in developer docs, API modules and diagnostic/support contexts
where they help operators resolve an issue.

Baseline product terms:

| Concept | Preferred UI term | Avoid in UI unless diagnostic |
|---|---|---|
| Administrator account | Administrator | `admin_user`, `platform_admin` |
| Current signed-in administrator | Your account | `current principal`, `actor` |
| Authentication session | Session | `token`, `cookie record` |
| Blocked administrator | Blocked | `inactive lock`, `disabled principal` |
| Archived administrator | Archived | `soft-deleted`, `tombstoned` |
| TOTP factor | Authenticator app | `totp secret`, `mfa seed` |
| Password setup | Password setup | `initial credential bootstrap` |
| Password reset | Password reset | `credential recovery token` |
| Request/support identifier | Request ID | `trace id`, `correlation internals` |

When a new module introduces domain terms, its TZ must add or reference the
operator-facing terminology before implementation.

### 9. Production-Ready By Default

Every accepted implementation must be suitable for production use unless the TZ
explicitly marks the work as a non-production spike. Production-ready means:

- scope is implemented exactly as agreed in the TZ;
- code follows the layer boundaries in this folder;
- SOLID rules are satisfied or exceptions are documented;
- changed production code has at least 90% coverage for the changed slice and
  the whole-app thresholds in `vite.config.ts` (90% statements, branches,
  functions, lines) still pass;
- `npm test`, `npm run lint` and `npm run build` pass before acceptance;
- security, error, loading and empty states are implemented;
- known limitations are documented as future work, not hidden in code.

## SOLID Rules

Single Responsibility:

- one component renders one coherent UI area;
- one hook orchestrates one scenario;
- one API function calls one endpoint or command;
- one mapper translates one payload shape.

Open/Closed:

- add new modules/routes without rewriting unrelated modules;
- extend existing local patterns before adding a new abstraction.

Liskov:

- shared primitives keep stable accessibility and behavior contracts;
- replacing an implementation must not surprise existing consumers.

Interface Segregation:

- avoid giant prop objects and catch-all types;
- separate list item, detail, form input, command result and transport types.

Dependency Inversion:

- UI and hooks depend on module API functions and frontend models;
- low-level transport details stay in `core/api` and module `api/`.

## Anti-Patterns

Do not introduce:

- direct `axios` calls from pages/components;
- raw backend DTOs in UI;
- browser calls outside `/api/admin/v1/*`;
- module imports that bypass another module's public boundary;
- shared domain components before a second consumer exists;
- broad refactors inside narrow TZ work;
- UI labels copied from internal backend terms;
- tests that only assert rendering without behavior.

## Architecture Decision Rule

When choosing between two designs:

1. Prefer the one that follows existing local patterns.
2. Prefer the one with fewer cross-module dependencies.
3. Prefer explicit DTO mapping over implicit shape reuse.
4. Prefer testable small pieces over clever generic abstractions.
5. Document exceptions in the owning TZ.

## Acceptance Rule

No feature is accepted as production code until architecture boundaries,
backend contracts, SOLID rules, tests, coverage and verification commands are
all satisfied. Reviewers must reject code that works only on the happy path or
depends on undocumented backend behavior.

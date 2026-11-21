# Development Guide

Status: `active_policy`.

This document defines practical development rules for the OTC Desk Admin
Portal. Setup and commands are in the [package README](../../README.md).

## Environment

- Node.js 22 (as in the `Dockerfile`), npm with the committed
  `package-lock.json`;
- backend on `http://127.0.0.1:8011` for manual runs (Vite proxies `/api`);
- before handing work over: `npm run lint`, `npm test`,
  `npm run test:coverage`, `npm run build` from `admin-portal/`.

## Before Implementation

Before writing code, confirm:

- owner module;
- accepted TZ or documented scope;
- backend contract readiness;
- route/navigation impact;
- security and permission requirements;
- required tests and coverage target;
- documentation updates.

If any of these are unknown, the correct first task is discovery/TZ work.

## Implementation Rules

Use local ownership:

- admin user management belongs in `src/modules/Admins`;
- staff (client user) management belongs in `src/modules/Clients`;
- current admin settings belong in `src/modules/Settings`;
- admin security factors belong in `src/modules/AdminSecurity`;
- new domains belong in `src/modules/<Domain>`;
- cross-cutting runtime behavior belongs in `src/core`;
- reusable neutral UI belongs in `src/shared`.

Keep changes narrow:

- do not refactor unrelated modules;
- do not rename public routes without TZ approval;
- do not change shared primitives to solve a one-module problem;
- do not add dependencies without documenting why local code is insufficient;
- do not change auth/API interceptors as part of a feature unless the TZ covers
  the cross-cutting impact.

Production implementation must satisfy:

- the accepted TZ;
- SOLID rules from `architecture.md`;
- backend contract rules from `backend-contracts.md`;
- testing and 90% coverage policy from `testing-strategy.md`;
- acceptance checklist from `architecture-review-checklist.md`.

## Cross-Cutting Rules

- HTTP only through module `api/` functions using `apiClient`; never `axios`
  or `fetch` from pages, components or hooks.
- Server reads use TanStack Query with a namespaced key (`['<domain>', ...]`)
  and pass the query `signal` to the API function; no secrets or raw payloads
  in keys. Mutations refresh affected queries explicitly.
- Decode every response at the API boundary (Zod or explicit readers) through
  the shared decoder; invalid payloads become `api_response_contract_invalid`.
- All UI text comes from `src/core/i18n/messages.ts`; add every new key to all
  four dictionaries (`en`, `ru`, `es`, `zh`). Format dates/numbers with the
  locale's `intlCode`.
- Use theme tokens (`var(--...)` from `src/theme/tokens.css`) instead of raw
  colors so light and dark themes both work.
- Browser storage only through `getStorageKey()` and only for non-secret
  convenience data.
- New `VITE_*` variables must be parsed in `src/core/config/env.ts`, added to
  `.env.example` and the `Dockerfile` build args, and documented in the README.
- Passwords, TOTP codes, provisioning secrets and tokens stay in component
  memory only: never in storage, query cache, logs, URLs or retry queues.

## Adding A New Module Or Page

For a future OTC Desk feature (for example a new trading or reporting area):

1. Write and agree a TZ ([`tz-writing-rules.md`](tz-writing-rules.md)):
   owner module, routes, backend endpoints with readiness, UI states,
   permissions, tests.
2. Confirm the backend endpoints exist under `/api/admin/v1/*` and add them to
   the registry in [`backend-contracts.md`](backend-contracts.md).
3. Create `src/modules/<Domain>/` with only the folders you need:
   - `api/<domain>Api.ts` - transport types, decoders, mappers, one function
     per endpoint, plus `<domain>Api.test.ts` contract tests;
   - `model/` - frontend types and hooks (`use<Thing>.ts`) wrapping
     `useQuery`/mutations;
   - `ui/` - presentational components and forms;
   - `pages/` - routed pages composing hooks and UI inside `AppShell`;
   - `index.ts` - export only the routed pages (and components another
     module genuinely needs).
4. Register the route in `src/core/router/routes.tsx` with `lazy()` through
   the module's `index.ts`, wrapped in `RequireAuth`, before the `*` route.
5. Add a navigation item in `src/shared/ui/AppShell/AppShell.tsx` if the page
   is a top-level section, with an i18n label.
6. Add i18n keys for all locales.
7. Write tests next to the code (API contract, hooks, UI states, page/route,
   security cases) and keep coverage at or above 90%.
8. Update this folder: route table in [`routing-rules.md`](routing-rules.md),
   module table in [`package-structure.md`](package-structure.md), endpoint
   registry, and the README feature list.

A page added to an existing module follows steps 3-8 within that module.

## Component Rules

Components must be:

- typed;
- small;
- accessible;
- free of direct HTTP calls;
- free of backend DTO parsing;
- tested when they contain behavior, branching or user interaction.

Split components when:

- the file becomes hard to scan;
- multiple states are mixed in one JSX block;
- form logic and display logic compete;
- table/action behavior becomes scenario-specific.

## Hook Rules

Hooks must:

- own one scenario;
- expose explicit loading/error/data/action state;
- call API functions, not raw clients;
- keep side effects visible;
- be tested when they contain branching or async behavior.

## Form Rules

Forms must define:

- initial state;
- client validation;
- server validation/error mapping;
- submit disabled/loading behavior;
- success behavior;
- cancellation/reset behavior when applicable.

Security-sensitive forms require regression tests.

## Table/List Rules

Tables and lists must define:

- loading state;
- empty state;
- error state;
- pagination/filter behavior when applicable;
- row identity;
- detail navigation;
- permission/action visibility.

Never use array index as stable row identity when backend refs exist.

## Command Rules

Admin commands must not be added until TZ defines:

- backend route;
- permission;
- CSRF/idempotency requirement;
- reason/audit requirement when applicable;
- confirmation UX;
- success/error state;
- regression tests.

Read-only screens must not show disabled command buttons unless product/design
explicitly asks for future capability hints.

## Documentation During Implementation

Update docs when implementation changes:

- routes;
- module ownership;
- backend endpoints;
- user-facing terminology;
- testing commands;
- known limitations.

Docs should describe current truth, not aspirational behavior hidden as if it
already exists.

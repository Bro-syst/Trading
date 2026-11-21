# Client Portal Package Structure

Status: `active_policy`

## Current tree

```text
client-portal/
  Dockerfile            # build + non-root Nginx runtime (build context: portals/)
  index.html            # entry; <meta name="referrer" content="no-referrer">
  package.json          # @otc/client-portal; scripts dev/build/lint/test
  vite.config.ts        # dev server :5174, /api/client/v1 proxy, Vitest config
  tsconfig.json         # extends ../tsconfig.base.json; alias @/* -> src/*
  .env.example
  docs/architecture/
  src/
    main.tsx            # applies the theme, renders the React root
    index.css           # tokens (PyCharm Int UI Light/Dark palette), shell and base styles
    setupTests.ts       # jest-dom, cleanup, localStorage/cookie reset
    securityBoundary.test.ts
    app/
      App.tsx           # provider tree
      registerSignOutCleanup.ts  # wires the Trading draft cleanup to the explicit sign-out
      pages/            # LoginPage, PasswordPages (setup, reset request, reset confirm)
    core/
      api/              # apiClient (axios + interceptors), clientApi (endpoints + Zod), errors
      auth/             # AuthProvider, AuthContext, useAuth, authRuntime (CSRF name, unauthorized and
                        # signed-out subscriptions), passwordAccessToken
      config/           # env.ts (validated VITE_* config)
      diagnostics/      # frontendDiagnostics (fixed-schema console event)
      errors/           # AppErrorBoundary, PageErrorBoundary (inside the shell)
      i18n/             # I18nProvider, typed en/ru catalog, useI18n
      query/            # createPortalQueryClient
      router/           # routes.tsx (route table), AppRoutes (useRoutes + Suspense), ProtectedLayout
                        # (guard + shell + page boundary), RequireAuth, paths
      theme.ts          # resolve/apply light|dark|system, follow OS changes
      security/         # passwordPolicy (Zod)
      preferences.ts    # theme/locale/last-email in localStorage
    modules/
      Trading/          # offers, chats/queue, review, history; see "Trading module" below
      Settings/         # SettingsPage: profile, sessions, theme/locale
      ClientSecurity/   # ClientTotpPanel: TOTP status/enroll/disable
    shared/
      AppShell.tsx      # authenticated layout: header + one responsive <nav>
      navigation.tsx    # navRoutes: single source of the menu
      ThemeSelect.tsx   # system/light/dark selector
      PublicShell.tsx   # public card layout
      ConfirmDialog.tsx # accessible modal confirmation
      NotFoundPage.tsx
```

Tests are colocated as `*.test.ts(x)`.

## Trading module

`modules/Trading` already follows the `api/ model/ ui/ pages/` split (it has no `hooks/`;
queries are `queryOptions` in `api/` and component-local `useQuery` calls):

```text
modules/Trading/
  index.ts          # public export: TradingPage (the router imports '@/modules/Trading')
  api/              # tradingApi.ts, tradingTransferApi.ts, tradingFilesApi.ts: every apiClient call,
                    # strict Zod decoding, queryOptions for the reference lists
  model/            # storageKeys.ts (all sessionStorage keys), persistedState.ts (write + notify,
                    # useSyncExternalStore hooks), signOutCleanup.ts (draft removal on explicit sign-out),
                    # tradingSchema.ts, unknownLabels.ts, bankKey.ts
  ui/               # the 15 components and useModalFocus.ts
  pages/            # TradingPage.tsx and trading.css (only the page imports the stylesheet)
  Characterization.*.test.tsx   # cross-component behaviour tests stay at the module root
```

Tests of one component sit next to it; tests that mount the whole page are in `pages/`.

## Ownership rules

- `core` owns transport, auth state, config, routing, i18n and cross-cutting
  policy. It must not contain feature presentation or business decisions.
- `modules/<Name>` owns one feature. Each module exposes a public `index.ts`;
  other code imports only from it. One exception: `app/registerSignOutCleanup.ts`
  imports `modules/Trading/model/signOutCleanup.ts` directly, because the
  Trading `index.ts` exports the lazily loaded page and the sign-out cleanup must
  run even when that chunk was never loaded (see tz-trading-refactor.md §15).
- `shared` holds domain-neutral UI with more than one real consumer.
- `app/pages` holds the public auth pages only.

## Layout for new feature modules

`core/api/clientApi.ts` holds the auth/session/TOTP/password endpoints and is
reserved for them; Trading already keeps its own adapters in `modules/Trading/api/`.
New OTC modules keep their own API and models:

```text
src/modules/<Feature>/
  api/<feature>Api.ts      # paths, Zod DTO schemas, DTO -> model mapping
  model/types.ts           # camelCase frontend models
  hooks/use<Feature>.ts    # TanStack Query hooks (query keys owned here)
  pages/<Feature>Page.tsx
  ui/                      # presentational components
  index.ts                 # public exports (pages for the router)
```

Keep transport DTOs, frontend models and form inputs as separate types.
Imports from `../admin-portal` are forbidden.

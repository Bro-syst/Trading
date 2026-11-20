# Login And Auth Architecture

Status: `active_policy`.

This document defines the local authentication and password access architecture
for the OTC Desk Admin Portal.

## Responsibilities

There is no self-registration. Administrator accounts are created by another
administrator (`/admins`, email + initial password) or by the backend operator
CLI. There is no "change own password" form and no web flow to change another
administrator's password; a forgotten password is recovered by the email
reset link.

The Admin Portal owns these browser flows:

- administrator login: password step, then an inline TOTP step when the
  backend answers `totp_required`;
- current session bootstrap;
- logout;
- password setup confirmation;
- password reset request;
- password reset confirmation;
- redirect back to the protected route after successful login.

The Admin Portal does not own:

- backend password policy enforcement;
- token minting or validation;
- session trust decisions;
- permission enforcement;
- long-term storage of secrets or reset/setup tokens.

## Route Baseline

Current public access routes:

- `/login`;
- `/password-setup` canonical first-password setup route;
- `/password-reset/request` canonical password reset request route;
- `/password-reset/confirm` canonical password reset confirmation route.

Compatibility aliases:

- `/auth/password-setup` legacy setup link alias;
- `/admin/password-setup` legacy setup link alias;
- `/admin/password-reset` legacy reset confirmation alias.

New UI links and backend-generated delivery links must use the canonical routes
with the purpose-specific fragment described below.
Compatibility aliases may remain for already-issued links, but new aliases must
not be added without a TZ that explains the migration and removal plan.

Protected routes must be wrapped by `RequireAuth`. The root route redirects an
authenticated administrator to `/admins`.

## Components

| Concern | Location |
|---|---|
| auth API calls and DTO mapping | `src/core/auth/authService.ts` |
| auth state, bootstrap, login/TOTP/logout orchestration | `src/core/auth/AuthProvider.tsx`, `AuthContext.ts`, `useAuth.ts` |
| centralized unauthorized events | `src/core/auth/authEvents.ts`, `src/core/api/interceptors/authInterceptor.ts` |
| CSRF header from `otc_admin_csrf` cookie | `src/core/api/interceptors/csrfInterceptor.ts` |
| route guard and bootstrap states | `src/core/router/routeGuards.tsx` (`RequireAuth`) |
| fragment token consumption and scrubbing | `src/core/auth/passwordAccessToken.ts` |
| password policy projection | `src/core/security/passwordPolicy.ts` |
| pages | `src/app/pages/LoginPage.tsx`, `src/app/pages/PasswordAccessPages.tsx` |

Session cookies (`otc_admin_at`, `otc_admin_rt`) and the CSRF cookie
(`otc_admin_csrf`) are issued by the backend; application code never reads the
session cookies.

## Auth Boundary Rules

Browser auth state is backend-driven:

- bootstrap uses the current admin context endpoint;
- login posts credentials to admin auth routes;
- refresh is handled through centralized auth/API infrastructure;
- logout calls backend logout and clears local auth state;
- a confirmed bootstrap `401` becomes anonymous and may redirect to login;
- inactive/locked bootstrap responses become a distinct blocked state;
- network, timeout, server and invalid bootstrap responses become a safe
  unavailable state with retry and never cause a false logout redirect.

Bootstrap, retry, login, TOTP verification, logout and centralized unauthorized
events are generation-safe: a superseded request cannot restore an older user.
Auth-owned identity is cleared when an operation changes or ends the session.
No authenticated state is accepted at the password step when the backend returns
the memory-only `totp_required` challenge.

The frontend may remember safe convenience data such as the last login email
(`otc_admin_portal:last_login_email` in `localStorage`). It must not store passwords, reset tokens, setup tokens, session secrets, CSRF
tokens or trusted actor context in local storage.

## Password Access Rules

Password setup and reset pages must:

- consume setup only from `#setup_token=<opaque-token>` and reset only from
  `#reset_token=<opaque-token>`;
- synchronously remove the complete fragment with `history.replaceState`
  during the initial layout commit, before network calls or user interaction;
- reject query-carried secrets and immediately scrub `token`, `setup_token` and
  `reset_token` query keys without consuming their values;
- keep the consumed token only in component memory and send it only in the API
  JSON request body;
- validate password confirmation client-side;
- project the shared 8–256/uppercase/lowercase/digit/control-character policy
  for immediate feedback while relying on Backend application services as the
  final authority;
- show safe success/error messages;
- redirect to login only after successful completion when the flow requires it;
- avoid logging or persisting tokens.

The document entrypoint must declare `Referrer-Policy: no-referrer`. Password
capabilities must never be written to localStorage, sessionStorage, IndexedDB,
logs, analytics, route state or a full token-bearing URL.

## API And Security Rules

Auth API code must:

- use `apiClient`;
- rely on CSRF and error interceptors;
- map backend responses to frontend auth/session models;
- reject invalid required auth payload fields;
- expose safe localized errors to UI.

Public password setup/reset endpoints may be available before an authenticated
session, but they are still Admin API contracts and must be covered by
API/page tests.

## Required Tests

Auth and password access changes require tests for:

- successful login and redirect;
- invalid form validation;
- failed login safe error rendering;
- authenticated users not staying on `/login`;
- missing setup/reset token state;
- successful setup/reset completion state;
- purpose-specific fragment consumption, synchronous URL scrubbing, no browser
  persistence and body-only API submission;
- unauthorized bootstrap path;
- blocked, timeout/network/server/invalid bootstrap paths and successful retry;
- no backend error details or secret values in bootstrap fallbacks;
- logout state clearing when relevant.

# OTC Desk Admin Portal

Internal operator UI of OTC Desk (browser title `OTC Desk Admin`). React 18,
Vite 5, TypeScript, TanStack Query, Zod and Tailwind CSS. The app calls only
the Admin API namespace `/api/admin/v1/*` and never `/api/client/v1/*`.

Product context: [OTC Desk overview](../docs/product/otc-desk-overview.md),
[application contours](../docs/architecture/portal-contours.md). Architecture
policy for this package: [`docs/architecture/`](docs/architecture/README.md).

## What it does

There is no self-registration: administrators and staff users are created by
an existing administrator (or the first administrator by the backend CLI).

- **Sign-in** - email + password, then an inline TOTP step when the
  administrator has an authenticator app enabled. Password reset by email link
  (`/password-reset/confirm#reset_token=...`); password setup links
  (`/password-setup#setup_token=...`) are also accepted. There is no "change
  own password" form.
- **Administrators** (`/admins`, `/admins/:adminId`) - list, detail, create
  (email + initial password), block, archive, revoke sessions. Passwords of
  other administrators cannot be changed from the web UI.
- **Staff** (`/staff`, menu label "Users" / "Сотрудники", module `Clients`) -
  paged list of the users of the single Trading workspace account (the server
  resolves the account; the UI has no client-account selection or id), add a
  user with email + initial password (the backend assigns the `client_user`
  role), block/unblock/archive a user, revoke sessions, reset TOTP, replace
  the password (revokes that user's sessions). Client accounts cannot be
  created or listed from the web UI.
- **Settings** (`/settings`) - own account summary, theme and language
  (`general` tab); own TOTP and own sessions (`?tab=security`).

Whether administrators may also act in the Client Portal is an open decision:
[ADR-0002](../docs/adr/0002-admin-access-to-client-portal.md).

## Local run

Requires Node.js 22 (the version used by the [`Dockerfile`](Dockerfile)) and
the backend running on `http://127.0.0.1:8011`.

```bash
npm install
cp .env.example .env.local   # optional; defaults are fine for local work
npm run dev
```

Open `http://localhost:5173/`. The Vite dev proxy forwards `/api/admin/v1` to
the backend and rewrites `Origin`/`Referer` and dev-only cookie attributes. Proxy
overrides (dev server only, read by `vite.config.ts`):

```bash
OTC_ADMIN_DEV_API_TARGET=http://127.0.0.1:8011 npm run dev
OTC_ADMIN_DEV_PORTAL_ORIGIN=http://localhost:5173 npm run dev
```

Build-time runtime configuration ([`.env.example`](.env.example)) is parsed
and validated in `src/core/config/env.ts` before the app mounts:

| Variable | Default | Rule |
|---|---|---|
| `VITE_API_BASE_URL` | empty (same origin) | empty or an absolute HTTP(S) origin; HTTPS required in production builds |
| `VITE_API_TIMEOUT_MS` | `5000` | integer, 1000-120000 |
| `VITE_APP_VERSION` | `web-1.0.0` | 1-64 printable ASCII characters |

Create or reset a local administrator from `backend/` (password is read from a
masked prompt; see the [Admin CLI guide](../backend/docs/guides/platform_admin_cli.md)
for the `--password-stdin` automation mode):

```bash
poetry run python scripts/platform_admin_cli.py create --env dev --email admin@example.test
poetry run python scripts/platform_admin_cli.py set-password --env dev --email admin@example.test
```

## Checks

Run from `admin-portal/`:

```bash
npm run lint            # ESLint
npm test                # Vitest (jsdom)
npm run test:coverage   # Vitest + V8 coverage, 90% floor on all four metrics
npm run build           # tsc --noEmit + vite build
```

Browser journeys (Playwright + Axe against the production build) live in the
workspace [`qa/`](../qa) package; see
[release QA](../docs/development/release-qa.md).

## Production image

The [`Dockerfile`](Dockerfile) builds the SPA from the package lock and copies
only static output into a non-root Nginx image (port `8080`) with SPA
fallback, `/health`, same-origin `/api/` proxying and security headers. See
the [production deployment contract](../docs/deployment/production-deployment.md).
Open release items are tracked in the
[production gap register](../docs/development/production-backlog.md).

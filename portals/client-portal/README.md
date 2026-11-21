# OTC Desk Client Portal

Standalone React 18 + Vite 5 + TypeScript application for users of an OTC Desk
client account (roles `client_admin` and `client_user`). It has its own route
tree, auth state, cookies, storage namespace (`otc_client_portal:`) and
`/api/client/v1/*` adapters. It does not import Admin Portal code and never
calls `/api/admin/v1/*`.

## What it does today

- **Login** with email and password. If the user has TOTP enabled, the backend
  returns a short-lived challenge and the page asks for a code before a session
  exists. Repeated failures lock the login temporarily (backend settings
  `OTC_CLIENT_LOGIN_MAX_FAILED_ATTEMPTS`, `OTC_CLIENT_LOGIN_LOCK_SECONDS`).
- **Password reset** by email link (`/password/reset` →
  `/password/reset/confirm#reset_token=...`). Delivery requires the backend
  SMTP password-delivery worker.
- **Password setup** page (`/password/setup#setup_token=...`). The page exists,
  but setup links are not issued on client creation at the moment.
- **Trading** (`/trading`, the landing page after sign-in, Russian UI): offers by
  source, recipient chats and queue, file review, transfer history; see
  [package-structure](docs/architecture/package-structure.md) and
  [backend contracts](docs/architecture/backend-contracts.md).
- **Settings** (`/settings`): profile (email, role label), sessions list /
  revoke / log out everywhere, TOTP enroll/disable, light/dark theme and
  locale (en/ru). Logout is in the navigation.

There is no self-registration: an administrator creates client accounts and
users in the Admin Portal (email + initial password; the first user of an
account is `client_admin`). There is no "change own password" form. Future OTC modules (quotes/RFQ, orders, deals,
balances) will own data by `client_account_id`; see
[development guide](docs/architecture/development-guide.md).

## Run locally

Requirements: Node.js 22 (the image uses `node:22.17`), npm, and the backend
running on `http://127.0.0.1:8011` with
`OTC_CLIENT_PANEL_FRONTEND_ORIGIN=http://localhost:5174` (its default).

```bash
cp .env.example .env
npm install
npm run dev
```

Open `http://localhost:5174/`. The Vite proxy forwards `/api/client/v1/*` to
`OTC_CLIENT_DEV_API_TARGET` (default `http://127.0.0.1:8011`), rewrites
`Origin`/`Referer` to `OTC_CLIENT_DEV_PORTAL_ORIGIN` and relaxes cookie
`Secure`/`Domain`/`SameSite=None` attributes for local HTTP.

| Variable | Purpose |
| --- | --- |
| `VITE_CLIENT_API_BASE_URL` | Empty for same-origin, or an absolute HTTP(S) origin (HTTPS required in production builds). |
| `VITE_CLIENT_API_TIMEOUT_MS` | Integer 1000–120000, default `15000`. |
| `VITE_CLIENT_APP_VERSION` | Printable ASCII, max 64 chars; sent as `X-App-Version`. |
| `OTC_CLIENT_DEV_API_TARGET` | Dev proxy target only. |
| `OTC_CLIENT_DEV_PORTAL_ORIGIN` | Origin presented to the backend by the dev proxy. |

`VITE_*` values are validated in `src/core/config/env.ts` before the app mounts;
an invalid value fails startup.

To get a test user, create a client account in the Admin Portal or with the
backend [Client User CLI](../backend/docs/guides/client_user_cli.md).

## Check

```bash
npm run lint
npm test               # Vitest, jsdom
npm run test:coverage  # enforces 90% statements/branches/functions/lines
npm run build          # tsc --noEmit + vite build
```

## Production image

[`Dockerfile`](Dockerfile) builds the SPA from the lockfile and serves the
static output from a non-root Nginx image on port 8080 using
[`deployment/nginx/nginx.conf`](../deployment/nginx/nginx.conf) (SPA fallback,
`/health`, same-origin `/api/` proxy, security headers). Build it from the
`portals/` directory (the build context). See the
[production deployment contract](../docs/deployment/production-deployment.md)
and the [production backlog](../docs/development/production-backlog.md) for
what is still required before launch.

## Documentation

- [Architecture docs](docs/architecture/README.md)
- Product: [OTC Desk overview](../docs/product/otc-desk-overview.md),
  [Client Portal requirements](../docs/product/client-portal-requirements.md),
  [portal contours](../docs/architecture/portal-contours.md)
- Open decision: [ADR-0002 admin access to the client portal](../docs/adr/0002-admin-access-to-client-portal.md)

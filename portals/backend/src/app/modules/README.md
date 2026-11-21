# Backend modules

Feature modules of the running `src/app` API. Each module owns its API adapter,
application services and persistence (`api/`, `application/`,
`infrastructure/db/`); see
[`docs/architecture/module-boundaries.md`](../../../docs/architecture/module-boundaries.md).

## Current modules

| Module | Purpose |
|---|---|
| `auth_hub` | Contour-neutral credential records and hash-only password setup/reset tokens. No HTTP routes of its own. |
| `admin` | Admin Portal login/session/TOTP/password-reset APIs and internal administrator management (`/api/admin/v1/auth/*`, `/users/me`, `/admins*`). |
| `client_iam` | Client accounts and users, Client Portal auth/session/TOTP APIs (`/api/client/v1/*`) and Admin staff/client-user management (`/api/admin/v1/staff`, `/client-users/*`). |

OTC business modules (quotes/RFQ, orders, deals, settlement, balances) are not
implemented. Add one only through a reviewed TZ, following
[`docs/architecture/new-business-module-guide.md`](../../../docs/architecture/new-business-module-guide.md).

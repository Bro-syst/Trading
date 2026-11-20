# Client Portal transfer provenance

Recorded: `2026-08-28`

Status: `historical_product_provenance`

## Reference revisions

The references were read-only sources of patterns. They are not runtime,
package, Git submodule or deployment dependencies.

- WEB Kassa Backend commit:
  `a774fe590891255f7b564ab09352f2551570a250`;
- WEB Kassa Frontend commit:
  `8c32af5966af398fe33a7c294be79b4c9eebc7fe`;
- OTC Desk source baseline:
  `d97b5a3ef43c9ebd47a997494e8d485534285c04`.

Billing Backend (`/Volumes/untitled/work/projects/Billing/back`) and Billing
Frontend (`/Volumes/untitled/work/projects/Billing/front`) were later reviewed
for production engineering principles. No Billing domain module was copied.

## Backend provenance

| Capability | Primary source pattern | OTC Desk target | Adaptation boundary |
| --- | --- | --- | --- |
| Account model | `Web_kassa/back/src/app/modules/merchant_iam/infrastructure/db/models/merchant.py` | `backend/src/app/modules/client_iam/infrastructure/db/models.py` | kept identity/status/timestamps; removed merchant/payment relations |
| Account-owned users | `Web_kassa/back/src/app/modules/merchant_iam/infrastructure/db/models/merchant_user.py` | same Client IAM model file | kept required account FK, normalized email, role/status; removed cashier/email-verification behavior |
| Atomic account + first user | `Web_kassa/back/src/app/modules/merchants/application/use_cases/create_merchant.py` | `backend/src/app/modules/client_iam/application/service.py` | rewritten for OTC Desk Auth Hub, Unit of Work, audit and idempotency |
| User lifecycle | `Web_kassa/back/src/app/modules/merchant_iam/application/use_cases/set_merchant_user_status_by_id.py` | Client IAM application service | added mandatory session revocation/audit; removed merchant scope |
| Administrative password replacement | `Web_kassa/back/src/app/modules/merchant_iam/application/use_cases/set_merchant_user_password_by_id.py` | Client IAM application service | write-only password, immediate hash and session revocation |
| Admin management contract shapes | `Web_kassa/back/tests/test_admin_merchants_management_api.py` and `test_merchant_user_management_api.py` | `backend/src/app/modules/client_iam/api/admin_router.py` and tests | adapted to Admin principal, CSRF, idempotency and Client IAM ownership |
| Client authentication | existing OTC Desk Admin/Auth Hub/session/security code | Client IAM auth service, repository and `/api/client/v1/*` | reused local primitives with Client principal/account policy; no WEB Kassa auth runtime |
| Real Client TOTP challenge | no complete approved source | Client IAM TOTP service/repository/API | newly designed hash-only, expiring, attempt-limited, single-use challenge |
| CLI | `backend/scripts/platform_admin_cli.py` and management-script tests | `backend/scripts/client_user_cli.py` | added account ownership, explicit environment, safe output and session revocation |

The OTC Desk extension points reused or extended include contours,
settings, cookies, JWT, Auth Hub, session persistence, refresh rotation,
security audit/outbox and the Admin principal dependency. Client lifecycle and
Client TOTP persistence remain owned by `client_iam`.

## Frontend provenance

| Capability | Primary source pattern | OTC Desk target | Adaptation boundary |
| --- | --- | --- | --- |
| Client application scaffold | existing `frontend/` package composition | `client-portal/` | new package, environment, brand, storage prefix, API prefix and build |
| Public auth/password pages | Admin Portal login/password pages | `client-portal/src/app/pages` | Client contracts plus memory-only inline TOTP state |
| Auth provider/interceptors | Admin Portal core auth/API code | `client-portal/src/core/auth` and `src/core/api` | Client-only endpoints, CSRF cookie discovery, refresh single-flight and safe errors |
| Settings/sessions/TOTP | Admin Portal Settings/AdminSecurity modules | Client Portal Settings/ClientSecurity modules | client terminology, safe own profile and TOTP/session behavior |
| Shell/theme/i18n | Admin Portal shared shell and core services | corresponding Client Portal paths | Settings/Logout only and a unique preference namespace |
| Admin client management | Admin Portal `Admins` module plus `Web_kassa/web_kassa_front/src/modules/Users` and `src/core/merchantUsers/merchantUsersService.ts` | `frontend/src/modules/Clients` | strict account/user DTO mapping, confirmation, pagination and safe error behavior |

## Deliberately excluded source behavior

- WEB Kassa merchant credential/session tables and legacy IAM stack;
- public merchant/client registration and email verification/change;
- cashier assignment and merchant product permissions;
- dashboard, orders, payments, cashdesks, settlements, PSP, reporting, AML or
  KYB behavior;
- WEB Kassa route/navigation/product modules;
- Billing financial modules, legacy settings/main composition, response-body
  logger, legacy CLI, placeholder E2E and Dockerfile.

## Preserved design decisions

- one client account owns multiple client users;
- tenant business data belongs to `client_account_id`;
- Client and Admin authentication are isolated contours;
- OTC Desk Auth Hub/session primitives are reused instead of adding a third
  auth stack;
- repositories remain commit-free and application services own atomic work;
- passwords and security secrets are never returned through management APIs;
- account/user block or archive revokes the affected sessions;
- WEB Kassa product concepts have no route, module or navigation footprint in
  OTC Desk.

## Historical verification provenance

Independent reviews accepted the Backend and Admin Portal increments through
`cpf001-REVIEW-S7-code-r4` without waivers. The Client Portal implementation
recorded `64/64` focused tests, `70/70` full tests and
`98.78/94.81/99.10/98.78%` S/B/F/L coverage, together with Backend Client
auth/TOTP `136/136` and Admin `295/295` regressions. Those figures are preserved
in `TEST_BASELINE.md` and require a fresh independent rerun after cleanup and
production hardening.

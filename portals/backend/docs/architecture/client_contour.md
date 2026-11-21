# Client Portal Contour

Status: `active_architecture_rule`

## Purpose And Availability

This is the authoritative backend ownership baseline for the implemented
Client Portal. The contour has isolated settings/JWT/cookies, auth/session
constraints and atomic refresh rotation, account/user persistence, operator
CLI, password/session routes and a real TOTP login challenge. The separate
browser package is `client-portal/`. Current singleton Alembic head is
`0016_trading_workspace`.

## Ownership

- `client_iam` owns client accounts, users, roles/statuses, login protection,
  TOTP factors/challenges, lifecycle use cases and their safe audit facts.
- `auth_hub` owns contour-neutral account credential, password setup/reset and
  opaque-token interfaces; it does not own Client IAM lifecycle.
- shared infrastructure owns cryptography, secret protection, cookie/JWT/CSRF
  mechanics and shared session primitives; it does not branch on Client IAM
  business rules.
- the client-facing adapter uses `/api/client/v1/*`; the Admin-authenticated
  management adapter uses `/api/admin/v1/staff` and
  `/api/admin/v1/client-users/*`. Both call Client IAM
  application interfaces and neither route layer owns transactions.
- repositories never commit. Application services/Unit of Work own atomic
  state, session revocation, audit and idempotency changes.

Future client business data belongs to its business module and references
`client_account_id`; it does not belong to one `client_user`.

## Isolation Contract

`admin_panel` and `client_panel` have separate authenticated principals,
audiences, configured origins and access/refresh/CSRF cookie names. Admin Portal
calls only `/api/admin/v1/*`; Client Portal calls only `/api/client/v1/*`.
CSRF and same-origin are enforced for every mutating cookie-authenticated route.
Negative tests must prove isolation in both directions.

Client routes and Admin client-management routes use the stable safe error
envelope:

```json
{ "code": "stable_machine_code", "message": "safe human-readable message" }
```

Common Admin and Client validation/unhandled-error handlers use the same
redacted envelope and request correlation ID. Submitted input and exception
details are not reflected in responses.

Every owning product change must specify exact DTOs, statuses, errors, lifecycle
effects, idempotency/retry rules and audit behavior before implementation.

## Onboarding And Access

There is no self-registration. Trading allows exactly one Client account (the
staff workspace; unique index `uq_client_accounts_trading_workspace`), seeded by
migration `0016_trading_workspace`, so the Admin API has no account-creation
route. An administrator adds an employee to that account with
`POST /api/admin/v1/staff` (`email`, initial `password`, required
`Idempotency-Key`); the user gets role `client_user`. The operator CLI can also
add users with either role (`add-user`). The administrator hands the
initial password to the user outside the system and may replace it later
(`POST /api/admin/v1/client-users/{client_user_id}/password`, which revokes
that user's sessions). A user who forgets the password uses the e-mail reset
link (requires the SMTP worker).

Current limits: the account record has only `id`, `status` and timestamps (no
company name/profile); roles carry no different permissions; Client users
cannot change their password while signed in or manage other users of their
account; setup links (`#setup_token`) are confirmable but never issued. Admin
access to the Client Portal is open
([ADR-0002](../../../docs/adr/0002-admin-access-to-client-portal.md); default:
the admin gets a separate `client_user` account).

## Lifecycle And Security

Client accounts and users use `active`, `blocked`, `archived`; archive is
terminal and application hard delete is forbidden. Account block/archive
revokes sessions for all its users (account lifecycle is available through the
operator CLI only; the Admin API has no account routes). A normalized email is unique within a
contour and may exist once in each contour.

Passwords, session/refresh/setup/reset/challenge tokens and TOTP secrets are
never returned outside their explicitly approved one-time channel, logged,
audited or persisted raw. Client TOTP is optional until enabled; once enabled it
is a real login challenge and no session is issued before successful atomic
verification.

## Implemented surface

- contour configuration, JWT/cookies/shared constraints and refresh CAS;
- Client IAM account/user persistence and operator CLI;
- Client auth/session/password and TOTP APIs;
- Admin staff/client-user management API (`/staff`, `/client-users/*`);
- protected Admin Portal `/staff` page (`Сотрудники`);
- separate Client Portal Settings/Logout application.

Quotes/RFQ, orders, deals, settlement, balances, documents, chat, public
registration, social login and complex RBAC remain outside the current product
foundation; see the [new business module guide](new-business-module-guide.md).

Production release still requires the remaining security, deployment and operations
remediations in the
[production gap register](../../../docs/development/production-backlog.md),
while operational password delivery, Admin TOTP enforcement and common safe
errors are already implemented.

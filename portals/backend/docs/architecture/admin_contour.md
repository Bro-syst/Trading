# Admin Portal User And Security Contour

Status: `active_architecture_rule`

## Purpose

This document defines the current Admin Portal backend contour. Historical
route names may still say `admin`, but the product meaning is peer internal
users/operators, not a role hierarchy.

## Current Route Boundary

Current Admin Portal APIs use:

```text
/api/admin/v1/*
```

Current implemented areas (module `admin`):

- password login with optional TOTP challenge, current user;
- auth refresh/logout/logout-all;
- session list/revoke;
- password reset by e-mail link; setup-link confirm (no issuer yet);
- TOTP status/enrollment/confirm/disable for the signed-in admin;
- administrator list/detail/create (e-mail + initial password);
- administrator block/archive/session revoke (not on oneself).

Staff/client-user management under the same prefix (`/staff`,
`/client-users/*`) is owned by `client_iam`; see [client_contour.md](client_contour.md).

Not available on the web (CLI `scripts/platform_admin_cli.py` only): unblock an
administrator, replace another administrator's password, reset another
administrator's TOTP. No contour offers "change own password" while signed in.

The historical `/api/admin/v1/admins*` path is compatibility naming. New
user-facing documentation should describe these records as internal users or
operators unless a reviewed TZ changes the term.

## User Model

Internal users are peers by default. Do not introduce RBAC/role hierarchy in
application behavior unless a reviewed TZ adds it.

Existing `platform_admin`-style fields may remain for compatibility, but new
authorization decisions must not assume a future role model from copied source
docs.

## Session Model

Admin Portal sessions must:

- use the shared auth session persistence already implemented;
- use Admin Portal cookies only;
- use refresh rotation;
- support logout/logout-all;
- support session list/revoke for the current user;
- enforce CSRF/same-origin on mutating endpoints.

## Password Setup And Reset

Password setup/reset endpoints must:

- store only token hashes;
- avoid account enumeration;
- revoke sessions on reset where required;
- not persist token-bearing URLs;
- keep frontend-compatible request/response shapes.

## TOTP

TOTP endpoints must:

- protect secrets at rest;
- return pending enrollment data only while setup is pending;
- validate code server-side;
- expose safe status values only.

## User Lifecycle Actions

User management actions must:

- validate actor/current user;
- prevent unsafe self-actions where current service rules require it;
- revoke sessions on block/archive/session-revoke actions where required;
- create safe audit evidence;
- expose stable errors.

## Out Of Scope

This contour does not add:

- OTC business workflows (quotes, orders, deals, settlement); their Admin
  routes belong to the owning business module;
- Client IAM persistence or Client Portal behavior;
- partner portal, cashdesk/PSP/AML/KYB/Sumsub runtime;
- new role hierarchy.

## Tests Required

Changes require targeted tests for:

- API success/error behavior;
- current user/session behavior;
- CSRF/same-origin refusal for mutations;
- self-action constraints;
- token/session/TOTP security cases;
- no secret leakage.

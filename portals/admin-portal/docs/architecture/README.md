# OTC Desk Admin Portal Architecture Standards

Status: `active_policy`.

This folder is the architecture policy for `admin-portal`. It describes the
current structure of the Admin Portal and the requirements that every new
module, TZ (technical assignment), review and acceptance check must follow.

The Admin Portal is a React/Vite browser application for internal
administrator workflows backed by cookie-based `/api/admin/v1/*` routes. The
separate Client Portal lives in `client-portal/` and is never imported here.

Workspace context:

- [OTC Desk product overview](../../../docs/product/otc-desk-overview.md);
- [application contours](../../../docs/architecture/portal-contours.md);
- [ADR-0002: admin access to the Client Portal](../../../docs/adr/0002-admin-access-to-client-portal.md)
  (open decision);
- [production gap register](../../../docs/development/production-backlog.md).

## Reading Order

1. [`architecture.md`](architecture.md) - architecture overview and
   principles.
2. [`package-structure.md`](package-structure.md) - layers, modules, public
   exports, storage keys.
3. [`routing-rules.md`](routing-rules.md) - full route table, guards and
   conventions.
4. [`backend-contracts.md`](backend-contracts.md) - every consumed endpoint
   and the API/error rules.
5. [`login-app-architecture.md`](login-app-architecture.md) - login, TOTP,
   session bootstrap and password access flows.
6. [`development-guide.md`](development-guide.md) - development rules and how
   to add a new module/page.
7. [`testing-strategy.md`](testing-strategy.md) - test layers, tooling and
   coverage policy.
8. [`tz-writing-rules.md`](tz-writing-rules.md) - how to write a TZ for a new
   OTC Desk feature.
9. [`architecture-review-checklist.md`](architecture-review-checklist.md) -
   checklist for TZ, code and acceptance reviews.
10. [`production deployment contract`](../../../docs/deployment/production-deployment.md)
    - Admin image, same-origin API proxy, health and browser headers.

## Policy Ownership

If a TZ, module README or feature note conflicts with this folder, the
stricter rule wins unless the TZ records a reviewed exception. Do not add
architecture files that compete with this folder; update the relevant file
here instead and reference the change from the TZ.

Use this folder for rules that affect multiple modules (layering, backend
contracts, routing, testing, TZ/review requirements, security boundaries).
Module-specific notes belong next to the module only when they cannot be
expressed here.

## Scope

The standards apply to `src/app`, `src/core`, `src/modules`, `src/shared`,
`src/theme`, every future module, and TZ files and reviews for this app.

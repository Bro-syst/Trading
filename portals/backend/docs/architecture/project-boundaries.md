# OTC Desk Backend Project Boundaries

Status: `active_architecture_rule`

## Purpose

This document prevents inherited starter concepts from leaking into OTC Desk
Backend implementation.

## Current Boundary

OTC Desk Backend runs an internal Admin Portal and a separate, isolated
Client Portal at singleton Alembic head `0016_trading_workspace`.

Allowed current product areas:

- operator authentication;
- operator sessions;
- password reset (setup-link confirm exists, no issuer);
- TOTP security;
- operator user management;
- security audit;
- local/bootstrap management scripts;
- health/readiness/metrics;
- typed `client_panel` configuration, isolated JWT/cookies and shared
  auth/session persistence;
- Admin-managed client accounts and users (no self-registration).

Implemented Client Portal foundation:

- client accounts/users and recovery CLI;
- client auth/session/password and TOTP APIs;
- Admin staff/client-user management API;
- Admin Portal `Сотрудники` UI at `/staff`;
- separate Client Portal Settings/Logout application.

## Future OTC Desk Areas

The following are expected OTC Desk business modules but are not current scope
until an explicit product brief and reviewed TZ add them:

- quotes and RFQ;
- orders, deals and trade lifecycle;
- settlement, balances and positions;
- client onboarding/KYC documents and company profile;
- notifications and chat;
- dashboards and reporting.

Each requires, before implementation (see the
[new business module guide](new-business-module-guide.md)):

- owner module;
- source of truth;
- API contract;
- data model and migration plan;
- security/audit requirements;
- tests and coverage plan;
- out-of-scope list.

## Forbidden Copied Scope

OTC Desk requirements are written from scratch for OTC Desk. Do not implement
behavior because it exists in the template history, in a reference project
(Billing, WEB Kassa) or in chat memory. In particular, these inherited concepts
are not OTC Desk scope unless a reviewed OTC Desk brief selects them:

- partner portal and partner merchant invitation/portfolio flows;
- domain-specific BFF/catalog;
- cashdesk and PSP integration;
- payment-processing order/settlement runtime from reference projects (OTC Desk
  orders/settlement are designed anew in their own modules);
- AML, KYB, Sumsub/compliance runtime;
- public standalone login frontend;
- multi-contour handoff UX.

If a future requirement resembles one of these areas, write a reviewed OTC Desk
product brief that selects its owner module and update active architecture
first.

## Route Boundary

Current allowed route groups:

- `/api/v1/health`, `/api/v1/health/readiness`, `/api/v1/metrics`;
- `/api/admin/v1/*` for Admin Portal auth, sessions, security, administrator
  management and staff/client-user management (`/staff`, `/client-users/*`);
- `/api/client/v1/*` for Client Portal auth, sessions, password and TOTP.

The exact list is the [API contract index](../api/target_api_contract_index.md).

New route groups require:

- versioned prefix;
- owner module;
- request/response schemas;
- stable error codes;
- authentication and CSRF policy;
- tests.

## Naming Boundary

User-facing product names are `OTC Desk`, `Admin Portal` and `Client Portal`.

Backend package names may still use historical module names where they are
already part of the codebase, but new docs and UI-facing contracts must use
current OTC Desk/Admin Portal vocabulary.

The current account-management screen represents peer internal users/operators.
Do not introduce a role hierarchy unless a reviewed TZ adds it.

## Data Boundary

The backend database owns current Admin Portal state and implemented Client IAM
foundation state:

- auth accounts/tokens needed by both portals;
- administrator users;
- auth sessions;
- TOTP state;
- security audit events;
- email outbox rows needed by auth flows;
- `client_accounts`, `client_users` and Client TOTP/challenge records, always
  owned by `client_iam`;
- admin staff/client-management idempotency records, owned by `client_iam`.

New OTC Desk business tables (quotes, orders, deals, balances, ...) require
their own owner module, migrations and reviewed TZ, and reference
`client_account_id` for client ownership.

## Stop Rule

When implementation pressure suggests adding inherited behavior "because it is
already present", stop. Copied behavior is not scope unless it is
listed in a reviewed OTC Desk product brief and passes architecture review.

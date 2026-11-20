# Portal production-readiness baseline

Recorded: `2026-08-28`

Status: `production_capable_release_candidate_r1_r7_accepted`

## Recovery purpose

This document records product truth after the documentation migration. After an
interruption, read this file, `TEST_BASELINE.md`, `PRODUCTION_GAPS.md` and
`WORKLOG.md`, inspect the current working tree, and continue from the first open
production item. Historical test results are context only; they do not replace
a fresh verification run.

## Repository checkpoint

- Git HEAD: `d97b5a3ef43c9ebd47a997494e8d485534285c04`.
- Work was implemented in a shared uncommitted working tree; do not assume HEAD
  alone contains the current product.
- Current singleton Alembic head: `0015_session_lifecycle`.
- Billing Backend and Frontend are read-only engineering references.
- WEB Kassa Backend and Frontend are pinned read-only pattern sources; they are
  not package or runtime dependencies.

Package snapshot SHA-256:

| Artifact | SHA-256 |
| --- | --- |
| `backend/pyproject.toml` | `90d16ae3021fd6f9f2172be473601010d38b54c374e9e489b2c4087cdbbbf0c0` |
| `backend/poetry.lock` | `d8b8a566346b334a6675989dd1182c8daf4eeef09ef16f563447ed3b0bfacd1d` |
| `frontend/package.json` | `3eacd67ebfc3914705d8a4597a2bf1f326bb02a6fc086aeaaaca6c93fe80caab` |
| `frontend/package-lock.json` | `e10f6b1cde88b5e512895cb6fb05a13e6846fbff33a0d5d1d3183860bca620f1` |
| `client-portal/package.json` | `0696f39eb454393a2942b54a2016a2e69f936e8d7587832bf3424f9bccd2a5fd` |
| `client-portal/package-lock.json` | `d335906bcfb55978153c43c15ba4fbe717337f9a90a1d45552b9f72d53d94e00` |

## Implemented product

### Backend

- typed `admin_panel` and `client_panel` contours with isolated JWT audiences,
  origins and cookies;
- shared auth/session/password-token persistence and refresh rotation;
- `client_accounts` and account-owned `client_users`;
- account/user lifecycle, session revocation and safe audit integration;
- Client password/session API and real inline TOTP challenge;
- Admin client-management API with idempotent create operations;
- explicit Client operations CLI;
- protected Admin/Client password-reset enqueue plus a shared leased SMTP
  outbox worker with bounded retry/dead-letter behavior;
- migrations through `0015_session_lifecycle` for contour, identity,
  TOTP/challenge, management idempotency, AEAD secret storage and delivery.

### Admin Portal

- existing login, password access, internal users and security Settings;
- protected `/clients` and `/clients/:clientAccountId` pages;
- client account/user create, list, details, lifecycle, session revoke,
  password replacement and TOTP reset commands;
- strict response mapping, confirmation flows and Admin-only API use.

### Client Portal

- standalone `@otc/client-portal` package and production build;
- public login/password routes and protected Settings route;
- inline password-to-TOTP login without premature authenticated state;
- own profile, session list/revoke, logout-all and TOTP lifecycle;
- Settings/Logout-only shell, Client-only API and preference namespace;
- strict DTO/error projection and no cross-frontend runtime dependency.

## Historical validation checkpoint

Independent product reviews accepted the Backend and Admin increments through
`cpf001-REVIEW-S7-code-r4` without waivers. The Client Portal implementation
recorded focused `64/64`, full `70/70`, coverage S/B/F/L
`98.78/94.81/99.10/98.78%`, Backend Client auth/TOTP `136/136`, and Admin
Portal `295/295` plus lint/build.

The Client Portal figures were implementation-time results rather than a
completed independent product acceptance. They are retained as provenance and
have been superseded by the current aggregate evidence below; see
`TEST_BASELINE.md` for exact history.

## Current release evidence

All frozen P0 and release-triage R1–R6 items are implemented and independently
accepted. The aggregate release marker covers Backend `795/795`, Admin
`374/374`, Client `111/111`, the four coverage floors, strict typing/lint/locks,
fresh migration `0001→0015`, Compose and three images, and browser/Axe `5/5`.
The separate security marker covers contour CSRF, runtime-secret non-retention,
accessibility/keyboard behavior and success/failure cleanup. Wave 5 atomic Admin
audit is included in this acceptance.

R7 documentation reconciliation and its final independent release/security
gates also passed. Optional module splits and Admin route/menu single-sourcing
remain non-blocking backlog, not unfinished release defects.

## Next safe product action

1. Hand off the production-capable repository without reopening a completed
   release slice.
2. Treat a live deployment as a separate controlled operation with immutable
   digests, protected configuration, current vulnerability policy and a restore
   checkpoint.
3. Start future product behavior only from a new explicit scope and preserve the
   accepted architecture and gate contract.

## Recovery guardrails

- Preserve product source, migrations, CLI and product tests during cleanup.
- Preserve unrelated dirty-worktree changes as user-owned.
- Never copy Billing or WEB Kassa domain behavior blindly.
- Do not confuse repository release acceptance with a completed live
  environment deployment.
- Record every completed product phase, changed paths, commands, results and the
  exact next action in `WORKLOG.md`.

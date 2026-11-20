# Backend Agent Development Rules

Status: `active_development_standard`

## Purpose

These rules tell AI agents how to work on OTC Desk Backend without drifting
outside approved architecture and TZ.

## Required Start Sequence

Before editing production code, an agent must read:

```text
docs/START_HERE.md
docs/architecture/README.md
docs/architecture/architecture.md
docs/architecture/project-boundaries.md
docs/architecture/package-structure.md
docs/architecture/module-boundaries.md
docs/architecture/api-contracts.md
docs/architecture/security-foundation.md
docs/architecture/data-persistence-and-uow.md
docs/architecture/development-standards.md
docs/architecture/testing-strategy.md
docs/architecture/tz-writing-rules.md
docs/architecture/new-business-module-guide.md   # when adding an OTC module
```

Then read the selected TZ, implementation plan, related API docs, code and
tests.

## Scope Rule

Implement only the selected reviewed TZ scope.

If the task asks for behavior outside the TZ:

1. stop;
2. update/write TZ;
3. run independent review;
4. implement only after scope is approved.

## No Memory-Based Requirements

Requirements from chat are not enough.

If a requirement is not in:

- selected TZ;
- active architecture docs;
- API docs;
- reviewed decision;
- existing failing test/bug evidence;

then it is not implementation scope.

## Implementation Discipline

Agents must:

- keep route handlers thin;
- put business logic in application services/use cases;
- use repositories/UoW for persistence;
- keep repositories commit-free;
- keep external calls outside DB transactions unless reviewed;
- separate API DTO, ORM model, application DTO and audit/event payloads;
- add tests listed in TZ;
- preserve current Admin Portal and Client Portal compatibility;
- scope every client-facing read/write to the principal's `client_account_id`;
- keep template/reference-project scope (partner, cashdesk, PSP, ...) out.

Agents must not:

- add inherited starter behavior because a copied doc mentions it;
- implement excluded behavior;
- broaden refactors beyond the selected scope;
- weaken tests or skip failing checks;
- store/log/expose raw secrets or tokens;
- silently close open decisions (for example ADR-0002);
- cite template history (`docs/history/`) or fixed test counts as evidence;
  run `bash scripts/final_gate.sh` and report its actual result.

## Evidence Required

Every implementation handoff must include:

- selected TZ/scope IDs;
- files changed;
- requirement-to-code trace;
- tests run;
- coverage evidence;
- final gate status;
- docs/API/runbook sync;
- blockers or residual risks.

## When To Block

Block instead of coding when:

- required architecture docs are missing;
- TZ contradicts active architecture;
- data/API/security scope is ambiguous;
- an inherited contour is needed but not approved for OTC Desk;
- tests/coverage commands cannot be defined;
- implementation would require a broad architecture decision.

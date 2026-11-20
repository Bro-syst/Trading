# Pipeline removal matrix

Status: reviewed inventory for product cleanup.

The Pipeline package is not imported by Backend, Admin Portal or Client Portal
runtime/build manifests. It is removed from this repository after the product
requirements, engineering rules and historical test baseline are migrated to
ordinary documentation.

## Delete after migration

- `backend/docs/development/pipeline-prompts/`
- `frontend/docs/development/pipeline-prompts/`
- `backend/tests/test_pipeline_action_executor.py`
- `backend/tests/test_pipeline_phase_contract.py`
- `backend/tests/test_s6_documentation_propagation.py`
- `backend/tests/test_s7_owner_transition_readiness.py` after its product
  assertions are preserved in ordinary product tests
- `docs/development/client-portal-foundation/` after the materials listed below
  are migrated

This removes prompts, templates, runners, authority contracts, ledgers,
receipts, recovery decisions/reviews, stage-state documents and their local
test tooling. The canonical reference repository outside OTC Desk is out
of scope and is not deleted.

## Migrate before deletion

Create and keep ordinary product documents:

- `docs/product/client-portal-requirements.md`
- `docs/architecture/portal-contours.md`
- `docs/development/engineering-standards.md`
- `docs/development/portal-production-readiness/BASELINE.md`
- `docs/development/portal-production-readiness/TEST_BASELINE.md`
- `docs/development/portal-production-readiness/TRANSFER_PROVENANCE.md`

Source material to consolidate:

- client-account/client-user requirements and accepted S1-S8 product evidence;
- final independent S1-S7 review checkpoints;
- Client Portal/API/Admin UI route and security boundaries;
- test counts, coverage baseline and WEB Kassa provenance;
- useful definition-of-done, module, API, data, transaction, security and test
  rules from the deployed Pipeline quality documents.

Do not migrate authority, claim, receipt, stage, runner or transition language.

## Keep and rewrite

- root, Backend, Admin Portal and Client Portal README files;
- Backend architecture/API/runbook/CLI documentation;
- Admin and Client frontend architecture documentation;
- all product source, migrations, CLI implementation and product tests.

Rewrites must remove stale `pending review`, `S7-S9 closed`, Pipeline and stage
status claims, and describe the actual three-application product.

## Generated artifacts

Generated `__pycache__`, `.pytest_cache`, `.ruff_cache`, `dist` and `coverage`
directories may be cleaned separately. `node_modules` is not a Pipeline artifact
and is not part of this removal.

## Mandatory independent absence checks

After cleanup:

```bash
test ! -e backend/docs/development/pipeline-prompts
test ! -e frontend/docs/development/pipeline-prompts
test ! -e docs/development/client-portal-foundation
```

Search the product tree, excluding `node_modules` and this readiness journal,
for Pipeline paths, authority/receipt identities, stale S8/S9 state and broken
links. Expected result: zero product matches.

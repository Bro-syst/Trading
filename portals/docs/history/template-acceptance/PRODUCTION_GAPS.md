# Portal production gaps

Source: independent read-only comparison with Billing Backend and Frontend on
2026-08-28. Billing is a source of engineering principles, not domain code.

Status: `frozen_release_scope_closed_r1_r6`; the lists below retain discovery
provenance. The final classification is in `RELEASE_GAP_TRIAGE.md`.

## P0 — production blockers

1. **Admin TOTP login enforcement — implemented and independently accepted**
   - Enabled factors use an atomic, expiring, attempt-limited, consume-once
     challenge. No session/cookie is issued before verification, and focused,
     PostgreSQL and full regression gates passed.

2. **Working password-recovery delivery for both contours — implemented and independently accepted**
   - Admin and Client reset issuance now atomically persists the token hash and
     an AES-256-GCM `pd1` capability envelope without a raw token or URL.
   - The shared SMTP worker uses contour/purpose-bound fragment links,
     database-time leases, `SKIP LOCKED`, claim-token CAS, bounded retries,
     dead letters and redacted audit/output. Migration `0014_password_delivery`
     terminalizes undeliverable legacy rows and enforces queue invariants.
   - Final independent release and security/operations gates passed without a
     waiver: full Backend `697/697`, focused delivery/cleanup `29/29`, Ruff,
     lock, singleton/fresh/populated Alembic verification, adversarial crypto,
     SMTP/worker behavior, documentation and zero leaked test databases.

3. **Fail-closed production configuration — implemented and independently accepted**
   - `Settings` now rejects every committed JWT/TOTP/idempotency sample value,
     debug/DB echo, insecure cookies, HTTP/localhost/loopback origins, wildcard
     CORS and invalid SameSite/Secure combinations when
     `OTC_APP_ENV=prod`. Only the normalized `dev`, `test` and `prod`
     values are accepted; aliases, empty values and unknown profiles fail closed.
   - It also enforces exact CORS membership, globally unique contour cookie
     names and Admin/Client refresh/CSRF path containment without echoing secrets.
   - Independent focused settings `192/192`, combined Backend `589/589` and
     security/config `174/174` gates passed against isolated PostgreSQL.

4. **Safe common API errors — implemented and independently accepted**
   - Admin and Client validation/unhandled errors use stable redacted envelopes
     with correlation IDs and never reflect submitted secrets or exception
     details. Focused and full regression gates passed.

5. **Atomic security audit for Admin operations — implemented and independently accepted**
   - Login/session/password/TOTP/admin lifecycle actions record explicit actor,
     target and result through rollback-safe audit events without secrets.
   - Wave 5 unit/PostgreSQL security gates and the aggregate R6 Backend,
     migration, redaction and security/operations gates passed without waiver.

6. **Standard authenticated encryption for TOTP secrets — implemented and independently accepted**
   - Runtime now uses versioned AES-256-GCM envelopes and rejects plaintext/
     legacy fallback. Migration `0013_totp_secret_aead` converts all four
     Admin/Client locations atomically, while an active/previous keyring and
     audited operator command provide the bounded rotation path. Independent
     full Backend/PostgreSQL/Alembic, adversarial CLI, old-writer race and
     security/documentation gates passed without waivers.

7. **Safe Admin management CLI — implemented and independently accepted**
   - Passwords are excluded from argv, mutations pass through application/UoW/
     audit boundaries, schema head is validated and errors/exit classes are
     stable and redacted. Independent CLI/management/PostgreSQL gates passed.

## P1/P2 triage status

The former P1/P2 list below is retained as discovery history. Its authoritative
current classification and finite implementation order are recorded in
[`RELEASE_GAP_TRIAGE.md`](RELEASE_GAP_TRIAGE.md). Completed and stale entries
must not be re-opened from this historical list without new evidence.

## P1 — required hardening (historical discovery list)

- Remove password/reset secrets from query URLs; use fragment consumption,
  immediate URL cleanup and `Referrer-Policy: no-referrer`.
- Distinguish Admin auth `anonymous`, `blocked` and `unavailable`; do not turn
  network/5xx errors into a false logout. Implemented and independently accepted
  by focused `36/36`, full `316/316`, lint and build gates.
- Introduce a shared server-state/cache/cancellation policy and clear scoped
  caches on logout/user change.
- Complete Client Portal typed i18n and accessible dialogs.
- Add UI error boundaries and safe telemetry adapters.
- Add idle/session limits, revocation reasons and scheduled record pruning.
- Add request IDs, safe structured logs and bounded metrics.
- Add configurable DB pool/timeouts and production migration rehearsal.
- Add isolated bounded test execution, coverage thresholds, type checking,
  OpenAPI/contract checks and package/image builds.
- Add non-root Backend and immutable Admin/Client deployment artifacts with SPA
  fallback, health checks and security headers.
- Add deterministic browser E2E and accessibility acceptance tests.
- Rewrite all product documentation and production runbooks.

## P2 — follow-up hardening (historical discovery list)

- Unify the backend-authoritative password policy.
- Add safe client request metadata and fail-fast frontend environment parsing.
- Split large Client settings/security components into query/mutation hooks and
  focused UI components.
- Make Admin route/menu metadata single-source.
- Either complete Admin authorization abilities or explicitly document the
  single-role model.

## Billing principles adopted

- Feature-first modules with thin API adapters and application-owned UoW.
- Fail-closed configuration and explicit security contracts.
- Cookie sessions backed by DB state and rotation/reuse controls.
- Stable safe API errors and atomic auditability.
- Transactional delivery with bounded retries.
- Structured observability without request/response secret logging.
- Isolated, bounded and reproducible test execution.
- Single-source architecture/runbooks and independently verified release gates.
- React provider composition, query-backed server state, scoped cache cleanup,
  typed locale catalog and dependency-boundary tests.

Billing financial modules, legacy settings/main structure, response-body logger,
legacy CLI, placeholder E2E and Dockerfile are explicitly not copied.

# Wave 5 — Admin security-audit matrix

Recorded: `2026-08-28`

Status: `accepted_by_aggregate_release_and_security_gates`

## Invariants

- A state-changing Admin operation and its success/security event use the same
  SQLAlchemy session and Unit of Work.
- An audit-write or commit failure rolls back the product mutation.
- Paths which deliberately persist a security failure before returning an API
  error use an explicit committed guard and do not roll back that committed
  failure state.
- Every event records an explicit actor, target and result. Anonymous public
  flows use a null actor and never store the submitted email.
- Passwords, raw setup/reset/challenge/session tokens, TOTP codes/secrets,
  hashes, cookies and request bodies are forbidden from audit metadata and
  dataclass representations.

## Runtime AdminService inventory

| Operation | Required event/result | Actor / target | Transactional state | Implementation state |
| --- | --- | --- | --- | --- |
| Password login rejected | `admin.auth.login_failed` / `failed` | anonymous / resolved Admin or null | audit of the attempt | accepted |
| Password login without TOTP | `admin.auth.login_succeeded` / `succeeded` | anonymous / Admin | session, last-login, audit | accepted |
| Password login with TOTP | `admin.auth.login_challenge_created` / `challenge_required` | anonymous / Admin | challenge replacement, audit | accepted |
| TOTP login failed/exhausted | `admin.auth.login_challenge_failed` | anonymous / Admin | attempt/invalidation, audit | accepted |
| TOTP login succeeded | `admin.auth.totp_login_succeeded` | anonymous / Admin | challenge consume, session, last-login, audit | accepted |
| Refresh succeeded | `admin.auth.session_refreshed` | Admin / same Admin | CAS rotation, audit | accepted |
| Refresh reuse/CAS loss | `admin.auth.refresh_reuse_detected` / `revoked` | Admin / same Admin | reuse mark/revoke, audit | accepted |
| Revoke owned session | `admin.auth.session_revoked` | Admin / same Admin + target session | revoke, audit | accepted |
| Logout | `admin.auth.session_revoked` | Admin / same Admin + current session | revoke, audit | accepted |
| Logout all | `admin.auth.logout_all` | Admin / same Admin | revoke count, audit | accepted |
| Password setup confirm | `admin.auth.password_setup_completed` | anonymous / token Admin | token consume, password, challenge invalidation, audit | accepted |
| Password reset request | `admin.auth.password_reset_enqueued` / `accepted` | anonymous / resolved Admin | token, protected outbox, audit | accepted |
| Password reset confirm | `admin.auth.password_reset_completed` | anonymous / token Admin | token consume, password, challenge/session revocation, audit | accepted |
| TOTP enrollment begin | `admin.auth.totp_enrollment_started` | Admin / same Admin | protected enrollment, audit | accepted |
| TOTP enrollment confirm | `admin.auth.totp_enabled` | Admin / same Admin | factor/enrollment, audit | accepted |
| TOTP disable/no-op | `admin.auth.totp_disabled` | Admin / same Admin | factor/challenge state or explicit no-effect, audit | accepted |
| Internal Admin create | `admin.platform_admin.created` | Admin / created Admin | identity aggregate, audit | accepted |
| Internal Admin block/archive | `admin.platform_admin.blocked/archived` | Admin / target Admin | status aggregate, sessions/challenges, audit | accepted |
| Internal Admin revoke sessions | `admin.platform_admin.sessions_revoked` | Admin / target Admin | revoke count, audit | accepted |

## Already conforming surfaces

- `AdminClientManagementService` already records the authenticated Admin actor,
  client-account/user targets, lifecycle/count results and rolls back mutations
  when audit or commit fails. Existing unit and PostgreSQL tests cover this.
- `PlatformAdminManagementService` and TOTP key rotation already place their
  audit writes before the same transaction commit and redact secret material.
  Both operator CLIs require the trusted deployment-provided actor reference
  and include it in safe audit metadata.

## Verification checkpoint

- `WAVE5_CORRECTED_UNIT_PASS`: Ruff passed, focused unit suite `83/83`, and
  both dedicated failed-login rollback and DTO-repr redaction regressions
  passed `2/2`.
- `WAVE5_CORRECTED_PG_SECURITY_PASS`: PostgreSQL Admin audit/atomicity `16/16`,
  focused security `73/73`, forced invalid-login audit failure produced
  `commit=0` and `rollback=1`, all 12 secret/hash markers were absent from
  eight DTO representations, and disposable database count remained zero.

## Final acceptance

Wave 5 is accepted. Its focused corrected markers remain recorded above, and
the later independent `R6_AGGREGATE_RELEASE_PASS` and
`R6_AGGREGATE_SECURITY_PASS` covered the full Backend, PostgreSQL migration,
audit/redaction/security regressions and zero-residue requirements without a
waiver.

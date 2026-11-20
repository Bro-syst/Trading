# TOTP secret encryption and key rotation

Admin and Client TOTP secrets use the same versioned `sp2` AES-256-GCM envelope
with an authenticated key identifier. Runtime code rejects plaintext, the old
`tp1` format, malformed ciphertext and envelopes whose key is not configured.

## Upgrade from migration 0012

This is an online, roll-forward data migration, but it requires a maintenance
fence. Back up the database, verify that the backup is restorable, and stop
every pre-0013 Backend/API/worker process before migration. Keep the wrap key
that protected existing `tp1` values in
`OTC_TOTP_SECRET_WRAP_KEY`. Explicitly select the same application
and migration environment, then upgrade before starting the new application:

```bash
export OTC_APP_ENV=prod
export OTC_MIGRATION_ENVIRONMENT=prod
poetry run alembic upgrade head
poetry run alembic current
poetry run alembic check
```

Migration `0013_totp_secret_aead` locks and converts non-null secrets in
`admin_users`, `admin_totp_enrollments`, `client_users` and
`client_totp_enrollments` in one migration transaction. It accepts legacy
authenticated `tp1` values and pre-migration plaintext only inside that frozen
migration. It first takes deterministic `ACCESS EXCLUSIVE` locks over all four
tables, converts the data, verifies that no non-`sp2` value remains and adds DB
CHECK constraints that reject later plaintext/`tp1` writes. A malformed legacy
value aborts the whole transaction. Runtime has no legacy/plaintext fallback.

`alembic upgrade ... --sql` is intentionally rejected for this revision:
encrypting live values requires an online connection and the deployment key
must never be embedded in a generated SQL artifact. Downgrade is refused while
any TOTP secret exists. Production rollback therefore means stopping the new
application and restoring the verified pre-migration backup together with the
old application and old key; it is not an Alembic downgrade over live factors.

## Rotate the deployment key

1. Generate a new high-entropy deployment secret in the secret manager.
2. Set the new value as `OTC_TOTP_SECRET_WRAP_KEY` and list the old
   value in `OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS`.
3. Deploy/restart the Backend so it can read both key identifiers and writes
   only with the new key.
4. From `backend`, inspect and rotate using an explicit environment:

```bash
export OTC_OPERATOR_ACTOR_REF=operator:approved-security-operator
poetry run python scripts/totp_secret_key_cli.py status --env prod
poetry run python scripts/totp_secret_key_cli.py rotate --env prod
poetry run python scripts/totp_secret_key_cli.py status --env prod
```

`rotate` locks and re-encrypts all four TOTP locations atomically and writes a
redacted `operator.totp_secrets.rotated` security event in the same transaction.
The event records the supervisor-provided operator actor and explicit Admin +
Client contour scope. The command prints only counts, the non-secret encryption
identifier and a correlation ID. It requires the exact singleton migration
head and returns a safe error class without exception or secret values.

5. When `status` reports `rotated=0`, remove the retired key from
   `OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS`, redeploy and run `status`
   once more. Keep the retired key only in the protected rollback record for
   the retention period; never put keys in shell history or command arguments.

If `status` or `rotate` fails, do not remove any previous key. Restore the
configuration, inspect the correlation ID in safe operational logs and retry
only after the cause is understood.

# Password Delivery Operations

Status: `active_runbook`

## Scope

Admin and Client password-reset requests use one shared transactional delivery
contour. The application stores a SHA-256 token hash and a versioned AES-256-GCM
`pd1` capability envelope in the same transaction as the outbox row. The raw
token exists only while the request is created and, later, in worker memory
immediately before the provider call.

Migration `0014_password_delivery` adds the protected delivery model. The
current singleton Alembic head is `0015_session_lifecycle`. The 0014 migration adds the
token purpose and delivery lease/retry fields, makes every legacy non-terminal
outbox row a terminal `LEGACY_CAPABILITY_UNAVAILABLE` record, and installs the
database constraints required by the worker.

The worker provides at-least-once delivery. A provider may accept a message
immediately before the worker loses its lease or crashes, so an occasional
duplicate is possible. Each attempt uses a deterministic `Message-ID` and
`X-Idempotency-Key` based on the outbox UUID; the selected provider should use
those values for deduplication when it supports that feature. Exactly-once
delivery is not claimed.

## Required configuration

Production requires all of these values from the deployment secret/config
store:

```text
OTC_PASSWORD_DELIVERY_WRAP_KEY=<deployment-specific-secret-at-least-32-characters>
OTC_PASSWORD_DELIVERY_PREVIOUS_WRAP_KEYS=
OTC_EMAIL_DELIVERY_PROVIDER=smtp
OTC_SMTP_HOST=<smtp-host>
OTC_SMTP_PORT=587
OTC_SMTP_USERNAME=<smtp-user>
OTC_SMTP_PASSWORD=<smtp-password>
OTC_SMTP_FROM_ADDRESS=<verified-sender-address>
OTC_SMTP_SECURITY=starttls
```

`tls` is also accepted for implicit TLS. Production rejects the disabled
provider, incomplete SMTP credentials, plaintext SMTP, committed sample
secrets, duplicate security keys, a retry base above its maximum, and a lease
that does not exceed the provider timeout by more than five seconds.

The password-delivery wrap key must be different from the JWT, TOTP and
idempotency keys. Neither the active nor previous delivery key is passed through
command-line arguments or printed in status output.

## Deploy and run

Migration 0014 is intentionally not compatible with pre-0014 password-token
writers: `purpose` becomes mandatory and every non-terminal delivery needs the
new protected fields. Treat this release as a maintenance-fenced deployment,
not a rolling schema change.

Before production rollout:

1. Verify a current database backup and rehearse restoring it into an isolated
   environment. Record the backup identifier and restore result in the release
   evidence.
2. Stop every pre-0014 API instance, password/identity operator job and other
   process that can insert password tokens or outbox rows. Block new traffic at
   the ingress and verify that no old writer connection remains.
3. Inspect the legacy non-terminal queue. Migration will deliberately make
   those unrecoverable rows `dead_letter` with
   `LEGACY_CAPABILITY_UNAVAILABLE`; affected users must request a new reset.
4. Apply the migration while the maintenance fence is active:

```bash
OTC_MIGRATION_ENVIRONMENT=prod poetry run alembic upgrade head
poetry run alembic heads
```

Expected head:

```text
0015_session_lifecycle (head)
```

5. Deploy only 0014-compatible API and worker binaries, run the bounded worker
   smoke check below, verify API health/readiness and exercise one Admin and one
   Client reset against the approved test recipients.
6. Remove the maintenance fence only after the schema, API and worker checks
   pass. Confirm that no pre-0014 process can restart from the supervisor.

Once any `pd1` row has been written, application rollback is forward-only:
never start a pre-0014 binary against schema 0014. The Alembic downgrade is
deliberately blocked while any protected row exists, including sent/dead rows.
For an application defect, keep the maintenance fence, deploy a corrected
0014-compatible build and roll forward. A full rollback to pre-0014 requires an
incident decision, stopping every writer and restoring the rehearsed
pre-migration database backup together with the old binaries; it discards or
requires reconciliation of all post-backup writes. Do not delete protected
history merely to force a schema downgrade.

Run one bounded batch for a smoke check:

```bash
poetry run python scripts/password_delivery_worker.py run-once --env prod
```

The bounded `run-once` command uses a disposable non-pooled database engine.
The supervised `run` command uses the centrally bounded runtime pool and
connection/statement timeouts.

Run the supervised long-lived process:

```bash
poetry run python scripts/password_delivery_worker.py run --env prod
```

The worker validates the exact singleton schema head before doing work. Its
stdout contains counts only:

```text
claimed=<n> sent=<n> retried=<n> dead_lettered=<n>
```

Configuration, database, provider and unexpected process-boundary failures use
fixed error classes on stderr and never echo the underlying exception,
traceback or settings. Unexpected batch failures emit only the fixed structured
failure event plus `error_code=internal_error`. Run the process under the
deployment supervisor with restart-on-failure and bounded log retention. The
API readiness endpoint continues to represent API/database readiness; worker
liveness and queue age are separate operational signals.

## Queue semantics and monitoring

Eligible rows have status `pending` or `retry`, a due `next_attempt_at`, and no
unexpired lease. Workers claim with PostgreSQL `FOR UPDATE SKIP LOCKED`, use
database time, commit the lease before contacting SMTP, and conditionally write
the result with the claim token. Provider I/O never runs inside the claim or
result transaction. Every claimed item in a configured batch starts delivery
concurrently, so the validated lease bound covers one provider timeout plus the
result-commit margin rather than a sequential sum of batch time. Reduce batch
size when the SMTP provider imposes a lower connection/concurrency limit.

Retryable failures use bounded exponential delay with jitter. A non-retryable
failure or the configured attempt limit produces `dead_letter`. Expired,
consumed or cross-boundary token rows are terminalized as `TOKEN_UNAVAILABLE`.
The runner checks the captured token expiry again immediately before building
or sending a link; it never waits behind earlier batch items.
Only fixed uppercase error classes are stored; exception text is forbidden.

These read-only queries expose no capability plaintext:

```sql
SELECT status, count(*)
FROM email_outbox_messages
GROUP BY status
ORDER BY status;

SELECT status,
       min(created_at) AS oldest_created_at,
       min(next_attempt_at) AS next_due_at,
       count(*) AS messages
FROM email_outbox_messages
WHERE status IN ('pending', 'retry')
GROUP BY status
ORDER BY status;

SELECT last_error_code, count(*)
FROM email_outbox_messages
WHERE status = 'dead_letter'
GROUP BY last_error_code
ORDER BY last_error_code;
```

Alert on a growing non-terminal count, an oldest due row older than the normal
provider recovery window, repeated worker restarts, and any sustained increase
in dead letters. Do not log or export `protected_capability`, token hashes,
message bodies, cookies or SMTP credentials.

The safest recovery for a dead password action is a new anti-enumeration-safe
reset request. Do not manually turn arbitrary dead rows back into pending: the
associated token may be expired, consumed, scoped to another contour/purpose or
encrypted under a retired key.

## Link and secret guarantees

The worker authenticates the envelope against outbox id, token id, contour,
purpose and template; it also verifies the recipient and token hash before
sending. It then builds exactly one of the contour-owned fragment routes. Reset
links use `#reset_token=...`; setup links use `#setup_token=...`. Raw
capabilities never appear in query parameters, persisted URLs, logs or audit
metadata.

Admin and Client pages synchronously remove the fragment from browser history,
keep the value in component memory only and apply
`Referrer-Policy: no-referrer`.

## Delivery-key rotation

Delivery envelopes are short-lived, so rotation uses the active/previous
keyring instead of an in-place database rewrite:

1. Add the future key to `OTC_PASSWORD_DELIVERY_PREVIOUS_WRAP_KEYS`
   on every worker and deploy/restart them. The old key remains active, but
   workers can already decrypt either key.
2. Deploy API writers with the future key as
   `OTC_PASSWORD_DELIVERY_WRAP_KEY` and the old key as a previous
   key. New rows now use the future key.
3. Deploy workers with the same new-active/old-previous configuration.
4. Wait until no `pending` or `retry` row uses the old public key id. The key id
   is the second colon-separated `pd1` segment and is not secret:

   ```sql
   SELECT split_part(protected_capability, ':', 2) AS key_id, count(*)
   FROM email_outbox_messages
   WHERE status IN ('pending', 'retry')
   GROUP BY key_id
   ORDER BY key_id;
   ```

5. Remove the old key from every worker and API instance only after the queue
   is clean and all old processes have stopped.

At most four distinct previous keys are accepted. The active key cannot also
appear in the previous list. If a required key is removed too early, envelope
authentication fails closed and the row becomes `CAPABILITY_INVALID`; restore
the key before processing or issue a new reset request according to the
incident decision.

## Verification

The required focused gates are:

```bash
poetry run pytest -q \
  tests/test_password_delivery.py \
  tests/test_password_delivery_worker.py \
  tests/test_password_delivery_postgres.py
poetry run ruff check .
poetry check --lock
```

The PostgreSQL suite covers the `0013 -> 0014` upgrade, legacy terminalization,
database invariants, downgrade refusal, concurrent claims, bounded retry/dead
letter behavior, invalid-token terminalization, both portal links and
persistence/audit redaction.

# Production deployment contract

Status: `active_deployment_contract` — not yet exercised on an OTC Desk
environment (see the [production backlog](../development/production-backlog.md)).

This is the authoritative production container contract for the Backend API,
password delivery worker, Admin Portal and Client Portal. The artifacts are
inherited from the upstream template, where they passed acceptance; they follow
the Billing project's principles—locked dependencies, separate processes and
explicit configuration—without copying its Dockerfiles.

## Artifact model

- `backend/Dockerfile` creates one non-root runtime image. The same immutable
  digest runs either the API or the password-delivery worker; process selection
  belongs to the deployment definition, not a mutable entrypoint script.
- `admin-portal/Dockerfile` and `client-portal/Dockerfile` build with `npm ci` and
  copy only `dist/` into non-root Nginx runtimes. Node, sources and package
  managers are absent from the runtime stages.
- Every base image is pinned by a multi-platform manifest digest. Release
  deployments must also reference the three resulting application images by
  registry digest, never only by a mutable tag.
- No `.env`, secret, development server or source bind mount enters an image.
  The production compose services run read-only, drop all Linux capabilities,
  set `no-new-privileges` and use bounded writable `/tmp` memory filesystems.

The static server exposes `/health`, serves unknown non-file routes through
`/index.html`, and proxies `/api/` to the internal `api:8011` service. Browser
traffic therefore remains same-origin in each portal. The two public portal
origins must still be distinct and must match Backend production settings.

## Build and publish

Run all builds from the workspace root so the Docker build context can include
the shared TypeScript configuration:

```bash
docker build --pull --file backend/Dockerfile \
  --build-arg OTC_IMAGE_VERSION="$RELEASE_VERSION" \
  --tag "$REGISTRY/otc-backend:$RELEASE_VERSION" .

docker build --pull --file admin-portal/Dockerfile \
  --build-arg VITE_API_BASE_URL= \
  --build-arg VITE_APP_VERSION="$RELEASE_VERSION" \
  --tag "$REGISTRY/otc-admin:$RELEASE_VERSION" .

docker build --pull --file client-portal/Dockerfile \
  --build-arg VITE_CLIENT_API_BASE_URL= \
  --build-arg VITE_CLIENT_APP_VERSION="$RELEASE_VERSION" \
  --tag "$REGISTRY/otc-client:$RELEASE_VERSION" .
```

An empty frontend API base is intentional: the immutable Nginx runtime owns
the same-origin `/api/` reverse proxy. `VITE_*_TIMEOUT_MS` may be passed as
bounded build arguments when the deployment requires a non-default request
deadline. These values are public build configuration, never secrets.

Push the images, resolve their registry digests, and export the repository and
64-character lowercase digest separately. Compose inserts the literal
`@sha256:` separator, so a tag-only reference cannot satisfy the contract:

```bash
export OTC_BACKEND_IMAGE_REPOSITORY="$REGISTRY/otc-backend"
export OTC_BACKEND_IMAGE_SHA256="<64-hex-digest>"
export OTC_ADMIN_IMAGE_REPOSITORY="$REGISTRY/otc-admin"
export OTC_ADMIN_IMAGE_SHA256="<64-hex-digest>"
export OTC_CLIENT_IMAGE_REPOSITORY="$REGISTRY/otc-client"
export OTC_CLIENT_IMAGE_SHA256="<64-hex-digest>"
```

Record the three digests, source revision and release version in the release
record. Rebuilding the same revision uses exact base manifests and dependency
locks; acceptance compares runtime behavior and the recorded artifact digests.
Before promotion, submit the resolved digests and generated SBOMs to the
organization's current dependency/container vulnerability policy. Record its
tool/database timestamp, findings, owner and disposition in the environment
release record; a stale repository-time scan is not a substitute for this
registry-time control.

## Protected environment

Copy `deployment/production.env.example` to the deployment secret/config store,
not into this repository. Keep the populated file mode `0600`. Its blank
database, cryptographic and SMTP values intentionally prevent accidental
startup. Generate four distinct high-entropy application keys and inject SMTP
and PostgreSQL credentials through the secret manager. Do not pass secrets in
image build arguments, Compose interpolation variables or command-line argv.

Set the two external HTTPS origins to the TLS endpoints serving Admin and
Client respectively and list both exact values in
`OTC_CORS_ALLOWED_ORIGINS`. The edge proxy must overwrite forwarded
headers, preserve the browser `Origin` header and expose the two container
ports only through HTTPS. The images emit HSTS and the remaining browser
security headers; the TLS edge must not remove or weaken them.

Export only the path and loopback bindings in the deployment shell:

```bash
export OTC_ENV_FILE=/run/otc/production.env
export OTC_ADMIN_BIND_ADDRESS=127.0.0.1
export OTC_CLIENT_BIND_ADDRESS=127.0.0.1
export OTC_ADMIN_PORT=8080
export OTC_CLIENT_PORT=8081
```

## Ordered release

1. Back up PostgreSQL and verify the documented restore checkpoint.
2. Validate that each exported digest is exactly 64 lowercase hexadecimal
   characters, inspect the rendered `repository@sha256:digest` references, and
   confirm that the protected environment has no blank required values.
3. Run the one-shot migration with the exact Backend image:

   ```bash
   docker compose --file deployment/compose.production.yaml \
     --profile operations run --rm migrate
   ```

4. Start the long-running processes:

   ```bash
   docker compose --file deployment/compose.production.yaml \
     up --detach api password-worker admin-portal client-portal
   ```

5. Require `api` to become healthy, then check both static health endpoints,
   SPA fallback and proxied Backend readiness:

   ```bash
   curl --fail --silent http://127.0.0.1:8080/health
   curl --fail --silent http://127.0.0.1:8081/health
   curl --fail --silent http://127.0.0.1:8080/settings
   curl --fail --silent http://127.0.0.1:8081/settings
   curl --fail --silent http://127.0.0.1:8080/api/v1/health/readiness
   ```

6. Verify that portal responses contain CSP, HSTS, `no-referrer`,
   `nosniff`, deny-framing, permissions, COOP and CORP headers. Verify that the
   worker produces bounded batch counters and no provider/message data.

The Nginx access format excludes paths, query strings, Referer, cookies and
bodies. Dotfile probes return a quiet `404`; Nginx emits only process-critical
errors because standard request errors include raw attacker-controlled URI and
Referer values. Uvicorn access logging is disabled because the application
already emits bounded structured request events with safe route-surface labels.

## Rollback and recovery

Keep the previous three application digests. An application rollback replaces
all three digest variables together and recreates the four long-running
services. Do not run an Alembic downgrade automatically: first check migration
compatibility. When a new schema cannot support the previous application,
restore the rehearsed database backup or deploy a forward corrective release.

The API and worker use the same Backend digest and environment, so they cannot
silently drift across schema or security contracts. Stop the worker before a
database restore, restore/migrate the database, start the API, require readiness,
then restart the worker and both portals. Follow the password-delivery, session
retention and TOTP-key-rotation guides for their subsystem-specific recovery.

Repository acceptance does not substitute for an environment release record.
Before routing production traffic, record the source revision and three image
digests, protected-config owner, migration output, backup/restore checkpoint,
health/header smoke results and rollback owner for that deployment.

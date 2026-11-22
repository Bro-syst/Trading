# Client Portal Backend Contracts

Status: `active_policy`

Backend source of truth: `backend/src/app/modules/client_iam/api/router.py`
(router prefix `/api/client/v1`) and `.../api/errors.py` (code → HTTP status).
Frontend adapter: `src/core/api/clientApi.ts`. The Trading routes
(`/api/client/v1/trading/*`) are a separate family, see [Trading routes](#trading-routes).

## Rules

- Browser code calls only `/api/client/v1/*`. Never `/api/admin/v1/*`, never a
  third-party service directly.
- An endpoint is consumed only after it exists in the backend with contract
  tests. Do not mock a missing endpoint into production code.
- Pages and components never build URLs, call axios, or read raw errors; they
  call typed API functions.
- Every response is parsed with a **strict** Zod schema (`.strict()`, UUID and
  ISO-8601-with-offset checks) and mapped from snake_case DTO to a camelCase
  model. Unknown fields fail decoding on purpose.
- Server reads accept TanStack Query's `AbortSignal`. Query keys contain no
  secrets.
- Mutations that the user triggers pass `skipAuthRefresh: true` so a 401 is
  surfaced instead of being retried after refresh.

## Request metadata (all requests)

| Header | Source |
| --- | --- |
| `X-Request-ID` | `crypto.randomUUID()` unless a canonical UUID is already set |
| `X-Locale` | current preference (`en`/`ru`) |
| `X-App-Version` | `VITE_CLIENT_APP_VERSION` |
| `x-client-app` | `otc-client-portal` |
| `X-CSRF-Token` | value of the cookie named by `csrf_cookie_name`, on non-GET/HEAD/OPTIONS requests when known |

Requests use `withCredentials: true`; the base URL and timeout come from
`env.ts`.

## Consumed endpoints

All 15 Client endpoints are consumed. "CSRF" marks endpoints guarded by the
backend `ClientCSRFDep`; public auth endpoints instead check Origin/Referer.

| Method + path | `clientApi` | Request | Response → model |
| --- | --- | --- | --- |
| `POST /auth/login` | `login` | `{email, password}` | auth context → `AuthenticatedSession`, or `{auth_state:'totp_required', challenge_token, expires_at}` → `TotpChallenge` |
| `POST /auth/totp/verify` | `verifyTotp` | `{challenge_token, code}` | auth context |
| `GET /users/me` | `current` | — | auth context |
| `POST /auth/refresh` (CSRF) | `refresh`, interceptor | `{}` | auth context |
| `POST /auth/logout` (CSRF) | `logout` | `{}` | `{status:'logged_out'}` |
| `POST /auth/logout-all` (CSRF) | `logoutAll` | `{}` | `{status:'logged_out', revoked_sessions}` → number |
| `GET /auth/sessions` | `sessions` | — | `{sessions:[{id, issued_at, last_seen_at, expires_at, idle_expires_at, current, status, revoked_at, revocation_reason}]}` → `ClientSession[]` |
| `DELETE /auth/sessions/{id}` (CSRF) | `revokeSession` | — | `{status:'revoked', revoked_sessions}` → number |
| `POST /auth/password-setup/confirm` | `setupPassword` | `{token, new_password}` | `{status:'password_setup_completed'}` |
| `POST /auth/password-reset/request` | `requestPasswordReset` | `{email}` | `{status:'password_reset_requested'}` (neutral) |
| `POST /auth/password-reset/confirm` | `confirmPasswordReset` | `{token, new_password}` | `{status:'password_reset_completed', revoked_sessions}` → number |
| `GET /auth/totp` | `totpStatus` | — | `{status: disabled\|enabled\|pending, ...}` (no provisioning material) → `TotpState` |
| `POST /auth/totp/enrollment` (CSRF) | `beginTotpEnrollment` | `{}` | pending + `otpauth_uri`, `manual_setup_key` → `TotpState` with `provisioning` |
| `POST /auth/totp/confirm` (CSRF) | `confirmTotpEnrollment` | `{enrollment_id, code}` | `{status:'enabled', ...nulls}` |
| `POST /auth/totp/disable` (CSRF) | `disableTotp` | `{code}` | `{status:'disabled', ...nulls}` |

Auth context DTO: `{client_user:{user_id, client_account_id, email, role_code,
auth_state}, auth_state:'authenticated', csrf_cookie_name}` →
`{kind:'authenticated', user:{userId, clientAccountId, email, roleCode}, csrfCookieName}`.

## Error envelope and mapping

Backend errors use `{ "code": "...", "message": "..." }`. `mapApiError`
(`src/core/api/errors.ts`) keeps only:

- `kind` from the HTTP status: 400/422 `validation`, 401 `unauthorized`,
  403 `forbidden`, 404 `not_found`, 409 `conflict`, 423 `locked`, 5xx
  `server`, no response `network`/`timeout`, otherwise `unknown`;
- `code` only if it is in the frontend allow-list (`backendCodes`), plus the
  local `api_response_contract_invalid` for DTO decoding failures;
- `status` and a sanitized `x-request-id`.

The backend `message` is never displayed. UI text comes from
`safeErrorMessage`, which picks a catalog key by context (`login`, `password`,
`general`) and kind/code. When a new module introduces backend codes, add them
to `backendCodes`, add catalog keys in `en` and `ru` if the UI must distinguish
them, and test the mapping.

## Refresh and unauthorized

- A 401 on a non-auth endpoint triggers one shared `POST /auth/refresh`, then a
  single retry. If refresh fails, `unauthorized` is emitted and the user
  becomes anonymous.
- A 401 on `logout`, `logout-all` or a `skipAuthRefresh` request also emits
  `unauthorized`. Public auth endpoints (login, TOTP verify, password
  setup/reset) never emit it.

## Trading routes

The Trading workspace (`/trading`) calls the routes under `/api/client/v1/trading`.
The route matrix with request fields, results and the owning backend operation is
[МАТРИЦА-ТОРГОВЫХ-МАРШРУТОВ.md](../../../МАТРИЦА-ТОРГОВЫХ-МАРШРУТОВ.md); this file does not copy it.
The frontend adapters are in `src/modules/Trading/api/` (the prefix is `TRADING_PREFIX` in
`tradingApi.ts`); each response is decoded with a strict Zod schema through `decodeApiResponse`.
React uses 28 of the 35 routes of the matrix:

| Area | Suffixes used | Adapter |
| --- | --- | --- |
| Search, reference lists, sources | `GET /search`, `/product-groups`, `/vat-options`, `/sources`, `/messages/{id}`, `/review`, `/companies` | `api/tradingApi.ts` |
| Card, text, lifecycle, creation | `POST /terms/{id}/card`, `/terms/{id}/public-text`, `/terms/{id}/lifecycle`, `/offers/create`; `GET /withdrawn`, `/chat-directory` (create-offer chats) | `api/tradingApi.ts` |
| Chats, queue, transfer | `GET /chat-directory`, `/chats`, `/tasks`, `/blocks/{id}`, `/history`; `POST /chat`, `/recipient`, `/chat-platform`, `/chat-visibility`, `/blocks`, `/common-preview`, `/blocks/{id}/send`, `/correction` | `api/tradingTransferApi.ts` |
| Documents | `POST /terms/{id}/documents`, `/terms/{id}/documents/{document_id}/share`; `GET /documents/{id}` (blob) | `api/tradingFilesApi.ts` |

Not used by React: the per-field routes `POST /terms/{id}/review`, `/vat-classification`,
`/client-fields`, `/classification`, `/client-comment`, `/offer-type`, `/invoice` (the card is saved
atomically through `/card`).

Behaviour that the adapters and the matrix fix, in short:

- Card and text writes carry the card version (and field revision) read from the search result;
  creation carries an `operation_id`. The matrix says how to retry and what to do on `409`.
- The browser keeps an unfinished write in `sessionStorage` (keys in `model/storageKeys.ts`). After
  a reload or a lost answer the UI reconciles with the server instead of resending blindly, and a
  `409` keeps the draft.
- Which writes pass `skipAuthRefresh: true` is visible per call in `api/`; it is not repeated here.
- Headers, CSRF, error mapping and refresh follow the sections above.

## Contracts for future OTC modules

Trading deals use the existing client trading BFF and shared Trading workspace. See the [deals 0.2 contract](../../../../Проект-сделок/КОНТРАКТ-API.md) for session, DTO, mutation and error rules.

Quotes/RFQ, orders and balances do not exist in the backend yet. Each
new family needs, before frontend work: method/path under `/api/client/v1`,
request/response DTOs, error codes with statuses, CSRF and idempotency rules
for mutations, pagination/filter parameters, and backend tests proving
`client_account_id` scoping is derived from the session. Money and quantity
fields should be transported as decimal strings, not JS numbers; decide and
document this in the first module's TZ.

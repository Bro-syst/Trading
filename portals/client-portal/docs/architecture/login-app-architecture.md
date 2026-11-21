# Client Portal Auth And Login Architecture

Status: `active_policy`

## Accounts

There is no self-registration. An administrator creates a client account and
its users in the Admin Portal (email + initial password); the first user of an
account is `client_admin`, others are `client_admin` or `client_user`. Operators
can do the same with the backend
[Client User CLI](../../../backend/docs/guides/client_user_cli.md). The user
signs in with the initial password; there is no in-app "change own password"
form (password changes go through reset or an administrator).

## Components

| Piece | Responsibility |
| --- | --- |
| `core/auth/AuthProvider.tsx` | Owns `status` (`loading`/`authenticated`/`anonymous`/`blocked`/`unavailable`), current `user`, `login`, `verifyTotp`, `logout`, `logoutAll`, `retryBootstrap`. |
| `core/auth/authRuntime.ts` | In-memory CSRF cookie name, the `unauthorized` event bus and the `signed out` notification (`subscribeSignedOut` / `notifySignedOut`). |
| `app/registerSignOutCleanup.ts` | Subscribes the Trading draft cleanup (`modules/Trading/model/signOutCleanup.ts`) to the sign-out notification. |
| `core/api/apiClient.ts` | Credentialed axios client and interceptors (request ID, locale, version, CSRF, refresh, error mapping). |
| `core/api/clientApi.ts` | Endpoint functions with strict Zod decoding. |
| `core/auth/passwordAccessToken.ts` | Fragment token extraction and URL scrubbing. |
| `app/pages/LoginPage.tsx` | Credentials form and inline TOTP step. |
| `app/pages/PasswordPages.tsx` | Setup, reset request and reset confirm pages. |

## Bootstrap

On mount `AuthProvider` calls `GET /users/me`. If the access cookie is expired
the interceptor performs one `POST /auth/refresh` and retries. Results:

- success → `authenticated`, CSRF cookie name stored, user identity recorded;
- 423 or `client_account_inactive` / `client_user_inactive` → `blocked`;
- network, timeout or 5xx → `unavailable` (retry offered);
- anything else (e.g. 401 after failed refresh) → `anonymous`.

A generation counter discards results of superseded requests.

## Login and TOTP challenge

```text
POST /auth/login {email, password}
  ├─ auth_state=authenticated → cookies set → acceptSession → navigate(from | /trading)
  └─ auth_state=totp_required {challenge_token, expires_at}
        → no session, status=anonymous, challenge kept in LoginPage state
        → POST /auth/totp/verify {challenge_token, code}
             ├─ success → cookies set → acceptSession → navigate
             └─ error → code cleared; challenge dropped on
                client_login_challenge_{invalid,expired,consumed,attempts_exceeded}
```

- Email is trimmed and remembered (`last_login_email` preference); the password
  field is cleared after every attempt.
- TOTP code input accepts 6–8 digits client-side.
- All login/TOTP failures show one generic message ("credentials or code could
  not be accepted"), so the UI does not reveal whether an account exists.
- Lockout is backend-owned: after `OTC_CLIENT_LOGIN_MAX_FAILED_ATTEMPTS`
  (default 5) failures the login is locked for `OTC_CLIENT_LOGIN_LOCK_SECONDS`
  (default 900). TOTP challenges are limited by
  `OTC_CLIENT_TOTP_LOGIN_CHALLENGE_TTL_SECONDS` (300) and
  `OTC_CLIENT_TOTP_LOGIN_CHALLENGE_MAX_ATTEMPTS` (5).

## Session lifecycle

- `acceptSession` clears the query cache when the user ID changes.
- Any 401 outside auth endpoints that cannot be refreshed emits
  `unauthorized`; `AuthProvider` becomes `anonymous`, clears the query cache
  and CSRF name, and the guard redirects to `/login`.
- Concurrent 401s share one in-flight refresh.
- `logout` calls `POST /auth/logout` and always clears local state, even if the
  request fails. `logoutAll` calls `POST /auth/logout-all` and clears state
  (also when the request fails).
- Only these two explicit sign-outs call `notifySignedOut({accountId, userId})`
  before the state becomes `anonymous`; an expired session (401), a failed
  login, a failed bootstrap and a change of user do not. The registered
  subscriber removes the signed-out user's unsent Trading drafts from
  `sessionStorage`; markers of sent requests with an unknown outcome stay
  ([tz-trading-refactor.md](tz-trading-refactor.md) §15). A failing subscriber
  never keeps the user signed in.
- Revoking another session (`DELETE /auth/sessions/{id}`) is done from
  Settings; the current session cannot be revoked there.

## Password reset and setup

- `/password/reset`: `POST /auth/password-reset/request {email}` always shows a
  neutral "if the account exists" message. Delivery needs the backend SMTP
  password-delivery worker
  ([operations guide](../../../backend/docs/guides/password_delivery_operations.md)).
- `/password/reset/confirm#reset_token=...` and
  `/password/setup#setup_token=...`: token taken from the fragment and scrubbed
  (see [routing-rules.md](routing-rules.md)); the new password is checked
  client-side with `passwordSchema` (8–256 chars, upper, lower, digit, no
  NUL/CR/LF) and confirmed; the backend remains authoritative. Reset confirm
  reports how many sessions were revoked.
- Setup links are not issued on client creation today; the page is ready for
  when the backend issues them.

## TOTP management (Settings)

`ClientTotpPanel` reads `GET /auth/totp` (query key `['client-auth','totp']`),
starts enrollment (`POST /auth/totp/enrollment`, QR + manual key held in
component state only), confirms (`POST /auth/totp/confirm`) and disables with a
current code after confirmation dialog (`POST /auth/totp/disable`).
Administrators can reset a user's TOTP from the Admin Portal.

## Admin access

Admin identities cannot authenticate to `/api/client/v1/*`. Whether and how
administrators may use the Client Portal is open:
[ADR-0002](../../../docs/adr/0002-admin-access-to-client-portal.md).

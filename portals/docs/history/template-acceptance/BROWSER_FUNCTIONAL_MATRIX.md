# Browser functional acceptance matrix

Last updated: 2026-08-29

## Purpose and release rule

This matrix is the durable plan and recovery point for acceptance of the real
local Admin and Client portals against PostgreSQL `portal_t`. It complements,
but does not replace, `scripts/release_qa.sh`: mocked browser QA proves UI
security contracts deterministically, while this pass proves that the built
application, the real API and the migrated database work together.

The browser pass is accepted only when every `P0`/`P1` row is `PASS`, or has a
documented environment dependency that is explicitly excluded from the local
profile and has separate production evidence. A failed row is never converted
to `PASS` by narrowing the scenario. After a product correction, the affected
contour and all cross-cutting rows are restarted from their first prerequisite.

Status values:

- `TODO` — not executed against the current local database;
- `PASS` — observed result matches the expected result;
- `FAIL` — reproducible product defect;
- `BLOCKED_ENV` — the current environment cannot exercise the scenario;
- `BLOCKED_USER_ACTION` — Browser safety requires the user to perform or
  explicitly approve the final sensitive/destructive action;
- `NOT_APPLICABLE` — excluded by an approved product contract, with a reason.

## Current execution context

| Item | Current state | Evidence |
|---|---|---|
| Backend | `PASS` — `127.0.0.1:8011` | health and readiness returned 200 |
| Admin Portal | `PASS` — `127.0.0.1:5173` | Vite root and Backend proxy returned 200 |
| Client Portal | `PASS` — `127.0.0.1:5174` | Vite root and Client API proxy returned expected responses |
| Database | `PASS` — `portal_t`, revision `0015_session_lifecycle` | project engine `SELECT 1`, Alembic current/check, 14/14 tables |
| Email delivery | `BLOCKED_ENV` | local profile intentionally has the email provider disabled |
| Independent in-app browser | `BLOCKED_ENV` | two independent agents received no Browser backend; no fallback was substituted |
| Primary in-app browser | available | selected Codex in-app Browser in the root task |

No credential, password, TOTP seed/code, setup/reset capability or cookie may
be written to this document, screenshots, repository files or agent reports.
Test identities use unique `@example.test` addresses and generated passwords.

## Execution order and recovery checkpoints

1. `CP-0`: confirm processes, readiness, migration head and empty error log.
2. `CP-1`: create a dedicated primary test administrator through the supported
   CLI; execute all unauthenticated/invalid-input scenarios.
3. `CP-2`: authenticate and test Admin settings, sessions and TOTP without
   mutating another contour.
4. `CP-3`: create a secondary administrator, one Client Account and two Client
   Users (`client_admin`, `client_user`); test Admin management actions.
5. `CP-4`: authenticate both Client roles; test isolated account context,
   settings, sessions, TOTP and logout.
6. `CP-5`: test block/unblock, session revocation, password replacement, TOTP
   reset and archive in dependency-safe order; archival scenarios run last.
7. `CP-6`: rerun guards, navigation, responsive, keyboard, accessibility,
   console/error and no-secret-visible-state checks on the final tree.
8. `CP-7`: independent evidence review, database invariants and final runtime
   smoke; update `WORKLOG.md` with the exact accepted or blocked marker.

If interrupted, resume from the first incomplete checkpoint. If a mutation may
have completed but its UI confirmation was lost, inspect the authoritative UI
detail page or perform a read-only database/API check before repeating it; do
not blindly resubmit non-idempotent actions.

## Matrix A — runtime and public routes

| ID | Pri | Scenario | Expected result | Status | Evidence/notes |
|---|---:|---|---|---|---|
| ENV-01 | P0 | Backend health/readiness | Both endpoints return safe JSON and 200 | PASS | Independent local runtime smoke |
| ENV-02 | P0 | Schema revision | Database and singleton code head are `0015_session_lifecycle`; Alembic check clean | PASS | Independent post-migration gate |
| ENV-03 | P0 | Admin and Client roots | Correct application/title loads, no 5xx | PASS | Independent local runtime smoke |
| PUB-01 | P0 | Anonymous Admin `/`, `/admins`, `/clients`, `/settings` | Redirect to `/login`; original protected destination is restored after login | PASS | All anonymous redirects passed; password and TOTP login both restored `/settings?tab=security` after the destination-race correction |
| PUB-02 | P0 | Anonymous Client `/`, `/settings` | Redirect to `/login`; `/settings` destination restored after login | PASS | Anonymous guards and password/TOTP restoration to `/settings` passed |
| PUB-03 | P1 | Admin legacy setup routes | All three approved aliases render the same setup contract and scrub capability fragments | PASS | All aliases rendered “Установка пароля”; fake capability removed from URL and visible/input DOM |
| PUB-04 | P1 | Admin reset routes | Request and confirm pages render; legacy confirm alias behaves identically | PASS | Request plus both confirm routes rendered; reset fragment removed |
| PUB-05 | P1 | Client setup/reset routes | Setup, request and confirm pages render and scrub fragments | PASS | All three rendered; setup/reset fragments removed |
| PUB-06 | P1 | Unknown route in each portal | Accessible not-found page, no protected data and no 5xx | PASS | Both portals rendered a level-one not-found heading at the requested URL |
| PUB-07 | P1 | Reload/back/forward on public pages | Route and safe state remain coherent; no token reappears in URL | PASS | Admin and Client back/forward retained safe public/canonical routes; scrubbed fake capability fragments never reappeared |
| PUB-08 | P1 | Password capability missing/invalid/expired | Safe actionable error; raw capability never appears in visible page/error | BLOCKED_USER_ACTION | Missing/invalid visible states and fragment hygiene passed; a real issued expired capability needs a fixture, and Browser policy requires user hand-off for final password submit |
| PUB-09 | P1 | Password reset request, known/unknown address | Same anti-enumeration UI response and safe error behavior | PASS | Admin and Client known/unknown synthetic identities receive identical safe responses; delivery remains ENV-04 |
| ENV-04 | P1 | Real setup/reset email delivery and link round-trip | Protected outbox is delivered and link completes setup/reset | BLOCKED_ENV | Local email provider disabled; production integration evidence required |

## Matrix B — Admin authentication and account security

| ID | Pri | Scenario | Expected result | Status | Evidence/notes |
|---|---:|---|---|---|---|
| AA-01 | P0 | First Admin CLI creation | Supported CLI creates active administrator; password is never printed/persisted | PASS | Supported audited CLI created dedicated active test Admin; password used masked TTY only |
| AA-02 | P0 | Invalid email and empty password | Client validation prevents invalid submit and exposes accessible feedback | PASS | Submit disabled; blur exposes associated Russian email validation text |
| AA-03 | P0 | Unknown email and wrong password | Same generic authentication error, cleared password, no account enumeration | PASS | Synthetic wrong password returned generic error, cleared the password and logged no console error |
| AA-04 | P0 | Valid login without TOTP | Session established and root redirects to `/admins` | PASS | Initial and post-disable password-only login passed |
| AA-05 | P0 | Protected destination restoration | Login entered from a protected route returns to that route | PASS | Fixed authenticated-render race; `/settings?tab=security` restored in real Browser |
| AA-06 | P0 | TOTP enrollment start/cancel/reissue | QR/manual key shown only for pending enrollment; cancel/reissue is coherent | PASS | Provisioning rendered only in component state; “new QR” reissue succeeded; navigating away cleared provisioning and returned to disabled state |
| AA-07 | P0 | TOTP confirmation validation | Invalid code rejected; valid current code enables factor | PASS | Stale code rejected, current code enabled TOTP; provisioning remained component-local |
| AA-08 | P0 | TOTP login challenge | Password step changes to focused code step; invalid code fails; valid code authenticates | PASS | Code input auto-focused; invalid stayed in challenge; current code authenticated and restored destination |
| AA-09 | P1 | TOTP challenge back/terminal failure | Back clears challenge; exhausted/expired challenge returns to password step | BLOCKED_USER_ACTION | Non-terminal invalid-code behavior passed; intentional exhaustion changes account access and awaits action-time approval on the secondary Admin |
| AA-10 | P0 | TOTP disable | Confirmation disables factor; next login needs password only | PASS | Stale code rejected; current code disabled; next login skipped challenge |
| AA-11 | P0 | Normal logout | Server session ends and protected routes return to login | PASS | Real logout endpoint and guard verified |
| AA-12 | P0 | Logout all sessions | Confirmation ends all sessions and returns to login | PASS | Focus trap/Escape/restore and final logout-all passed |
| AA-13 | P1 | Session list/current marker | Current session is visible; its explicit revoke confirmation warns that this browser will be logged out | PASS | Current marker/timestamps passed; revoke-current dialog cancellation restored focus; logout-all covered termination |
| AA-14 | P1 | Revoke another Admin session | Selected non-current session is revoked while current session survives | BLOCKED_ENV | Requires a second isolated Browser context; subagent Browser backends are unavailable |
| AA-15 | P1 | Blocked/archived Admin login/bootstrap | Access fails closed with the correct safe state | BLOCKED_USER_ACTION | Synthetic secondary Admin is prepared; block/archive confirmations await action-time approval |

## Matrix C — Admin protected UI and Admin management

| ID | Pri | Scenario | Expected result | Status | Evidence/notes |
|---|---:|---|---|---|---|
| AU-01 | P0 | Authenticated menu | Exactly Settings, Users, Clients and Logout are usable in desktop/mobile navigation | PASS | Desktop and 360 px navigation expose the four intended actions only |
| AU-02 | P1 | Root redirect/menu selection | `/` canonicalizes to `/admins`; current navigation is clear | PASS | Root canonicalized to `/admins`; active navigation remained clear through direct/reload navigation |
| AU-03 | P1 | General settings | Current identity/role/status shown; light/dark switch persists; EN/RU/ES/ZH work | PASS | Identity/role/status and corrected last-login timestamp rendered; theme and all four Admin locales survived reload |
| AU-04 | P1 | Settings tabs/query | General/Security tabs work; `?tab=security` reloads canonically | PASS | Both tabs and direct/reloaded security query passed |
| AU-05 | P0 | Admin list | Current and secondary Admin statuses/roles render; reload is consistent | PASS | Current and synthetic secondary Admin rendered consistently after reload |
| AU-06 | P0 | Create Admin validation | Invalid/duplicate inputs are safe; valid create opens correct detail | PASS | Weak password blocked; duplicate email returned a safe accessible alert; valid creation opened the correct detail |
| AU-07 | P0 | Admin detail | Identity, role, status and timestamps match list; back navigation works | PASS | Detail matched list; missing `common.back` locale key corrected in EN/RU/ES/ZH and verified in Browser |
| AU-08 | P0 | Self-action restrictions | Current Admin cannot block/archive/revoke own active session set through management controls | PASS | Current Admin destructive controls are disabled; current session revoke requires explicit confirmation |
| AU-09 | P0 | Block secondary Admin | Confirmation/state update succeeds; login/bootstrap is denied | BLOCKED_USER_ACTION | Synthetic secondary Admin only; final access-changing confirmation awaits explicit approval |
| AU-10 | P0 | Revoke secondary Admin sessions | Sessions revoked; account remains active and can log in again | BLOCKED_ENV | A meaningful proof requires a simultaneously isolated secondary-Admin session, which the current Browser backend cannot provide |
| AU-11 | P0 | Archive secondary Admin | Irreversible action clearly confirmed; controls close and login remains denied | BLOCKED_USER_ACTION | Irreversible synthetic-data confirmation awaits explicit approval and runs after block/login proof |
| AU-12 | P1 | Loading/empty/error/retry states | Accessible state and safe support/request details; no stack/secret leakage | PASS | Controlled Backend outage rendered an accessible fail-closed alert/retry; recovery restored the authoritative detail; empty/safe support states have component QA |

## Matrix D — Client Account and Client User management from Admin

| ID | Pri | Scenario | Expected result | Status | Evidence/notes |
|---|---:|---|---|---|---|
| CM-01 | P0 | Clients list and canonical pagination | `/clients?offset=0`, empty/list states and navigation are stable | PASS | Negative offset canonicalized once to zero; list/detail/reload remained stable |
| CM-02 | P0 | Create Client Account validation | Email/password confirmation validated; duplicate/weak input safe | PASS | Weak/mismatch feedback is now announced per field; duplicate identity returned one safe alert; valid creation passed |
| CM-03 | P0 | Create Account + first user | One account and account-scoped `client_admin` are created atomically | PASS | Real UI atomically created one account with its first `client_admin` |
| CM-04 | P0 | Account detail | Account ID/status/timestamps and user collection match creation result | PASS | Account identity/status/timestamps and first user matched the creation result |
| CM-05 | P0 | Add second Client User | `client_user` belongs to the same account and appears on detail page | PASS | Second account-scoped `client_user` created and rendered on the same detail page |
| CM-06 | P0 | Account isolation | Users from another account never appear in this account detail/client session | PASS | Second synthetic account created; Admin detail excluded first-account users and Client login exposed only its own distinct account ID |
| CM-07 | P1 | User pagination/query correction | Invalid/oversized offsets canonicalize once without loop or stale result | PASS | Negative and `999999` account/user offsets canonicalized once to zero and stayed stable; invalid UUID remained safe |
| CM-08 | P0 | Block/unblock Client User | Status changes; blocked login denied; unblock restores login | PASS | Existing session failed closed when blocked; credential login denied; unblock required a fresh successful login |
| CM-09 | P0 | Revoke Client User sessions | Existing sessions end; account/user remain active | PASS | Real member session was revoked and redirected to login; identity remained active and could log in again |
| CM-10 | P0 | Replace Client User password | Old password fails, new password succeeds; sessions/challenges invalidated | BLOCKED_USER_ACTION | Form, focus, validation and cancel passed; Browser policy requires user hand-off for the final password-change submit |
| CM-11 | P0 | Reset Client User TOTP | Factor removed, sessions/challenges invalidated; password-only login restored | PASS | Admin reset removed factor and revoked the session; next Client login was password-only |
| CM-12 | P0 | Archive Client User | User cannot log in and mutating controls are no longer available | BLOCKED_USER_ACTION | Irreversible synthetic member archive awaits action-time approval; runs after password hand-off |
| CM-13 | P0 | Block/unblock Client Account | Both roles lose/regain access as an account-level invariant | PASS | Active owner bootstrap failed closed while account blocked; unblock did not restore old sessions and fresh login succeeded |
| CM-14 | P0 | Revoke Account sessions | Sessions for both Client Users end; identities remain active | PASS | Account-wide revoke ended the active owner session; identities remained active |
| CM-15 | P0 | Archive Client Account | All access denied; add/mutation controls close; archive is irreversible | BLOCKED_USER_ACTION | Both synthetic accounts await explicit irreversible archive approval; this is the final data mutation |
| CM-16 | P1 | Confirmation dialogs and sync failure | Cancel is no-op; confirm is single-submit; post-command reload errors are explicit/retryable | BLOCKED_ENV | Real initial focus/cancel/confirm and controlled outage retry passed; exact post-command transport fault needs a dedicated fault-injection profile |

## Matrix E — Client authentication and protected portal

| ID | Pri | Scenario | Expected result | Status | Evidence/notes |
|---|---:|---|---|---|---|
| CA-01 | P0 | Invalid email/empty password | Client validation blocks submit with accessible feedback | PASS | Native `type=email` validity blocks invalid email; application blank-password guard remains covered by unit QA |
| CA-02 | P0 | Unknown/wrong credentials | Generic failure, password cleared, no enumeration | PASS | Wrong credentials produced the generic safe error and cleared the password |
| CA-03 | P0 | Valid login for `client_admin` | Redirect to `/settings`; correct account ID and role shown | PASS | Owner login opened settings with the authoritative account ID and `client_admin` role |
| CA-04 | P0 | Valid login for `client_user` | Same minimal portal, correct role and same account ID | PASS | Member login showed the same account ID, distinct identity and `client_user` role |
| CA-05 | P0 | TOTP enrollment/confirm | Invalid code fails; valid code enables authenticator | PASS | Stale code rejected; current code enabled the authenticator without persisting provisioning data |
| CA-06 | P0 | TOTP challenge login | Focused challenge, invalid/valid behavior and safe back transition | PASS | Code field focused; corrected non-terminal invalid-code contract kept the challenge; current code authenticated |
| CA-07 | P0 | TOTP disable | Confirmation removes factor; next login is password-only | PASS | Stale disable code kept the dialog; current code disabled TOTP and next login was password-only |
| CA-08 | P1 | Profile/account context | Email/account/role are authoritative and no other-account data is exposed | PASS | Both roles rendered only their authoritative shared account context and their own identity/role |
| CA-09 | P1 | Theme and EN/RU language | UI changes immediately and remains coherent after reload | PASS | Theme and both Client locales updated immediately and survived reload |
| CA-10 | P1 | Session list/current marker | Current session visible and non-revocable individually | PASS | Current session marker/timestamps rendered and no individual current-session revoke was exposed |
| CA-11 | P1 | Revoke another Client session | Only selected non-current session ends | BLOCKED_ENV | Requires a second isolated Browser context; subagent Browser backends are unavailable |
| CA-12 | P0 | Logout all confirmation | Focus trap/Escape/restore work; confirm ends sessions and returns to login | PASS | Tab/Shift+Tab trap, Escape/focus restoration and confirmed session termination passed |
| CA-13 | P0 | Normal logout/menu contract | Menu contains only Settings and Logout; logout fails closed to login | PASS | Both roles exposed exactly Settings/Logout; normal logout returned to Login and guards stayed closed |
| CA-14 | P0 | Blocked/account-blocked/archive bootstrap | Protected UI is not rendered; safe blocked state/redirect is shown | PASS | User-blocked and account-blocked active sessions failed closed with safe state; archive is separately covered by CM-12/15 |

## Matrix F — cross-cutting browser quality and security

| ID | Pri | Scenario | Expected result | Status | Evidence/notes |
|---|---:|---|---|---|---|
| X-01 | P0 | No 5xx/runtime crash | No page/API 5xx, unhandled exception or React error boundary in happy paths | PASS | Complete happy-path Browser/API log review had no 5xx, React boundary or unhandled exception; expected 4xx validation/auth states were safe |
| X-02 | P0 | Console errors | No unexpected error/warning entries after each contour pass | PASS | Fresh public/protected Admin and Client passes had no Browser console error/warning; Client Router future flags removed the only warnings |
| X-03 | P0 | Visible secret hygiene | Password/TOTP/capability disappears from inputs, URL, alerts and rendered DOM after use | PASS | Visible DOM/URL scan across both contours was clean; cookie/storage inspection is prohibited and covered by R7 automated QA |
| X-04 | P0 | CSRF through real UI | All protected browser mutations succeed only via the portal/API contract | PASS | All exercised protected UI mutations succeeded via the real CSRF/session contract; R7 separately proves missing-header `403 csrf_failed` |
| X-05 | P0 | Contour isolation | Admin cookie/session does not authenticate Client API and vice versa | PASS | Concurrent real Admin and Client sessions retained distinct menus/principals; R7 API negative evidence proves cross-contour rejection |
| X-06 | P1 | Keyboard-only navigation | Logical order, visible focus, activation and no keyboard trap | PASS | Real Login/challenge/dialog traversal plus fresh production Browser gate verified focus order, activation, containment, Escape and restoration |
| X-07 | P1 | Dialog accessibility | Initial focus, Tab/Shift+Tab trap, Escape/cancel and focus restore | PASS | Verified on Admin/Client session and management dialogs, including Escape and trigger-focus restoration |
| X-08 | P1 | Semantic landmarks/names | One useful main region, labeled navigation/forms/controls and useful headings | PASS | Manual Browser semantic snapshots plus Axe covered headings, navigation, tabs, forms, controls and live error/status roles |
| X-09 | P1 | WCAG A/AA automated scan | Zero Axe violations in critical authenticated and public states | PASS | Fresh corrected-tree production-build Playwright/Axe `5/5`, zero WCAG 2/2.1 A/AA violations; no exclusions/waivers |
| X-10 | P1 | Responsive Admin | 360×800, 768×1024 and desktop: no clipped critical action/horizontal page overflow | PASS | Public plus protected Users and Client Account detail passed exact 360/768 viewports with no horizontal overflow or hidden critical action |
| X-11 | P1 | Responsive Client | Same viewports; settings/cards/dialogs remain usable | PASS | Public/protected Settings passed exact 360/768 viewports with no page overflow or hidden actions |
| X-12 | P1 | Locale overflow | Long RU/ES labels and ZH Admin labels do not hide actions at mobile width | BLOCKED_ENV | Public EN/ES/RU/ZH and protected RU mobile checks passed; current Browser viewport override stopped applying (reports 1280 px), so protected ES/ZH exact-width replay is not claimed |
| X-13 | P1 | Refresh/session persistence | Reload keeps valid session and chosen safe preferences; logout stays logged out | PASS | Valid sessions/theme/locale survived reload; normal and logout-all terminations stayed logged out |
| X-14 | P1 | Browser history | Back/forward never restores a submitted password/TOTP form or capability URL | PASS | Admin/Client capability fragments remained scrubbed across back/forward; authenticated navigation did not restore credential/TOTP input |
| X-15 | P1 | Safe request/support details | Correlation details are usable; stack, SQL, DSN and secrets are absent | PASS | Invalid UUID, authentication and not-found paths exposed only safe actionable messages; no stack, SQL, DSN or secret rendered |
| X-16 | P1 | Network/backend unavailable | Bootstrap fails closed with accessible retry and recovers after service returns | PASS | Controlled Backend stop produced accessible Admin/Client fail-closed retry states; restart restored Admin detail and sent anonymous Client safely to Login |

## Acceptance record

Current marker: `REAL_BROWSER_WAITING_USER_FINAL_ACTIONS`

Independent Browser execution is currently unavailable to subagents. This does
not lower the release rule: the root browser observations must be preserved and
an independent agent must review the saved matrix, repository evidence and
read-only runtime/database invariants. A true independent Browser rerun remains
required when that backend is available; until then it is reported as
`BLOCKED_ENV`, never as `PASS`.

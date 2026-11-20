from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.modules.client_iam.application.errors import (
    ClientAuthError,
    ClientManagementError,
)

_CLIENT_AUTH_ERRORS: dict[str, tuple[int, str]] = {
    "invalid_credentials": (401, "Invalid credentials."),
    "client_account_inactive": (403, "Client account is inactive."),
    "client_user_inactive": (403, "Client user is inactive."),
    "client_login_temporarily_locked": (423, "Client login is temporarily locked."),
    "client_session_missing": (401, "Not authenticated."),
    "client_access_token_invalid": (401, "Access token is invalid."),
    "client_session_invalid": (401, "Session is invalid."),
    "client_session_expired": (401, "Session is expired."),
    "client_refresh_missing": (401, "Refresh token is missing."),
    "client_refresh_invalid": (401, "Refresh token is invalid."),
    "client_refresh_reuse_detected": (401, "Session was revoked."),
    "client_session_not_found": (404, "Session not found."),
    "client_current_session_revoke_forbidden": (400, "Use logout."),
    "client_password_token_invalid": (401, "Password token is invalid."),
    "client_password_token_expired": (401, "Password token has expired."),
    "client_password_token_already_consumed": (409, "Password token was already consumed."),
    "password_policy_failed": (400, "Password policy validation failed."),
    "client_public_origin_forbidden": (403, "Client public auth origin is not allowed."),
    "totp_enrollment_invalid": (400, "TOTP enrollment is invalid."),
    "totp_code_invalid": (400, "Invalid TOTP code."),
    "client_login_challenge_invalid": (401, "Login challenge is invalid."),
    "client_login_challenge_expired": (401, "Login challenge has expired."),
    "client_login_challenge_attempts_exceeded": (
        401,
        "Login challenge attempts were exceeded.",
    ),
    "client_login_challenge_consumed": (409, "Login challenge was already consumed."),
}

_CLIENT_MANAGEMENT_ERRORS: dict[str, tuple[int, str]] = {
    "idempotency_key_required": (400, "Idempotency-Key is required."),
    "idempotency_key_conflict": (409, "Idempotency-Key intent conflicts."),
    "staff_workspace_unavailable": (503, "Staff workspace is unavailable."),
    "client_account_not_found": (404, "Client account not found."),
    "client_user_not_found": (404, "Client user not found."),
    "client_user_email_exists": (409, "Client user e-mail already exists."),
    "client_account_inactive": (400, "Client account is inactive."),
    "client_invalid_role": (400, "Client user role is invalid."),
    "client_invalid_status_transition": (400, "Client lifecycle command is invalid."),
    "password_policy_failed": (400, "Password policy validation failed."),
    "validation_error": (422, "Request validation failed."),
}


def register_client_auth_error_handler(app: FastAPI) -> None:
    @app.exception_handler(ClientAuthError)
    async def handle_client_auth_error(_: Request, exc: ClientAuthError) -> JSONResponse:
        status_code, message = _CLIENT_AUTH_ERRORS[exc.code]
        return JSONResponse(
            status_code=status_code,
            content={"code": exc.code, "message": message},
        )

    @app.exception_handler(ClientManagementError)
    async def handle_client_management_error(
        _: Request,
        exc: ClientManagementError,
    ) -> JSONResponse:
        status_code, message = _CLIENT_MANAGEMENT_ERRORS[exc.code]
        return JSONResponse(
            status_code=status_code,
            content={"code": exc.code, "message": message},
        )

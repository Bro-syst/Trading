from __future__ import annotations

from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.api.dependencies import SettingsDep
from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.cookies import clear_auth_cookies, set_auth_cookies
from app.modules.client_iam.api.dependencies import (
    ClientAuthServiceDep,
    ClientCSRFDep,
    ClientPrincipalDep,
    ClientTOTPServiceDep,
)
from app.modules.client_iam.api.schemas import (
    ClientAuthContextResponse,
    ClientAuthSessionPayload,
    ClientAuthSessionsResponse,
    ClientLoginRequest,
    ClientLogoutAllResponse,
    ClientLogoutResponse,
    ClientPasswordResetConfirmRequest,
    ClientPasswordResetConfirmResponse,
    ClientPasswordResetRequest,
    ClientPasswordResetRequestResponse,
    ClientPasswordSetupConfirmRequest,
    ClientPasswordSetupConfirmResponse,
    ClientRevokeSessionResponse,
    ClientTOTPConfirmRequest,
    ClientTOTPDisabledResponse,
    ClientTOTPDisableRequest,
    ClientTOTPEnabledResponse,
    ClientTOTPPendingProvisioningResponse,
    ClientTOTPPendingSummaryResponse,
    ClientTOTPRequiredResponse,
    ClientTOTPStatusResponse,
    ClientTOTPVerifyRequest,
    ClientUserPayload,
)
from app.modules.client_iam.application.auth_dto import (
    ClientAuthIdentity,
    ClientAuthSession,
    ClientTOTPRequired,
    IssuedClientSession,
)
from app.modules.client_iam.application.totp_dto import (
    ClientTOTPDisabledState,
    ClientTOTPEnabledState,
    ClientTOTPPendingProvisioningState,
    ClientTOTPPendingSummaryState,
    ClientTOTPState,
)

client_api_router = APIRouter(prefix="/api/client/v1", tags=["client"])


@client_api_router.post(
    "/auth/login",
    response_model=ClientAuthContextResponse | ClientTOTPRequiredResponse,
)
async def login_client(
    payload: ClientLoginRequest,
    request: Request,
    response: Response,
    service: ClientAuthServiceDep,
    settings: SettingsDep,
) -> ClientAuthContextResponse | ClientTOTPRequiredResponse:
    issued = await service.login(
        email=payload.email,
        password=payload.password,
        origin=request.headers.get("origin"),
        referer=request.headers.get("referer"),
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    if isinstance(issued, ClientTOTPRequired):
        return ClientTOTPRequiredResponse(
            auth_state="totp_required",
            challenge_token=issued.challenge_token,
            expires_at=issued.expires_at,
        )
    _set_client_cookies(response=response, settings=settings, issued=issued)
    return _auth_context(issued.identity, settings=settings)


@client_api_router.post("/auth/refresh", response_model=ClientAuthContextResponse)
async def refresh_client_session(
    request: Request,
    response: Response,
    service: ClientAuthServiceDep,
    settings: SettingsDep,
    _csrf: ClientCSRFDep,
) -> ClientAuthContextResponse:
    issued = await service.refresh(
        refresh_token=request.cookies.get(settings.client_refresh_cookie_name),
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    _set_client_cookies(response=response, settings=settings, issued=issued)
    return _auth_context(issued.identity, settings=settings)


@client_api_router.post("/auth/logout", response_model=ClientLogoutResponse)
async def logout_client_session(
    response: Response,
    principal: ClientPrincipalDep,
    service: ClientAuthServiceDep,
    settings: SettingsDep,
    _csrf: ClientCSRFDep,
) -> ClientLogoutResponse:
    await service.logout(principal)
    clear_auth_cookies(response, settings=settings, contour=PortalContour.CLIENT_PANEL)
    return ClientLogoutResponse(status="logged_out")


@client_api_router.post("/auth/logout-all", response_model=ClientLogoutAllResponse)
async def logout_all_client_sessions(
    response: Response,
    principal: ClientPrincipalDep,
    service: ClientAuthServiceDep,
    settings: SettingsDep,
    _csrf: ClientCSRFDep,
) -> ClientLogoutAllResponse:
    revoked = await service.logout_all(principal)
    clear_auth_cookies(response, settings=settings, contour=PortalContour.CLIENT_PANEL)
    return ClientLogoutAllResponse(status="logged_out", revoked_sessions=revoked)


@client_api_router.get("/auth/sessions", response_model=ClientAuthSessionsResponse)
async def list_client_sessions(
    principal: ClientPrincipalDep,
    service: ClientAuthServiceDep,
) -> ClientAuthSessionsResponse:
    sessions = await service.list_sessions(principal)
    return ClientAuthSessionsResponse(
        sessions=[
            _session_payload(session, current=session.id == principal.session.id)
            for session in sessions
        ]
    )


@client_api_router.delete(
    "/auth/sessions/{session_id}",
    response_model=ClientRevokeSessionResponse,
)
async def revoke_client_session(
    session_id: UUID,
    principal: ClientPrincipalDep,
    service: ClientAuthServiceDep,
    _csrf: ClientCSRFDep,
) -> ClientRevokeSessionResponse:
    revoked = await service.revoke_session(principal, session_id)
    return ClientRevokeSessionResponse(status="revoked", revoked_sessions=revoked)


@client_api_router.post(
    "/auth/password-setup/confirm",
    response_model=ClientPasswordSetupConfirmResponse,
)
async def confirm_client_password_setup(
    payload: ClientPasswordSetupConfirmRequest,
    request: Request,
    service: ClientAuthServiceDep,
) -> ClientPasswordSetupConfirmResponse:
    await service.confirm_password_setup(
        token=payload.token,
        new_password=payload.new_password,
        origin=request.headers.get("origin"),
        referer=request.headers.get("referer"),
    )
    return ClientPasswordSetupConfirmResponse(status="password_setup_completed")


@client_api_router.post(
    "/auth/password-reset/request",
    response_model=ClientPasswordResetRequestResponse,
)
async def request_client_password_reset(
    payload: ClientPasswordResetRequest,
    request: Request,
    service: ClientAuthServiceDep,
) -> ClientPasswordResetRequestResponse:
    await service.request_password_reset(
        email=payload.email,
        origin=request.headers.get("origin"),
        referer=request.headers.get("referer"),
    )
    return ClientPasswordResetRequestResponse(status="password_reset_requested")


@client_api_router.post(
    "/auth/password-reset/confirm",
    response_model=ClientPasswordResetConfirmResponse,
)
async def confirm_client_password_reset(
    payload: ClientPasswordResetConfirmRequest,
    request: Request,
    service: ClientAuthServiceDep,
) -> ClientPasswordResetConfirmResponse:
    revoked = await service.confirm_password_reset(
        token=payload.token,
        new_password=payload.new_password,
        origin=request.headers.get("origin"),
        referer=request.headers.get("referer"),
    )
    return ClientPasswordResetConfirmResponse(
        status="password_reset_completed",
        revoked_sessions=revoked,
    )


@client_api_router.get("/users/me", response_model=ClientAuthContextResponse)
async def current_client(
    principal: ClientPrincipalDep,
    settings: SettingsDep,
) -> ClientAuthContextResponse:
    return _auth_context(principal.identity, settings=settings)


@client_api_router.get("/auth/totp", response_model=ClientTOTPStatusResponse)
async def get_client_totp_status(
    principal: ClientPrincipalDep,
    service: ClientTOTPServiceDep,
) -> ClientTOTPStatusResponse:
    return _totp_status(await service.status(principal))


@client_api_router.post(
    "/auth/totp/enrollment",
    response_model=ClientTOTPPendingProvisioningResponse,
)
async def begin_client_totp_enrollment(
    principal: ClientPrincipalDep,
    service: ClientTOTPServiceDep,
    _csrf: ClientCSRFDep,
) -> ClientTOTPPendingProvisioningResponse:
    return _totp_provisioning(await service.begin_enrollment(principal))


@client_api_router.post(
    "/auth/totp/confirm",
    response_model=ClientTOTPEnabledResponse,
)
async def confirm_client_totp_enrollment(
    payload: ClientTOTPConfirmRequest,
    principal: ClientPrincipalDep,
    service: ClientTOTPServiceDep,
    _csrf: ClientCSRFDep,
) -> ClientTOTPEnabledResponse:
    return _totp_enabled(
        await service.confirm_enrollment(
            principal=principal,
            enrollment_id=payload.enrollment_id,
            code=payload.code,
        )
    )


@client_api_router.post(
    "/auth/totp/disable",
    response_model=ClientTOTPDisabledResponse,
)
async def disable_client_totp(
    payload: ClientTOTPDisableRequest,
    principal: ClientPrincipalDep,
    service: ClientTOTPServiceDep,
    _csrf: ClientCSRFDep,
) -> ClientTOTPDisabledResponse:
    return _totp_disabled(await service.disable(principal=principal, code=payload.code))


@client_api_router.post(
    "/auth/totp/verify",
    response_model=ClientAuthContextResponse,
)
async def verify_client_totp_login(
    payload: ClientTOTPVerifyRequest,
    request: Request,
    response: Response,
    service: ClientTOTPServiceDep,
    settings: SettingsDep,
) -> ClientAuthContextResponse:
    issued = await service.verify_login_challenge(
        challenge_token=payload.challenge_token,
        code=payload.code,
        origin=request.headers.get("origin"),
        referer=request.headers.get("referer"),
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    _set_client_cookies(response=response, settings=settings, issued=issued)
    return _auth_context(issued.identity, settings=settings)


def _set_client_cookies(
    *,
    response: Response,
    settings: Settings,
    issued: IssuedClientSession,
) -> None:
    set_auth_cookies(
        response,
        settings=settings,
        contour=PortalContour.CLIENT_PANEL,
        access_token=issued.access_token,
        refresh_token=issued.refresh_token,
        csrf_token=issued.csrf_token,
        access_max_age=settings.access_token_ttl_seconds,
        refresh_max_age=settings.refresh_token_ttl_seconds,
    )


def _auth_context(
    identity: ClientAuthIdentity,
    *,
    settings: Settings,
) -> ClientAuthContextResponse:
    return ClientAuthContextResponse(
        client_user=ClientUserPayload(
            user_id=identity.user_id,
            client_account_id=identity.client_account_id,
            email=identity.email,
            role_code=cast(Literal["client_admin", "client_user"], identity.role_code),
            auth_state="authenticated",
        ),
        auth_state="authenticated",
        csrf_cookie_name=settings.client_csrf_cookie_name,
    )


def _session_payload(
    session: ClientAuthSession,
    *,
    current: bool,
) -> ClientAuthSessionPayload:
    return ClientAuthSessionPayload(
        id=session.id,
        issued_at=session.created_at,
        last_seen_at=session.last_seen_at or session.created_at,
        expires_at=session.expires_at,
        idle_expires_at=session.idle_expires_at or session.expires_at,
        current=current,
        status="revoked" if session.revoked_at else "active",
        revoked_at=session.revoked_at,
        revocation_reason=session.revocation_reason,
    )


def _totp_status(state: ClientTOTPState) -> ClientTOTPStatusResponse:
    if isinstance(state, ClientTOTPDisabledState):
        return ClientTOTPStatusResponse(root=_disabled_response(state))
    if isinstance(state, ClientTOTPEnabledState):
        return ClientTOTPStatusResponse(root=_enabled_response(state))
    if isinstance(state, ClientTOTPPendingSummaryState):
        return ClientTOTPStatusResponse(root=_pending_summary_response(state))
    raise RuntimeError("Client TOTP GET cannot expose provisioning material.")


def _totp_provisioning(
    state: ClientTOTPState,
) -> ClientTOTPPendingProvisioningResponse:
    if not isinstance(state, ClientTOTPPendingProvisioningState):
        raise RuntimeError("Client TOTP enrollment must return provisioning state.")
    return ClientTOTPPendingProvisioningResponse(
        status=state.status,
        enrollment_id=state.enrollment_id,
        expires_at=state.expires_at,
        issuer=state.issuer,
        account_label=state.account_label,
        otpauth_uri=state.otpauth_uri,
        manual_setup_key=state.manual_setup_key,
    )


def _totp_enabled(state: ClientTOTPState) -> ClientTOTPEnabledResponse:
    if not isinstance(state, ClientTOTPEnabledState):
        raise RuntimeError("Client TOTP confirmation must return enabled state.")
    return _enabled_response(state)


def _totp_disabled(state: ClientTOTPState) -> ClientTOTPDisabledResponse:
    if not isinstance(state, ClientTOTPDisabledState):
        raise RuntimeError("Client TOTP disable must return disabled state.")
    return _disabled_response(state)


def _disabled_response(state: ClientTOTPDisabledState) -> ClientTOTPDisabledResponse:
    return ClientTOTPDisabledResponse(
        status=state.status,
        enrollment_id=state.enrollment_id,
        expires_at=state.expires_at,
        issuer=state.issuer,
        account_label=state.account_label,
        otpauth_uri=state.otpauth_uri,
        manual_setup_key=state.manual_setup_key,
    )


def _enabled_response(state: ClientTOTPEnabledState) -> ClientTOTPEnabledResponse:
    return ClientTOTPEnabledResponse(
        status=state.status,
        enrollment_id=state.enrollment_id,
        expires_at=state.expires_at,
        issuer=state.issuer,
        account_label=state.account_label,
        otpauth_uri=state.otpauth_uri,
        manual_setup_key=state.manual_setup_key,
    )


def _pending_summary_response(
    state: ClientTOTPPendingSummaryState,
) -> ClientTOTPPendingSummaryResponse:
    return ClientTOTPPendingSummaryResponse(
        status=state.status,
        enrollment_id=state.enrollment_id,
        expires_at=state.expires_at,
        issuer=state.issuer,
        account_label=state.account_label,
        otpauth_uri=state.otpauth_uri,
        manual_setup_key=state.manual_setup_key,
    )

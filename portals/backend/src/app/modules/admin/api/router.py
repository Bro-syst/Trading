from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.api.dependencies import SettingsDep
from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.cookies import clear_auth_cookies, set_auth_cookies
from app.modules.admin.api.dependencies import AdminCSRFDep, AdminPrincipalDep, AdminServiceDep
from app.modules.admin.api.schemas import (
    AdminAuthContextResponse,
    AdminDetailPayload,
    AdminLifecyclePayload,
    AdminLifecycleResponse,
    AdminListItemPayload,
    AdminListResponse,
    AdminLoginRequest,
    AdminPayload,
    AdminResponse,
    AdminSessionsRevokedResponse,
    AdminTOTPRequiredResponse,
    AdminTOTPVerifyRequest,
    AuthSessionPayload,
    AuthSessionsResponse,
    CreateAdminRequest,
    LogoutAllResponse,
    PasswordResetConfirmRequest,
    PasswordResetConfirmResponse,
    PasswordResetRequest,
    PasswordResetRequestResponse,
    PasswordSetupConfirmRequest,
    PasswordSetupConfirmResponse,
    RevokeSessionResponse,
    TOTPConfirmRequest,
    TOTPDisableRequest,
    TOTPStatusResponse,
)
from app.modules.admin.application.service import (
    AdminSession,
    AdminTOTPRequired,
    AdminUser,
    IssuedAdminSession,
)

admin_api_router = APIRouter(prefix="/api/admin/v1", tags=["admin"])


@admin_api_router.post(
    "/auth/login",
    response_model=AdminAuthContextResponse | AdminTOTPRequiredResponse,
)
async def login_admin(
    payload: AdminLoginRequest,
    request: Request,
    response: Response,
    service: AdminServiceDep,
    settings: SettingsDep,
) -> AdminAuthContextResponse | AdminTOTPRequiredResponse:
    issued = await service.login(
        email=payload.email,
        password=payload.password,
        origin=request.headers.get("origin"),
        referer=request.headers.get("referer"),
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    if isinstance(issued, AdminTOTPRequired):
        return AdminTOTPRequiredResponse(
            auth_state="totp_required",
            challenge_token=issued.challenge_token,
            expires_at=issued.expires_at,
        )
    _set_admin_cookies(response=response, settings=settings, issued=issued)
    return _auth_context(issued.admin, settings=settings)


@admin_api_router.post(
    "/auth/totp/verify",
    response_model=AdminAuthContextResponse,
)
async def verify_admin_totp_login(
    payload: AdminTOTPVerifyRequest,
    request: Request,
    response: Response,
    service: AdminServiceDep,
    settings: SettingsDep,
) -> AdminAuthContextResponse:
    issued = await service.verify_totp_login_challenge(
        challenge_token=payload.challenge_token,
        code=payload.code,
        origin=request.headers.get("origin"),
        referer=request.headers.get("referer"),
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    _set_admin_cookies(response=response, settings=settings, issued=issued)
    return _auth_context(issued.admin, settings=settings)


@admin_api_router.get("/users/me", response_model=AdminAuthContextResponse)
async def current_admin(
    principal: AdminPrincipalDep,
    settings: SettingsDep,
) -> AdminAuthContextResponse:
    return _auth_context(principal.admin, settings=settings)


@admin_api_router.post("/auth/refresh", response_model=AdminAuthContextResponse)
async def refresh_admin_session(
    request: Request,
    response: Response,
    service: AdminServiceDep,
    settings: SettingsDep,
    _csrf: AdminCSRFDep,
) -> AdminAuthContextResponse:
    issued = await service.refresh(
        refresh_token=request.cookies.get(settings.admin_refresh_cookie_name),
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    _set_admin_cookies(response=response, settings=settings, issued=issued)
    return _auth_context(issued.admin, settings=settings)


@admin_api_router.post("/auth/logout")
async def logout_admin_session(
    response: Response,
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
    settings: SettingsDep,
    _csrf: AdminCSRFDep,
) -> dict[str, str]:
    await service.logout(principal)
    clear_auth_cookies(response, settings=settings, contour=PortalContour.ADMIN_PANEL)
    return {"status": "logged_out"}


@admin_api_router.post("/auth/logout-all", response_model=LogoutAllResponse)
async def logout_all_admin_sessions(
    response: Response,
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
    settings: SettingsDep,
    _csrf: AdminCSRFDep,
) -> LogoutAllResponse:
    revoked = await service.logout_all(principal)
    clear_auth_cookies(response, settings=settings, contour=PortalContour.ADMIN_PANEL)
    return LogoutAllResponse(status="logged_out", revoked_sessions=revoked)


@admin_api_router.get("/auth/sessions", response_model=AuthSessionsResponse)
async def list_admin_sessions(
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
) -> AuthSessionsResponse:
    sessions = await service.list_sessions(principal)
    return AuthSessionsResponse(
        sessions=[
            _session_payload(session, current=session.id == principal.session.id)
            for session in sessions
        ]
    )


@admin_api_router.delete("/auth/sessions/{session_id}", response_model=RevokeSessionResponse)
async def revoke_admin_session(
    session_id: UUID,
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
    _csrf: AdminCSRFDep,
) -> RevokeSessionResponse:
    revoked = await service.revoke_session(principal, session_id)
    return RevokeSessionResponse(status="revoked", revoked_sessions=revoked)


@admin_api_router.post(
    "/auth/password-setup/confirm",
    response_model=PasswordSetupConfirmResponse,
)
async def confirm_admin_password_setup(
    payload: PasswordSetupConfirmRequest,
    request: Request,
    service: AdminServiceDep,
) -> PasswordSetupConfirmResponse:
    await service.confirm_password_setup(
        token=payload.token,
        new_password=payload.new_password,
        origin=request.headers.get("origin"),
        referer=request.headers.get("referer"),
    )
    return PasswordSetupConfirmResponse(status="password_setup_completed")


@admin_api_router.post(
    "/auth/password-reset/request",
    response_model=PasswordResetRequestResponse,
)
async def request_admin_password_reset(
    payload: PasswordResetRequest,
    request: Request,
    service: AdminServiceDep,
) -> PasswordResetRequestResponse:
    await service.request_password_reset(
        email=payload.email,
        origin=request.headers.get("origin"),
        referer=request.headers.get("referer"),
    )
    return PasswordResetRequestResponse(status="password_reset_requested")


@admin_api_router.post(
    "/auth/password-reset/confirm",
    response_model=PasswordResetConfirmResponse,
)
async def confirm_admin_password_reset(
    payload: PasswordResetConfirmRequest,
    request: Request,
    service: AdminServiceDep,
) -> PasswordResetConfirmResponse:
    revoked = await service.confirm_password_reset(
        token=payload.token,
        new_password=payload.new_password,
        origin=request.headers.get("origin"),
        referer=request.headers.get("referer"),
    )
    return PasswordResetConfirmResponse(
        status="password_reset_completed",
        revoked_sessions=revoked,
    )


@admin_api_router.get("/auth/totp", response_model=TOTPStatusResponse)
async def get_admin_totp_status(
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
) -> TOTPStatusResponse:
    return TOTPStatusResponse(status=await service.totp_status(principal))


@admin_api_router.post("/auth/totp/enrollment", response_model=TOTPStatusResponse)
async def begin_admin_totp_enrollment(
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
    _csrf: AdminCSRFDep,
) -> TOTPStatusResponse:
    secret, enrollment = await service.begin_totp_enrollment(principal)
    provisioning = service.totp_service.build_provisioning_data(
        secret=secret,
        account_name=principal.admin.email,
    )
    return TOTPStatusResponse(
        status="pending",
        enrollment_id=enrollment.id,
        expires_at=enrollment.expires_at,
        issuer=provisioning.issuer,
        account_label=provisioning.account_label,
        otpauth_uri=provisioning.otpauth_uri,
        manual_setup_key=provisioning.manual_entry_key,
    )


@admin_api_router.post("/auth/totp/confirm", response_model=TOTPStatusResponse)
async def confirm_admin_totp_enrollment(
    payload: TOTPConfirmRequest,
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
    _csrf: AdminCSRFDep,
) -> TOTPStatusResponse:
    return TOTPStatusResponse(
        status=await service.confirm_totp_enrollment(
            principal=principal,
            enrollment_id=payload.enrollment_id,
            code=payload.code,
        )
    )


@admin_api_router.post("/auth/totp/disable", response_model=TOTPStatusResponse)
async def disable_admin_totp(
    payload: TOTPDisableRequest,
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
    _csrf: AdminCSRFDep,
) -> TOTPStatusResponse:
    return TOTPStatusResponse(
        status=await service.disable_totp(principal=principal, code=payload.code)
    )


@admin_api_router.get("/admins", response_model=AdminListResponse)
async def list_admins(
    _principal: AdminPrincipalDep,
    service: AdminServiceDep,
) -> AdminListResponse:
    return AdminListResponse(
        admins=[_admin_list_item(admin) for admin in await service.list_admins()]
    )


@admin_api_router.get("/admins/{admin_id}", response_model=AdminResponse)
async def get_admin(
    admin_id: UUID,
    _principal: AdminPrincipalDep,
    service: AdminServiceDep,
) -> AdminResponse:
    return AdminResponse(admin=_admin_detail(await service.get_admin(admin_id)))


@admin_api_router.post("/admins", response_model=AdminResponse)
async def create_admin(
    payload: CreateAdminRequest,
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
    _csrf: AdminCSRFDep,
) -> AdminResponse:
    return AdminResponse(
        admin=_admin_detail(
            await service.create_admin(
                principal=principal,
                email=payload.email,
                password=payload.password,
                role=payload.role,
            )
        )
    )


@admin_api_router.post("/admins/{admin_id}/block", response_model=AdminLifecycleResponse)
async def block_admin(
    admin_id: UUID,
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
    _csrf: AdminCSRFDep,
) -> AdminLifecycleResponse:
    return AdminLifecycleResponse(
        admin=_admin_lifecycle(await service.block_admin(principal=principal, admin_id=admin_id))
    )


@admin_api_router.post("/admins/{admin_id}/archive", response_model=AdminLifecycleResponse)
async def archive_admin(
    admin_id: UUID,
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
    _csrf: AdminCSRFDep,
) -> AdminLifecycleResponse:
    return AdminLifecycleResponse(
        admin=_admin_lifecycle(await service.archive_admin(principal=principal, admin_id=admin_id))
    )


@admin_api_router.post(
    "/admins/{admin_id}/revoke-sessions", response_model=AdminSessionsRevokedResponse
)
async def revoke_admin_sessions(
    admin_id: UUID,
    principal: AdminPrincipalDep,
    service: AdminServiceDep,
    _csrf: AdminCSRFDep,
) -> AdminSessionsRevokedResponse:
    revoked = await service.revoke_admin_sessions(principal=principal, admin_id=admin_id)
    return AdminSessionsRevokedResponse(admin_id=admin_id, sessions_revoked=revoked > 0)


def _set_admin_cookies(
    *,
    response: Response,
    settings: Settings,
    issued: IssuedAdminSession,
) -> None:
    set_auth_cookies(
        response,
        settings=settings,
        contour=PortalContour.ADMIN_PANEL,
        access_token=issued.access_token,
        refresh_token=issued.refresh_token,
        csrf_token=issued.csrf_token,
        access_max_age=settings.access_token_ttl_seconds,
        refresh_max_age=settings.refresh_token_ttl_seconds,
    )


def _auth_context(admin: AdminUser, *, settings: Settings) -> AdminAuthContextResponse:
    return AdminAuthContextResponse(
        admin=AdminPayload(
            user_id=admin.id,
            email=admin.email,
            role=admin.role,
            permissions=[],
            auth_state="authenticated",
            last_login_at=admin.last_login_at,
        ),
        auth_state="authenticated",
        csrf_cookie_name=settings.admin_csrf_cookie_name,
    )


def _session_payload(session: AdminSession, *, current: bool) -> AuthSessionPayload:
    return AuthSessionPayload(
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


def _admin_list_item(admin: AdminUser) -> AdminListItemPayload:
    return AdminListItemPayload(
        id=admin.id,
        email=admin.email,
        role=admin.role,
        status=admin.status,
        last_login_at=admin.last_login_at,
    )


def _admin_detail(admin: AdminUser) -> AdminDetailPayload:
    return AdminDetailPayload(
        id=admin.id,
        email=admin.email,
        role=admin.role,
        status=admin.status,
        created_at=admin.created_at,
        updated_at=admin.updated_at or admin.created_at,
        last_login_at=admin.last_login_at,
    )


def _admin_lifecycle(admin: AdminUser) -> AdminLifecyclePayload:
    return AdminLifecyclePayload(
        id=admin.id, email=admin.email, role=admin.role, status=admin.status
    )

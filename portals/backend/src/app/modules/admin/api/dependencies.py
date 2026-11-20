from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request

from app.api.dependencies import SettingsDep
from app.common.api_errors import APIError
from app.infrastructure.audit.security_events import SecurityAuditEventWriter
from app.infrastructure.db.session import get_session_factory
from app.infrastructure.db.uow import SQLAlchemyUnitOfWork
from app.infrastructure.security.csrf import CSRFValidationError, enforce_csrf_and_same_origin
from app.modules.admin.application.service import AdminPrincipal, AdminService
from app.modules.admin.infrastructure.db.repository import SQLAlchemyAdminRepository
from app.modules.auth_hub.application.service import AuthHubService
from app.modules.auth_hub.infrastructure.db.repository import SQLAlchemyAuthHubRepository


async def get_admin_service(settings: SettingsDep) -> AsyncIterator[AdminService]:
    session_factory = get_session_factory()
    async with session_factory() as session:
        unit_of_work = SQLAlchemyUnitOfWork(session)
        auth_hub_repository = SQLAlchemyAuthHubRepository(session)
        admin_repository = SQLAlchemyAdminRepository(session, settings=settings)
        service = AdminService(
            settings=settings,
            repository=admin_repository,
            unit_of_work=unit_of_work,
            auth_hub_service=AuthHubService(settings=settings, repository=auth_hub_repository),
            audit_writer=SecurityAuditEventWriter(session),
        )
        try:
            yield service
        except Exception:
            await unit_of_work.rollback()
            raise


AdminServiceDep = Annotated[AdminService, Depends(get_admin_service)]


async def require_current_admin(
    request: Request,
    service: AdminServiceDep,
    settings: SettingsDep,
) -> AdminPrincipal:
    return await service.current_principal(
        request.cookies.get(settings.admin_access_cookie_name),
    )


AdminPrincipalDep = Annotated[AdminPrincipal, Depends(require_current_admin)]


async def require_admin_csrf(
    request: Request,
    settings: SettingsDep,
) -> None:
    try:
        enforce_csrf_and_same_origin(
            method=request.method,
            csrf_cookie=request.cookies.get(settings.admin_csrf_cookie_name),
            csrf_header=request.headers.get(settings.csrf_header_name),
            origin=request.headers.get("origin"),
            referer=request.headers.get("referer"),
            allowed_origins=(settings.admin_panel_frontend_origin,),
        )
    except CSRFValidationError as exc:
        raise APIError(
            status_code=403, code="csrf_failed", message="CSRF validation failed."
        ) from exc


AdminCSRFDep = Annotated[None, Depends(require_admin_csrf)]

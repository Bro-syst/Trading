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
from app.modules.client_iam.application.auth_dto import ClientPrincipal
from app.modules.client_iam.application.auth_service import ClientAuthService
from app.modules.client_iam.application.totp_service import ClientTOTPService
from app.modules.client_iam.infrastructure.db.auth_repository import (
    SQLAlchemyClientAuthRepository,
)
from app.modules.client_iam.infrastructure.db.totp_repository import (
    SQLAlchemyClientTOTPRepository,
)


async def get_client_auth_service(
    settings: SettingsDep,
) -> AsyncIterator[ClientAuthService]:
    session_factory = get_session_factory()
    async with session_factory() as session:
        unit_of_work = SQLAlchemyUnitOfWork(session)
        totp_repository = SQLAlchemyClientTOTPRepository(session, settings=settings)
        service = ClientAuthService(
            settings=settings,
            repository=SQLAlchemyClientAuthRepository(session, settings=settings),
            unit_of_work=unit_of_work,
            audit_writer=SecurityAuditEventWriter(session),
            totp_repository=totp_repository,
        )
        try:
            yield service
        except Exception:
            await unit_of_work.rollback()
            raise


ClientAuthServiceDep = Annotated[ClientAuthService, Depends(get_client_auth_service)]


async def get_client_totp_service(
    settings: SettingsDep,
) -> AsyncIterator[ClientTOTPService]:
    session_factory = get_session_factory()
    async with session_factory() as session:
        unit_of_work = SQLAlchemyUnitOfWork(session)
        service = ClientTOTPService(
            settings=settings,
            repository=SQLAlchemyClientTOTPRepository(session, settings=settings),
            unit_of_work=unit_of_work,
            audit_writer=SecurityAuditEventWriter(session),
        )
        try:
            yield service
        except Exception:
            await unit_of_work.rollback()
            raise


ClientTOTPServiceDep = Annotated[ClientTOTPService, Depends(get_client_totp_service)]


async def require_current_client(
    request: Request,
    service: ClientAuthServiceDep,
    settings: SettingsDep,
) -> ClientPrincipal:
    return await service.current_principal(
        request.cookies.get(settings.client_access_cookie_name)
    )


ClientPrincipalDep = Annotated[ClientPrincipal, Depends(require_current_client)]


async def require_client_csrf(
    request: Request,
    settings: SettingsDep,
) -> None:
    try:
        enforce_csrf_and_same_origin(
            method=request.method,
            csrf_cookie=request.cookies.get(settings.client_csrf_cookie_name),
            csrf_header=request.headers.get(settings.csrf_header_name),
            origin=request.headers.get("origin"),
            referer=request.headers.get("referer"),
            allowed_origins=(settings.client_panel_frontend_origin,),
        )
    except CSRFValidationError as exc:
        raise APIError(
            status_code=403,
            code="csrf_failed",
            message="CSRF validation failed.",
        ) from exc


ClientCSRFDep = Annotated[None, Depends(require_client_csrf)]

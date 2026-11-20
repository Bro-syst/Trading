from __future__ import annotations

from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Header, Query

from app.modules.admin.api.dependencies import AdminCSRFDep, AdminPrincipalDep
from app.modules.client_iam.api.admin_dependencies import (
    AdminClientManagementServiceDep,
)
from app.modules.client_iam.api.admin_schemas import (
    ClientUserPayload,
    ClientUserResponse,
    CreateStaffRequest,
    CreateStaffResponse,
    EmptyClientCommand,
    LifecycleResultResponse,
    PagedStaffResponse,
    PasswordReplacementResultResponse,
    ReplaceClientPasswordRequest,
    StaffUserPayload,
)
from app.modules.client_iam.application.admin_management_dto import (
    AdminClientLifecycleResult,
    AdminClientPasswordReplacementResult,
    AdminClientUser,
    ReplaceAdminClientPasswordCommand,
)

admin_client_api_router = APIRouter(prefix="/api/admin/v1", tags=["admin-clients"])
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]
PageLimit = Annotated[int, Query(ge=1, le=200)]
PageOffset = Annotated[int, Query(ge=0)]


@admin_client_api_router.get("/staff", response_model=PagedStaffResponse)
async def list_staff(
    _principal: AdminPrincipalDep,
    service: AdminClientManagementServiceDep,
    limit: PageLimit = 50,
    offset: PageOffset = 0,
) -> PagedStaffResponse:
    page = await service.list_staff(limit=limit, offset=offset)
    return PagedStaffResponse(
        items=[_staff_user(item) for item in page.items],
        total=page.total,
        limit=page.limit,
        offset=page.offset,
    )


@admin_client_api_router.post(
    "/staff",
    response_model=CreateStaffResponse,
    status_code=201,
)
async def add_staff(
    payload: CreateStaffRequest,
    principal: AdminPrincipalDep,
    service: AdminClientManagementServiceDep,
    _csrf: AdminCSRFDep,
    idempotency_key: IdempotencyKey = None,
) -> CreateStaffResponse:
    created = await service.add_staff(
        actor_id=principal.admin.id,
        idempotency_key=idempotency_key,
        email=payload.email,
        password=payload.password,
    )
    return CreateStaffResponse(user=_staff_user(created.user))


@admin_client_api_router.get(
    "/client-users/{client_user_id}",
    response_model=ClientUserResponse,
)
async def get_client_user(
    client_user_id: UUID,
    _principal: AdminPrincipalDep,
    service: AdminClientManagementServiceDep,
) -> ClientUserResponse:
    return ClientUserResponse(user=_user(await service.get_user(client_user_id)))


@admin_client_api_router.post(
    "/client-users/{client_user_id}/block",
    response_model=LifecycleResultResponse,
)
async def block_client_user(
    client_user_id: UUID,
    _payload: EmptyClientCommand,
    principal: AdminPrincipalDep,
    service: AdminClientManagementServiceDep,
    _csrf: AdminCSRFDep,
) -> LifecycleResultResponse:
    return _lifecycle(
        await service.transition_user(
            actor_id=principal.admin.id,
            user_id=client_user_id,
            action="block",
        )
    )


@admin_client_api_router.post(
    "/client-users/{client_user_id}/unblock",
    response_model=LifecycleResultResponse,
)
async def unblock_client_user(
    client_user_id: UUID,
    _payload: EmptyClientCommand,
    principal: AdminPrincipalDep,
    service: AdminClientManagementServiceDep,
    _csrf: AdminCSRFDep,
) -> LifecycleResultResponse:
    return _lifecycle(
        await service.transition_user(
            actor_id=principal.admin.id,
            user_id=client_user_id,
            action="unblock",
        )
    )


@admin_client_api_router.post(
    "/client-users/{client_user_id}/archive",
    response_model=LifecycleResultResponse,
)
async def archive_client_user(
    client_user_id: UUID,
    _payload: EmptyClientCommand,
    principal: AdminPrincipalDep,
    service: AdminClientManagementServiceDep,
    _csrf: AdminCSRFDep,
) -> LifecycleResultResponse:
    return _lifecycle(
        await service.transition_user(
            actor_id=principal.admin.id,
            user_id=client_user_id,
            action="archive",
        )
    )


@admin_client_api_router.post(
    "/client-users/{client_user_id}/revoke-sessions",
    response_model=LifecycleResultResponse,
)
async def revoke_client_user_sessions(
    client_user_id: UUID,
    _payload: EmptyClientCommand,
    principal: AdminPrincipalDep,
    service: AdminClientManagementServiceDep,
    _csrf: AdminCSRFDep,
) -> LifecycleResultResponse:
    return _lifecycle(
        await service.revoke_user_sessions(
            actor_id=principal.admin.id,
            user_id=client_user_id,
        )
    )


@admin_client_api_router.post(
    "/client-users/{client_user_id}/reset-totp",
    response_model=LifecycleResultResponse,
)
async def reset_client_user_totp(
    client_user_id: UUID,
    _payload: EmptyClientCommand,
    principal: AdminPrincipalDep,
    service: AdminClientManagementServiceDep,
    _csrf: AdminCSRFDep,
) -> LifecycleResultResponse:
    return _lifecycle(
        await service.reset_totp(
            actor_id=principal.admin.id,
            user_id=client_user_id,
        )
    )


@admin_client_api_router.post(
    "/client-users/{client_user_id}/password",
    response_model=PasswordReplacementResultResponse,
)
async def replace_client_user_password(
    client_user_id: UUID,
    payload: ReplaceClientPasswordRequest,
    principal: AdminPrincipalDep,
    service: AdminClientManagementServiceDep,
    _csrf: AdminCSRFDep,
) -> PasswordReplacementResultResponse:
    return _password_result(
        await service.replace_password(
            ReplaceAdminClientPasswordCommand(
                actor_id=principal.admin.id,
                client_user_id=client_user_id,
                new_password=payload.new_password,
            )
        )
    )


def _staff_user(value: AdminClientUser) -> StaffUserPayload:
    return StaffUserPayload(
        id=value.id,
        email=value.email,
        role_code=cast(Literal["client_admin", "client_user"], value.role_code),
        status=cast(Literal["active", "blocked", "archived"], value.status),
        totp_enabled=value.totp_enabled,
        last_login_at=value.last_login_at,
        created_at=value.created_at,
        updated_at=value.updated_at,
    )


def _user(value: AdminClientUser) -> ClientUserPayload:
    return ClientUserPayload(
        client_account_id=value.client_account_id,
        **_staff_user(value).model_dump(),
    )


def _lifecycle(value: AdminClientLifecycleResult) -> LifecycleResultResponse:
    return LifecycleResultResponse(
        target_type=cast(Literal["client_account", "client_user"], value.target_type),
        id=value.id,
        status=cast(Literal["active", "blocked", "archived"], value.status),
        revoked_sessions=value.revoked_sessions,
    )


def _password_result(
    value: AdminClientPasswordReplacementResult,
) -> PasswordReplacementResultResponse:
    return PasswordReplacementResultResponse(
        target_type="client_user",
        id=value.id,
        result="password_replaced",
        revoked_sessions=value.revoked_sessions,
    )

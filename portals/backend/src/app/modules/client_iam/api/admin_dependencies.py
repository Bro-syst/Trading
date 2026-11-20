from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends

from app.api.dependencies import SettingsDep
from app.infrastructure.audit.security_events import SecurityAuditEventWriter
from app.infrastructure.db.session import get_session_factory
from app.infrastructure.db.uow import SQLAlchemyUnitOfWork
from app.modules.client_iam.api.admin_schemas import (
    AdminClientCreationResponseValidator,
)
from app.modules.client_iam.application.admin_management_service import (
    AdminClientManagementService,
)
from app.modules.client_iam.infrastructure.db.admin_management_repository import (
    SQLAlchemyAdminClientManagementRepository,
)


async def get_admin_client_management_service(
    settings: SettingsDep,
) -> AsyncIterator[AdminClientManagementService]:
    session_factory = get_session_factory()
    async with session_factory() as session:
        unit_of_work = SQLAlchemyUnitOfWork(session)
        service = AdminClientManagementService(
            settings=settings,
            repository=SQLAlchemyAdminClientManagementRepository(session),
            unit_of_work=unit_of_work,
            audit_writer=SecurityAuditEventWriter(session),
            response_validator=AdminClientCreationResponseValidator(),
        )
        try:
            yield service
        except Exception:
            await unit_of_work.rollback()
            raise


AdminClientManagementServiceDep = Annotated[
    AdminClientManagementService,
    Depends(get_admin_client_management_service),
]

from __future__ import annotations

from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.infrastructure.audit.security_events import SecurityAuditEvent
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.admin.application.service import AdminUser


class PlatformAdminManagementRepository(Protocol):
    async def get_admin_by_email(
        self,
        email_normalized: str,
        *,
        for_update: bool = False,
    ) -> AdminUser | None: ...

    async def list_admins(self) -> list[AdminUser]: ...

    async def create_admin(
        self,
        *,
        email: str,
        email_normalized: str,
        role: str,
        password_hash: str,
        now: datetime,
    ) -> AdminUser: ...

    async def set_admin_status(
        self,
        *,
        admin_id: UUID,
        status: str,
        now: datetime,
    ) -> AdminUser: ...

    async def replace_admin_password_for_management(
        self,
        *,
        admin_id: UUID,
        password_hash: str,
        now: datetime,
    ) -> AdminUser: ...

    async def revoke_subject_sessions(
        self,
        *,
        subject_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
        except_session_id: UUID | None = None,
    ) -> int: ...

    async def invalidate_totp_login_challenges(
        self,
        *,
        admin_id: UUID,
        now: datetime,
    ) -> int: ...

    async def reset_admin_totp_state(
        self,
        *,
        admin_id: UUID,
        now: datetime,
    ) -> tuple[AdminUser, int, int]: ...


class PlatformAdminManagementUnitOfWork(Protocol):
    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class PlatformAdminManagementAuditWriter(Protocol):
    async def write(self, event: SecurityAuditEvent) -> object: ...


class PlatformAdminPasswordHasher(Protocol):
    def hash(self, plain_password: str) -> str: ...

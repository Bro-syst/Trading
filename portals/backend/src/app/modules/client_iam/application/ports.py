from __future__ import annotations

from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.infrastructure.audit.security_events import SecurityAuditEvent
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.client_iam.application.dto import ClientAccount, ClientUser


class ClientIAMRepository(Protocol):
    async def create_account(self, *, now: datetime) -> ClientAccount: ...

    async def create_user(
        self,
        *,
        client_account_id: UUID,
        email: str,
        email_normalized: str,
        role_code: str,
        now: datetime,
    ) -> ClientUser: ...

    async def create_auth_account(
        self,
        *,
        user: ClientUser,
        password_hash: str,
        now: datetime,
    ) -> None: ...

    async def get_account(
        self,
        account_id: UUID,
        *,
        for_update: bool = False,
    ) -> ClientAccount | None: ...

    async def get_user(
        self,
        user_id: UUID,
        *,
        account_id: UUID | None = None,
        for_update: bool = False,
    ) -> ClientUser | None: ...

    async def get_user_by_email(self, email_normalized: str) -> ClientUser | None: ...

    async def list_accounts(self) -> list[ClientAccount]: ...

    async def list_users(self, account_id: UUID) -> list[ClientUser]: ...

    async def set_account_status(
        self,
        *,
        account_id: UUID,
        status: str,
        now: datetime,
    ) -> ClientAccount: ...

    async def validate_account_auth_aggregate(
        self,
        *,
        account_id: UUID,
        account_status: str,
    ) -> None: ...

    async def synchronize_account_auth_statuses(
        self,
        *,
        account_id: UUID,
        account_status: str,
        now: datetime,
    ) -> None: ...

    async def set_user_status_and_auth(
        self,
        *,
        user_id: UUID,
        status: str,
        auth_active: bool,
        now: datetime,
    ) -> ClientUser: ...

    async def replace_user_password(
        self,
        *,
        user_id: UUID,
        password_hash: str,
        now: datetime,
    ) -> ClientUser: ...

    async def revoke_account_sessions(
        self,
        *,
        account_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int: ...

    async def revoke_user_sessions(
        self,
        *,
        user_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int: ...


class ClientIAMUnitOfWork(Protocol):
    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class ClientIAMAuditWriter(Protocol):
    async def write(self, event: SecurityAuditEvent) -> object: ...


class ClientPasswordHasher(Protocol):
    def hash(self, plain_password: str) -> str: ...

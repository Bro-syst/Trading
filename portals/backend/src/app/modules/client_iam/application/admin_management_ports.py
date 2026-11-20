from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.infrastructure.audit.security_events import SecurityAuditEvent
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.client_iam.application.admin_management_dto import (
    AdminClientAccount,
    AdminClientIdempotencyRecord,
    AdminClientUser,
)


class AdminClientManagementRepository(Protocol):
    async def database_now(self) -> datetime: ...

    async def insert_idempotency_record(
        self,
        record: AdminClientIdempotencyRecord,
    ) -> bool: ...

    async def get_idempotency_record(
        self,
        *,
        admin_actor_id: UUID,
        operation_code: str,
        idempotency_key_hash: str,
        for_update: bool = False,
    ) -> AdminClientIdempotencyRecord | None: ...

    async def replace_idempotency_record(
        self,
        *,
        record_id: UUID,
        request_fingerprint: str,
        response_json: Mapping[str, object],
        created_at: datetime,
        expires_at: datetime,
    ) -> None: ...

    async def list_accounts(
        self,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[AdminClientAccount], int]: ...

    async def get_account(
        self,
        account_id: UUID,
        *,
        for_update: bool = False,
    ) -> AdminClientAccount | None: ...

    async def list_users(
        self,
        *,
        account_id: UUID,
        limit: int,
        offset: int,
    ) -> tuple[list[AdminClientUser], int]: ...

    async def get_user(
        self,
        user_id: UUID,
        *,
        account_id: UUID | None = None,
        for_update: bool = False,
    ) -> AdminClientUser | None: ...

    async def get_user_by_email(self, email_normalized: str) -> AdminClientUser | None: ...

    async def create_account_with_primary_user(
        self,
        *,
        account: AdminClientAccount,
        user: AdminClientUser,
        email_normalized: str,
        password_hash: str,
    ) -> None: ...

    async def create_user(
        self,
        *,
        user: AdminClientUser,
        email_normalized: str,
        password_hash: str,
    ) -> None: ...

    async def validate_account_auth_aggregate(
        self,
        *,
        account_id: UUID,
        account_status: str,
    ) -> None: ...

    async def set_account_status(
        self,
        *,
        account_id: UUID,
        status: str,
        now: datetime,
    ) -> AdminClientAccount: ...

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
    ) -> AdminClientUser: ...

    async def replace_user_password(
        self,
        *,
        user_id: UUID,
        password_hash: str,
        now: datetime,
    ) -> AdminClientUser: ...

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

    async def reset_user_totp(
        self,
        *,
        user_id: UUID,
        now: datetime,
    ) -> tuple[int, int]: ...


class AdminClientManagementUnitOfWork(Protocol):
    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class AdminClientManagementAuditWriter(Protocol):
    async def write(self, event: SecurityAuditEvent) -> object: ...


class AdminClientPasswordHasher(Protocol):
    def hash(self, plain_password: str) -> str: ...


class AdminClientCreationResponseValidator(Protocol):
    def validate(
        self,
        *,
        operation_code: str,
        response: Mapping[str, object],
    ) -> dict[str, object]: ...

from __future__ import annotations

from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.auth_hub.application.service import AuthHubTokenRecord
from app.modules.client_iam.application.auth_dto import (
    ClientAuthIdentity,
    ClientAuthSession,
)


class ClientAuthRepository(Protocol):
    async def get_identity_by_email_for_update(
        self,
        email_normalized: str,
    ) -> ClientAuthIdentity | None: ...

    async def get_identity_by_user_id(
        self,
        user_id: UUID,
        *,
        for_update: bool = False,
    ) -> ClientAuthIdentity | None: ...

    async def set_login_protection(
        self,
        *,
        user_id: UUID,
        failed_login_attempts: int,
        locked_until: datetime | None,
        last_login_at: datetime | None,
        now: datetime,
    ) -> ClientAuthIdentity: ...

    async def create_session(
        self,
        *,
        session_id: UUID,
        contour: PortalContour,
        subject_id: UUID,
        refresh_token_hash: str,
        csrf_token_hash: str,
        user_agent: str | None,
        ip_address: str | None,
        now: datetime,
        expires_at: datetime,
        idle_expires_at: datetime,
    ) -> ClientAuthSession: ...

    async def get_session(self, session_id: UUID) -> ClientAuthSession | None: ...

    async def list_sessions(
        self,
        *,
        subject_id: UUID,
        now: datetime,
    ) -> list[ClientAuthSession]: ...

    async def rotate_session_if_current(
        self,
        *,
        contour: PortalContour,
        session_id: UUID,
        expected_refresh_token_hash: str,
        expected_token_version: int,
        new_refresh_token_hash: str,
        new_csrf_token_hash: str,
        now: datetime,
        expires_at: datetime,
        idle_expires_at: datetime,
    ) -> ClientAuthSession | None: ...

    async def revoke_session(
        self,
        *,
        session_id: UUID,
        subject_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int: ...

    async def revoke_subject_sessions(
        self,
        *,
        subject_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int: ...

    async def mark_session_reuse(
        self,
        *,
        contour: PortalContour,
        session_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> None: ...

    async def create_password_reset_request(
        self,
        *,
        email_normalized: str,
        token_hash: str,
        raw_token: str,
        expires_at: datetime,
        now: datetime,
    ) -> bool: ...

    async def claim_password_token(
        self,
        *,
        token_hash: str,
        purpose: str,
        now: datetime,
    ) -> AuthHubTokenRecord | None: ...

    async def get_password_token(
        self,
        token_hash: str,
        *,
        for_update: bool = False,
    ) -> AuthHubTokenRecord | None: ...

    async def replace_password(
        self,
        *,
        user_id: UUID,
        password_hash: str,
        now: datetime,
    ) -> ClientAuthIdentity: ...


class ClientAuthUnitOfWork(Protocol):
    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class ClientAuthPasswordHasher(Protocol):
    def hash(self, plain_password: str) -> str: ...

    def verify(self, plain_password: str, hashed_password: str) -> bool: ...

from __future__ import annotations

from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.client_iam.application.auth_dto import ClientAuthIdentity, ClientAuthSession
from app.modules.client_iam.application.totp_dto import (
    ClientTOTPEnrollment,
    ClientTOTPEnrollmentSummary,
    ClientTOTPFactor,
    ClientTOTPIdentity,
    ClientTOTPLoginChallenge,
)


class ClientTOTPRepository(Protocol):
    async def get_totp_identity_by_user_id(
        self,
        user_id: UUID,
        *,
        for_update: bool = False,
    ) -> ClientTOTPIdentity | None: ...

    async def get_pending_totp_enrollment_summary(
        self,
        *,
        user_id: UUID,
        for_update: bool = False,
    ) -> ClientTOTPEnrollmentSummary | None: ...

    async def get_totp_factor_for_update(
        self,
        *,
        user_id: UUID,
    ) -> ClientTOTPFactor | None: ...

    async def get_totp_enrollment_for_update(
        self,
        *,
        enrollment_id: UUID,
        user_id: UUID,
        now: datetime,
    ) -> ClientTOTPEnrollment | None: ...

    async def replace_pending_totp_enrollment(
        self,
        *,
        user_id: UUID,
        secret: str,
        expires_at: datetime,
        now: datetime,
    ) -> ClientTOTPEnrollmentSummary: ...

    async def enable_totp_from_enrollment(
        self,
        *,
        enrollment_id: UUID,
        user_id: UUID,
        secret: str,
        now: datetime,
    ) -> bool: ...

    async def disable_totp(self, *, user_id: UUID, now: datetime) -> bool: ...

    async def invalidate_totp_enrollments(
        self,
        *,
        user_id: UUID,
        now: datetime,
    ) -> int: ...

    async def invalidate_totp_challenges(
        self,
        *,
        user_id: UUID,
        now: datetime,
    ) -> int: ...

    async def get_totp_login_challenge_for_update(
        self,
        token_hash: str,
    ) -> ClientTOTPLoginChallenge | None: ...

    async def replace_totp_login_challenge(
        self,
        *,
        user_id: UUID,
        token_hash: str,
        expires_at: datetime,
        max_attempts: int,
        now: datetime,
    ) -> None: ...

    async def record_totp_challenge_failure(
        self,
        *,
        challenge_id: UUID,
        user_id: UUID,
        expected_attempt_count: int,
        attempt_count: int,
        invalidated_at: datetime | None,
        locked_until: datetime | None,
        now: datetime,
    ) -> bool: ...

    async def consume_totp_login_challenge(
        self,
        *,
        challenge_id: UUID,
        user_id: UUID,
        token_hash: str,
        now: datetime,
    ) -> bool: ...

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

    async def revoke_subject_sessions(
        self,
        *,
        subject_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int: ...

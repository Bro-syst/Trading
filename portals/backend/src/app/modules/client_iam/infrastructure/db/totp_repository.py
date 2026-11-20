from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.config.settings import Settings
from app.infrastructure.db.command_results import affected_row_count
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.secret_protector import SecretProtector
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.auth_hub.infrastructure.db.models import AuthHubAccountModel
from app.modules.client_iam.application.auth_dto import (
    ClientAuthIdentity,
    ClientAuthSession,
)
from app.modules.client_iam.application.totp_dto import (
    ClientTOTPEnrollment,
    ClientTOTPEnrollmentSummary,
    ClientTOTPFactor,
    ClientTOTPIdentity,
    ClientTOTPLoginChallenge,
)
from app.modules.client_iam.infrastructure.db.auth_repository import (
    SQLAlchemyClientAuthRepository,
)
from app.modules.client_iam.infrastructure.db.models import (
    ClientAccountModel,
    ClientTOTPEnrollmentModel,
    ClientTOTPLoginChallengeModel,
    ClientUserModel,
)

_TOTP_INVARIANT_ERROR = "Client TOTP persistence invariant is broken."


class SQLAlchemyClientTOTPRepository:
    """Commit-free Client-owned TOTP persistence adapter."""

    def __init__(self, session: AsyncSession, *, settings: Settings) -> None:
        self.session = session
        self.secret_protector = SecretProtector(settings)
        self.auth = SQLAlchemyClientAuthRepository(
            session,
        )

    async def get_totp_identity_by_user_id(
        self,
        user_id: UUID,
        *,
        for_update: bool = False,
    ) -> ClientTOTPIdentity | None:
        return await self._totp_identity(user_id, for_update=for_update)

    async def get_pending_totp_enrollment_summary(
        self,
        *,
        user_id: UUID,
        for_update: bool = False,
    ) -> ClientTOTPEnrollmentSummary | None:
        statement = (
            select(ClientTOTPEnrollmentModel)
            .where(
                ClientTOTPEnrollmentModel.client_user_id == user_id,
                ClientTOTPEnrollmentModel.confirmed_at.is_(None),
                ClientTOTPEnrollmentModel.invalidated_at.is_(None),
            )
            .order_by(ClientTOTPEnrollmentModel.created_at.desc())
        )
        if for_update:
            statement = statement.with_for_update()
        model = await self.session.scalar(statement)
        return self._enrollment_summary(model) if model else None

    async def get_totp_factor_for_update(
        self,
        *,
        user_id: UUID,
    ) -> ClientTOTPFactor | None:
        identity = await self._totp_identity(user_id, for_update=True)
        if identity is None:
            return None
        protected_secret = await self.session.scalar(
            select(ClientUserModel.totp_secret)
            .where(ClientUserModel.id == user_id)
            .with_for_update()
        )
        secret = self.secret_protector.reveal(protected_secret)
        if secret is None:
            return None
        return ClientTOTPFactor(identity=identity, secret=secret)

    async def get_totp_enrollment_for_update(
        self,
        *,
        enrollment_id: UUID,
        user_id: UUID,
        now: datetime,
    ) -> ClientTOTPEnrollment | None:
        model = await self.session.scalar(
            select(ClientTOTPEnrollmentModel)
            .where(
                ClientTOTPEnrollmentModel.id == enrollment_id,
                ClientTOTPEnrollmentModel.client_user_id == user_id,
                ClientTOTPEnrollmentModel.confirmed_at.is_(None),
                ClientTOTPEnrollmentModel.invalidated_at.is_(None),
                ClientTOTPEnrollmentModel.expires_at > now,
            )
            .with_for_update()
        )
        return self._enrollment(model) if model else None

    async def replace_pending_totp_enrollment(
        self,
        *,
        user_id: UUID,
        secret: str,
        expires_at: datetime,
        now: datetime,
    ) -> ClientTOTPEnrollmentSummary:
        await self._lock_user(user_id)
        await self.session.execute(
            update(ClientTOTPEnrollmentModel)
            .where(
                ClientTOTPEnrollmentModel.client_user_id == user_id,
                ClientTOTPEnrollmentModel.confirmed_at.is_(None),
                ClientTOTPEnrollmentModel.invalidated_at.is_(None),
            )
            .values(invalidated_at=now)
        )
        protected = self.secret_protector.protect(secret)
        model = ClientTOTPEnrollmentModel(
            client_user_id=user_id,
            secret=protected,
            expires_at=expires_at,
        )
        self.session.add(model)
        await self.session.flush()
        await self.session.refresh(model)
        return self._enrollment_summary(model)

    async def enable_totp_from_enrollment(
        self,
        *,
        enrollment_id: UUID,
        user_id: UUID,
        secret: str,
        now: datetime,
    ) -> bool:
        enrollment_result = await self.session.execute(
            update(ClientTOTPEnrollmentModel)
            .where(
                ClientTOTPEnrollmentModel.id == enrollment_id,
                ClientTOTPEnrollmentModel.client_user_id == user_id,
                ClientTOTPEnrollmentModel.confirmed_at.is_(None),
                ClientTOTPEnrollmentModel.invalidated_at.is_(None),
                ClientTOTPEnrollmentModel.expires_at > now,
            )
            .values(confirmed_at=now)
        )
        if affected_row_count(enrollment_result) != 1:
            return False
        protected = self.secret_protector.protect(secret)
        user_result = await self.session.execute(
            update(ClientUserModel)
            .where(ClientUserModel.id == user_id)
            .values(totp_secret=protected, totp_enabled=True, updated_at=now)
        )
        if affected_row_count(user_result) != 1:
            raise RuntimeError(_TOTP_INVARIANT_ERROR)
        return True

    async def disable_totp(self, *, user_id: UUID, now: datetime) -> bool:
        result = await self.session.execute(
            update(ClientUserModel)
            .where(ClientUserModel.id == user_id)
            .values(totp_secret=None, totp_enabled=False, updated_at=now)
        )
        return affected_row_count(result) == 1

    async def invalidate_totp_enrollments(
        self,
        *,
        user_id: UUID,
        now: datetime,
    ) -> int:
        result = await self.session.execute(
            update(ClientTOTPEnrollmentModel)
            .where(
                ClientTOTPEnrollmentModel.client_user_id == user_id,
                ClientTOTPEnrollmentModel.confirmed_at.is_(None),
                ClientTOTPEnrollmentModel.invalidated_at.is_(None),
            )
            .values(invalidated_at=now)
        )
        return affected_row_count(result)

    async def invalidate_totp_challenges(
        self,
        *,
        user_id: UUID,
        now: datetime,
    ) -> int:
        result = await self.session.execute(
            update(ClientTOTPLoginChallengeModel)
            .where(
                ClientTOTPLoginChallengeModel.client_user_id == user_id,
                ClientTOTPLoginChallengeModel.consumed_at.is_(None),
                ClientTOTPLoginChallengeModel.invalidated_at.is_(None),
            )
            .values(invalidated_at=now)
        )
        return affected_row_count(result)

    async def replace_totp_login_challenge(
        self,
        *,
        user_id: UUID,
        token_hash: str,
        expires_at: datetime,
        max_attempts: int,
        now: datetime,
    ) -> None:
        await self._lock_user(user_id)
        await self.invalidate_totp_challenges(user_id=user_id, now=now)
        model = ClientTOTPLoginChallengeModel(
            client_user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
            max_attempts=max_attempts,
        )
        self.session.add(model)
        await self.session.flush()

    async def get_totp_login_challenge_for_update(
        self,
        token_hash: str,
    ) -> ClientTOTPLoginChallenge | None:
        locator = (
            await self.session.execute(
                select(
                    ClientTOTPLoginChallengeModel.id,
                    ClientTOTPLoginChallengeModel.client_user_id,
                ).where(ClientTOTPLoginChallengeModel.token_hash == token_hash)
            )
        ).one_or_none()
        if locator is None:
            return None
        identity = await self._totp_identity(locator.client_user_id, for_update=True)
        if identity is None:
            raise RuntimeError(_TOTP_INVARIANT_ERROR)
        model = await self.session.scalar(
            select(ClientTOTPLoginChallengeModel)
            .where(
                ClientTOTPLoginChallengeModel.id == locator.id,
                ClientTOTPLoginChallengeModel.token_hash == token_hash,
            )
            .with_for_update()
        )
        return self._challenge(model, identity=identity) if model else None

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
    ) -> bool:
        result = await self.session.execute(
            update(ClientTOTPLoginChallengeModel)
            .where(
                ClientTOTPLoginChallengeModel.id == challenge_id,
                ClientTOTPLoginChallengeModel.client_user_id == user_id,
                ClientTOTPLoginChallengeModel.attempt_count == expected_attempt_count,
                ClientTOTPLoginChallengeModel.consumed_at.is_(None),
                ClientTOTPLoginChallengeModel.invalidated_at.is_(None),
                ClientTOTPLoginChallengeModel.expires_at > now,
                ClientTOTPLoginChallengeModel.attempt_count
                < ClientTOTPLoginChallengeModel.max_attempts,
            )
            .values(attempt_count=attempt_count, invalidated_at=invalidated_at)
        )
        if affected_row_count(result) != 1:
            return False
        if locked_until is not None:
            user_result = await self.session.execute(
                update(ClientUserModel)
                .where(ClientUserModel.id == user_id)
                .values(
                    failed_login_attempts=attempt_count,
                    locked_until=locked_until,
                    updated_at=now,
                )
            )
            if affected_row_count(user_result) != 1:
                raise RuntimeError(_TOTP_INVARIANT_ERROR)
        return True

    async def consume_totp_login_challenge(
        self,
        *,
        challenge_id: UUID,
        user_id: UUID,
        token_hash: str,
        now: datetime,
    ) -> bool:
        result = await self.session.execute(
            update(ClientTOTPLoginChallengeModel)
            .where(
                ClientTOTPLoginChallengeModel.id == challenge_id,
                ClientTOTPLoginChallengeModel.client_user_id == user_id,
                ClientTOTPLoginChallengeModel.token_hash == token_hash,
                ClientTOTPLoginChallengeModel.consumed_at.is_(None),
                ClientTOTPLoginChallengeModel.invalidated_at.is_(None),
                ClientTOTPLoginChallengeModel.expires_at > now,
                ClientTOTPLoginChallengeModel.attempt_count
                < ClientTOTPLoginChallengeModel.max_attempts,
            )
            .values(consumed_at=now)
        )
        return affected_row_count(result) == 1

    async def set_login_protection(
        self,
        *,
        user_id: UUID,
        failed_login_attempts: int,
        locked_until: datetime | None,
        last_login_at: datetime | None,
        now: datetime,
    ) -> ClientAuthIdentity:
        return await self.auth.set_login_protection(
            user_id=user_id,
            failed_login_attempts=failed_login_attempts,
            locked_until=locked_until,
            last_login_at=last_login_at,
            now=now,
        )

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
    ) -> ClientAuthSession:
        return await self.auth.create_session(
            session_id=session_id,
            contour=contour,
            subject_id=subject_id,
            refresh_token_hash=refresh_token_hash,
            csrf_token_hash=csrf_token_hash,
            user_agent=user_agent,
            ip_address=ip_address,
            now=now,
            expires_at=expires_at,
            idle_expires_at=idle_expires_at,
        )

    async def revoke_subject_sessions(
        self,
        *,
        subject_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int:
        return await self.auth.revoke_subject_sessions(
            subject_id=subject_id,
            now=now,
            reason=reason,
        )

    async def _lock_user(self, user_id: UUID) -> ClientUserModel:
        model = await self.session.scalar(
            select(ClientUserModel)
            .where(ClientUserModel.id == user_id)
            .with_for_update()
        )
        if model is None:
            raise RuntimeError(_TOTP_INVARIANT_ERROR)
        return model

    async def _totp_identity(
        self,
        user_id: UUID,
        *,
        for_update: bool,
    ) -> ClientTOTPIdentity | None:
        statement = (
            select(ClientUserModel, ClientAccountModel)
            .join(
                ClientAccountModel,
                ClientAccountModel.id == ClientUserModel.client_account_id,
            )
            .where(ClientUserModel.id == user_id)
        )
        if for_update:
            statement = statement.with_for_update()
        row = (await self.session.execute(statement)).one_or_none()
        if row is None:
            return None
        user, account = row
        auth_statement = (
            select(
                AuthHubAccountModel.id,
                AuthHubAccountModel.subject_id,
                AuthHubAccountModel.email,
                AuthHubAccountModel.email_normalized,
                AuthHubAccountModel.status,
            )
            .where(
                AuthHubAccountModel.contour == "client_panel",
                or_(
                    AuthHubAccountModel.subject_id == user.id,
                    AuthHubAccountModel.email_normalized == user.email_normalized,
                ),
            )
            .order_by(AuthHubAccountModel.id)
        )
        if for_update:
            auth_statement = auth_statement.with_for_update()
        auth_rows = (await self.session.execute(auth_statement)).all()
        if len(auth_rows) != 1:
            raise RuntimeError(_TOTP_INVARIANT_ERROR)
        auth = auth_rows[0]
        if (
            auth.subject_id != user.id
            or auth.email != user.email
            or auth.email_normalized != user.email_normalized
        ):
            raise RuntimeError(_TOTP_INVARIANT_ERROR)
        return ClientTOTPIdentity(
            user_id=user.id,
            client_account_id=account.id,
            email=user.email,
            role_code=user.role_code,
            user_status=user.status,
            account_status=account.status,
            auth_status=auth.status,
            totp_enabled=user.totp_enabled,
        )

    def _enrollment(self, model: ClientTOTPEnrollmentModel) -> ClientTOTPEnrollment:
        secret = self.secret_protector.reveal(model.secret)
        return ClientTOTPEnrollment(
            id=model.id,
            client_user_id=model.client_user_id,
            secret=secret,
            expires_at=model.expires_at,
            confirmed_at=model.confirmed_at,
            invalidated_at=model.invalidated_at,
        )

    @staticmethod
    def _enrollment_summary(
        model: ClientTOTPEnrollmentModel,
    ) -> ClientTOTPEnrollmentSummary:
        return ClientTOTPEnrollmentSummary(
            id=model.id,
            client_user_id=model.client_user_id,
            expires_at=model.expires_at,
        )

    @staticmethod
    def _challenge(
        model: ClientTOTPLoginChallengeModel,
        *,
        identity: ClientTOTPIdentity,
    ) -> ClientTOTPLoginChallenge:
        return ClientTOTPLoginChallenge(
            id=model.id,
            client_user_id=model.client_user_id,
            expires_at=model.expires_at,
            attempt_count=model.attempt_count,
            max_attempts=model.max_attempts,
            consumed_at=model.consumed_at,
            invalidated_at=model.invalidated_at,
            identity=identity,
        )

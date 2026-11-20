from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.config.settings import Settings
from app.infrastructure.db.command_results import affected_row_count
from app.infrastructure.db.models.auth_session import AuthSessionModel
from app.infrastructure.db.models.email_outbox import EmailOutboxMessageModel
from app.infrastructure.email.capability_protector import (
    PasswordDeliveryCapabilityProtector,
)
from app.infrastructure.email.contracts import PasswordDeliveryPurpose
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.auth_hub.application.service import AuthHubTokenRecord
from app.modules.auth_hub.infrastructure.db.models import (
    AuthHubAccountModel,
    AuthHubPasswordSetupTokenModel,
)
from app.modules.client_iam.application.auth_dto import (
    ClientAuthIdentity,
    ClientAuthSession,
)
from app.modules.client_iam.infrastructure.db.models import (
    ClientAccountModel,
    ClientUserModel,
)

CLIENT_CONTOUR = PortalContour.CLIENT_PANEL
_AUTH_IDENTITY_INVARIANT_ERROR = "Client authentication identity invariant is broken."


class SQLAlchemyClientAuthRepository:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.password_delivery_protector = PasswordDeliveryCapabilityProtector(
            settings or Settings()
        )

    async def get_identity_by_email_for_update(
        self,
        email_normalized: str,
    ) -> ClientAuthIdentity | None:
        row = (
            await self.session.execute(
                select(ClientUserModel, ClientAccountModel)
                .join(
                    ClientAccountModel,
                    ClientAccountModel.id == ClientUserModel.client_account_id,
                )
                .where(ClientUserModel.email_normalized == email_normalized)
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            return None
        return await self._identity_from_locked_models(row[0], row[1])

    async def get_identity_by_user_id(
        self,
        user_id: UUID,
        *,
        for_update: bool = False,
    ) -> ClientAuthIdentity | None:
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
        return await self._identity_from_locked_models(
            row[0],
            row[1],
            lock_auth=for_update,
        )

    async def _identity_from_locked_models(
        self,
        user: ClientUserModel,
        account: ClientAccountModel,
        *,
        lock_auth: bool = True,
    ) -> ClientAuthIdentity:
        statement = (
            select(AuthHubAccountModel)
            .where(
                AuthHubAccountModel.contour == CLIENT_CONTOUR.value,
                or_(
                    AuthHubAccountModel.subject_id == user.id,
                    AuthHubAccountModel.email_normalized == user.email_normalized,
                ),
            )
            .order_by(AuthHubAccountModel.id)
        )
        if lock_auth:
            statement = statement.with_for_update()
        auth_accounts = (await self.session.scalars(statement)).all()
        if len(auth_accounts) != 1:
            raise RuntimeError(_AUTH_IDENTITY_INVARIANT_ERROR)
        auth = auth_accounts[0]
        if (
            auth.subject_id != user.id
            or auth.email != user.email
            or auth.email_normalized != user.email_normalized
        ):
            raise RuntimeError(_AUTH_IDENTITY_INVARIANT_ERROR)
        return ClientAuthIdentity(
            user_id=user.id,
            client_account_id=account.id,
            email=user.email,
            email_normalized=user.email_normalized,
            role_code=user.role_code,
            user_status=user.status,
            account_status=account.status,
            failed_login_attempts=user.failed_login_attempts,
            locked_until=user.locked_until,
            password_hash=auth.password_hash,
            auth_status=auth.status,
            totp_enabled=user.totp_enabled,
        )

    async def set_login_protection(
        self,
        *,
        user_id: UUID,
        failed_login_attempts: int,
        locked_until: datetime | None,
        last_login_at: datetime | None,
        now: datetime,
    ) -> ClientAuthIdentity:
        values: dict[str, object] = {
            "failed_login_attempts": failed_login_attempts,
            "locked_until": locked_until,
            "updated_at": now,
        }
        if last_login_at is not None:
            values["last_login_at"] = last_login_at
        result = await self.session.execute(
            update(ClientUserModel)
            .where(ClientUserModel.id == user_id)
            .values(**values)
        )
        if affected_row_count(result) != 1:
            raise RuntimeError(_AUTH_IDENTITY_INVARIANT_ERROR)
        identity = await self.get_identity_by_user_id(user_id, for_update=True)
        if identity is None:
            raise RuntimeError(_AUTH_IDENTITY_INVARIANT_ERROR)
        return identity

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
        if contour != CLIENT_CONTOUR:
            raise ValueError("Client auth repository requires the Client contour.")
        model = AuthSessionModel(
            id=session_id,
            contour=CLIENT_CONTOUR.value,
            subject_id=subject_id,
            refresh_token_hash=refresh_token_hash,
            csrf_token_hash=csrf_token_hash,
            token_version=1,
            user_agent=user_agent,
            ip_address=ip_address,
            last_seen_at=now,
            expires_at=expires_at,
            idle_expires_at=idle_expires_at,
        )
        self.session.add(model)
        await self.session.flush()
        await self.session.refresh(model)
        return _session_from_model(model)

    async def get_session(self, session_id: UUID) -> ClientAuthSession | None:
        model = await self.session.scalar(
            select(AuthSessionModel).where(
                AuthSessionModel.id == session_id,
                AuthSessionModel.contour == CLIENT_CONTOUR.value,
            )
        )
        return _session_from_model(model) if model else None

    async def list_sessions(
        self,
        *,
        subject_id: UUID,
        now: datetime,
    ) -> list[ClientAuthSession]:
        models = (
            await self.session.scalars(
                select(AuthSessionModel)
                .where(
                    AuthSessionModel.contour == CLIENT_CONTOUR.value,
                    AuthSessionModel.subject_id == subject_id,
                    AuthSessionModel.revoked_at.is_(None),
                    AuthSessionModel.expires_at > now,
                    AuthSessionModel.idle_expires_at > now,
                )
                .order_by(AuthSessionModel.created_at.desc(), AuthSessionModel.id)
            )
        ).all()
        return [_session_from_model(model) for model in models]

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
    ) -> ClientAuthSession | None:
        if contour != CLIENT_CONTOUR:
            return None
        result = await self.session.execute(
            update(AuthSessionModel)
            .where(
                AuthSessionModel.id == session_id,
                AuthSessionModel.contour == CLIENT_CONTOUR.value,
                AuthSessionModel.refresh_token_hash == expected_refresh_token_hash,
                AuthSessionModel.token_version == expected_token_version,
                AuthSessionModel.revoked_at.is_(None),
                AuthSessionModel.reuse_detected_at.is_(None),
                AuthSessionModel.expires_at > now,
                AuthSessionModel.idle_expires_at > now,
            )
            .values(
                refresh_token_hash=new_refresh_token_hash,
                csrf_token_hash=new_csrf_token_hash,
                token_version=AuthSessionModel.token_version + 1,
                rotated_at=now,
                last_seen_at=now,
                expires_at=expires_at,
                idle_expires_at=idle_expires_at,
            )
            .returning(AuthSessionModel)
        )
        model = result.scalar_one_or_none()
        return _session_from_model(model) if model else None

    async def revoke_session(
        self,
        *,
        session_id: UUID,
        subject_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int:
        result = await self.session.execute(
            update(AuthSessionModel)
            .where(
                AuthSessionModel.id == session_id,
                AuthSessionModel.contour == CLIENT_CONTOUR.value,
                AuthSessionModel.subject_id == subject_id,
                AuthSessionModel.revoked_at.is_(None),
            )
            .values(revoked_at=now, revocation_reason=reason.value)
        )
        return affected_row_count(result)

    async def revoke_subject_sessions(
        self,
        *,
        subject_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int:
        result = await self.session.execute(
            update(AuthSessionModel)
            .where(
                AuthSessionModel.contour == CLIENT_CONTOUR.value,
                AuthSessionModel.subject_id == subject_id,
                AuthSessionModel.revoked_at.is_(None),
            )
            .values(revoked_at=now, revocation_reason=reason.value)
        )
        return affected_row_count(result)

    async def mark_session_reuse(
        self,
        *,
        contour: PortalContour,
        session_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> None:
        if contour != CLIENT_CONTOUR:
            return
        await self.session.execute(
            update(AuthSessionModel)
            .where(
                AuthSessionModel.id == session_id,
                AuthSessionModel.contour == CLIENT_CONTOUR.value,
            )
            .values(
                reuse_detected_at=now,
                revoked_at=now,
                revocation_reason=reason.value,
            )
        )

    async def create_password_reset_request(
        self,
        *,
        email_normalized: str,
        token_hash: str,
        raw_token: str,
        expires_at: datetime,
        now: datetime,
    ) -> bool:
        identity = await self.get_identity_by_email_for_update(email_normalized)
        if identity is None or not _identity_is_active(identity):
            return False
        token_id = uuid4()
        outbox_id = uuid4()
        purpose: PasswordDeliveryPurpose = "reset"
        template_key = "client_password_reset"
        protected_capability = self.password_delivery_protector.protect(
            token=raw_token,
            recipient_email=identity.email,
            outbox_id=outbox_id,
            token_id=token_id,
            contour=CLIENT_CONTOUR,
            purpose=purpose,
            template_key=template_key,
        )
        self.session.add(
            AuthHubPasswordSetupTokenModel(
                id=token_id,
                token_hash=token_hash,
                contour=CLIENT_CONTOUR.value,
                purpose=purpose,
                subject_id=identity.user_id,
                email=identity.email,
                expires_at=expires_at,
            )
        )
        await self.session.flush()
        self.session.add(
            EmailOutboxMessageModel(
                id=outbox_id,
                recipient_email=identity.email,
                subject="Client Portal password reset requested",
                body_text=None,
                template_key=template_key,
                template_context={"purpose": "client_password_reset"},
                status="pending",
                dispatch_attempts=0,
                next_attempt_at=now,
                password_token_id=token_id,
                contour=CLIENT_CONTOUR.value,
                purpose=purpose,
                protected_capability=protected_capability,
            )
        )
        await self.session.flush()
        return True

    async def claim_password_token(
        self,
        *,
        token_hash: str,
        purpose: str,
        now: datetime,
    ) -> AuthHubTokenRecord | None:
        result = await self.session.execute(
            update(AuthHubPasswordSetupTokenModel)
            .where(
                AuthHubPasswordSetupTokenModel.token_hash == token_hash,
                AuthHubPasswordSetupTokenModel.contour == CLIENT_CONTOUR.value,
                AuthHubPasswordSetupTokenModel.purpose == purpose,
                AuthHubPasswordSetupTokenModel.consumed_at.is_(None),
                AuthHubPasswordSetupTokenModel.expires_at > now,
            )
            .values(consumed_at=now)
            .returning(AuthHubPasswordSetupTokenModel)
        )
        model = result.scalar_one_or_none()
        return _password_token_from_model(model) if model else None

    async def get_password_token(
        self,
        token_hash: str,
        *,
        for_update: bool = False,
    ) -> AuthHubTokenRecord | None:
        statement = select(AuthHubPasswordSetupTokenModel).where(
            AuthHubPasswordSetupTokenModel.token_hash == token_hash
        )
        if for_update:
            statement = statement.with_for_update()
        model = await self.session.scalar(statement)
        return _password_token_from_model(model) if model else None

    async def replace_password(
        self,
        *,
        user_id: UUID,
        password_hash: str,
        now: datetime,
    ) -> ClientAuthIdentity:
        result = await self.session.execute(
            update(AuthHubAccountModel)
            .where(
                AuthHubAccountModel.contour == CLIENT_CONTOUR.value,
                AuthHubAccountModel.subject_id == user_id,
            )
            .values(password_hash=password_hash, status="active", updated_at=now)
        )
        if affected_row_count(result) != 1:
            raise RuntimeError(_AUTH_IDENTITY_INVARIANT_ERROR)
        user_result = await self.session.execute(
            update(ClientUserModel)
            .where(ClientUserModel.id == user_id)
            .values(
                failed_login_attempts=0,
                locked_until=None,
                updated_at=now,
            )
        )
        if affected_row_count(user_result) != 1:
            raise RuntimeError(_AUTH_IDENTITY_INVARIANT_ERROR)
        identity = await self.get_identity_by_user_id(user_id, for_update=True)
        if identity is None:
            raise RuntimeError(_AUTH_IDENTITY_INVARIANT_ERROR)
        return identity


def _identity_is_active(identity: ClientAuthIdentity) -> bool:
    return (
        identity.account_status == "active"
        and identity.user_status == "active"
        and identity.auth_status == "active"
    )


def _session_from_model(model: AuthSessionModel) -> ClientAuthSession:
    return ClientAuthSession(
        id=model.id,
        subject_id=model.subject_id,
        refresh_token_hash=model.refresh_token_hash,
        csrf_token_hash=model.csrf_token_hash,
        token_version=model.token_version,
        created_at=model.created_at,
        expires_at=model.expires_at,
        revoked_at=model.revoked_at,
        last_seen_at=model.last_seen_at,
        idle_expires_at=model.idle_expires_at,
        revocation_reason=model.revocation_reason,
        rotated_at=model.rotated_at,
        reuse_detected_at=model.reuse_detected_at,
    )


def _password_token_from_model(
    model: AuthHubPasswordSetupTokenModel,
) -> AuthHubTokenRecord:
    return AuthHubTokenRecord(
        id=model.id,
        token_hash=model.token_hash,
        contour=PortalContour(model.contour),
        subject_id=model.subject_id,
        email=model.email,
        expires_at=model.expires_at,
        consumed_at=model.consumed_at,
        purpose=model.purpose,
    )

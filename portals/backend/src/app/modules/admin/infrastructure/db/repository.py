from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.api_errors import APIError
from app.infrastructure.config.settings import Settings
from app.infrastructure.db.command_results import affected_row_count
from app.infrastructure.db.models.auth_session import AuthSessionModel
from app.infrastructure.db.models.email_outbox import EmailOutboxMessageModel
from app.infrastructure.email.capability_protector import (
    PasswordDeliveryCapabilityProtector,
)
from app.infrastructure.email.contracts import PasswordDeliveryPurpose
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.secret_protector import SecretProtector
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.admin.application.management_errors import (
    PlatformAdminIdentityInvariantError,
)
from app.modules.admin.application.service import (
    AdminSession,
    AdminTOTPLoginChallenge,
    AdminUser,
    TOTPEnrollment,
)
from app.modules.admin.infrastructure.db.models import (
    AdminTOTPEnrollmentModel,
    AdminTOTPLoginChallengeModel,
    AdminUserModel,
)
from app.modules.auth_hub.application.service import AuthHubTokenRecord
from app.modules.auth_hub.infrastructure.db.models import (
    AuthHubAccountModel,
    AuthHubPasswordSetupTokenModel,
)


class SQLAlchemyAdminRepository:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        resolved_settings = settings or Settings()
        self.secret_protector = SecretProtector(resolved_settings)
        self.password_delivery_protector = PasswordDeliveryCapabilityProtector(
            resolved_settings
        )

    async def get_admin(
        self,
        admin_id: UUID,
        *,
        for_update: bool = False,
    ) -> AdminUser | None:
        if for_update:
            model = await self.session.scalar(
                select(AdminUserModel)
                .where(AdminUserModel.id == admin_id)
                .with_for_update()
            )
        else:
            model = await self.session.get(AdminUserModel, admin_id)
        return _admin_from_model(model, self.secret_protector) if model else None

    async def get_admin_by_email(
        self,
        email_normalized: str,
        *,
        for_update: bool = False,
    ) -> AdminUser | None:
        statement = select(AdminUserModel).where(
            AdminUserModel.email_normalized == email_normalized
        )
        if for_update:
            statement = statement.with_for_update()
        result = await self.session.execute(statement)
        model = result.scalar_one_or_none()
        return _admin_from_model(model, self.secret_protector) if model else None

    async def get_auth_account_status(
        self,
        *,
        email_normalized: str,
        contour: PortalContour,
    ) -> str | None:
        result = await self.session.execute(
            select(AuthHubAccountModel.status).where(
                AuthHubAccountModel.email_normalized == email_normalized,
                AuthHubAccountModel.contour == contour.value,
            )
        )
        return result.scalar_one_or_none()

    async def list_admins(self) -> list[AdminUser]:
        result = await self.session.execute(
            select(AdminUserModel).order_by(AdminUserModel.created_at)
        )
        return [_admin_from_model(model, self.secret_protector) for model in result.scalars().all()]

    async def create_admin(
        self,
        *,
        email: str,
        email_normalized: str,
        role: str,
        password_hash: str,
        now: datetime,
    ) -> AdminUser:
        admin_id = uuid4()
        model = AdminUserModel(
            id=admin_id,
            email=email,
            email_normalized=email_normalized,
            role=role,
            status="active",
            updated_at=now,
        )
        self.session.add(model)
        self.session.add(
            AuthHubAccountModel(
                email=email,
                email_normalized=email_normalized,
                contour=PortalContour.ADMIN_PANEL.value,
                subject_id=admin_id,
                password_hash=password_hash,
                status="active",
                updated_at=now,
            )
        )
        await self.session.flush()
        await self.session.refresh(model)
        return _admin_from_model(model, self.secret_protector)

    async def set_admin_status(self, *, admin_id: UUID, status: str, now: datetime) -> AdminUser:
        model = await self.session.get(AdminUserModel, admin_id)
        if model is None:
            raise APIError(status_code=404, code="admin_not_found", message="Admin not found.")
        result = await self.session.execute(
            select(AuthHubAccountModel)
            .where(
                AuthHubAccountModel.contour == PortalContour.ADMIN_PANEL.value,
                AuthHubAccountModel.subject_id == admin_id,
            )
            .with_for_update()
        )
        auth_account = result.scalar_one_or_none()
        if auth_account is None:
            raise PlatformAdminIdentityInvariantError(
                "Admin identity aggregate is inconsistent."
            )
        expected_current_auth_status = (
            "active" if model.status == "active" else "inactive"
        )
        if auth_account.status != expected_current_auth_status:
            raise PlatformAdminIdentityInvariantError(
                "Admin identity aggregate is inconsistent."
            )
        model.status = status
        model.updated_at = now
        auth_account.status = "active" if status == "active" else "inactive"
        auth_account.updated_at = now
        await self.session.flush()
        return _admin_from_model(model, self.secret_protector)

    async def replace_admin_password_for_management(
        self,
        *,
        admin_id: UUID,
        password_hash: str,
        now: datetime,
    ) -> AdminUser:
        model = await self.session.scalar(
            select(AdminUserModel)
            .where(AdminUserModel.id == admin_id)
            .with_for_update()
        )
        if model is None:
            raise PlatformAdminIdentityInvariantError(
                "Admin identity aggregate is inconsistent."
            )
        account = await self.session.scalar(
            select(AuthHubAccountModel)
            .where(
                AuthHubAccountModel.contour == PortalContour.ADMIN_PANEL.value,
                AuthHubAccountModel.subject_id == admin_id,
            )
            .with_for_update()
        )
        if account is None:
            raise PlatformAdminIdentityInvariantError(
                "Admin identity aggregate is inconsistent."
            )
        expected_auth_status = "active" if model.status == "active" else "inactive"
        if account.status != expected_auth_status:
            raise PlatformAdminIdentityInvariantError(
                "Admin identity aggregate is inconsistent."
            )
        account.password_hash = password_hash
        account.updated_at = now
        model.updated_at = now
        await self.session.flush()
        return _admin_from_model(model, self.secret_protector)

    async def set_admin_totp(
        self,
        *,
        admin_id: UUID,
        secret: str | None,
        enabled: bool,
        now: datetime,
    ) -> AdminUser:
        model = await self.session.get(AdminUserModel, admin_id)
        if model is None:
            raise APIError(status_code=404, code="admin_not_found", message="Admin not found.")
        model.totp_secret = self.secret_protector.protect(secret)
        model.totp_enabled = enabled
        model.updated_at = now
        await self.session.flush()
        return _admin_from_model(model, self.secret_protector)

    async def update_admin_last_login(self, *, admin_id: UUID, now: datetime) -> None:
        await self.session.execute(
            update(AdminUserModel)
            .where(AdminUserModel.id == admin_id)
            .values(last_login_at=now, updated_at=now)
        )

    async def invalidate_totp_login_challenges(
        self,
        *,
        admin_id: UUID,
        now: datetime,
    ) -> int:
        result = await self.session.execute(
            update(AdminTOTPLoginChallengeModel)
            .where(
                AdminTOTPLoginChallengeModel.admin_id == admin_id,
                AdminTOTPLoginChallengeModel.consumed_at.is_(None),
                AdminTOTPLoginChallengeModel.invalidated_at.is_(None),
            )
            .values(invalidated_at=now)
        )
        return affected_row_count(result)

    async def reset_admin_totp_state(
        self,
        *,
        admin_id: UUID,
        now: datetime,
    ) -> tuple[AdminUser, int, int]:
        model = await self.session.scalar(
            select(AdminUserModel)
            .where(AdminUserModel.id == admin_id)
            .with_for_update()
        )
        if model is None:
            raise PlatformAdminIdentityInvariantError(
                "Admin identity aggregate is inconsistent."
            )
        model.totp_enabled = False
        model.totp_secret = None
        model.updated_at = now
        enrollments = await self.session.execute(
            delete(AdminTOTPEnrollmentModel).where(
                AdminTOTPEnrollmentModel.admin_id == admin_id
            )
        )
        invalidated = await self.invalidate_totp_login_challenges(
            admin_id=admin_id,
            now=now,
        )
        await self.session.flush()
        return (
            _admin_from_model(model, self.secret_protector),
            affected_row_count(enrollments),
            invalidated,
        )

    async def replace_totp_login_challenge(
        self,
        *,
        admin_id: UUID,
        token_hash: str,
        expires_at: datetime,
        max_attempts: int,
        now: datetime,
    ) -> None:
        admin = await self.session.scalar(
            select(AdminUserModel)
            .where(AdminUserModel.id == admin_id)
            .with_for_update()
        )
        if admin is None:
            raise RuntimeError("Admin TOTP identity invariant is broken.")
        await self.invalidate_totp_login_challenges(admin_id=admin_id, now=now)
        self.session.add(
            AdminTOTPLoginChallengeModel(
                admin_id=admin_id,
                token_hash=token_hash,
                expires_at=expires_at,
                max_attempts=max_attempts,
            )
        )
        await self.session.flush()

    async def get_totp_login_challenge_for_update(
        self,
        token_hash: str,
    ) -> AdminTOTPLoginChallenge | None:
        locator = (
            await self.session.execute(
                select(
                    AdminTOTPLoginChallengeModel.id,
                    AdminTOTPLoginChallengeModel.admin_id,
                ).where(AdminTOTPLoginChallengeModel.token_hash == token_hash)
            )
        ).one_or_none()
        if locator is None:
            return None
        admin_model = await self.session.scalar(
            select(AdminUserModel)
            .where(AdminUserModel.id == locator.admin_id)
            .with_for_update()
        )
        if admin_model is None:
            raise RuntimeError("Admin TOTP identity invariant is broken.")
        model = await self.session.scalar(
            select(AdminTOTPLoginChallengeModel)
            .where(
                AdminTOTPLoginChallengeModel.id == locator.id,
                AdminTOTPLoginChallengeModel.token_hash == token_hash,
            )
            .with_for_update()
        )
        if model is None:
            return None
        return _totp_login_challenge_from_model(
            model,
            admin=_admin_from_model(admin_model, self.secret_protector),
        )

    async def record_totp_challenge_failure(
        self,
        *,
        challenge_id: UUID,
        admin_id: UUID,
        expected_attempt_count: int,
        attempt_count: int,
        invalidated_at: datetime | None,
        now: datetime,
    ) -> bool:
        result = await self.session.execute(
            update(AdminTOTPLoginChallengeModel)
            .where(
                AdminTOTPLoginChallengeModel.id == challenge_id,
                AdminTOTPLoginChallengeModel.admin_id == admin_id,
                AdminTOTPLoginChallengeModel.attempt_count == expected_attempt_count,
                AdminTOTPLoginChallengeModel.consumed_at.is_(None),
                AdminTOTPLoginChallengeModel.invalidated_at.is_(None),
                AdminTOTPLoginChallengeModel.expires_at > now,
                AdminTOTPLoginChallengeModel.attempt_count
                < AdminTOTPLoginChallengeModel.max_attempts,
            )
            .values(attempt_count=attempt_count, invalidated_at=invalidated_at)
        )
        return affected_row_count(result) == 1

    async def consume_totp_login_challenge(
        self,
        *,
        challenge_id: UUID,
        admin_id: UUID,
        token_hash: str,
        now: datetime,
    ) -> bool:
        result = await self.session.execute(
            update(AdminTOTPLoginChallengeModel)
            .where(
                AdminTOTPLoginChallengeModel.id == challenge_id,
                AdminTOTPLoginChallengeModel.admin_id == admin_id,
                AdminTOTPLoginChallengeModel.token_hash == token_hash,
                AdminTOTPLoginChallengeModel.consumed_at.is_(None),
                AdminTOTPLoginChallengeModel.invalidated_at.is_(None),
                AdminTOTPLoginChallengeModel.expires_at > now,
                AdminTOTPLoginChallengeModel.attempt_count
                < AdminTOTPLoginChallengeModel.max_attempts,
            )
            .values(consumed_at=now)
        )
        return affected_row_count(result) == 1

    async def create_admin_password_reset_token(
        self,
        *,
        email_normalized: str,
        token_hash: str,
        raw_token: str,
        expires_at: datetime,
        now: datetime,
    ) -> UUID | None:
        result = await self.session.execute(
            select(AdminUserModel).where(
                AdminUserModel.email_normalized == email_normalized,
                AdminUserModel.status == "active",
            ).with_for_update()
        )
        admin = result.scalar_one_or_none()
        if admin is None:
            return None

        token_id = uuid4()
        outbox_id = uuid4()
        purpose: PasswordDeliveryPurpose = "reset"
        template_key = "admin_password_reset"
        protected_capability = self.password_delivery_protector.protect(
            token=raw_token,
            recipient_email=admin.email,
            outbox_id=outbox_id,
            token_id=token_id,
            contour=PortalContour.ADMIN_PANEL,
            purpose=purpose,
            template_key=template_key,
        )
        self.session.add(
            AuthHubPasswordSetupTokenModel(
                id=token_id,
                token_hash=token_hash,
                contour=PortalContour.ADMIN_PANEL.value,
                purpose=purpose,
                subject_id=admin.id,
                email=admin.email,
                expires_at=expires_at,
            )
        )
        await self.session.flush()
        self.session.add(
            EmailOutboxMessageModel(
                id=outbox_id,
                recipient_email=admin.email,
                subject="Reset your Admin Portal password",
                body_text=None,
                template_key=template_key,
                template_context={"purpose": "admin_password_reset"},
                status="pending",
                dispatch_attempts=0,
                next_attempt_at=now,
                password_token_id=token_id,
                contour=PortalContour.ADMIN_PANEL.value,
                purpose=purpose,
                protected_capability=protected_capability,
            )
        )
        return admin.id

    async def claim_admin_password_token(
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
                AuthHubPasswordSetupTokenModel.contour == PortalContour.ADMIN_PANEL.value,
                AuthHubPasswordSetupTokenModel.purpose == purpose,
                AuthHubPasswordSetupTokenModel.consumed_at.is_(None),
                AuthHubPasswordSetupTokenModel.expires_at > now,
            )
            .values(consumed_at=now)
            .returning(AuthHubPasswordSetupTokenModel)
        )
        model = result.scalar_one_or_none()
        return _password_token_from_model(model) if model else None

    async def get_admin_password_token(self, token_hash: str) -> AuthHubTokenRecord | None:
        result = await self.session.execute(
            select(AuthHubPasswordSetupTokenModel).where(
                AuthHubPasswordSetupTokenModel.token_hash == token_hash
            )
        )
        model = result.scalar_one_or_none()
        return _password_token_from_model(model) if model else None

    async def update_admin_password(
        self,
        *,
        admin_id: UUID,
        password_hash: str,
        now: datetime,
    ) -> None:
        admin = await self.session.get(AdminUserModel, admin_id)
        if admin is None:
            raise APIError(status_code=404, code="admin_not_found", message="Admin not found.")
        if admin.status != "active":
            raise APIError(
                status_code=403,
                code="admin_account_inactive",
                message="Admin account is inactive.",
            )
        result = await self.session.execute(
            select(AuthHubAccountModel).where(
                AuthHubAccountModel.contour == PortalContour.ADMIN_PANEL.value,
                AuthHubAccountModel.subject_id == admin_id,
            )
        )
        account = result.scalar_one_or_none()
        if account is None:
            raise APIError(
                status_code=404,
                code="admin_auth_account_not_found",
                message="Admin auth account not found.",
            )
        if account.status == "inactive":
            raise APIError(
                status_code=403,
                code="admin_auth_account_inactive",
                message="Admin auth account is inactive.",
            )
        account.password_hash = password_hash
        account.status = "active"
        account.updated_at = now
        admin.updated_at = now

    async def create_session(
        self,
        *,
        contour: PortalContour,
        subject_id: UUID,
        refresh_token_hash: str,
        csrf_token_hash: str,
        user_agent: str | None,
        ip_address: str | None,
        now: datetime,
        expires_at: datetime,
        idle_expires_at: datetime,
    ) -> AdminSession:
        model = AuthSessionModel(
            contour=contour.value,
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

    async def get_session(self, session_id: UUID) -> AdminSession | None:
        model = await self.session.get(AuthSessionModel, session_id)
        if model is None or model.contour != PortalContour.ADMIN_PANEL.value:
            return None
        return _session_from_model(model)

    async def get_session_by_refresh_hash(self, refresh_token_hash: str) -> AdminSession | None:
        result = await self.session.execute(
            select(AuthSessionModel).where(
                AuthSessionModel.contour == PortalContour.ADMIN_PANEL.value,
                AuthSessionModel.refresh_token_hash == refresh_token_hash,
            )
        )
        model = result.scalar_one_or_none()
        return _session_from_model(model) if model else None

    async def list_sessions(self, *, subject_id: UUID, now: datetime) -> list[AdminSession]:
        result = await self.session.execute(
            select(AuthSessionModel)
            .where(
                AuthSessionModel.contour == PortalContour.ADMIN_PANEL.value,
                AuthSessionModel.subject_id == subject_id,
                AuthSessionModel.revoked_at.is_(None),
                AuthSessionModel.expires_at > now,
                AuthSessionModel.idle_expires_at > now,
            )
            .order_by(AuthSessionModel.created_at.desc())
        )
        return [_session_from_model(model) for model in result.scalars().all()]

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
    ) -> AdminSession | None:
        result = await self.session.execute(
            update(AuthSessionModel)
            .where(
                AuthSessionModel.id == session_id,
                AuthSessionModel.contour == contour.value,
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
                AuthSessionModel.contour == PortalContour.ADMIN_PANEL.value,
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
        except_session_id: UUID | None = None,
    ) -> int:
        conditions = [
            AuthSessionModel.contour == PortalContour.ADMIN_PANEL.value,
            AuthSessionModel.subject_id == subject_id,
            AuthSessionModel.revoked_at.is_(None),
        ]
        if except_session_id is not None:
            conditions.append(AuthSessionModel.id != except_session_id)
        result = await self.session.execute(
            update(AuthSessionModel)
            .where(*conditions)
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
        await self.session.execute(
            update(AuthSessionModel)
            .where(
                AuthSessionModel.id == session_id,
                AuthSessionModel.contour == contour.value,
            )
            .values(
                reuse_detected_at=now,
                revoked_at=now,
                revocation_reason=reason.value,
            )
        )

    async def create_totp_enrollment(
        self,
        *,
        admin_id: UUID,
        secret: str,
        expires_at: datetime,
    ) -> TOTPEnrollment:
        model = AdminTOTPEnrollmentModel(
            admin_id=admin_id,
            secret=self.secret_protector.protect(secret) or "",
            expires_at=expires_at,
        )
        self.session.add(model)
        await self.session.flush()
        await self.session.refresh(model)
        return _totp_enrollment_from_model(model, self.secret_protector)

    async def get_totp_enrollment(
        self,
        enrollment_id: UUID,
        *,
        for_update: bool = False,
    ) -> TOTPEnrollment | None:
        if for_update:
            model = await self.session.scalar(
                select(AdminTOTPEnrollmentModel)
                .where(AdminTOTPEnrollmentModel.id == enrollment_id)
                .with_for_update()
            )
        else:
            model = await self.session.get(AdminTOTPEnrollmentModel, enrollment_id)
        return _totp_enrollment_from_model(model, self.secret_protector) if model else None

    async def confirm_totp_enrollment(self, *, enrollment_id: UUID, now: datetime) -> None:
        await self.session.execute(
            update(AdminTOTPEnrollmentModel)
            .where(AdminTOTPEnrollmentModel.id == enrollment_id)
            .values(confirmed_at=now)
        )

def _admin_from_model(model: AdminUserModel, secret_protector: SecretProtector) -> AdminUser:
    created = model.created_at
    return AdminUser(
        id=model.id,
        email=model.email,
        role=model.role,
        status=model.status,
        created_at=created,
        updated_at=model.updated_at or created,
        last_login_at=model.last_login_at,
        totp_enabled=model.totp_enabled,
        totp_secret=secret_protector.reveal(model.totp_secret),
    )


def _session_from_model(model: AuthSessionModel) -> AdminSession:
    return AdminSession(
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
        user_agent=model.user_agent,
        ip_address=model.ip_address,
        rotated_at=model.rotated_at,
        reuse_detected_at=model.reuse_detected_at,
    )


def _totp_enrollment_from_model(
    model: AdminTOTPEnrollmentModel,
    secret_protector: SecretProtector,
) -> TOTPEnrollment:
    return TOTPEnrollment(
        id=model.id,
        admin_id=model.admin_id,
        secret=secret_protector.reveal(model.secret) or "",
        expires_at=model.expires_at,
        confirmed_at=model.confirmed_at,
    )


def _totp_login_challenge_from_model(
    model: AdminTOTPLoginChallengeModel,
    *,
    admin: AdminUser,
) -> AdminTOTPLoginChallenge:
    return AdminTOTPLoginChallenge(
        id=model.id,
        admin_id=model.admin_id,
        expires_at=model.expires_at,
        attempt_count=model.attempt_count,
        max_attempts=model.max_attempts,
        consumed_at=model.consumed_at,
        invalidated_at=model.invalidated_at,
        admin=admin,
    )


def _password_token_from_model(model: AuthHubPasswordSetupTokenModel) -> AuthHubTokenRecord:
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

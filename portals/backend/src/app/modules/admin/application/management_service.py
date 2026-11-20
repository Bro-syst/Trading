from __future__ import annotations

from datetime import UTC, datetime

from app.infrastructure.audit.security_events import SecurityAuditEvent
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.password_hasher import ScryptPasswordHasher
from app.infrastructure.security.password_policy import (
    PasswordPolicyViolation,
    validate_password,
)
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.admin.application.management_dto import (
    CreatePlatformAdminCommand,
    OperatorContext,
    PlatformAdminLifecycleResult,
    PlatformAdminPasswordReplacement,
    PlatformAdminSessionRevocation,
    PlatformAdminTOTPReset,
    ReplacePlatformAdminPasswordCommand,
)
from app.modules.admin.application.management_errors import (
    PlatformAdminManagementError,
)
from app.modules.admin.application.management_ports import (
    PlatformAdminManagementAuditWriter,
    PlatformAdminManagementRepository,
    PlatformAdminManagementUnitOfWork,
    PlatformAdminPasswordHasher,
)
from app.modules.admin.application.service import AdminUser
from app.modules.auth_hub.application.service import normalize_email

_ADMIN_ROLES = frozenset({"platform_admin"})
_ADMIN_STATUSES = frozenset({"active", "blocked", "archived"})
_ALLOWED_TRANSITIONS = frozenset(
    {
        ("active", "blocked"),
        ("active", "archived"),
        ("blocked", "active"),
        ("blocked", "archived"),
    }
)


class PlatformAdminManagementService:
    """Application-owned platform-admin lifecycle used by operator adapters."""

    def __init__(
        self,
        *,
        repository: PlatformAdminManagementRepository,
        unit_of_work: PlatformAdminManagementUnitOfWork,
        audit_writer: PlatformAdminManagementAuditWriter,
        password_hasher: PlatformAdminPasswordHasher | None = None,
    ) -> None:
        self.repository = repository
        self.unit_of_work = unit_of_work
        self.audit_writer = audit_writer
        self.password_hasher = password_hasher or ScryptPasswordHasher()

    async def list_admins(self) -> list[AdminUser]:
        return await self.repository.list_admins()

    async def create_admin(self, command: CreatePlatformAdminCommand) -> AdminUser:
        email, email_normalized = _validate_email(command.email)
        password = _validate_password(command.password)
        role = _validate_role(command.role)
        try:
            if await self.repository.get_admin_by_email(
                email_normalized,
                for_update=True,
            ) is not None:
                raise _error("platform_admin_email_exists")
            admin = await self.repository.create_admin(
                email=email,
                email_normalized=email_normalized,
                role=role,
                password_hash=self.password_hasher.hash(password),
                now=datetime.now(UTC),
            )
            await self._audit(
                event_type="operator.platform_admin.created",
                admin=admin,
                context=command.context,
                role=admin.role,
                new_status=admin.status,
            )
            await self.unit_of_work.commit()
            return admin
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def replace_password(
        self,
        command: ReplacePlatformAdminPasswordCommand,
    ) -> PlatformAdminPasswordReplacement:
        email_normalized = normalize_email(_validate_email(command.email)[0])
        password = _validate_password(command.password)
        try:
            admin = await self._require_admin(email_normalized, for_update=True)
            if admin.status == "archived":
                raise _error("platform_admin_archived")
            now = datetime.now(UTC)
            updated = await self.repository.replace_admin_password_for_management(
                admin_id=admin.id,
                password_hash=self.password_hasher.hash(password),
                now=now,
            )
            revoked = await self.repository.revoke_subject_sessions(
                subject_id=admin.id,
                now=now,
                reason=SessionRevocationReason.PASSWORD_REPLACED,
                except_session_id=None,
            )
            invalidated = await self.repository.invalidate_totp_login_challenges(
                admin_id=admin.id,
                now=now,
            )
            await self._audit(
                event_type="operator.platform_admin.password_replaced",
                admin=updated,
                context=command.context,
                revoked_sessions=revoked,
                invalidated_challenges=invalidated,
            )
            await self.unit_of_work.commit()
            return PlatformAdminPasswordReplacement(updated, revoked)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def transition_status(
        self,
        *,
        email: str,
        action: str,
        context: OperatorContext,
    ) -> PlatformAdminLifecycleResult:
        email_normalized = normalize_email(_validate_email(email)[0])
        target_status = _target_status(action)
        try:
            admin = await self._require_admin(email_normalized, for_update=True)
            if admin.status == target_status:
                await self.unit_of_work.rollback()
                return PlatformAdminLifecycleResult(
                    admin=admin,
                    previous_status=admin.status,
                    revoked_sessions=0,
                    changed=False,
                )
            if (admin.status, target_status) not in _ALLOWED_TRANSITIONS:
                raise _error("platform_admin_invalid_status_transition")
            now = datetime.now(UTC)
            updated = await self.repository.set_admin_status(
                admin_id=admin.id,
                status=target_status,
                now=now,
            )
            revoked = 0
            if target_status in {"blocked", "archived"}:
                revoked = await self.repository.revoke_subject_sessions(
                    subject_id=admin.id,
                    now=now,
                    reason=(
                        SessionRevocationReason.IDENTITY_BLOCKED
                        if target_status == "blocked"
                        else SessionRevocationReason.IDENTITY_ARCHIVED
                    ),
                    except_session_id=None,
                )
            invalidated = await self.repository.invalidate_totp_login_challenges(
                admin_id=admin.id,
                now=now,
            )
            await self._audit(
                event_type=f"operator.platform_admin.{_event_action(target_status)}",
                admin=updated,
                context=context,
                previous_status=admin.status,
                new_status=updated.status,
                revoked_sessions=revoked,
                invalidated_challenges=invalidated,
            )
            await self.unit_of_work.commit()
            return PlatformAdminLifecycleResult(
                admin=updated,
                previous_status=admin.status,
                revoked_sessions=revoked,
                changed=True,
            )
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def revoke_sessions(
        self,
        *,
        email: str,
        context: OperatorContext,
    ) -> PlatformAdminSessionRevocation:
        email_normalized = normalize_email(_validate_email(email)[0])
        try:
            admin = await self._require_admin(email_normalized, for_update=True)
            now = datetime.now(UTC)
            revoked = await self.repository.revoke_subject_sessions(
                subject_id=admin.id,
                now=now,
                reason=SessionRevocationReason.MANUAL_REVOKE,
                except_session_id=None,
            )
            invalidated = await self.repository.invalidate_totp_login_challenges(
                admin_id=admin.id,
                now=now,
            )
            await self._audit(
                event_type="operator.platform_admin.sessions_revoked",
                admin=admin,
                context=context,
                revoked_sessions=revoked,
                invalidated_challenges=invalidated,
            )
            await self.unit_of_work.commit()
            return PlatformAdminSessionRevocation(admin, revoked)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def reset_totp(
        self,
        *,
        email: str,
        context: OperatorContext,
    ) -> PlatformAdminTOTPReset:
        email_normalized = normalize_email(_validate_email(email)[0])
        try:
            admin = await self._require_admin(email_normalized, for_update=True)
            now = datetime.now(UTC)
            updated, removed_enrollments, invalidated_challenges = (
                await self.repository.reset_admin_totp_state(
                    admin_id=admin.id,
                    now=now,
                )
            )
            revoked = await self.repository.revoke_subject_sessions(
                subject_id=admin.id,
                now=now,
                reason=SessionRevocationReason.TOTP_RESET,
                except_session_id=None,
            )
            await self._audit(
                event_type="operator.platform_admin.totp_reset",
                admin=updated,
                context=context,
                removed_enrollments=removed_enrollments,
                invalidated_challenges=invalidated_challenges,
                revoked_sessions=revoked,
            )
            await self.unit_of_work.commit()
            return PlatformAdminTOTPReset(
                admin=updated,
                removed_enrollments=removed_enrollments,
                invalidated_challenges=invalidated_challenges,
                revoked_sessions=revoked,
            )
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def _require_admin(
        self,
        email_normalized: str,
        *,
        for_update: bool,
    ) -> AdminUser:
        admin = await self.repository.get_admin_by_email(
            email_normalized,
            for_update=for_update,
        )
        if admin is None:
            raise _error("platform_admin_not_found")
        if admin.status not in _ADMIN_STATUSES:
            raise _error("platform_admin_invalid_status")
        return admin

    async def _audit(
        self,
        *,
        event_type: str,
        admin: AdminUser,
        context: OperatorContext,
        **metadata: object,
    ) -> None:
        await self.audit_writer.write(
            SecurityAuditEvent(
                event_type=event_type,
                contour=PortalContour.ADMIN_PANEL,
                metadata={
                    "actor_kind": "operator",
                    "actor_ref": context.actor_ref,
                    "correlation_id": context.correlation_id,
                    "environment": context.environment,
                    "target_admin_id": str(admin.id),
                    "result": "succeeded",
                    **metadata,
                },
            )
        )


def _validate_email(value: str) -> tuple[str, str]:
    email = value.strip()
    normalized = normalize_email(email)
    local, separator, domain = email.partition("@")
    if (
        not separator
        or not local
        or not domain
        or len(email) > 320
        or any(character.isspace() for character in email)
    ):
        raise _error("platform_admin_validation_error")
    return email, normalized


def _validate_password(value: str) -> str:
    try:
        return validate_password(value)
    except PasswordPolicyViolation as exc:
        raise _error("platform_admin_password_policy_failed") from exc


def _validate_role(value: str) -> str:
    role = value.strip().lower()
    if role not in _ADMIN_ROLES:
        raise _error("platform_admin_invalid_role")
    return role


def _target_status(action: str) -> str:
    try:
        return {"block": "blocked", "unblock": "active", "archive": "archived"}[action]
    except KeyError as exc:
        raise _error("platform_admin_invalid_status_transition") from exc


def _event_action(status: str) -> str:
    return {"active": "unblocked", "blocked": "blocked", "archived": "archived"}[status]


def _error(code: str) -> PlatformAdminManagementError:
    return PlatformAdminManagementError(code)

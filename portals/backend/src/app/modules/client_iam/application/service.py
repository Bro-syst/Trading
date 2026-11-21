from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from app.infrastructure.audit.security_events import SecurityAuditEvent
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.password_hasher import ScryptPasswordHasher
from app.infrastructure.security.password_policy import (
    PasswordPolicyViolation,
    validate_password,
)
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.auth_hub.application.service import normalize_email
from app.modules.client_iam.application.dto import (
    AddClientUserCommand,
    ClientAccount,
    ClientAccountBootstrap,
    ClientUser,
    CreateClientAccountCommand,
    LifecycleResult,
    OperatorContext,
    PasswordReplacementResult,
    ReplaceClientPasswordCommand,
    SessionRevocationResult,
)
from app.modules.client_iam.application.errors import (
    ClientUserEmailConflict,
    ClientWorkspaceConflict,
    client_error,
)
from app.modules.client_iam.application.ports import (
    ClientIAMAuditWriter,
    ClientIAMRepository,
    ClientIAMUnitOfWork,
    ClientPasswordHasher,
)

CLIENT_CONTOUR = PortalContour.CLIENT_PANEL
CLIENT_ROLES = frozenset({"client_admin", "client_user"})
CLIENT_STATUSES = frozenset({"active", "blocked", "archived"})
_SAFE_CORRELATION_ID = re.compile(r"^[a-zA-Z0-9-]{1,128}$")


class ClientIAMService:
    def __init__(
        self,
        *,
        repository: ClientIAMRepository,
        unit_of_work: ClientIAMUnitOfWork,
        audit_writer: ClientIAMAuditWriter,
        password_hasher: ClientPasswordHasher | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.unit_of_work = unit_of_work
        self.audit_writer = audit_writer
        self.password_hasher = password_hasher or ScryptPasswordHasher()
        self.clock = clock or (lambda: datetime.now(UTC))

    async def create_account(
        self,
        command: CreateClientAccountCommand,
    ) -> ClientAccountBootstrap:
        email, email_normalized = _validate_email(command.email)
        _validate_password(command.password)
        _validate_context(command.context)
        password_hash = self.password_hasher.hash(command.password)
        now = self.clock()
        try:
            if await self.repository.get_user_by_email(email_normalized) is not None:
                raise client_error("client_user_email_exists")
            account = await self.repository.create_account(now=now)
            user = await self.repository.create_user(
                client_account_id=account.id,
                email=email,
                email_normalized=email_normalized,
                role_code="client_admin",
                now=now,
            )
            await self.repository.create_auth_account(
                user=user,
                password_hash=password_hash,
                now=now,
            )
            await self._audit(
                event_type="ops.client_account.created",
                subject_id=user.id,
                context=command.context,
                metadata={
                    "target_account_id": str(account.id),
                    "target_user_id": str(user.id),
                },
            )
            await self.unit_of_work.commit()
            return ClientAccountBootstrap(account=account, first_user=user)
        except ClientWorkspaceConflict as exc:
            await self.unit_of_work.rollback()
            raise client_error("client_workspace_exists") from exc
        except ClientUserEmailConflict as exc:
            await self.unit_of_work.rollback()
            raise client_error("client_user_email_exists") from exc
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def add_user(self, command: AddClientUserCommand) -> ClientUser:
        email, email_normalized = _validate_email(command.email)
        role_code = _validate_role(command.role_code)
        _validate_password(command.password)
        _validate_context(command.context)
        password_hash = self.password_hasher.hash(command.password)
        now = self.clock()
        try:
            account = await self.repository.get_account(
                command.client_account_id,
                for_update=True,
            )
            if account is None:
                raise client_error("client_account_not_found")
            if account.status != "active":
                raise client_error("client_account_inactive")
            if await self.repository.get_user_by_email(email_normalized) is not None:
                raise client_error("client_user_email_exists")
            user = await self.repository.create_user(
                client_account_id=account.id,
                email=email,
                email_normalized=email_normalized,
                role_code=role_code,
                now=now,
            )
            await self.repository.create_auth_account(
                user=user,
                password_hash=password_hash,
                now=now,
            )
            await self._audit(
                event_type="ops.client_user.created",
                subject_id=user.id,
                context=command.context,
                metadata={
                    "target_account_id": str(account.id),
                    "target_user_id": str(user.id),
                },
            )
            await self.unit_of_work.commit()
            return user
        except ClientUserEmailConflict as exc:
            await self.unit_of_work.rollback()
            raise client_error("client_user_email_exists") from exc
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def list_accounts(self) -> list[ClientAccount]:
        return await self.repository.list_accounts()

    async def list_users(self, account_id: UUID) -> list[ClientUser]:
        if await self.repository.get_account(account_id) is None:
            raise client_error("client_account_not_found")
        return await self.repository.list_users(account_id)

    async def transition_account(
        self,
        *,
        account_id: UUID,
        action: str,
        context: OperatorContext,
    ) -> LifecycleResult:
        _validate_context(context)
        target_status = _target_status(action)
        now = self.clock()
        try:
            account = await self.repository.get_account(account_id, for_update=True)
            if account is None:
                raise client_error("client_account_not_found")
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            if account.status == target_status:
                await self.unit_of_work.commit()
                return LifecycleResult(account.id, account.status, 0, False)
            _validate_transition(account.status, target_status)
            revoked = 0
            if target_status in {"blocked", "archived"}:
                revoked = await self.repository.revoke_account_sessions(
                    account_id=account.id,
                    now=now,
                    reason=(
                        SessionRevocationReason.ACCOUNT_BLOCKED
                        if target_status == "blocked"
                        else SessionRevocationReason.ACCOUNT_ARCHIVED
                    ),
                )
            updated = await self.repository.set_account_status(
                account_id=account.id,
                status=target_status,
                now=now,
            )
            await self.repository.synchronize_account_auth_statuses(
                account_id=account.id,
                account_status=target_status,
                now=now,
            )
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=updated.status,
            )
            await self._audit(
                event_type=f"ops.client_account.{_event_action(target_status)}",
                subject_id=None,
                context=context,
                metadata={
                    "target_account_id": str(account.id),
                    "previous_status": account.status,
                    "new_status": updated.status,
                    "revoked_sessions": revoked,
                },
            )
            await self.unit_of_work.commit()
            return LifecycleResult(updated.id, updated.status, revoked, True)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def transition_user(
        self,
        *,
        user_id: UUID,
        action: str,
        context: OperatorContext,
    ) -> LifecycleResult:
        _validate_context(context)
        target_status = _target_status(action)
        now = self.clock()
        try:
            initial = await self.repository.get_user(user_id)
            if initial is None:
                raise client_error("client_user_not_found")
            account = await self.repository.get_account(
                initial.client_account_id,
                for_update=True,
            )
            if account is None:
                raise client_error("client_account_not_found")
            user = await self.repository.get_user(
                user_id,
                account_id=account.id,
                for_update=True,
            )
            if user is None:
                raise client_error("client_user_not_found")
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            if user.status == target_status:
                await self.unit_of_work.commit()
                return LifecycleResult(user.id, user.status, 0, False)
            _validate_transition(user.status, target_status)
            revoked = 0
            if target_status in {"blocked", "archived"}:
                revoked = await self.repository.revoke_user_sessions(
                    user_id=user.id,
                    now=now,
                    reason=(
                        SessionRevocationReason.IDENTITY_BLOCKED
                        if target_status == "blocked"
                        else SessionRevocationReason.IDENTITY_ARCHIVED
                    ),
                )
            updated = await self.repository.set_user_status_and_auth(
                user_id=user.id,
                status=target_status,
                auth_active=target_status == "active" and account.status == "active",
                now=now,
            )
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            await self._audit(
                event_type=f"ops.client_user.{_event_action(target_status)}",
                subject_id=user.id,
                context=context,
                metadata={
                    "target_account_id": str(account.id),
                    "target_user_id": str(user.id),
                    "previous_status": user.status,
                    "new_status": updated.status,
                    "revoked_sessions": revoked,
                },
            )
            await self.unit_of_work.commit()
            return LifecycleResult(updated.id, updated.status, revoked, True)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def replace_password(
        self,
        command: ReplaceClientPasswordCommand,
    ) -> PasswordReplacementResult:
        _validate_password(command.password)
        _validate_context(command.context)
        now = self.clock()
        try:
            initial = await self.repository.get_user(command.client_user_id)
            if initial is None:
                raise client_error("client_user_not_found")
            account = await self.repository.get_account(
                initial.client_account_id,
                for_update=True,
            )
            if account is None:
                raise client_error("client_account_not_found")
            user = await self.repository.get_user(
                command.client_user_id,
                account_id=account.id,
                for_update=True,
            )
            if user is None:
                raise client_error("client_user_not_found")
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            if user.status == "archived":
                raise client_error("client_invalid_status_transition")
            password_hash = self.password_hasher.hash(command.password)
            updated = await self.repository.replace_user_password(
                user_id=user.id,
                password_hash=password_hash,
                now=now,
            )
            revoked = await self.repository.revoke_user_sessions(
                user_id=user.id,
                now=now,
                reason=SessionRevocationReason.PASSWORD_REPLACED,
            )
            await self._audit(
                event_type="ops.client_user.password_replaced",
                subject_id=user.id,
                context=command.context,
                metadata={
                    "target_account_id": str(user.client_account_id),
                    "target_user_id": str(user.id),
                    "revoked_sessions": revoked,
                },
            )
            await self.unit_of_work.commit()
            return PasswordReplacementResult(user=updated, revoked_sessions=revoked)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def revoke_account_sessions(
        self,
        *,
        account_id: UUID,
        context: OperatorContext,
    ) -> SessionRevocationResult:
        _validate_context(context)
        now = self.clock()
        try:
            account = await self.repository.get_account(account_id, for_update=True)
            if account is None:
                raise client_error("client_account_not_found")
            revoked = await self.repository.revoke_account_sessions(
                account_id=account.id,
                now=now,
                reason=SessionRevocationReason.MANUAL_REVOKE,
            )
            await self._audit(
                event_type="ops.client_account.sessions_revoked",
                subject_id=None,
                context=context,
                metadata={
                    "target_account_id": str(account.id),
                    "revoked_sessions": revoked,
                },
            )
            await self.unit_of_work.commit()
            return SessionRevocationResult(account.id, revoked)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def revoke_user_sessions(
        self,
        *,
        user_id: UUID,
        context: OperatorContext,
    ) -> SessionRevocationResult:
        _validate_context(context)
        now = self.clock()
        try:
            user = await self.repository.get_user(user_id, for_update=True)
            if user is None:
                raise client_error("client_user_not_found")
            revoked = await self.repository.revoke_user_sessions(
                user_id=user.id,
                now=now,
                reason=SessionRevocationReason.MANUAL_REVOKE,
            )
            await self._audit(
                event_type="ops.client_user.sessions_revoked",
                subject_id=user.id,
                context=context,
                metadata={
                    "target_account_id": str(user.client_account_id),
                    "target_user_id": str(user.id),
                    "revoked_sessions": revoked,
                },
            )
            await self.unit_of_work.commit()
            return SessionRevocationResult(user.id, revoked)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def _audit(
        self,
        *,
        event_type: str,
        subject_id: UUID | None,
        context: OperatorContext,
        metadata: dict[str, object],
    ) -> None:
        await self.audit_writer.write(
            SecurityAuditEvent(
                event_type=event_type,
                contour=CLIENT_CONTOUR,
                subject_id=subject_id,
                metadata={
                    **metadata,
                    "env": context.env,
                    "correlation_id": context.correlation_id,
                },
            )
        )


def _validate_password(password: str) -> None:
    try:
        validate_password(password)
    except PasswordPolicyViolation as exc:
        raise client_error("client_password_invalid") from exc


def _validate_email(value: str) -> tuple[str, str]:
    email = value.strip()
    email_normalized = normalize_email(email)
    local, separator, domain = email.partition("@")
    if (
        not separator
        or not local
        or not domain
        or len(email) > 320
        or any(character.isspace() for character in email)
    ):
        raise client_error("client_user_email_invalid")
    return email, email_normalized


def _validate_role(role_code: str) -> str:
    normalized = role_code.strip().lower()
    if normalized not in CLIENT_ROLES:
        raise client_error("client_invalid_role")
    return normalized


def _validate_context(context: OperatorContext) -> None:
    if context.env not in {"dev", "test"} or not _SAFE_CORRELATION_ID.fullmatch(
        context.correlation_id
    ):
        raise client_error("client_operation_context_invalid")


def _target_status(action: str) -> str:
    try:
        return {"block": "blocked", "unblock": "active", "archive": "archived"}[action]
    except KeyError as exc:
        raise client_error("client_invalid_status_transition") from exc


def _validate_transition(current_status: str, target_status: str) -> None:
    if current_status == "archived":
        raise client_error("client_invalid_status_transition")
    if target_status == "blocked" and current_status != "active":
        raise client_error("client_invalid_status_transition")
    if target_status == "active" and current_status != "blocked":
        raise client_error("client_invalid_status_transition")
    if target_status == "archived" and current_status not in {"active", "blocked"}:
        raise client_error("client_invalid_status_transition")


def _event_action(target_status: str) -> str:
    return {"active": "unblocked", "blocked": "blocked", "archived": "archived"}[
        target_status
    ]

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import TypeVar, cast
from uuid import UUID, uuid4

from app.infrastructure.audit.security_events import SecurityAuditEvent
from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.password_hasher import ScryptPasswordHasher
from app.infrastructure.security.password_policy import (
    PasswordPolicyViolation,
    validate_password,
)
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.auth_hub.application.service import normalize_email
from app.modules.client_iam.application.admin_management_dto import (
    AddAdminClientUserCommand,
    AdminClientAccount,
    AdminClientIdempotencyRecord,
    AdminClientLifecycleResult,
    AdminClientPasswordReplacementResult,
    AdminClientUser,
    CreateAdminClientAccountCommand,
    CreatedAdminClientAccount,
    CreatedAdminClientUser,
    PagedClientAccounts,
    PagedClientUsers,
    ReplaceAdminClientPasswordCommand,
)
from app.modules.client_iam.application.admin_management_ports import (
    AdminClientCreationResponseValidator,
    AdminClientManagementAuditWriter,
    AdminClientManagementRepository,
    AdminClientManagementUnitOfWork,
    AdminClientPasswordHasher,
)
from app.modules.client_iam.application.errors import (
    ClientManagementError,
    ClientUserEmailConflict,
)

_ACCOUNT_CREATE_OPERATION = "create_client_account"
_USER_CREATE_OPERATION = "add_client_user"
_IDEMPOTENCY_TTL = timedelta(hours=24)
_CLIENT_ROLES = frozenset({"client_admin", "client_user"})
_CLIENT_STATUSES = frozenset({"active", "blocked", "archived"})
_CreationResult = TypeVar(
    "_CreationResult",
    CreatedAdminClientAccount,
    CreatedAdminClientUser,
)


class AdminClientManagementService:
    def __init__(
        self,
        *,
        settings: Settings,
        repository: AdminClientManagementRepository,
        unit_of_work: AdminClientManagementUnitOfWork,
        audit_writer: AdminClientManagementAuditWriter,
        response_validator: AdminClientCreationResponseValidator,
        password_hasher: AdminClientPasswordHasher | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.unit_of_work = unit_of_work
        self.audit_writer = audit_writer
        self.response_validator = response_validator
        self.password_hasher = password_hasher or ScryptPasswordHasher()

    async def list_accounts(self, *, limit: int, offset: int) -> PagedClientAccounts:
        _validate_page(limit=limit, offset=offset)
        items, total = await self.repository.list_accounts(limit=limit, offset=offset)
        return PagedClientAccounts(items=items, total=total, limit=limit, offset=offset)

    async def get_account(self, account_id: UUID) -> AdminClientAccount:
        account = await self.repository.get_account(account_id)
        if account is None:
            raise _error("client_account_not_found")
        return account

    async def list_users(
        self,
        *,
        account_id: UUID,
        limit: int,
        offset: int,
    ) -> PagedClientUsers:
        _validate_page(limit=limit, offset=offset)
        if await self.repository.get_account(account_id) is None:
            raise _error("client_account_not_found")
        items, total = await self.repository.list_users(
            account_id=account_id,
            limit=limit,
            offset=offset,
        )
        return PagedClientUsers(items=items, total=total, limit=limit, offset=offset)

    async def get_user(self, user_id: UUID) -> AdminClientUser:
        user = await self.repository.get_user(user_id)
        if user is None:
            raise _error("client_user_not_found")
        return user

    async def _staff_workspace_id(self) -> UUID:
        accounts, total = await self.repository.list_accounts(limit=2, offset=0)
        if total != 1 or len(accounts) != 1 or accounts[0].status != "active":
            raise _error("staff_workspace_unavailable")
        return accounts[0].id

    async def list_staff(self, *, limit: int, offset: int) -> PagedClientUsers:
        return await self.list_users(
            account_id=await self._staff_workspace_id(), limit=limit, offset=offset
        )

    async def add_staff(
        self,
        *,
        actor_id: UUID,
        idempotency_key: str | None,
        email: str,
        password: str,
    ) -> CreatedAdminClientUser:
        return await self.add_user(
            AddAdminClientUserCommand(
                actor_id=actor_id,
                client_account_id=await self._staff_workspace_id(),
                idempotency_key=idempotency_key,
                email=email,
                password=password,
                role_code="client_user",
            ),
            staff=True,
        )

    async def create_account(
        self,
        command: CreateAdminClientAccountCommand,
    ) -> CreatedAdminClientAccount:
        email, email_normalized = _validate_email(command.email)
        _validate_password(command.password)
        idempotency_key = _validate_idempotency_key(command.idempotency_key)
        password_hash = self.password_hasher.hash(command.password)
        path = "/api/admin/v1/clients"
        fingerprint = self._fingerprint(
            operation=_ACCOUNT_CREATE_OPERATION,
            path=path,
            body={"email": email_normalized, "password": command.password},
        )
        key_hash = _key_hash(idempotency_key)
        try:
            now = await self.repository.database_now()
            account_id = uuid4()
            result = CreatedAdminClientAccount(
                account=AdminClientAccount(
                    id=account_id,
                    status="active",
                    created_at=now,
                    updated_at=now,
                ),
                primary_user=AdminClientUser(
                    id=uuid4(),
                    client_account_id=account_id,
                    email=email,
                    role_code="client_admin",
                    status="active",
                    totp_enabled=False,
                    last_login_at=None,
                    created_at=now,
                    updated_at=now,
                ),
            )
            safe_response = self.response_validator.validate(
                operation_code=_ACCOUNT_CREATE_OPERATION,
                response=_account_creation_response(result),
            )
            candidate = _idempotency_record(
                actor_id=command.actor_id,
                operation=_ACCOUNT_CREATE_OPERATION,
                key_hash=key_hash,
                fingerprint=fingerprint,
                response=safe_response,
                now=now,
            )
            owns_execution, replay = await self._claim_creation(candidate)
            if not owns_execution:
                await self.unit_of_work.rollback()
                return _account_creation_result(cast(dict[str, object], replay))

            if await self.repository.get_user_by_email(email_normalized) is not None:
                raise _error("client_user_email_exists")
            await self.repository.create_account_with_primary_user(
                account=result.account,
                user=result.primary_user,
                email_normalized=email_normalized,
                password_hash=password_hash,
            )
            await self.repository.validate_account_auth_aggregate(
                account_id=result.account.id,
                account_status=result.account.status,
            )
            await self._audit(
                event_type="admin.client_account.created",
                actor_id=command.actor_id,
                target_account_id=result.account.id,
                target_user_id=result.primary_user.id,
            )
            await self.unit_of_work.commit()
            return result
        except ClientUserEmailConflict as exc:
            await self.unit_of_work.rollback()
            raise _error("client_user_email_exists") from exc
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def add_user(
        self,
        command: AddAdminClientUserCommand,
        *,
        staff: bool = False,
    ) -> CreatedAdminClientUser:
        email, email_normalized = _validate_email(command.email)
        role_code = _validate_role(command.role_code)
        _validate_password(command.password)
        idempotency_key = _validate_idempotency_key(command.idempotency_key)
        password_hash = self.password_hasher.hash(command.password)
        path = (
            "/api/admin/v1/staff"
            if staff
            else f"/api/admin/v1/clients/{command.client_account_id}/users"
        )
        fingerprint = self._fingerprint(
            operation=_USER_CREATE_OPERATION,
            path=path,
            body={
                "email": email_normalized,
                "password": command.password,
                "role_code": role_code,
            },
        )
        key_hash = _key_hash(idempotency_key)
        try:
            now = await self.repository.database_now()
            result = CreatedAdminClientUser(
                user=AdminClientUser(
                    id=uuid4(),
                    client_account_id=command.client_account_id,
                    email=email,
                    role_code=role_code,
                    status="active",
                    totp_enabled=False,
                    last_login_at=None,
                    created_at=now,
                    updated_at=now,
                )
            )
            safe_response = self.response_validator.validate(
                operation_code=_USER_CREATE_OPERATION,
                response=_user_creation_response(result),
            )
            candidate = _idempotency_record(
                actor_id=command.actor_id,
                operation=_USER_CREATE_OPERATION,
                key_hash=key_hash,
                fingerprint=fingerprint,
                response=safe_response,
                now=now,
            )
            owns_execution, replay = await self._claim_creation(candidate)
            if not owns_execution:
                await self.unit_of_work.rollback()
                return _user_creation_result(cast(dict[str, object], replay))

            account = await self.repository.get_account(
                command.client_account_id,
                for_update=True,
            )
            if account is None:
                raise _error("client_account_not_found")
            if account.status != "active":
                raise _error("client_account_inactive")
            if staff:
                _, existing_users = await self.repository.list_users(
                    account_id=account.id, limit=1, offset=0
                )
            if not staff or existing_users:
                await self.repository.validate_account_auth_aggregate(
                    account_id=account.id,
                    account_status=account.status,
                )
            if await self.repository.get_user_by_email(email_normalized) is not None:
                raise _error("client_user_email_exists")
            await self.repository.create_user(
                user=result.user,
                email_normalized=email_normalized,
                password_hash=password_hash,
            )
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            await self._audit(
                event_type="admin.client_user.created",
                actor_id=command.actor_id,
                target_account_id=account.id,
                target_user_id=result.user.id,
            )
            await self.unit_of_work.commit()
            return result
        except ClientUserEmailConflict as exc:
            await self.unit_of_work.rollback()
            raise _error("client_user_email_exists") from exc
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def transition_account(
        self,
        *,
        actor_id: UUID,
        account_id: UUID,
        action: str,
    ) -> AdminClientLifecycleResult:
        target_status = _target_status(action)
        try:
            account = await self.repository.get_account(account_id, for_update=True)
            if account is None:
                raise _error("client_account_not_found")
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            if account.status == target_status:
                await self.unit_of_work.commit()
                return _lifecycle("client_account", account.id, account.status, 0)
            _validate_transition(account.status, target_status)
            now = await self.repository.database_now()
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
                account_status=updated.status,
                now=now,
            )
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=updated.status,
            )
            await self._audit(
                event_type=f"admin.client_account.{_event_action(target_status)}",
                actor_id=actor_id,
                target_account_id=account.id,
                previous_status=account.status,
                new_status=updated.status,
                revoked_sessions=revoked,
            )
            await self.unit_of_work.commit()
            return _lifecycle("client_account", updated.id, updated.status, revoked)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def transition_user(
        self,
        *,
        actor_id: UUID,
        user_id: UUID,
        action: str,
    ) -> AdminClientLifecycleResult:
        target_status = _target_status(action)
        try:
            account, user = await self._locked_user(user_id)
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            if user.status == target_status:
                await self.unit_of_work.commit()
                return _lifecycle("client_user", user.id, user.status, 0)
            _validate_transition(user.status, target_status)
            now = await self.repository.database_now()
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
                event_type=f"admin.client_user.{_event_action(target_status)}",
                actor_id=actor_id,
                target_account_id=account.id,
                target_user_id=user.id,
                previous_status=user.status,
                new_status=updated.status,
                revoked_sessions=revoked,
            )
            await self.unit_of_work.commit()
            return _lifecycle("client_user", updated.id, updated.status, revoked)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def revoke_account_sessions(
        self,
        *,
        actor_id: UUID,
        account_id: UUID,
    ) -> AdminClientLifecycleResult:
        try:
            account = await self.repository.get_account(account_id, for_update=True)
            if account is None:
                raise _error("client_account_not_found")
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            now = await self.repository.database_now()
            revoked = await self.repository.revoke_account_sessions(
                account_id=account.id,
                now=now,
                reason=SessionRevocationReason.MANUAL_REVOKE,
            )
            await self._audit(
                event_type="admin.client_account.sessions_revoked",
                actor_id=actor_id,
                target_account_id=account.id,
                revoked_sessions=revoked,
            )
            await self.unit_of_work.commit()
            return _lifecycle("client_account", account.id, account.status, revoked)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def revoke_user_sessions(
        self,
        *,
        actor_id: UUID,
        user_id: UUID,
    ) -> AdminClientLifecycleResult:
        try:
            account, user = await self._locked_user(user_id)
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            now = await self.repository.database_now()
            revoked = await self.repository.revoke_user_sessions(
                user_id=user.id,
                now=now,
                reason=SessionRevocationReason.MANUAL_REVOKE,
            )
            await self._audit(
                event_type="admin.client_user.sessions_revoked",
                actor_id=actor_id,
                target_account_id=account.id,
                target_user_id=user.id,
                revoked_sessions=revoked,
            )
            await self.unit_of_work.commit()
            return _lifecycle("client_user", user.id, user.status, revoked)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def replace_password(
        self,
        command: ReplaceAdminClientPasswordCommand,
    ) -> AdminClientPasswordReplacementResult:
        _validate_password(command.new_password)
        password_hash = self.password_hasher.hash(command.new_password)
        try:
            account, user = await self._locked_user(command.client_user_id)
            if account.status == "archived" or user.status == "archived":
                raise _error("client_invalid_status_transition")
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            now = await self.repository.database_now()
            await self.repository.replace_user_password(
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
                event_type="admin.client_user.password_replaced",
                actor_id=command.actor_id,
                target_account_id=account.id,
                target_user_id=user.id,
                revoked_sessions=revoked,
            )
            await self.unit_of_work.commit()
            return AdminClientPasswordReplacementResult(
                target_type="client_user",
                id=user.id,
                result="password_replaced",
                revoked_sessions=revoked,
            )
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def reset_totp(
        self,
        *,
        actor_id: UUID,
        user_id: UUID,
    ) -> AdminClientLifecycleResult:
        try:
            account, user = await self._locked_user(user_id)
            if account.status == "archived" or user.status == "archived":
                raise _error("client_invalid_status_transition")
            await self.repository.validate_account_auth_aggregate(
                account_id=account.id,
                account_status=account.status,
            )
            now = await self.repository.database_now()
            invalidated_enrollments, invalidated_challenges = (
                await self.repository.reset_user_totp(user_id=user.id, now=now)
            )
            revoked = await self.repository.revoke_user_sessions(
                user_id=user.id,
                now=now,
                reason=SessionRevocationReason.TOTP_RESET,
            )
            await self._audit(
                event_type="admin.client_user.totp_reset",
                actor_id=actor_id,
                target_account_id=account.id,
                target_user_id=user.id,
                revoked_sessions=revoked,
                invalidated_enrollments=invalidated_enrollments,
                invalidated_challenges=invalidated_challenges,
            )
            await self.unit_of_work.commit()
            return _lifecycle("client_user", user.id, user.status, revoked)
        except Exception:
            await self.unit_of_work.rollback()
            raise

    async def _claim_creation(
        self,
        candidate: AdminClientIdempotencyRecord,
    ) -> tuple[bool, dict[str, object] | None]:
        if await self.repository.insert_idempotency_record(candidate):
            return True, None
        current = await self.repository.get_idempotency_record(
            admin_actor_id=candidate.admin_actor_id,
            operation_code=candidate.operation_code,
            idempotency_key_hash=candidate.idempotency_key_hash,
        )
        if current is None:
            raise RuntimeError("Client management idempotency invariant is broken.")
        database_now = await self.repository.database_now()
        if current.expires_at <= database_now:
            current = await self.repository.get_idempotency_record(
                admin_actor_id=candidate.admin_actor_id,
                operation_code=candidate.operation_code,
                idempotency_key_hash=candidate.idempotency_key_hash,
                for_update=True,
            )
            if current is None:
                raise RuntimeError("Client management idempotency invariant is broken.")
            database_now = await self.repository.database_now()
            if current.expires_at <= database_now:
                refreshed = self.response_validator.validate(
                    operation_code=candidate.operation_code,
                    response=candidate.response_json,
                )
                await self.repository.replace_idempotency_record(
                    record_id=current.id,
                    request_fingerprint=candidate.request_fingerprint,
                    response_json=refreshed,
                    created_at=database_now,
                    expires_at=database_now + _IDEMPOTENCY_TTL,
                )
                return True, None
        if not hmac.compare_digest(
            current.request_fingerprint,
            candidate.request_fingerprint,
        ):
            raise _error("idempotency_key_conflict")
        replay = self.response_validator.validate(
            operation_code=current.operation_code,
            response=current.response_json,
        )
        return False, replay

    async def _locked_user(
        self,
        user_id: UUID,
    ) -> tuple[AdminClientAccount, AdminClientUser]:
        initial = await self.repository.get_user(user_id)
        if initial is None:
            raise _error("client_user_not_found")
        account = await self.repository.get_account(
            initial.client_account_id,
            for_update=True,
        )
        if account is None:
            raise _error("client_account_not_found")
        user = await self.repository.get_user(
            user_id,
            account_id=account.id,
            for_update=True,
        )
        if user is None:
            raise _error("client_user_not_found")
        return account, user

    def _fingerprint(
        self,
        *,
        operation: str,
        path: str,
        body: Mapping[str, object],
    ) -> str:
        canonical = json.dumps(
            {"version": 1, "operation": operation, "path": path, "body": body},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        return hmac.new(
            self.settings.idempotency_hmac_key.encode("utf-8"),
            canonical,
            hashlib.sha256,
        ).hexdigest()

    async def _audit(
        self,
        *,
        event_type: str,
        actor_id: UUID,
        target_account_id: UUID,
        target_user_id: UUID | None = None,
        **metadata: object,
    ) -> None:
        safe_metadata: dict[str, object] = {
            "actor_id": str(actor_id),
            "target_account_id": str(target_account_id),
            **metadata,
        }
        if target_user_id is not None:
            safe_metadata["target_user_id"] = str(target_user_id)
        await self.audit_writer.write(
            SecurityAuditEvent(
                event_type=event_type,
                contour=PortalContour.ADMIN_PANEL,
                subject_id=actor_id,
                metadata=safe_metadata,
            )
        )


def _validate_page(*, limit: int, offset: int) -> None:
    if not 1 <= limit <= 200 or offset < 0:
        raise _error("validation_error")


def _validate_idempotency_key(value: str | None) -> str:
    if value is None:
        raise _error("idempotency_key_required")
    if not 16 <= len(value) <= 128 or any(not 0x20 <= ord(char) <= 0x7E for char in value):
        raise _error("validation_error")
    return value


def _validate_password(value: str) -> None:
    try:
        validate_password(value)
    except PasswordPolicyViolation as exc:
        raise _error("password_policy_failed") from exc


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
        raise _error("validation_error")
    return email, normalized


def _validate_role(value: str) -> str:
    role = value.strip().lower()
    if role not in _CLIENT_ROLES:
        raise _error("client_invalid_role")
    return role


def _target_status(action: str) -> str:
    try:
        return {"block": "blocked", "unblock": "active", "archive": "archived"}[
            action
        ]
    except KeyError as exc:
        raise _error("client_invalid_status_transition") from exc


def _validate_transition(current: str, target: str) -> None:
    if current not in _CLIENT_STATUSES or target not in _CLIENT_STATUSES:
        raise _error("client_invalid_status_transition")
    allowed = {
        ("active", "blocked"),
        ("active", "archived"),
        ("blocked", "active"),
        ("blocked", "archived"),
    }
    if (current, target) not in allowed:
        raise _error("client_invalid_status_transition")


def _event_action(status: str) -> str:
    return {"active": "unblocked", "blocked": "blocked", "archived": "archived"}[
        status
    ]


def _error(code: str) -> ClientManagementError:
    return ClientManagementError(code)


def _key_hash(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _idempotency_record(
    *,
    actor_id: UUID,
    operation: str,
    key_hash: str,
    fingerprint: str,
    response: dict[str, object],
    now: datetime,
) -> AdminClientIdempotencyRecord:
    return AdminClientIdempotencyRecord(
        id=uuid4(),
        admin_actor_id=actor_id,
        operation_code=operation,
        idempotency_key_hash=key_hash,
        request_fingerprint=fingerprint,
        success_http_status=201,
        response_json=response,
        created_at=now,
        expires_at=now + _IDEMPOTENCY_TTL,
    )


def _account_dict(account: AdminClientAccount) -> dict[str, object]:
    return {
        "id": account.id,
        "status": account.status,
        "created_at": account.created_at,
        "updated_at": account.updated_at,
    }


def _user_dict(user: AdminClientUser) -> dict[str, object]:
    return {
        "id": user.id,
        "client_account_id": user.client_account_id,
        "email": user.email,
        "role_code": user.role_code,
        "status": user.status,
        "totp_enabled": user.totp_enabled,
        "last_login_at": user.last_login_at,
        "created_at": user.created_at,
        "updated_at": user.updated_at,
    }


def _account_creation_response(result: CreatedAdminClientAccount) -> dict[str, object]:
    return {
        "account": _account_dict(result.account),
        "primary_user": _user_dict(result.primary_user),
    }


def _user_creation_response(result: CreatedAdminClientUser) -> dict[str, object]:
    return {"user": _user_dict(result.user)}


def _account_creation_result(response: dict[str, object]) -> CreatedAdminClientAccount:
    return CreatedAdminClientAccount(
        account=_account_from_mapping(_mapping(response["account"])),
        primary_user=_user_from_mapping(_mapping(response["primary_user"])),
    )


def _user_creation_result(response: dict[str, object]) -> CreatedAdminClientUser:
    return CreatedAdminClientUser(user=_user_from_mapping(_mapping(response["user"])))


def _account_from_mapping(value: Mapping[str, object]) -> AdminClientAccount:
    return AdminClientAccount(
        id=UUID(str(value["id"])),
        status=str(value["status"]),
        created_at=_datetime(value["created_at"]),
        updated_at=_datetime(value["updated_at"]),
    )


def _user_from_mapping(value: Mapping[str, object]) -> AdminClientUser:
    last_login = value["last_login_at"]
    return AdminClientUser(
        id=UUID(str(value["id"])),
        client_account_id=UUID(str(value["client_account_id"])),
        email=str(value["email"]),
        role_code=str(value["role_code"]),
        status=str(value["status"]),
        totp_enabled=bool(value["totp_enabled"]),
        last_login_at=_datetime(last_login) if last_login is not None else None,
        created_at=_datetime(value["created_at"]),
        updated_at=_datetime(value["updated_at"]),
    )


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise RuntimeError("Stored Client management response is invalid.")
    return cast(Mapping[str, object], value)


def _datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def _lifecycle(
    target_type: str,
    target_id: UUID,
    status: str,
    revoked: int,
) -> AdminClientLifecycleResult:
    return AdminClientLifecycleResult(
        target_type=target_type,
        id=target_id,
        status=status,
        revoked_sessions=revoked,
    )

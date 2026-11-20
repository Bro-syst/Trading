from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.command_results import affected_row_count
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.auth_hub.infrastructure.db.models import AuthHubAccountModel
from app.modules.client_iam.application.admin_management_dto import (
    AdminClientAccount,
    AdminClientIdempotencyRecord,
    AdminClientUser,
)
from app.modules.client_iam.application.errors import ClientUserEmailConflict
from app.modules.client_iam.infrastructure.db.models import (
    ClientAccountModel,
    ClientAdminIdempotencyRecordModel,
    ClientTOTPEnrollmentModel,
    ClientTOTPLoginChallengeModel,
    ClientUserModel,
)
from app.modules.client_iam.infrastructure.db.repository import (
    SQLAlchemyClientIAMRepository,
)

_INVARIANT_ERROR = "Client Admin management persistence invariant is broken."


class SQLAlchemyAdminClientManagementRepository:
    """Commit-free persistence for the Admin-operated Client IAM surface."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.identity = SQLAlchemyClientIAMRepository(session)

    async def database_now(self) -> datetime:
        value = await self.session.scalar(select(func.clock_timestamp()))
        if value is None:
            raise RuntimeError(_INVARIANT_ERROR)
        return value

    async def insert_idempotency_record(
        self,
        record: AdminClientIdempotencyRecord,
    ) -> bool:
        inserted_id = await self.session.scalar(
            postgresql_insert(ClientAdminIdempotencyRecordModel)
            .values(
                id=record.id,
                admin_actor_id=record.admin_actor_id,
                operation_code=record.operation_code,
                idempotency_key_hash=record.idempotency_key_hash,
                request_fingerprint=record.request_fingerprint,
                success_http_status=record.success_http_status,
                response_json=record.response_json,
                created_at=record.created_at,
                expires_at=record.expires_at,
            )
            .on_conflict_do_nothing(
                index_elements=(
                    ClientAdminIdempotencyRecordModel.admin_actor_id,
                    ClientAdminIdempotencyRecordModel.operation_code,
                    ClientAdminIdempotencyRecordModel.idempotency_key_hash,
                )
            )
            .returning(ClientAdminIdempotencyRecordModel.id)
        )
        return inserted_id is not None

    async def get_idempotency_record(
        self,
        *,
        admin_actor_id: UUID,
        operation_code: str,
        idempotency_key_hash: str,
        for_update: bool = False,
    ) -> AdminClientIdempotencyRecord | None:
        statement = select(ClientAdminIdempotencyRecordModel).where(
            ClientAdminIdempotencyRecordModel.admin_actor_id == admin_actor_id,
            ClientAdminIdempotencyRecordModel.operation_code == operation_code,
            ClientAdminIdempotencyRecordModel.idempotency_key_hash
            == idempotency_key_hash,
        )
        if for_update:
            statement = statement.with_for_update()
        model = await self.session.scalar(statement)
        return _idempotency(model) if model else None

    async def replace_idempotency_record(
        self,
        *,
        record_id: UUID,
        request_fingerprint: str,
        response_json: Mapping[str, object],
        created_at: datetime,
        expires_at: datetime,
    ) -> None:
        result = await self.session.execute(
            update(ClientAdminIdempotencyRecordModel)
            .where(ClientAdminIdempotencyRecordModel.id == record_id)
            .values(
                request_fingerprint=request_fingerprint,
                response_json=dict(response_json),
                success_http_status=201,
                created_at=created_at,
                expires_at=expires_at,
            )
        )
        if affected_row_count(result) != 1:
            raise RuntimeError(_INVARIANT_ERROR)

    async def list_accounts(
        self,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[AdminClientAccount], int]:
        total = int(
            await self.session.scalar(select(func.count()).select_from(ClientAccountModel))
            or 0
        )
        models = (
            await self.session.scalars(
                select(ClientAccountModel)
                .order_by(
                    ClientAccountModel.created_at.desc(),
                    ClientAccountModel.id.desc(),
                )
                .limit(limit)
                .offset(offset)
            )
        ).all()
        return [_account(model) for model in models], total

    async def get_account(
        self,
        account_id: UUID,
        *,
        for_update: bool = False,
    ) -> AdminClientAccount | None:
        statement = select(ClientAccountModel).where(ClientAccountModel.id == account_id)
        if for_update:
            statement = statement.with_for_update()
        model = await self.session.scalar(statement)
        return _account(model) if model else None

    async def list_users(
        self,
        *,
        account_id: UUID,
        limit: int,
        offset: int,
    ) -> tuple[list[AdminClientUser], int]:
        predicate = ClientUserModel.client_account_id == account_id
        total = int(
            await self.session.scalar(
                select(func.count()).select_from(ClientUserModel).where(predicate)
            )
            or 0
        )
        models = (
            await self.session.scalars(
                select(ClientUserModel)
                .where(predicate)
                .order_by(
                    ClientUserModel.created_at.desc(),
                    ClientUserModel.id.desc(),
                )
                .limit(limit)
                .offset(offset)
            )
        ).all()
        return [_user(model) for model in models], total

    async def get_user(
        self,
        user_id: UUID,
        *,
        account_id: UUID | None = None,
        for_update: bool = False,
    ) -> AdminClientUser | None:
        statement = select(ClientUserModel).where(ClientUserModel.id == user_id)
        if account_id is not None:
            statement = statement.where(ClientUserModel.client_account_id == account_id)
        if for_update:
            statement = statement.with_for_update()
        model = await self.session.scalar(statement)
        return _user(model) if model else None

    async def get_user_by_email(self, email_normalized: str) -> AdminClientUser | None:
        model = await self.session.scalar(
            select(ClientUserModel).where(
                ClientUserModel.email_normalized == email_normalized
            )
        )
        return _user(model) if model else None

    async def create_account_with_primary_user(
        self,
        *,
        account: AdminClientAccount,
        user: AdminClientUser,
        email_normalized: str,
        password_hash: str,
    ) -> None:
        self.session.add(
            ClientAccountModel(
                id=account.id,
                status=account.status,
                created_at=account.created_at,
                updated_at=account.updated_at,
            )
        )
        await self.session.flush()
        await self._create_user_and_auth(
            user=user,
            email_normalized=email_normalized,
            password_hash=password_hash,
        )

    async def create_user(
        self,
        *,
        user: AdminClientUser,
        email_normalized: str,
        password_hash: str,
    ) -> None:
        await self._create_user_and_auth(
            user=user,
            email_normalized=email_normalized,
            password_hash=password_hash,
        )

    async def validate_account_auth_aggregate(
        self,
        *,
        account_id: UUID,
        account_status: str,
    ) -> None:
        await self.identity.validate_account_auth_aggregate(
            account_id=account_id,
            account_status=account_status,
        )

    async def set_account_status(
        self,
        *,
        account_id: UUID,
        status: str,
        now: datetime,
    ) -> AdminClientAccount:
        await self.identity.set_account_status(
            account_id=account_id,
            status=status,
            now=now,
        )
        account = await self.get_account(account_id)
        if account is None:
            raise RuntimeError(_INVARIANT_ERROR)
        return account

    async def synchronize_account_auth_statuses(
        self,
        *,
        account_id: UUID,
        account_status: str,
        now: datetime,
    ) -> None:
        await self.identity.synchronize_account_auth_statuses(
            account_id=account_id,
            account_status=account_status,
            now=now,
        )

    async def set_user_status_and_auth(
        self,
        *,
        user_id: UUID,
        status: str,
        auth_active: bool,
        now: datetime,
    ) -> AdminClientUser:
        await self.identity.set_user_status_and_auth(
            user_id=user_id,
            status=status,
            auth_active=auth_active,
            now=now,
        )
        user = await self.get_user(user_id)
        if user is None:
            raise RuntimeError(_INVARIANT_ERROR)
        return user

    async def replace_user_password(
        self,
        *,
        user_id: UUID,
        password_hash: str,
        now: datetime,
    ) -> AdminClientUser:
        await self.identity.replace_user_password(
            user_id=user_id,
            password_hash=password_hash,
            now=now,
        )
        user = await self.get_user(user_id)
        if user is None:
            raise RuntimeError(_INVARIANT_ERROR)
        return user

    async def revoke_account_sessions(
        self,
        *,
        account_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int:
        return await self.identity.revoke_account_sessions(
            account_id=account_id,
            now=now,
            reason=reason,
        )

    async def revoke_user_sessions(
        self,
        *,
        user_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int:
        return await self.identity.revoke_user_sessions(
            user_id=user_id,
            now=now,
            reason=reason,
        )

    async def reset_user_totp(
        self,
        *,
        user_id: UUID,
        now: datetime,
    ) -> tuple[int, int]:
        enrollments = await self.session.execute(
            update(ClientTOTPEnrollmentModel)
            .where(
                ClientTOTPEnrollmentModel.client_user_id == user_id,
                ClientTOTPEnrollmentModel.confirmed_at.is_(None),
                ClientTOTPEnrollmentModel.invalidated_at.is_(None),
            )
            .values(invalidated_at=now)
        )
        challenges = await self.session.execute(
            update(ClientTOTPLoginChallengeModel)
            .where(
                ClientTOTPLoginChallengeModel.client_user_id == user_id,
                ClientTOTPLoginChallengeModel.consumed_at.is_(None),
                ClientTOTPLoginChallengeModel.invalidated_at.is_(None),
            )
            .values(invalidated_at=now)
        )
        user_result = await self.session.execute(
            update(ClientUserModel)
            .where(ClientUserModel.id == user_id)
            .values(totp_secret=None, totp_enabled=False, updated_at=now)
        )
        if affected_row_count(user_result) != 1:
            raise RuntimeError(_INVARIANT_ERROR)
        return affected_row_count(enrollments), affected_row_count(challenges)

    async def _create_user_and_auth(
        self,
        *,
        user: AdminClientUser,
        email_normalized: str,
        password_hash: str,
    ) -> None:
        self.session.add(
            ClientUserModel(
                id=user.id,
                client_account_id=user.client_account_id,
                email=user.email,
                email_normalized=email_normalized,
                role_code=user.role_code,
                status=user.status,
                failed_login_attempts=0,
                locked_until=None,
                last_login_at=user.last_login_at,
                totp_secret=None,
                totp_enabled=False,
                created_at=user.created_at,
                updated_at=user.updated_at,
            )
        )
        try:
            await self.session.flush()
            self.session.add(
                AuthHubAccountModel(
                    email=user.email,
                    email_normalized=email_normalized,
                    contour="client_panel",
                    subject_id=user.id,
                    password_hash=password_hash,
                    status="active",
                    created_at=user.created_at,
                    updated_at=user.updated_at,
                )
            )
            await self.session.flush()
        except IntegrityError as exc:
            raise ClientUserEmailConflict from exc


def _account(model: ClientAccountModel) -> AdminClientAccount:
    return AdminClientAccount(
        id=model.id,
        status=model.status,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _user(model: ClientUserModel) -> AdminClientUser:
    return AdminClientUser(
        id=model.id,
        client_account_id=model.client_account_id,
        email=model.email,
        role_code=model.role_code,
        status=model.status,
        totp_enabled=model.totp_enabled,
        last_login_at=model.last_login_at,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _idempotency(
    model: ClientAdminIdempotencyRecordModel,
) -> AdminClientIdempotencyRecord:
    return AdminClientIdempotencyRecord(
        id=model.id,
        admin_actor_id=model.admin_actor_id,
        operation_code=model.operation_code,
        idempotency_key_hash=model.idempotency_key_hash,
        request_fingerprint=model.request_fingerprint,
        success_http_status=model.success_http_status,
        response_json=dict(model.response_json),
        created_at=model.created_at,
        expires_at=model.expires_at,
    )

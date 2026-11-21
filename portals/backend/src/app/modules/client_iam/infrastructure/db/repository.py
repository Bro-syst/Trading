from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import case, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.command_results import affected_row_count
from app.infrastructure.db.models.auth_session import AuthSessionModel
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.auth_hub.infrastructure.db.models import AuthHubAccountModel
from app.modules.client_iam.application.dto import ClientAccount, ClientUser
from app.modules.client_iam.application.errors import (
    ClientUserEmailConflict,
    ClientWorkspaceConflict,
)
from app.modules.client_iam.infrastructure.db.models import (
    ClientAccountModel,
    ClientUserModel,
)

_AUTH_ACCOUNT_INVARIANT_ERROR = "Client Auth Hub account invariant is broken."
_WORKSPACE_INDEX = "uq_client_accounts_trading_workspace"


def _is_workspace_conflict(exc: IntegrityError) -> bool:
    """Recognise the single-workspace unique index without exposing driver text."""
    driver_error = exc.orig
    constraint = getattr(driver_error, "constraint_name", None) or getattr(
        getattr(driver_error, "__cause__", None), "constraint_name", None
    )
    return constraint == _WORKSPACE_INDEX or _WORKSPACE_INDEX in str(driver_error)


class SQLAlchemyClientIAMRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_account(self, *, now: datetime) -> ClientAccount:
        model = ClientAccountModel(status="active", updated_at=now)
        self.session.add(model)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            if _is_workspace_conflict(exc):
                raise ClientWorkspaceConflict from exc
            raise
        await self.session.refresh(model)
        return _account_from_model(model)

    async def create_user(
        self,
        *,
        client_account_id: UUID,
        email: str,
        email_normalized: str,
        role_code: str,
        now: datetime,
    ) -> ClientUser:
        model = ClientUserModel(
            client_account_id=client_account_id,
            email=email,
            email_normalized=email_normalized,
            role_code=role_code,
            status="active",
            failed_login_attempts=0,
            updated_at=now,
        )
        self.session.add(model)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise ClientUserEmailConflict from exc
        await self.session.refresh(model)
        return _user_from_model(model)

    async def create_auth_account(
        self,
        *,
        user: ClientUser,
        password_hash: str,
        now: datetime,
    ) -> None:
        existing_id = await self.session.scalar(
            select(AuthHubAccountModel.id).where(
                AuthHubAccountModel.contour == PortalContour.CLIENT_PANEL.value,
                AuthHubAccountModel.subject_id == user.id,
            )
        )
        if existing_id is not None:
            raise RuntimeError("Client user already has an Auth Hub account.")
        self.session.add(
            AuthHubAccountModel(
                email=user.email,
                email_normalized=user.email_normalized,
                contour=PortalContour.CLIENT_PANEL.value,
                subject_id=user.id,
                password_hash=password_hash,
                status="active",
                updated_at=now,
            )
        )
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise ClientUserEmailConflict from exc

    async def get_account(
        self,
        account_id: UUID,
        *,
        for_update: bool = False,
    ) -> ClientAccount | None:
        statement = select(ClientAccountModel).where(ClientAccountModel.id == account_id)
        if for_update:
            statement = statement.with_for_update()
        model = (await self.session.execute(statement)).scalar_one_or_none()
        return _account_from_model(model) if model else None

    async def get_user(
        self,
        user_id: UUID,
        *,
        account_id: UUID | None = None,
        for_update: bool = False,
    ) -> ClientUser | None:
        statement = select(ClientUserModel).where(ClientUserModel.id == user_id)
        if account_id is not None:
            statement = statement.where(ClientUserModel.client_account_id == account_id)
        if for_update:
            statement = statement.with_for_update()
        model = (await self.session.execute(statement)).scalar_one_or_none()
        return _user_from_model(model) if model else None

    async def get_user_by_email(self, email_normalized: str) -> ClientUser | None:
        model = await self.session.scalar(
            select(ClientUserModel).where(
                ClientUserModel.email_normalized == email_normalized
            )
        )
        return _user_from_model(model) if model else None

    async def list_accounts(self) -> list[ClientAccount]:
        models = (
            await self.session.scalars(
                select(ClientAccountModel).order_by(
                    ClientAccountModel.created_at,
                    ClientAccountModel.id,
                )
            )
        ).all()
        return [_account_from_model(model) for model in models]

    async def list_users(self, account_id: UUID) -> list[ClientUser]:
        models = (
            await self.session.scalars(
                select(ClientUserModel)
                .where(ClientUserModel.client_account_id == account_id)
                .order_by(ClientUserModel.created_at, ClientUserModel.id)
            )
        ).all()
        return [_user_from_model(model) for model in models]

    async def set_account_status(
        self,
        *,
        account_id: UUID,
        status: str,
        now: datetime,
    ) -> ClientAccount:
        model = await self.session.get(ClientAccountModel, account_id)
        if model is None:
            raise RuntimeError("Locked Client account disappeared.")
        model.status = status
        model.updated_at = now
        await self.session.flush()
        return _account_from_model(model)

    async def validate_account_auth_aggregate(
        self,
        *,
        account_id: UUID,
        account_status: str,
    ) -> None:
        users = (
            await self.session.scalars(
                select(ClientUserModel)
                .where(ClientUserModel.client_account_id == account_id)
                .order_by(ClientUserModel.id)
                .with_for_update()
            )
        ).all()
        if not users:
            raise RuntimeError(_AUTH_ACCOUNT_INVARIANT_ERROR)

        user_ids = [user.id for user in users]
        email_normalized_values = [user.email_normalized for user in users]
        auth_accounts = (
            await self.session.scalars(
                select(AuthHubAccountModel)
                .where(
                    AuthHubAccountModel.contour
                    == PortalContour.CLIENT_PANEL.value,
                    or_(
                        AuthHubAccountModel.subject_id.in_(user_ids),
                        AuthHubAccountModel.email_normalized.in_(
                            email_normalized_values
                        ),
                    ),
                )
                .order_by(AuthHubAccountModel.id)
                .with_for_update()
            )
        ).all()
        expected = {
            (
                user.id,
                user.email,
                user.email_normalized,
                PortalContour.CLIENT_PANEL.value,
                (
                    "active"
                    if account_status == "active" and user.status == "active"
                    else "inactive"
                ),
            )
            for user in users
        }
        actual = [
            (
                auth_account.subject_id,
                auth_account.email,
                auth_account.email_normalized,
                auth_account.contour,
                auth_account.status,
            )
            for auth_account in auth_accounts
        ]
        if len(actual) != len(expected) or set(actual) != expected:
            raise RuntimeError(_AUTH_ACCOUNT_INVARIANT_ERROR)

    async def synchronize_account_auth_statuses(
        self,
        *,
        account_id: UUID,
        account_status: str,
        now: datetime,
    ) -> None:
        all_user_ids = select(ClientUserModel.id).where(
            ClientUserModel.client_account_id == account_id
        )
        active_user_ids = select(ClientUserModel.id).where(
            ClientUserModel.client_account_id == account_id,
            ClientUserModel.status == "active",
        )
        auth_status = (
            case(
                (AuthHubAccountModel.subject_id.in_(active_user_ids), "active"),
                else_="inactive",
            )
            if account_status == "active"
            else "inactive"
        )
        await self.session.execute(
            update(AuthHubAccountModel)
            .where(
                AuthHubAccountModel.contour == PortalContour.CLIENT_PANEL.value,
                AuthHubAccountModel.subject_id.in_(all_user_ids),
            )
            .values(status=auth_status, updated_at=now)
        )

    async def set_user_status_and_auth(
        self,
        *,
        user_id: UUID,
        status: str,
        auth_active: bool,
        now: datetime,
    ) -> ClientUser:
        model = await self.session.get(ClientUserModel, user_id)
        if model is None:
            raise RuntimeError("Locked Client user disappeared.")
        model.status = status
        model.updated_at = now
        result = await self.session.execute(
            update(AuthHubAccountModel)
            .where(
                AuthHubAccountModel.contour == PortalContour.CLIENT_PANEL.value,
                AuthHubAccountModel.subject_id == user_id,
            )
            .values(status="active" if auth_active else "inactive", updated_at=now)
        )
        if affected_row_count(result) != 1:
            raise RuntimeError(_AUTH_ACCOUNT_INVARIANT_ERROR)
        await self.session.flush()
        return _user_from_model(model)

    async def replace_user_password(
        self,
        *,
        user_id: UUID,
        password_hash: str,
        now: datetime,
    ) -> ClientUser:
        auth_result = await self.session.execute(
            update(AuthHubAccountModel)
            .where(
                AuthHubAccountModel.contour == PortalContour.CLIENT_PANEL.value,
                AuthHubAccountModel.subject_id == user_id,
            )
            .values(password_hash=password_hash, updated_at=now)
        )
        if affected_row_count(auth_result) != 1:
            raise RuntimeError(_AUTH_ACCOUNT_INVARIANT_ERROR)
        user_result = await self.session.execute(
            update(ClientUserModel)
            .where(ClientUserModel.id == user_id)
            .values(
                failed_login_attempts=0,
                locked_until=None,
                updated_at=now,
            )
            .returning(ClientUserModel)
        )
        model = user_result.scalar_one_or_none()
        if model is None:
            raise RuntimeError("Locked Client user disappeared.")
        return _user_from_model(model)

    async def revoke_account_sessions(
        self,
        *,
        account_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int:
        user_ids = select(ClientUserModel.id).where(
            ClientUserModel.client_account_id == account_id
        )
        result = await self.session.execute(
            update(AuthSessionModel)
            .where(
                AuthSessionModel.contour == PortalContour.CLIENT_PANEL.value,
                AuthSessionModel.subject_id.in_(user_ids),
                AuthSessionModel.revoked_at.is_(None),
            )
            .values(revoked_at=now, revocation_reason=reason.value)
        )
        return affected_row_count(result)

    async def revoke_user_sessions(
        self,
        *,
        user_id: UUID,
        now: datetime,
        reason: SessionRevocationReason,
    ) -> int:
        result = await self.session.execute(
            update(AuthSessionModel)
            .where(
                AuthSessionModel.contour == PortalContour.CLIENT_PANEL.value,
                AuthSessionModel.subject_id == user_id,
                AuthSessionModel.revoked_at.is_(None),
            )
            .values(revoked_at=now, revocation_reason=reason.value)
        )
        return affected_row_count(result)


def _account_from_model(model: ClientAccountModel) -> ClientAccount:
    return ClientAccount(
        id=model.id,
        status=model.status,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _user_from_model(model: ClientUserModel) -> ClientUser:
    return ClientUser(
        id=model.id,
        client_account_id=model.client_account_id,
        email=model.email,
        email_normalized=model.email_normalized,
        role_code=model.role_code,
        status=model.status,
        failed_login_attempts=model.failed_login_attempts,
        locked_until=model.locked_until,
        last_login_at=model.last_login_at,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )

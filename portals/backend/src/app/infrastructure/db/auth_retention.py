from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, and_, delete, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.models.auth_session import AuthSessionModel
from app.infrastructure.db.models.email_outbox import EmailOutboxMessageModel
from app.modules.admin.infrastructure.db.models import (
    AdminTOTPEnrollmentModel,
    AdminTOTPLoginChallengeModel,
)
from app.modules.auth_hub.infrastructure.db.models import (
    AuthHubPasswordSetupTokenModel,
)
from app.modules.client_iam.infrastructure.db.models import (
    ClientTOTPEnrollmentModel,
    ClientTOTPLoginChallengeModel,
)


@dataclass(frozen=True)
class AuthRetentionCounts:
    auth_sessions: int = 0
    password_tokens: int = 0
    admin_totp_enrollments: int = 0
    admin_totp_challenges: int = 0
    client_totp_enrollments: int = 0
    client_totp_challenges: int = 0

    @property
    def total(self) -> int:
        return sum(self.as_dict().values())

    def as_dict(self) -> dict[str, int]:
        return {
            "auth_sessions": self.auth_sessions,
            "password_tokens": self.password_tokens,
            "admin_totp_enrollments": self.admin_totp_enrollments,
            "admin_totp_challenges": self.admin_totp_challenges,
            "client_totp_enrollments": self.client_totp_enrollments,
            "client_totp_challenges": self.client_totp_challenges,
        }

    def plus(self, other: AuthRetentionCounts) -> AuthRetentionCounts:
        return AuthRetentionCounts(
            **{
                key: value + other.as_dict()[key]
                for key, value in self.as_dict().items()
            }
        )


class SQLAlchemyAuthRetentionRepository:
    """Bounded deletion of terminal authentication records only."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def database_now(self) -> datetime:
        value = await self.session.scalar(select(func.now()))
        if value is None:
            raise RuntimeError("Database clock is unavailable.")
        return value

    async def count_eligible(self, *, cutoff: datetime) -> AuthRetentionCounts:
        values: dict[str, int] = {}
        for key, _model, eligible_ids in _retention_targets(cutoff):
            values[key] = int(
                await self.session.scalar(
                    select(func.count()).select_from(eligible_ids.subquery())
                )
                or 0
            )
        return AuthRetentionCounts(**values)

    async def prune_batch(
        self,
        *,
        cutoff: datetime,
        batch_size: int,
    ) -> AuthRetentionCounts:
        values: dict[str, int] = {}
        for key, model, eligible_ids in _retention_targets(cutoff):
            locked_ids = (
                eligible_ids.order_by(model.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
            result = await self.session.execute(
                delete(model)
                .where(model.id.in_(locked_ids))
                .returning(model.id)
            )
            values[key] = len(result.scalars().all())
        return AuthRetentionCounts(**values)


def _retention_targets(
    cutoff: datetime,
) -> tuple[tuple[str, Any, Select[tuple[Any]]], ...]:
    nonterminal_delivery_exists = select(EmailOutboxMessageModel.id).where(
        EmailOutboxMessageModel.password_token_id
        == AuthHubPasswordSetupTokenModel.id,
        EmailOutboxMessageModel.status.not_in(("sent", "dead_letter")),
    )
    return (
        (
            "auth_sessions",
            AuthSessionModel,
            select(AuthSessionModel.id).where(
                or_(
                    AuthSessionModel.expires_at <= cutoff,
                    and_(
                        AuthSessionModel.revoked_at.is_not(None),
                        AuthSessionModel.revoked_at <= cutoff,
                    ),
                )
            ),
        ),
        (
            "password_tokens",
            AuthHubPasswordSetupTokenModel,
            select(AuthHubPasswordSetupTokenModel.id).where(
                or_(
                    AuthHubPasswordSetupTokenModel.expires_at <= cutoff,
                    and_(
                        AuthHubPasswordSetupTokenModel.consumed_at.is_not(None),
                        AuthHubPasswordSetupTokenModel.consumed_at <= cutoff,
                    ),
                ),
                not_(nonterminal_delivery_exists.exists()),
            ),
        ),
        (
            "admin_totp_enrollments",
            AdminTOTPEnrollmentModel,
            select(AdminTOTPEnrollmentModel.id).where(
                or_(
                    AdminTOTPEnrollmentModel.expires_at <= cutoff,
                    and_(
                        AdminTOTPEnrollmentModel.confirmed_at.is_not(None),
                        AdminTOTPEnrollmentModel.confirmed_at <= cutoff,
                    ),
                )
            ),
        ),
        (
            "admin_totp_challenges",
            AdminTOTPLoginChallengeModel,
            select(AdminTOTPLoginChallengeModel.id).where(
                or_(
                    AdminTOTPLoginChallengeModel.expires_at <= cutoff,
                    AdminTOTPLoginChallengeModel.consumed_at <= cutoff,
                    AdminTOTPLoginChallengeModel.invalidated_at <= cutoff,
                )
            ),
        ),
        (
            "client_totp_enrollments",
            ClientTOTPEnrollmentModel,
            select(ClientTOTPEnrollmentModel.id).where(
                or_(
                    ClientTOTPEnrollmentModel.expires_at <= cutoff,
                    ClientTOTPEnrollmentModel.confirmed_at <= cutoff,
                    ClientTOTPEnrollmentModel.invalidated_at <= cutoff,
                )
            ),
        ),
        (
            "client_totp_challenges",
            ClientTOTPLoginChallengeModel,
            select(ClientTOTPLoginChallengeModel.id).where(
                or_(
                    ClientTOTPLoginChallengeModel.expires_at <= cutoff,
                    ClientTOTPLoginChallengeModel.consumed_at <= cutoff,
                    ClientTOTPLoginChallengeModel.invalidated_at <= cutoff,
                )
            ),
        ),
    )

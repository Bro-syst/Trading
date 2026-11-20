from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.security.contours import PortalContour
from app.modules.auth_hub.application.service import AuthHubAccount
from app.modules.auth_hub.infrastructure.db.models import AuthHubAccountModel


class SQLAlchemyAuthHubRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_account_by_email_and_contour(
        self,
        *,
        email_normalized: str,
        contour: PortalContour,
    ) -> AuthHubAccount | None:
        result = await self.session.execute(
            select(AuthHubAccountModel).where(
                AuthHubAccountModel.email_normalized == email_normalized,
                AuthHubAccountModel.contour == contour.value,
            )
        )
        model = result.scalar_one_or_none()
        return _account_from_model(model) if model else None


def _account_from_model(model: AuthHubAccountModel) -> AuthHubAccount:
    return AuthHubAccount(
        id=model.id,
        email=model.email,
        email_normalized=model.email_normalized,
        contour=PortalContour(model.contour),
        subject_id=model.subject_id,
        password_hash=model.password_hash,
        status=model.status,
    )

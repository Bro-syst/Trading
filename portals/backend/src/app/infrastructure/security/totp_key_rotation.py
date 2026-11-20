from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.security.secret_protector import SecretProtector
from app.modules.admin.infrastructure.db.models import (
    AdminTOTPEnrollmentModel,
    AdminUserModel,
)
from app.modules.client_iam.infrastructure.db.models import (
    ClientTOTPEnrollmentModel,
    ClientUserModel,
)


@dataclass(frozen=True)
class TOTPSecretTableRotation:
    table_name: str
    scanned: int
    rotated: int


@dataclass(frozen=True)
class TOTPSecretRotationResult:
    tables: tuple[TOTPSecretTableRotation, ...]

    @property
    def scanned(self) -> int:
        return sum(table.scanned for table in self.tables)

    @property
    def rotated(self) -> int:
        return sum(table.rotated for table in self.tables)


class TOTPSecretKeyRotationService:
    """Commit-free cross-contour TOTP key inspection and rotation."""

    _locations = (
        (AdminUserModel, "totp_secret"),
        (AdminTOTPEnrollmentModel, "secret"),
        (ClientUserModel, "totp_secret"),
        (ClientTOTPEnrollmentModel, "secret"),
    )

    def __init__(self, session: AsyncSession, protector: SecretProtector) -> None:
        self.session = session
        self.protector = protector

    async def inspect(self) -> TOTPSecretRotationResult:
        return await self._scan(apply=False)

    async def rotate(self) -> TOTPSecretRotationResult:
        return await self._scan(apply=True)

    async def _scan(self, *, apply: bool) -> TOTPSecretRotationResult:
        table_results: list[TOTPSecretTableRotation] = []
        for model_type, attribute_name in self._locations:
            protected_attribute = getattr(model_type, attribute_name)
            statement = (
                select(model_type)
                .where(protected_attribute.is_not(None))
                .order_by(model_type.id)
            )
            if apply:
                statement = statement.with_for_update()
            models = (await self.session.scalars(statement)).all()
            rotated = 0
            for model in models:
                protected = getattr(model, attribute_name)
                if not isinstance(protected, str):
                    raise RuntimeError("TOTP secret persistence invariant is broken.")
                self.protector.reveal(protected)
                if self.protector.needs_rotation(protected):
                    rotated += 1
                    if apply:
                        setattr(model, attribute_name, self.protector.rotate(protected))
            table_results.append(
                TOTPSecretTableRotation(
                    table_name=model_type.__tablename__,
                    scanned=len(models),
                    rotated=rotated,
                )
            )
        if apply:
            await self.session.flush()
        return TOTPSecretRotationResult(tables=tuple(table_results))

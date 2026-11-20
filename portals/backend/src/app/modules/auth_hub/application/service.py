from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.common.api_errors import APIError
from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.password_hasher import ScryptPasswordHasher

_DUMMY_PASSWORD_HASH = (
    "scrypt$16384$8$1$cj4NbzzykZN8DuduY1JxCw==$"
    "VIC-f_LEMZ7FHtYUSMGFFIcVdygPtmYDy1AD4eDHQeZfI-3O619P2oUNodnLnghnMRUZuIoNL7QPL9uB8ydpVg=="
)


@dataclass(frozen=True)
class AuthHubAccount:
    id: UUID
    email: str
    email_normalized: str
    contour: PortalContour
    subject_id: UUID
    password_hash: str | None = field(repr=False)
    status: str


@dataclass(frozen=True)
class AuthHubTokenRecord:
    id: UUID
    token_hash: str = field(repr=False)
    contour: PortalContour
    subject_id: UUID
    email: str = field(repr=False)
    expires_at: datetime
    consumed_at: datetime | None
    purpose: str = "setup"


@dataclass(frozen=True)
class ConsumedHandoff:
    target_contour: PortalContour
    subject_id: UUID
    email: str = field(repr=False)


class AuthHubRepository(Protocol):
    async def get_account_by_email_and_contour(
        self,
        *,
        email_normalized: str,
        contour: PortalContour,
    ) -> AuthHubAccount | None: ...


class AuthHubService:
    def __init__(
        self,
        *,
        settings: Settings,
        repository: AuthHubRepository,
        password_hasher: ScryptPasswordHasher | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.password_hasher = password_hasher or ScryptPasswordHasher()

    async def authenticate_for_contour(
        self,
        *,
        email: str,
        password: str,
        expected_contour: PortalContour,
    ) -> ConsumedHandoff:
        if not isinstance(expected_contour, PortalContour):
            raise APIError(
                status_code=400,
                code="unsupported_portal_contour",
                message="Portal contour is unsupported.",
            )

        email_normalized = normalize_email(email)
        account = await self.repository.get_account_by_email_and_contour(
            email_normalized=email_normalized,
            contour=expected_contour,
        )
        password_hash = (
            account.password_hash
            if account is not None and account.password_hash
            else _DUMMY_PASSWORD_HASH
        )
        password_matches = self.password_hasher.verify(password, password_hash)
        if password_matches and account is not None and account.status == "active":
            return ConsumedHandoff(
                target_contour=account.contour,
                subject_id=account.subject_id,
                email=account.email,
            )
        if password_matches:
            raise APIError(status_code=403, code="account_inactive", message="Account is inactive.")
        raise APIError(status_code=401, code="invalid_credentials", message="Invalid credentials.")


def normalize_email(value: str) -> str:
    return value.strip().lower()


def mask_email(value: str) -> str:
    email = value.strip()
    local, separator, domain = email.partition("@")
    if not separator:
        return "***"
    if not local:
        return f"***@{domain}"
    return f"{local[0]}***@{domain}"

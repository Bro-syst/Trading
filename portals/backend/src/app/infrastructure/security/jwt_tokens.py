from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import jwt
from jwt import InvalidTokenError

from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour


class AccessTokenError(ValueError):
    pass


@dataclass(frozen=True)
class AccessTokenClaims:
    subject_id: UUID
    session_id: UUID
    contour: PortalContour
    expires_at: datetime
    issued_at: datetime
    jwt_id: str


class AccessTokenService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def issue(
        self,
        *,
        contour: PortalContour,
        subject_id: UUID,
        session_id: UUID,
        now: datetime | None = None,
    ) -> str:
        audience = self._audience_for(contour)
        issued_at = now or datetime.now(UTC)
        expires_at = issued_at + timedelta(seconds=self.settings.access_token_ttl_seconds)
        payload: dict[str, Any] = {
            "sub": str(subject_id),
            "sid": str(session_id),
            "contour": contour.value,
            "typ": "access",
            "jti": str(uuid4()),
            "iss": self.settings.jwt_issuer,
            "aud": audience,
            "iat": issued_at,
            "nbf": issued_at,
            "exp": expires_at,
        }
        return jwt.encode(
            payload,
            self.settings.jwt_secret_key,
            algorithm=self.settings.jwt_algorithm,
        )

    def decode(self, token: str, *, expected_contour: PortalContour) -> AccessTokenClaims:
        try:
            payload = jwt.decode(
                token,
                self.settings.jwt_secret_key,
                algorithms=[self.settings.jwt_algorithm],
                audience=self._audience_for(expected_contour),
                issuer=self.settings.jwt_issuer,
            )
            if payload.get("typ") != "access":
                raise AccessTokenError("JWT type is not access.")
            contour = PortalContour(str(payload["contour"]))
            if contour != expected_contour:
                raise AccessTokenError("JWT contour does not match expected contour.")
            return AccessTokenClaims(
                subject_id=UUID(str(payload["sub"])),
                session_id=UUID(str(payload["sid"])),
                contour=contour,
                expires_at=datetime.fromtimestamp(int(payload["exp"]), UTC),
                issued_at=datetime.fromtimestamp(int(payload["iat"]), UTC),
                jwt_id=str(payload["jti"]),
            )
        except (InvalidTokenError, KeyError, ValueError) as exc:
            raise AccessTokenError("Invalid access token.") from exc

    def _audience_for(self, contour: PortalContour) -> str:
        if not isinstance(contour, PortalContour):
            raise AccessTokenError(f"Unsupported contour: {contour}")
        if contour == PortalContour.ADMIN_PANEL:
            return self.settings.admin_jwt_audience
        if contour == PortalContour.CLIENT_PANEL:
            return self.settings.client_jwt_audience
        raise AccessTokenError(f"Unsupported contour: {contour}")

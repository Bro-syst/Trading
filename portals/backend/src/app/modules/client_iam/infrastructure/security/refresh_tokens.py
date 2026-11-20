from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass, field
from uuid import UUID

from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.opaque_tokens import OpaqueTokenService

_TOKEN_VERSION = "spcr1"


class RefreshTokenLocatorError(ValueError):
    """The refresh token does not contain an authentic locator."""


@dataclass(frozen=True)
class IssuedRefreshToken:
    raw: str = field(repr=False)
    token_hash: str = field(repr=False)
    session_id: UUID


class RefreshTokenService:
    """Issue opaque verifiers with an authenticated session-family locator."""

    def __init__(
        self,
        settings: Settings,
        *,
        opaque_tokens: OpaqueTokenService | None = None,
    ) -> None:
        self._key = settings.jwt_secret_key.encode("utf-8")
        self._opaque_tokens = opaque_tokens or OpaqueTokenService()

    def issue(
        self,
        *,
        contour: PortalContour,
        session_id: UUID,
    ) -> IssuedRefreshToken:
        verifier = self._opaque_tokens.generate().raw
        locator = _encode(session_id.bytes)
        signed = f"{_TOKEN_VERSION}.{contour.value}.{locator}.{verifier}"
        signature = _encode(hmac.new(self._key, signed.encode("utf-8"), hashlib.sha256).digest())
        raw = f"{signed}.{signature}"
        return IssuedRefreshToken(
            raw=raw,
            token_hash=self._opaque_tokens.hash(raw),
            session_id=session_id,
        )

    def locate(self, token: str, *, expected_contour: PortalContour) -> UUID:
        try:
            version, contour, locator, verifier, signature = token.split(".")
            if version != _TOKEN_VERSION or contour != expected_contour.value or not verifier:
                raise RefreshTokenLocatorError("Invalid refresh token locator.")
            signed = f"{version}.{contour}.{locator}.{verifier}"
            expected_signature = _encode(
                hmac.new(self._key, signed.encode("utf-8"), hashlib.sha256).digest()
            )
            if not hmac.compare_digest(signature, expected_signature):
                raise RefreshTokenLocatorError("Invalid refresh token locator.")
            raw_locator = _decode(locator)
            if len(raw_locator) != 16:
                raise RefreshTokenLocatorError("Invalid refresh token locator.")
            return UUID(bytes=raw_locator)
        except (TypeError, ValueError) as exc:
            if isinstance(exc, RefreshTokenLocatorError):
                raise
            raise RefreshTokenLocatorError("Invalid refresh token locator.") from exc


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))

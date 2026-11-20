from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from app.infrastructure.security.opaque_tokens import OpaqueTokenService


@dataclass(frozen=True)
class RefreshSessionState:
    id: UUID
    refresh_token_hash: str
    token_version: int
    revoked_at: datetime | None = None
    reuse_detected_at: datetime | None = None


@dataclass(frozen=True)
class RefreshRotationResult:
    accepted: bool
    reuse_detected: bool
    new_refresh_token_hash: str | None
    new_token_version: int
    revoke_session: bool


class RefreshTokenRotator:
    def __init__(self, token_service: OpaqueTokenService | None = None) -> None:
        self.token_service = token_service or OpaqueTokenService()

    def rotate(
        self,
        *,
        session: RefreshSessionState,
        presented_refresh_token: str,
        replacement_refresh_token: str,
        now: datetime | None = None,
    ) -> RefreshRotationResult:
        _ = now or datetime.now(UTC)
        if session.revoked_at is not None or session.reuse_detected_at is not None:
            return RefreshRotationResult(
                accepted=False,
                reuse_detected=True,
                new_refresh_token_hash=None,
                new_token_version=session.token_version,
                revoke_session=True,
            )

        if not self.token_service.verify(
            presented_refresh_token,
            session.refresh_token_hash,
        ):
            return RefreshRotationResult(
                accepted=False,
                reuse_detected=True,
                new_refresh_token_hash=None,
                new_token_version=session.token_version,
                revoke_session=True,
            )

        return RefreshRotationResult(
            accepted=True,
            reuse_detected=False,
            new_refresh_token_hash=self.token_service.hash(replacement_refresh_token),
            new_token_version=session.token_version + 1,
            revoke_session=False,
        )

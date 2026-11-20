from datetime import UTC, datetime
from uuid import uuid4

from app.infrastructure.security.opaque_tokens import OpaqueTokenService
from app.infrastructure.security.password_hasher import ScryptPasswordHasher
from app.infrastructure.security.refresh_rotation import RefreshSessionState, RefreshTokenRotator


def test_password_hash_verifies_without_storing_raw_password() -> None:
    hasher = ScryptPasswordHasher(n=2**12)

    hashed = hasher.hash("correct horse battery staple")

    assert "correct horse" not in hashed
    assert hasher.verify("correct horse battery staple", hashed)
    assert not hasher.verify("wrong password", hashed)
    assert not hasher.verify("correct horse battery staple", "not-a-valid-hash")


def test_opaque_tokens_are_verified_by_hash_only() -> None:
    token_service = OpaqueTokenService(token_bytes=32)

    generated = token_service.generate()

    assert generated.raw not in generated.token_hash
    assert len(generated.token_hash) == 64
    assert token_service.verify(generated.raw, generated.token_hash)
    assert not token_service.verify("different-token", generated.token_hash)


def test_refresh_rotation_replaces_hash_on_success() -> None:
    token_service = OpaqueTokenService()
    old_token = token_service.generate()
    session = RefreshSessionState(
        id=uuid4(),
        refresh_token_hash=old_token.token_hash,
        token_version=3,
    )

    result = RefreshTokenRotator(token_service).rotate(
        session=session,
        presented_refresh_token=old_token.raw,
        replacement_refresh_token="new-refresh-token",
    )

    assert result.accepted
    assert not result.reuse_detected
    assert result.new_token_version == 4
    assert result.new_refresh_token_hash == token_service.hash("new-refresh-token")
    assert result.new_refresh_token_hash != old_token.token_hash


def test_refresh_rotation_flags_reuse_on_hash_mismatch() -> None:
    token_service = OpaqueTokenService()
    session = RefreshSessionState(
        id=uuid4(),
        refresh_token_hash=token_service.hash("current-token"),
        token_version=1,
    )

    result = RefreshTokenRotator(token_service).rotate(
        session=session,
        presented_refresh_token="stolen-or-stale-token",
        replacement_refresh_token="replacement",
    )

    assert not result.accepted
    assert result.reuse_detected
    assert result.revoke_session
    assert result.new_refresh_token_hash is None


def test_refresh_rotation_flags_already_revoked_or_reused_session() -> None:
    token_service = OpaqueTokenService()
    session = RefreshSessionState(
        id=uuid4(),
        refresh_token_hash=token_service.hash("current-token"),
        token_version=2,
        revoked_at=datetime.now(UTC),
    )

    result = RefreshTokenRotator(token_service).rotate(
        session=session,
        presented_refresh_token="current-token",
        replacement_refresh_token="replacement",
    )

    assert not result.accepted
    assert result.reuse_detected
    assert result.revoke_session
    assert result.new_token_version == 2

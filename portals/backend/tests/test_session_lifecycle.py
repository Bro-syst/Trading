from datetime import UTC, datetime, timedelta

from app.infrastructure.security.session_lifecycle import (
    SessionRevocationReason,
    next_idle_expiry,
    session_is_expired,
)

NOW = datetime(2026, 8, 28, tzinfo=UTC)


def test_idle_expiry_is_sliding_but_never_exceeds_absolute_expiry() -> None:
    absolute = NOW + timedelta(hours=8)
    assert next_idle_expiry(
        now=NOW,
        absolute_expires_at=absolute,
        idle_timeout_seconds=3_600,
    ) == NOW + timedelta(hours=1)
    assert next_idle_expiry(
        now=NOW + timedelta(hours=7, minutes=30),
        absolute_expires_at=absolute,
        idle_timeout_seconds=3_600,
    ) == absolute


def test_session_expiry_treats_absolute_and_idle_boundaries_as_terminal() -> None:
    assert not session_is_expired(
        absolute_expires_at=NOW + timedelta(hours=2),
        idle_expires_at=NOW + timedelta(hours=1),
        now=NOW,
    )
    assert session_is_expired(
        absolute_expires_at=NOW,
        idle_expires_at=NOW + timedelta(hours=1),
        now=NOW,
    )
    assert session_is_expired(
        absolute_expires_at=NOW + timedelta(hours=2),
        idle_expires_at=NOW,
        now=NOW,
    )


def test_revocation_reasons_are_bounded_stable_machine_codes() -> None:
    values = [reason.value for reason in SessionRevocationReason]
    assert len(values) == len(set(values))
    assert all(value and len(value) <= 64 for value in values)
    assert all(value.replace("_", "").isalnum() for value in values)

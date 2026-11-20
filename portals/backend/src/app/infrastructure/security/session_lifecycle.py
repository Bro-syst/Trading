from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum


class SessionRevocationReason(StrEnum):
    LOGOUT = "logout"
    LOGOUT_ALL = "logout_all"
    MANUAL_REVOKE = "manual_revoke"
    PASSWORD_REPLACED = "password_replaced"
    IDENTITY_BLOCKED = "identity_blocked"
    IDENTITY_ARCHIVED = "identity_archived"
    ACCOUNT_BLOCKED = "account_blocked"
    ACCOUNT_ARCHIVED = "account_archived"
    TOTP_RESET = "totp_reset"
    REFRESH_REUSE = "refresh_reuse"


def next_idle_expiry(
    *,
    now: datetime,
    absolute_expires_at: datetime,
    idle_timeout_seconds: int,
) -> datetime:
    return min(
        absolute_expires_at,
        now + timedelta(seconds=idle_timeout_seconds),
    )


def session_is_expired(
    *,
    absolute_expires_at: datetime,
    idle_expires_at: datetime,
    now: datetime,
) -> bool:
    return absolute_expires_at <= now or idle_expires_at <= now

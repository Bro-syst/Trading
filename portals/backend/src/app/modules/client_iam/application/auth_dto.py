from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class ClientAuthIdentity:
    user_id: UUID
    client_account_id: UUID
    email: str
    email_normalized: str
    role_code: str
    user_status: str
    account_status: str
    failed_login_attempts: int
    locked_until: datetime | None
    password_hash: str | None = field(repr=False)
    auth_status: str
    totp_enabled: bool = False


@dataclass(frozen=True)
class ClientAuthSession:
    id: UUID
    subject_id: UUID
    refresh_token_hash: str = field(repr=False)
    csrf_token_hash: str = field(repr=False)
    token_version: int
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_seen_at: datetime | None = None
    idle_expires_at: datetime | None = None
    revocation_reason: str | None = None
    rotated_at: datetime | None = None
    reuse_detected_at: datetime | None = None


@dataclass(frozen=True)
class IssuedClientSession:
    identity: ClientAuthIdentity
    session: ClientAuthSession
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    csrf_token: str = field(repr=False)


@dataclass(frozen=True)
class ClientTOTPRequired:
    auth_state: str
    challenge_token: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True)
class ClientPrincipal:
    identity: ClientAuthIdentity
    session: ClientAuthSession

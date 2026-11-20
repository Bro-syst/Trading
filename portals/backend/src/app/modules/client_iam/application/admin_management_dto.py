from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class AdminClientAccount:
    id: UUID
    status: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class AdminClientUser:
    id: UUID
    client_account_id: UUID
    email: str
    role_code: str
    status: str
    totp_enabled: bool
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class PagedClientAccounts:
    items: list[AdminClientAccount]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True)
class PagedClientUsers:
    items: list[AdminClientUser]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True)
class CreateAdminClientAccountCommand:
    actor_id: UUID
    idempotency_key: str | None = field(repr=False)
    email: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class AddAdminClientUserCommand:
    actor_id: UUID
    client_account_id: UUID
    idempotency_key: str | None = field(repr=False)
    email: str
    password: str = field(repr=False)
    role_code: str


@dataclass(frozen=True)
class ReplaceAdminClientPasswordCommand:
    actor_id: UUID
    client_user_id: UUID
    new_password: str = field(repr=False)


@dataclass(frozen=True)
class CreatedAdminClientAccount:
    account: AdminClientAccount
    primary_user: AdminClientUser


@dataclass(frozen=True)
class CreatedAdminClientUser:
    user: AdminClientUser


@dataclass(frozen=True)
class AdminClientLifecycleResult:
    target_type: str
    id: UUID
    status: str
    revoked_sessions: int


@dataclass(frozen=True)
class AdminClientPasswordReplacementResult:
    target_type: str
    id: UUID
    result: str
    revoked_sessions: int


@dataclass(frozen=True)
class AdminClientIdempotencyRecord:
    id: UUID
    admin_actor_id: UUID
    operation_code: str
    idempotency_key_hash: str = field(repr=False)
    request_fingerprint: str = field(repr=False)
    success_http_status: int
    response_json: dict[str, object] = field(repr=False)
    created_at: datetime
    expires_at: datetime

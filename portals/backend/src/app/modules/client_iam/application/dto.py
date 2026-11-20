from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True)
class ClientAccount:
    id: UUID
    status: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class ClientUser:
    id: UUID
    client_account_id: UUID
    email: str
    email_normalized: str
    role_code: str
    status: str
    failed_login_attempts: int
    locked_until: datetime | None
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class OperatorContext:
    env: str
    correlation_id: str


@dataclass(frozen=True)
class CreateClientAccountCommand:
    email: str
    password: str = field(repr=False)
    context: OperatorContext


@dataclass(frozen=True)
class AddClientUserCommand:
    client_account_id: UUID
    email: str
    role_code: str
    password: str = field(repr=False)
    context: OperatorContext


@dataclass(frozen=True)
class ReplaceClientPasswordCommand:
    client_user_id: UUID
    password: str = field(repr=False)
    context: OperatorContext


@dataclass(frozen=True)
class ClientAccountBootstrap:
    account: ClientAccount
    first_user: ClientUser


@dataclass(frozen=True)
class LifecycleResult:
    target_id: UUID
    status: str
    revoked_sessions: int
    changed: bool


@dataclass(frozen=True)
class PasswordReplacementResult:
    user: ClientUser
    revoked_sessions: int


@dataclass(frozen=True)
class SessionRevocationResult:
    target_id: UUID
    revoked_sessions: int

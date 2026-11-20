from __future__ import annotations

from dataclasses import dataclass, field

from app.modules.admin.application.service import AdminUser


@dataclass(frozen=True)
class OperatorContext:
    environment: str
    correlation_id: str
    actor_ref: str


@dataclass(frozen=True)
class CreatePlatformAdminCommand:
    email: str
    password: str = field(repr=False)
    role: str
    context: OperatorContext


@dataclass(frozen=True)
class ReplacePlatformAdminPasswordCommand:
    email: str
    password: str = field(repr=False)
    context: OperatorContext


@dataclass(frozen=True)
class PlatformAdminPasswordReplacement:
    admin: AdminUser
    revoked_sessions: int


@dataclass(frozen=True)
class PlatformAdminLifecycleResult:
    admin: AdminUser
    previous_status: str
    revoked_sessions: int
    changed: bool


@dataclass(frozen=True)
class PlatformAdminSessionRevocation:
    admin: AdminUser
    revoked_sessions: int


@dataclass(frozen=True)
class PlatformAdminTOTPReset:
    admin: AdminUser
    removed_enrollments: int
    invalidated_challenges: int
    revoked_sessions: int

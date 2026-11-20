from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID


@dataclass(frozen=True)
class ClientTOTPDisabledState:
    status: Literal["disabled"] = field(default="disabled", init=False)
    enrollment_id: None = field(default=None, init=False)
    expires_at: None = field(default=None, init=False)
    issuer: None = field(default=None, init=False)
    account_label: None = field(default=None, init=False)
    otpauth_uri: None = field(default=None, init=False, repr=False)
    manual_setup_key: None = field(default=None, init=False, repr=False)


@dataclass(frozen=True)
class ClientTOTPEnabledState:
    status: Literal["enabled"] = field(default="enabled", init=False)
    enrollment_id: None = field(default=None, init=False)
    expires_at: None = field(default=None, init=False)
    issuer: None = field(default=None, init=False)
    account_label: None = field(default=None, init=False)
    otpauth_uri: None = field(default=None, init=False, repr=False)
    manual_setup_key: None = field(default=None, init=False, repr=False)


@dataclass(frozen=True)
class ClientTOTPPendingSummaryState:
    enrollment_id: UUID
    expires_at: datetime
    issuer: str
    account_label: str
    status: Literal["pending"] = field(default="pending", init=False)
    otpauth_uri: None = field(default=None, init=False, repr=False)
    manual_setup_key: None = field(default=None, init=False, repr=False)


@dataclass(frozen=True)
class ClientTOTPPendingProvisioningState:
    enrollment_id: UUID
    expires_at: datetime
    issuer: str
    account_label: str
    otpauth_uri: str = field(repr=False)
    manual_setup_key: str = field(repr=False)
    status: Literal["pending"] = field(default="pending", init=False)


type ClientTOTPState = (
    ClientTOTPDisabledState
    | ClientTOTPEnabledState
    | ClientTOTPPendingSummaryState
    | ClientTOTPPendingProvisioningState
)


@dataclass(frozen=True)
class ClientTOTPIdentity:
    user_id: UUID
    client_account_id: UUID
    email: str
    role_code: str
    user_status: str
    account_status: str
    auth_status: str
    totp_enabled: bool


@dataclass(frozen=True)
class ClientTOTPFactor:
    identity: ClientTOTPIdentity
    secret: str = field(repr=False)


@dataclass(frozen=True)
class ClientTOTPEnrollmentSummary:
    id: UUID
    client_user_id: UUID
    expires_at: datetime


@dataclass(frozen=True)
class ClientTOTPEnrollment:
    id: UUID
    client_user_id: UUID
    secret: str = field(repr=False)
    expires_at: datetime
    confirmed_at: datetime | None
    invalidated_at: datetime | None


@dataclass(frozen=True)
class ClientTOTPLoginChallenge:
    id: UUID
    client_user_id: UUID
    expires_at: datetime
    attempt_count: int
    max_attempts: int
    consumed_at: datetime | None
    invalidated_at: datetime | None
    identity: ClientTOTPIdentity


@dataclass(frozen=True)
class ClientTOTPOperatorResetResult:
    client_user_id: UUID
    revoked_sessions: int
    invalidated_enrollments: int
    invalidated_challenges: int

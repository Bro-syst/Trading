from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AdminLoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024, repr=False)


class AdminPayload(BaseModel):
    user_id: UUID
    email: str
    role: str
    permissions: list[str]
    auth_state: str
    last_login_at: datetime | None


class AdminAuthContextResponse(BaseModel):
    admin: AdminPayload
    auth_state: str
    csrf_cookie_name: str


class AdminTOTPRequiredResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auth_state: Literal["totp_required"]
    challenge_token: str = Field(repr=False)
    expires_at: datetime


class AdminTOTPVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_token: str = Field(min_length=16, max_length=4096, repr=False)
    code: str = Field(min_length=1, max_length=32, repr=False)


class AuthSessionPayload(BaseModel):
    id: UUID
    issued_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    idle_expires_at: datetime
    current: bool
    status: str
    revoked_at: datetime | None
    revocation_reason: str | None


class AuthSessionsResponse(BaseModel):
    sessions: list[AuthSessionPayload]


class LogoutAllResponse(BaseModel):
    status: str
    revoked_sessions: int


class RevokeSessionResponse(BaseModel):
    status: str
    revoked_sessions: int


class PasswordSetupConfirmRequest(BaseModel):
    token: str = Field(min_length=16, max_length=4096, repr=False)
    new_password: str = Field(max_length=1024, repr=False)


class PasswordSetupConfirmResponse(BaseModel):
    status: str


class PasswordResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class PasswordResetRequestResponse(BaseModel):
    status: str


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=16, max_length=4096, repr=False)
    new_password: str = Field(max_length=1024, repr=False)


class PasswordResetConfirmResponse(BaseModel):
    status: str
    revoked_sessions: int


class TOTPStatusResponse(BaseModel):
    status: str
    enrollment_id: UUID | None = None
    expires_at: datetime | None = None
    issuer: str | None = None
    account_label: str | None = None
    otpauth_uri: str | None = None
    manual_setup_key: str | None = None


class TOTPConfirmRequest(BaseModel):
    enrollment_id: UUID
    code: str = Field(min_length=6, max_length=8)


class TOTPDisableRequest(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class AdminListItemPayload(BaseModel):
    id: UUID
    email: str
    role: str
    status: str
    last_login_at: datetime | None


class AdminDetailPayload(AdminListItemPayload):
    created_at: datetime
    updated_at: datetime


class AdminListResponse(BaseModel):
    admins: list[AdminListItemPayload]


class AdminResponse(BaseModel):
    admin: AdminDetailPayload


class AdminLifecyclePayload(BaseModel):
    id: UUID
    email: str
    role: str
    status: str


class AdminLifecycleResponse(BaseModel):
    admin: AdminLifecyclePayload


class CreateAdminRequest(BaseModel):
    email: str
    password: str = Field(max_length=1024, repr=False)
    role: str | None = Field(default=None, max_length=64)


class AdminSessionsRevokedResponse(BaseModel):
    admin_id: UUID
    sessions_revoked: bool

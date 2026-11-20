from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, RootModel
from pydantic.json_schema import GetJsonSchemaHandler, JsonSchemaValue
from pydantic_core import CoreSchema


class ClientLoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024, repr=False)


class ClientUserPayload(BaseModel):
    user_id: UUID
    client_account_id: UUID
    email: str
    role_code: Literal["client_admin", "client_user"]
    auth_state: Literal["authenticated"]


class ClientAuthContextResponse(BaseModel):
    client_user: ClientUserPayload
    auth_state: Literal["authenticated"]
    csrf_cookie_name: str


class ClientAuthSessionPayload(BaseModel):
    id: UUID
    issued_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    idle_expires_at: datetime
    current: bool
    status: Literal["active", "revoked"]
    revoked_at: datetime | None
    revocation_reason: str | None


class ClientAuthSessionsResponse(BaseModel):
    sessions: list[ClientAuthSessionPayload]


class ClientLogoutResponse(BaseModel):
    status: Literal["logged_out"]


class ClientLogoutAllResponse(ClientLogoutResponse):
    revoked_sessions: int


class ClientRevokeSessionResponse(BaseModel):
    status: Literal["revoked"]
    revoked_sessions: int


class ClientPasswordSetupConfirmRequest(BaseModel):
    token: str = Field(min_length=16, max_length=4096, repr=False)
    new_password: str = Field(min_length=1, max_length=1024, repr=False)


class ClientPasswordSetupConfirmResponse(BaseModel):
    status: Literal["password_setup_completed"]


class ClientPasswordResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class ClientPasswordResetRequestResponse(BaseModel):
    status: Literal["password_reset_requested"]


class ClientPasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=16, max_length=4096, repr=False)
    new_password: str = Field(min_length=1, max_length=1024, repr=False)


class ClientPasswordResetConfirmResponse(BaseModel):
    status: Literal["password_reset_completed"]
    revoked_sessions: int


class _ClientTOTPStateVariant(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClientTOTPDisabledResponse(_ClientTOTPStateVariant):
    status: Literal["disabled"]
    enrollment_id: None
    expires_at: None
    issuer: None
    account_label: None
    otpauth_uri: None = Field(repr=False)
    manual_setup_key: None = Field(repr=False)


class ClientTOTPEnabledResponse(_ClientTOTPStateVariant):
    status: Literal["enabled"]
    enrollment_id: None
    expires_at: None
    issuer: None
    account_label: None
    otpauth_uri: None = Field(repr=False)
    manual_setup_key: None = Field(repr=False)


class ClientTOTPPendingSummaryResponse(_ClientTOTPStateVariant):
    status: Literal["pending"]
    enrollment_id: UUID
    expires_at: datetime
    issuer: str
    account_label: str
    otpauth_uri: None = Field(repr=False)
    manual_setup_key: None = Field(repr=False)


class ClientTOTPPendingProvisioningResponse(_ClientTOTPStateVariant):
    status: Literal["pending"]
    enrollment_id: UUID
    expires_at: datetime
    issuer: str
    account_label: str
    otpauth_uri: str = Field(repr=False)
    manual_setup_key: str = Field(repr=False)


class ClientTOTPStateResponse(
    RootModel[
        ClientTOTPDisabledResponse
        | ClientTOTPEnabledResponse
        | ClientTOTPPendingSummaryResponse
        | ClientTOTPPendingProvisioningResponse
    ]
):
    @classmethod
    def __get_pydantic_json_schema__(
        cls,
        core_schema: CoreSchema,
        handler: GetJsonSchemaHandler,
    ) -> JsonSchemaValue:
        schema = handler(core_schema)
        variants = schema.pop("anyOf", None)
        if variants is not None:
            schema["oneOf"] = variants
        return schema

    @property
    def status(self) -> Literal["disabled", "enabled", "pending"]:
        return self.root.status


class ClientTOTPStatusResponse(
    RootModel[
        ClientTOTPDisabledResponse
        | ClientTOTPEnabledResponse
        | ClientTOTPPendingSummaryResponse
    ]
):
    @classmethod
    def __get_pydantic_json_schema__(
        cls,
        core_schema: CoreSchema,
        handler: GetJsonSchemaHandler,
    ) -> JsonSchemaValue:
        schema = handler(core_schema)
        variants = schema.pop("anyOf", None)
        if variants is not None:
            schema["oneOf"] = variants
        return schema


class ClientTOTPConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enrollment_id: UUID
    code: str = Field(min_length=1, max_length=32, repr=False)


class ClientTOTPDisableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=32, repr=False)


class ClientTOTPRequiredResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auth_state: Literal["totp_required"]
    challenge_token: str = Field(repr=False)
    expires_at: datetime


class ClientTOTPVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_token: str = Field(min_length=16, max_length=4096, repr=False)
    code: str = Field(min_length=1, max_length=32, repr=False)

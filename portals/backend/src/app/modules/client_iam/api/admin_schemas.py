from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClientAccountPayload(_StrictModel):
    id: UUID
    status: Literal["active", "blocked", "archived"]
    created_at: datetime
    updated_at: datetime


class StaffUserPayload(_StrictModel):
    id: UUID
    email: str
    role_code: Literal["client_admin", "client_user"]
    status: Literal["active", "blocked", "archived"]
    totp_enabled: bool
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ClientUserPayload(StaffUserPayload):
    client_account_id: UUID


class PagedAccountsResponse(_StrictModel):
    items: list[ClientAccountPayload]
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=200)
    offset: int = Field(ge=0)


class PagedUsersResponse(_StrictModel):
    items: list[ClientUserPayload]
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=200)
    offset: int = Field(ge=0)


class PagedStaffResponse(_StrictModel):
    items: list[StaffUserPayload]
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=200)
    offset: int = Field(ge=0)


class CreateStaffRequest(_StrictModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024, repr=False)


class CreateClientAccountRequest(CreateStaffRequest):
    pass


class AddClientUserRequest(CreateStaffRequest):
    role_code: str = Field(min_length=1, max_length=64)


class ReplaceClientPasswordRequest(_StrictModel):
    new_password: str = Field(min_length=1, max_length=1024, repr=False)


class EmptyClientCommand(_StrictModel):
    pass


class CreateClientAccountResponse(_StrictModel):
    account: ClientAccountPayload
    primary_user: ClientUserPayload


class CreateStaffResponse(_StrictModel):
    user: StaffUserPayload


class CreateClientUserResponse(_StrictModel):
    user: ClientUserPayload


class ClientAccountResponse(_StrictModel):
    account: ClientAccountPayload


class ClientUserResponse(_StrictModel):
    user: ClientUserPayload


class LifecycleResultResponse(_StrictModel):
    target_type: Literal["client_account", "client_user"]
    id: UUID
    status: Literal["active", "blocked", "archived"]
    revoked_sessions: int = Field(ge=0)


class PasswordReplacementResultResponse(_StrictModel):
    target_type: Literal["client_user"]
    id: UUID
    result: Literal["password_replaced"]
    revoked_sessions: int = Field(ge=0)


class AdminClientCreationResponseValidator:
    """Fail-closed API schema adapter used before idempotency persistence."""

    def validate(
        self,
        *,
        operation_code: str,
        response: Mapping[str, object],
    ) -> dict[str, object]:
        if operation_code == "create_client_account":
            account_response = CreateClientAccountResponse.model_validate(response)
            return cast(dict[str, object], account_response.model_dump(mode="json"))
        if operation_code == "add_client_user":
            user_response = CreateClientUserResponse.model_validate(response)
            return cast(dict[str, object], user_response.model_dump(mode="json"))
        raise RuntimeError("Unknown Client management creation operation.")

from __future__ import annotations

import pytest

from app.modules.admin.api.schemas import (
    AdminLoginRequest,
    CreateAdminRequest,
    PasswordResetConfirmRequest,
    PasswordSetupConfirmRequest,
)


@pytest.mark.parametrize(
    ("request_type", "payload", "secret_markers"),
    [
        (
            AdminLoginRequest,
            {"email": "admin@example.test", "password": "login-secret-marker"},
            ("login-secret-marker",),
        ),
        (
            PasswordSetupConfirmRequest,
            {"token": "setup-token-secret-marker", "new_password": "short"},
            ("setup-token-secret-marker", "short"),
        ),
        (
            PasswordResetConfirmRequest,
            {"token": "reset-token-secret-marker", "new_password": "alllowercase1"},
            ("reset-token-secret-marker", "alllowercase1"),
        ),
        (
            CreateAdminRequest,
            {
                "email": "created@example.test",
                "password": "UPPERCASE1",
                "role": "admin",
            },
            ("UPPERCASE1",),
        ),
    ],
)
def test_request_secret_fields_are_excluded_from_repr(
    request_type,
    payload: dict[str, str],
    secret_markers: tuple[str, ...],
) -> None:
    request = request_type(**payload)
    rendered = repr(request)
    for marker in secret_markers:
        assert marker not in rendered


@pytest.mark.parametrize(
    "request_type",
    [PasswordSetupConfirmRequest, PasswordResetConfirmRequest, CreateAdminRequest],
)
def test_password_policy_invalid_composition_reaches_service_layer(request_type) -> None:
    payload = {"new_password": "short"}
    if request_type is CreateAdminRequest:
        payload = {"email": "created@example.test", "password": "short"}
    else:
        payload["token"] = "opaque-token-long-enough"

    request = request_type(**payload)
    password = (
        request.password
        if isinstance(request, CreateAdminRequest)
        else request.new_password
    )
    assert password == "short"

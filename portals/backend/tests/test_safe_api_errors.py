from __future__ import annotations

import logging
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.common.api_errors import REQUEST_ID_HEADER
from app.main import create_app
from app.modules.admin.api.dependencies import (
    get_admin_service,
    require_admin_csrf,
    require_current_admin,
)
from app.modules.client_iam.api.dependencies import get_client_auth_service

_SAFE_VALIDATION_ERROR = {
    "code": "validation_error",
    "message": "Request validation failed.",
}


def _client() -> TestClient:
    app = create_app()
    # Invalid payloads must be rejected before any application service is called.
    app.dependency_overrides[get_admin_service] = lambda: object()
    app.dependency_overrides[require_current_admin] = lambda: object()
    app.dependency_overrides[require_admin_csrf] = lambda: None
    app.dependency_overrides[get_client_auth_service] = lambda: object()
    return TestClient(app)


@pytest.mark.parametrize(
    ("path", "payload", "secret_markers"),
    [
        (
            "/api/admin/v1/auth/login",
            {
                "email": "admin@example.test",
                "password": {"raw": "ADMIN-LOGIN-PASSWORD"},
            },
            ("ADMIN-LOGIN-PASSWORD", "raw", "input"),
        ),
        (
            "/api/admin/v1/admins",
            {
                "email": "next@example.test",
                "password": {"token": "ADMIN-CREATE-SECRET"},
            },
            ("ADMIN-CREATE-SECRET", "token", "input"),
        ),
        (
            "/api/client/v1/auth/login",
            {
                "email": "client@example.test",
                "password": {"raw": "CLIENT-LOGIN-PASSWORD"},
            },
            ("CLIENT-LOGIN-PASSWORD", "raw", "input"),
        ),
    ],
)
def test_portal_validation_errors_never_echo_sensitive_input(
    path: str,
    payload: dict[str, object],
    secret_markers: tuple[str, ...],
) -> None:
    response = _client().post(path, json=payload)

    assert response.status_code == 422
    assert response.json() == _SAFE_VALIDATION_ERROR
    assert set(response.json()) == {"code", "message"}
    for marker in secret_markers:
        assert marker not in response.text


@pytest.mark.parametrize("prefix", ["/api/admin/v1", "/api/client/v1"])
def test_unhandled_portal_failures_are_safe_and_redacted(
    prefix: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app()

    async def fail_with_sensitive_exception() -> None:
        raise RuntimeError(
            "SELECT password, token FROM secrets; EXCEPTION-SECRET"
        )

    app.add_api_route(
        f"{prefix}/_test/unhandled",
        fail_with_sensitive_exception,
        methods=["POST"],
    )
    with caplog.at_level(logging.ERROR, logger="app.common.api_errors"):
        response = TestClient(app).post(
            f"{prefix}/_test/unhandled",
            headers={"Authorization": "Bearer RAW-HEADER-TOKEN"},
            json={"password": "RAW-BODY-PASSWORD", "token": "RAW-BODY-TOKEN"},
        )

    assert response.status_code == 500
    assert response.json() == {
        "code": "internal_error",
        "message": "An unexpected error occurred.",
    }
    for marker in (
        "SELECT",
        "password",
        "token",
        "secrets",
        "EXCEPTION-SECRET",
        "RAW-HEADER-TOKEN",
        "RAW-BODY-PASSWORD",
        "RAW-BODY-TOKEN",
        "RuntimeError",
    ):
        assert marker not in response.text
        assert marker not in caplog.text
    assert '"event":"http.request.unhandled_failure"' in caplog.text
    assert '"surface":' in caplog.text
    assert '"request_id":' in caplog.text


def test_valid_request_id_is_propagated_to_portal_error_and_exposed_by_cors() -> None:
    request_id = "c17d38c0-aefd-4ac7-bc43-7b4fcd40f15f"
    response = _client().post(
        "/api/client/v1/auth/login",
        headers={
            REQUEST_ID_HEADER: request_id,
            "Origin": "http://localhost:5174",
        },
        json={"email": "x"},
    )

    assert response.status_code == 422
    assert response.headers[REQUEST_ID_HEADER] == request_id
    assert response.headers["access-control-expose-headers"] == REQUEST_ID_HEADER


@pytest.mark.parametrize(
    "supplied",
    [
        None,
        "not-a-uuid",
        "C17D38C0-AEFD-4AC7-BC43-7B4FCD40F15F",
        "token-or-password-must-not-be-trusted",
    ],
)
def test_missing_or_invalid_request_id_is_replaced_with_canonical_uuid(
    supplied: str | None,
) -> None:
    headers = {} if supplied is None else {REQUEST_ID_HEADER: supplied}
    response = _client().post(
        "/api/admin/v1/auth/login",
        headers=headers,
        json={},
    )

    generated = response.headers[REQUEST_ID_HEADER]
    assert str(UUID(generated)) == generated
    assert generated != supplied
    assert supplied is None or supplied not in response.text


def test_request_id_does_not_change_health_response_contract() -> None:
    response = _client().get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "OTC Desk Backend",
        "version": "0.1.0",
    }
    response_request_id = response.headers[REQUEST_ID_HEADER]
    assert str(UUID(response_request_id)) == response_request_id

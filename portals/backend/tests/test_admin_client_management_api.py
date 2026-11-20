from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.infrastructure.config.settings import get_settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.jwt_tokens import AccessTokenService
from app.main import create_app
from app.modules.admin.api.dependencies import require_current_admin
from app.modules.client_iam.api.admin_dependencies import (
    get_admin_client_management_service,
)
from app.modules.client_iam.api.admin_schemas import (
    AdminClientCreationResponseValidator,
    CreateStaffRequest,
    ReplaceClientPasswordRequest,
)
from app.modules.client_iam.application.admin_management_dto import (
    AdminClientAccount,
    AdminClientLifecycleResult,
    AdminClientPasswordReplacementResult,
    AdminClientUser,
    CreatedAdminClientUser,
    PagedClientUsers,
)
from app.modules.client_iam.application.errors import ClientManagementError

NOW = datetime(2026, 8, 27, 15, 0, tzinfo=UTC)
ACTOR_ID = uuid4()
ACCOUNT_ID = uuid4()
USER_ID = uuid4()


def _account() -> AdminClientAccount:
    return AdminClientAccount(
        id=ACCOUNT_ID,
        status="active",
        created_at=NOW,
        updated_at=NOW,
    )


def _user() -> AdminClientUser:
    return AdminClientUser(
        id=USER_ID,
        client_account_id=ACCOUNT_ID,
        email="client@example.test",
        role_code="client_admin",
        status="active",
        totp_enabled=False,
        last_login_at=None,
        created_at=NOW,
        updated_at=NOW,
    )


class FakeAdminClientManagementService:
    def __init__(self, error_code: str | None = None, *, empty: bool = False) -> None:
        self.error_code = error_code
        self.empty = empty
        self.calls: list[tuple[str, object]] = []

    def _raise(self) -> None:
        if self.error_code:
            raise ClientManagementError(self.error_code)

    async def list_staff(self, *, limit, offset):
        self._raise()
        self.calls.append(("list_staff", (limit, offset)))
        return PagedClientUsers(
            [] if self.empty else [_user()],
            0 if self.empty else 1,
            limit,
            offset,
        )

    async def get_user(self, user_id):
        self._raise()
        self.calls.append(("get_user", user_id))
        return _user()

    async def add_staff(self, **kwargs):
        self._raise()
        self.calls.append(("add_staff", kwargs))
        return CreatedAdminClientUser(_user())

    async def transition_user(self, **kwargs):
        self._raise()
        self.calls.append(("transition_user", kwargs))
        return AdminClientLifecycleResult("client_user", USER_ID, "blocked", 2)

    async def revoke_user_sessions(self, **kwargs):
        self._raise()
        self.calls.append(("revoke_user_sessions", kwargs))
        return AdminClientLifecycleResult("client_user", USER_ID, "active", 2)

    async def reset_totp(self, **kwargs):
        self._raise()
        self.calls.append(("reset_totp", kwargs))
        return AdminClientLifecycleResult("client_user", USER_ID, "active", 2)

    async def replace_password(self, command):
        self._raise()
        self.calls.append(("replace_password", command))
        return AdminClientPasswordReplacementResult(
            "client_user",
            USER_ID,
            "password_replaced",
            2,
        )


def _client(service: FakeAdminClientManagementService) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_admin_client_management_service] = lambda: service
    app.dependency_overrides[require_current_admin] = lambda: SimpleNamespace(
        admin=SimpleNamespace(id=ACTOR_ID)
    )
    return TestClient(app)


def _csrf() -> dict[str, object]:
    return {
        "cookies": {"otc_admin_csrf": "csrf-value"},
        "headers": {
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": "csrf-value",
        },
    }


def test_staff_list_and_user_details_use_frozen_pagination_and_dtos() -> None:
    service = FakeAdminClientManagementService()
    client = _client(service)

    users = client.get("/api/admin/v1/staff?limit=10&offset=2")
    user = client.get(f"/api/admin/v1/client-users/{USER_ID}")

    assert users.status_code == user.status_code == 200
    detail = user.json()["user"]
    assert detail.pop("client_account_id") == str(ACCOUNT_ID)
    assert users.json()["items"][0] == detail
    assert users.json()["limit"] == 10
    assert users.json()["offset"] == 2
    assert user.json()["user"]["totp_enabled"] is False
    assert service.calls[0] == ("list_staff", (10, 2))


def test_staff_list_returns_frozen_empty_page() -> None:
    users = _client(FakeAdminClientManagementService(empty=True)).get("/api/admin/v1/staff")
    assert users.status_code == 200
    assert users.json() == {"items": [], "total": 0, "limit": 50, "offset": 0}


def test_staff_creation_requires_no_account_and_rejects_escalation_fields() -> None:
    service = FakeAdminClientManagementService()
    client = _client(service)
    security = _csrf()
    payload = CreateStaffRequest(email="client@example.test", password="StrongPass1")
    kwargs = {
        "headers": {**security["headers"], "Idempotency-Key": "staff-user-key1"},
        "cookies": security["cookies"],
    }

    response = client.post("/api/admin/v1/staff", json=payload.model_dump(), **kwargs)
    assert response.status_code == 201
    assert response.json()["user"]["id"] == str(USER_ID)
    assert "client_account_id" not in response.json()["user"]
    assert service.calls == [
        ("add_staff", {"actor_id": ACTOR_ID, "idempotency_key": "staff-user-key1",
                       "email": payload.email, "password": payload.password}),
    ]
    assert "StrongPass1" not in repr(payload)
    for field, value in (("client_account_id", str(ACCOUNT_ID)), ("role_code", "client_admin")):
        rejected = client.post(
            "/api/admin/v1/staff", json={**payload.model_dump(), field: value}, **kwargs
        )
        assert rejected.status_code == 422
    assert len(service.calls) == 1


def test_account_management_routes_are_unavailable() -> None:
    client = _client(FakeAdminClientManagementService())
    for route in (
        "/api/admin/v1/clients",
        f"/api/admin/v1/clients/{ACCOUNT_ID}",
        f"/api/admin/v1/clients/{ACCOUNT_ID}/users",
        f"/api/admin/v1/clients/{ACCOUNT_ID}/block",
        f"/api/admin/v1/clients/{ACCOUNT_ID}/unblock",
        f"/api/admin/v1/clients/{ACCOUNT_ID}/archive",
        f"/api/admin/v1/clients/{ACCOUNT_ID}/revoke-sessions",
    ):
        assert client.get(route).status_code == 404
        assert client.post(route, json={}).status_code == 404


@pytest.mark.parametrize(
    ("path", "expected_call", "expected_target"),
    [
        (f"/api/admin/v1/client-users/{USER_ID}/block", "transition_user", "client_user"),
        (f"/api/admin/v1/client-users/{USER_ID}/unblock", "transition_user", "client_user"),
        (f"/api/admin/v1/client-users/{USER_ID}/archive", "transition_user", "client_user"),
        (
            f"/api/admin/v1/client-users/{USER_ID}/revoke-sessions",
            "revoke_user_sessions",
            "client_user",
        ),
        (f"/api/admin/v1/client-users/{USER_ID}/reset-totp", "reset_totp", "client_user"),
    ],
)
def test_lifecycle_session_and_totp_routes_are_exact(
    path: str,
    expected_call: str,
    expected_target: str,
) -> None:
    service = FakeAdminClientManagementService()
    client = _client(service)
    security = _csrf()

    response = client.post(
        path,
        headers=security["headers"],
        cookies=security["cookies"],
        json={},
    )

    assert response.status_code == 200
    assert response.json()["target_type"] == expected_target
    assert response.json()["revoked_sessions"] >= 0
    assert service.calls[0][0] == expected_call


def test_password_replacement_is_explicit_and_secret_safe() -> None:
    service = FakeAdminClientManagementService()
    client = _client(service)
    security = _csrf()

    response = client.post(
        f"/api/admin/v1/client-users/{USER_ID}/password",
        headers=security["headers"],
        cookies=security["cookies"],
        json={"new_password": "ReplacementPass1"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "target_type": "client_user",
        "id": str(USER_ID),
        "result": "password_replaced",
        "revoked_sessions": 2,
    }
    command = service.calls[0][1]
    assert command.actor_id == ACTOR_ID
    assert "ReplacementPass1" not in repr(command)
    assert "ReplacementPass1" not in repr(
        ReplaceClientPasswordRequest(new_password="ReplacementPass1")
    )


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("idempotency_key_required", 400),
        ("idempotency_key_conflict", 409),
        ("client_account_not_found", 404),
        ("staff_workspace_unavailable", 503),
        ("client_user_not_found", 404),
        ("client_user_email_exists", 409),
        ("client_account_inactive", 400),
        ("client_invalid_role", 400),
        ("client_invalid_status_transition", 400),
        ("password_policy_failed", 400),
        ("validation_error", 422),
    ],
)
def test_all_management_errors_use_safe_frozen_envelope(code: str, status: int) -> None:
    client = _client(FakeAdminClientManagementService(error_code=code))

    response = client.get("/api/admin/v1/staff")

    assert response.status_code == status
    assert response.json()["code"] == code
    assert set(response.json()) == {"code", "message"}


@pytest.mark.parametrize(
    "path",
    [
        "/api/admin/v1/staff?limit=0",
        "/api/admin/v1/staff?limit=201",
        "/api/admin/v1/staff?offset=-1",
        "/api/admin/v1/client-users/not-a-uuid",
    ],
)
def test_s6_validation_errors_are_stable_without_changing_legacy_admin(path: str) -> None:
    response = _client(FakeAdminClientManagementService()).get(path)

    assert response.status_code == 422
    assert response.json() == {
        "code": "validation_error",
        "message": "Request validation failed.",
    }


def test_mutations_require_admin_csrf_and_same_origin() -> None:
    client = _client(FakeAdminClientManagementService())
    payload = {"email": "client@example.test", "password": "StrongPass1"}

    missing = client.post(
        "/api/admin/v1/staff",
        headers={"Idempotency-Key": "account-key-0001"},
        json=payload,
    )
    wrong_origin = client.post(
        "/api/admin/v1/staff",
        headers={
            "Idempotency-Key": "account-key-0001",
            "Origin": "http://localhost:5174",
            "X-CSRF-Token": "csrf-value",
        },
        cookies={"otc_admin_csrf": "csrf-value"},
        json=payload,
    )

    assert missing.status_code == wrong_origin.status_code == 403
    assert missing.json()["code"] == wrong_origin.json()["code"] == "csrf_failed"


def test_anonymous_and_client_contour_tokens_cannot_authenticate_s6() -> None:
    settings = get_settings()
    client = TestClient(create_app())
    client_access = AccessTokenService(settings).issue(
        contour=PortalContour.CLIENT_PANEL,
        subject_id=uuid4(),
        session_id=uuid4(),
        now=NOW,
    )

    anonymous = client.get("/api/admin/v1/staff")
    client_cookie = client.get(
        "/api/admin/v1/staff",
        cookies={settings.client_access_cookie_name: client_access},
    )
    wrong_contour_in_admin_cookie = client.get(
        "/api/admin/v1/staff",
        cookies={settings.admin_access_cookie_name: client_access},
    )

    assert anonymous.status_code == client_cookie.status_code == 401
    assert anonymous.json()["code"] == client_cookie.json()["code"] == "admin_session_missing"
    assert wrong_contour_in_admin_cookie.status_code == 401
    assert wrong_contour_in_admin_cookie.json()["code"] == "admin_access_token_invalid"


def test_creation_response_validator_rejects_extra_or_secret_fields() -> None:
    validator = AdminClientCreationResponseValidator()
    valid = {
        "account": _account().__dict__,
        "primary_user": _user().__dict__,
    }
    assert validator.validate(
        operation_code="create_client_account",
        response=valid,
    )["account"]["id"] == str(ACCOUNT_ID)

    with pytest.raises(ValueError):
        validator.validate(
            operation_code="create_client_account",
            response={**valid, "password": "must-not-persist"},
        )
    with pytest.raises(RuntimeError):
        validator.validate(operation_code="unknown", response={})


def test_openapi_inventory_is_exact_and_has_no_secret_response_fields() -> None:
    schema = create_app().openapi()
    s6_paths = {path for path in schema["paths"] if path.startswith("/api/admin/v1/client")}
    admin_auth_paths = {
        path for path in schema["paths"] if path.startswith("/api/admin/v1/auth")
    }

    assert len(schema["paths"]) == 45
    assert len(s6_paths) == 7
    assert admin_auth_paths == {
        "/api/admin/v1/auth/login",
        "/api/admin/v1/auth/logout",
        "/api/admin/v1/auth/logout-all",
        "/api/admin/v1/auth/password-reset/confirm",
        "/api/admin/v1/auth/password-reset/request",
        "/api/admin/v1/auth/password-setup/confirm",
        "/api/admin/v1/auth/refresh",
        "/api/admin/v1/auth/sessions",
        "/api/admin/v1/auth/sessions/{session_id}",
        "/api/admin/v1/auth/totp",
        "/api/admin/v1/auth/totp/confirm",
        "/api/admin/v1/auth/totp/disable",
        "/api/admin/v1/auth/totp/enrollment",
        "/api/admin/v1/auth/totp/verify",
    }
    assert set(schema["paths"]["/api/admin/v1/staff"]) >= {"get", "post"}
    admin_user_schema = schema["components"]["schemas"][
        "app__modules__client_iam__api__admin_schemas__ClientUserPayload"
    ]
    assert "password" not in admin_user_schema["properties"]
    assert "totp_secret" not in str(schema)
    assert "challenge_token" not in str(
        {
            name: value
            for name, value in schema["components"]["schemas"].items()
            if name.startswith(("ClientAccount", "ClientUser", "Paged", "Lifecycle"))
        }
    )

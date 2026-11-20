from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from app.infrastructure.config.settings import Settings, get_settings
from app.main import create_app
from app.modules.client_iam.api import dependencies as client_dependencies
from app.modules.client_iam.api.dependencies import (
    get_client_auth_service,
    require_current_client,
)
from app.modules.client_iam.application.auth_dto import (
    ClientAuthIdentity,
    ClientAuthSession,
    ClientPrincipal,
    IssuedClientSession,
)
from app.modules.client_iam.application.errors import ClientAuthError

NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


def _identity() -> ClientAuthIdentity:
    return ClientAuthIdentity(
        user_id=uuid4(),
        client_account_id=uuid4(),
        email="client@example.test",
        email_normalized="client@example.test",
        role_code="client_admin",
        user_status="active",
        account_status="active",
        failed_login_attempts=0,
        locked_until=None,
        password_hash="hash",
        auth_status="active",
    )


def _session(identity: ClientAuthIdentity, *, session_id=None) -> ClientAuthSession:
    return ClientAuthSession(
        id=session_id or uuid4(),
        subject_id=identity.user_id,
        refresh_token_hash="refresh-hash",
        csrf_token_hash="csrf-hash",
        token_version=1,
        created_at=NOW,
        expires_at=NOW + timedelta(days=1),
        revoked_at=None,
    )


class FakeClientAuthService:
    def __init__(self, *, error_code: str | None = None) -> None:
        self.identity = _identity()
        self.session = _session(self.identity)
        self.error_code = error_code
        self.calls: list[tuple[str, dict]] = []

    def _raise_if_requested(self) -> None:
        if self.error_code:
            raise ClientAuthError(self.error_code)

    async def login(self, **kwargs) -> IssuedClientSession:
        self.calls.append(("login", kwargs))
        self._raise_if_requested()
        return self._issued("client-access", "client-refresh", "client-csrf")

    async def current_principal(self, access_token: str | None) -> ClientPrincipal:
        self.calls.append(("current_principal", {"access_token": access_token}))
        return ClientPrincipal(identity=self.identity, session=self.session)

    async def refresh(self, **kwargs) -> IssuedClientSession:
        self.calls.append(("refresh", kwargs))
        self._raise_if_requested()
        return self._issued("client-access-2", "client-refresh-2", "client-csrf-2")

    async def logout(self, principal: ClientPrincipal) -> None:
        self.calls.append(("logout", {"principal": principal}))

    async def logout_all(self, principal: ClientPrincipal) -> int:
        self.calls.append(("logout_all", {"principal": principal}))
        return 2

    async def list_sessions(self, principal: ClientPrincipal) -> list[ClientAuthSession]:
        return [principal.session, _session(principal.identity)]

    async def revoke_session(self, principal: ClientPrincipal, session_id) -> int:
        self.calls.append(
            ("revoke_session", {"principal": principal, "session_id": session_id})
        )
        return 1

    async def confirm_password_setup(self, **kwargs) -> None:
        self.calls.append(("confirm_password_setup", kwargs))

    async def request_password_reset(self, **kwargs) -> None:
        self.calls.append(("request_password_reset", kwargs))

    async def confirm_password_reset(self, **kwargs) -> int:
        self.calls.append(("confirm_password_reset", kwargs))
        return 3

    def _issued(self, access: str, refresh: str, csrf: str) -> IssuedClientSession:
        return IssuedClientSession(
            identity=self.identity,
            session=self.session,
            access_token=access,
            refresh_token=refresh,
            csrf_token=csrf,
        )


def _client_with_service(
    service: FakeClientAuthService,
    *,
    csrf_cookie_name: str = "otc_client_csrf",
) -> tuple[TestClient, ClientPrincipal]:
    settings = get_settings()
    assert settings.client_csrf_cookie_name == csrf_cookie_name
    principal = ClientPrincipal(identity=service.identity, session=service.session)
    app = create_app()
    app.dependency_overrides[get_client_auth_service] = lambda: service
    app.dependency_overrides[require_current_client] = lambda: principal
    return TestClient(app), principal


def _csrf(name: str = "otc_client_csrf") -> dict:
    return {
        "cookies": {name: "csrf"},
        "headers": {
            "Origin": "http://localhost:5174",
            "X-CSRF-Token": "csrf",
        },
    }


def test_client_login_uses_exact_context_and_only_client_cookies() -> None:
    service = FakeClientAuthService()
    client, _ = _client_with_service(service)

    response = client.post(
        "/api/client/v1/auth/login",
        headers={"Origin": "http://localhost:5174"},
        json={"email": "client@example.test", "password": "StrongPass1"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "client_user": {
            "user_id": str(service.identity.user_id),
            "client_account_id": str(service.identity.client_account_id),
            "email": "client@example.test",
            "role_code": "client_admin",
            "auth_state": "authenticated",
        },
        "auth_state": "authenticated",
        "csrf_cookie_name": "otc_client_csrf",
    }
    cookies = response.headers.get("set-cookie", "")
    assert "otc_client_at=client-access" in cookies
    assert "otc_client_rt=client-refresh" in cookies
    assert "otc_client_csrf=client-csrf" in cookies
    assert "otc_admin_" not in cookies
    assert service.calls[0][1]["origin"] == "http://localhost:5174"


def test_non_default_client_csrf_cookie_matches_context_and_emitted_cookie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTC_CLIENT_CSRF_COOKIE_NAME", "tenant_client_csrf")
    get_settings.cache_clear()
    service = FakeClientAuthService()
    client, _ = _client_with_service(service, csrf_cookie_name="tenant_client_csrf")

    response = client.post(
        "/api/client/v1/auth/login",
        headers={"Origin": "http://localhost:5174"},
        json={"email": "client@example.test", "password": "StrongPass1"},
    )

    assert response.status_code == 200
    assert response.json()["csrf_cookie_name"] == "tenant_client_csrf"
    assert "tenant_client_csrf=client-csrf" in response.headers.get("set-cookie", "")
    assert "otc_client_csrf=" not in response.headers.get("set-cookie", "")


def test_client_refresh_uses_only_client_refresh_and_custom_csrf_cookie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTC_CLIENT_CSRF_COOKIE_NAME", "tenant_client_csrf")
    get_settings.cache_clear()
    service = FakeClientAuthService()
    client, _ = _client_with_service(service, csrf_cookie_name="tenant_client_csrf")

    response = client.post(
        "/api/client/v1/auth/refresh",
        cookies={
            "otc_client_rt": "client-refresh-cookie",
            "tenant_client_csrf": "csrf",
            "otc_admin_rt": "admin-refresh-cookie",
        },
        headers={"Origin": "http://localhost:5174", "X-CSRF-Token": "csrf"},
        json={},
    )

    assert response.status_code == 200
    assert service.calls[0][1]["refresh_token"] == "client-refresh-cookie"
    assert "otc_client_at=client-access-2" in response.headers.get("set-cookie", "")
    assert "otc_admin_" not in response.headers.get("set-cookie", "")


@pytest.mark.parametrize(
    ("cookies", "headers"),
    [
        ({"otc_admin_csrf": "csrf"}, {"Origin": "http://localhost:5174"}),
        (
            {"otc_client_csrf": "csrf"},
            {"Origin": "http://localhost:5173", "X-CSRF-Token": "csrf"},
        ),
        (
            {"otc_client_csrf": "csrf"},
            {"Origin": "http://localhost:5174", "X-CSRF-Token": "different"},
        ),
    ],
)
def test_client_mutations_reject_admin_cookie_cross_origin_and_csrf_mismatch(
    cookies: dict,
    headers: dict,
) -> None:
    client, _ = _client_with_service(FakeClientAuthService())

    response = client.post(
        "/api/client/v1/auth/logout",
        cookies=cookies,
        headers=headers,
        json={},
    )

    assert response.status_code == 403
    assert response.json() == {
        "code": "csrf_failed",
        "message": "CSRF validation failed.",
    }


def test_client_session_and_current_user_routes_map_frozen_responses() -> None:
    service = FakeClientAuthService()
    client, principal = _client_with_service(service)
    csrf = _csrf()
    target_id = uuid4()

    current = client.get("/api/client/v1/users/me")
    sessions = client.get("/api/client/v1/auth/sessions")
    revoke = client.delete(f"/api/client/v1/auth/sessions/{target_id}", **csrf)
    logout = client.post("/api/client/v1/auth/logout", json={}, **csrf)
    logout_all = client.post("/api/client/v1/auth/logout-all", json={}, **csrf)

    assert current.status_code == 200
    assert current.json()["client_user"]["user_id"] == str(principal.identity.user_id)
    assert sessions.status_code == 200
    assert len(sessions.json()["sessions"]) == 2
    assert sessions.json()["sessions"][0]["current"] is True
    assert set(sessions.json()["sessions"][0]) == {
        "id",
        "issued_at",
        "last_seen_at",
        "expires_at",
        "idle_expires_at",
        "current",
        "status",
        "revoked_at",
        "revocation_reason",
    }
    assert revoke.json() == {"status": "revoked", "revoked_sessions": 1}
    assert logout.json() == {"status": "logged_out"}
    assert logout_all.json() == {"status": "logged_out", "revoked_sessions": 2}
    clear_headers = logout.headers.get("set-cookie", "")
    assert "otc_client_at=" in clear_headers
    assert "otc_admin_" not in clear_headers


def test_client_password_routes_map_frozen_responses_and_public_origin() -> None:
    service = FakeClientAuthService()
    client, _ = _client_with_service(service)
    headers = {"Origin": "http://localhost:5174"}

    setup = client.post(
        "/api/client/v1/auth/password-setup/confirm",
        headers=headers,
        json={"token": "opaque-client-setup-token", "new_password": "StrongPass1"},
    )
    request = client.post(
        "/api/client/v1/auth/password-reset/request",
        headers=headers,
        json={"email": "client@example.test"},
    )
    confirm = client.post(
        "/api/client/v1/auth/password-reset/confirm",
        headers=headers,
        json={"token": "opaque-client-reset-token", "new_password": "StrongPass2"},
    )

    assert setup.json() == {"status": "password_setup_completed"}
    assert request.json() == {"status": "password_reset_requested"}
    assert confirm.json() == {
        "status": "password_reset_completed",
        "revoked_sessions": 3,
    }
    assert service.calls[0][1]["origin"] == "http://localhost:5174"
    assert service.calls[1][1]["origin"] == "http://localhost:5174"
    assert service.calls[2][1]["origin"] == "http://localhost:5174"


def test_api_error_and_validation_use_stable_safe_envelope() -> None:
    client, _ = _client_with_service(
        FakeClientAuthService(error_code="invalid_credentials")
    )

    failed = client.post(
        "/api/client/v1/auth/login",
        headers={"Origin": "http://localhost:5174"},
        json={"email": "client@example.test", "password": "wrong"},
    )
    invalid = client.post(
        "/api/client/v1/auth/login",
        headers={"Origin": "http://localhost:5174"},
        json={"email": "x"},
    )

    assert failed.status_code == 401
    assert failed.json() == {
        "code": "invalid_credentials",
        "message": "Invalid credentials.",
    }
    assert invalid.status_code == 422
    assert invalid.json() == {
        "code": "validation_error",
        "message": "Request validation failed.",
    }


@pytest.mark.parametrize(
    ("code", "status", "message"),
    [
        ("invalid_credentials", 401, "Invalid credentials."),
        ("client_account_inactive", 403, "Client account is inactive."),
        ("client_user_inactive", 403, "Client user is inactive."),
        ("client_login_temporarily_locked", 423, "Client login is temporarily locked."),
        ("client_session_missing", 401, "Not authenticated."),
        ("client_access_token_invalid", 401, "Access token is invalid."),
        ("client_session_invalid", 401, "Session is invalid."),
        ("client_session_expired", 401, "Session is expired."),
        ("client_refresh_missing", 401, "Refresh token is missing."),
        ("client_refresh_invalid", 401, "Refresh token is invalid."),
        ("client_refresh_reuse_detected", 401, "Session was revoked."),
        ("client_session_not_found", 404, "Session not found."),
        ("client_current_session_revoke_forbidden", 400, "Use logout."),
        ("client_password_token_invalid", 401, "Password token is invalid."),
        ("client_password_token_expired", 401, "Password token has expired."),
        (
            "client_password_token_already_consumed",
            409,
            "Password token was already consumed.",
        ),
        ("password_policy_failed", 400, "Password policy validation failed."),
        (
            "client_public_origin_forbidden",
            403,
            "Client public auth origin is not allowed.",
        ),
    ],
)
def test_client_auth_application_codes_map_only_at_api_boundary(
    code: str,
    status: int,
    message: str,
) -> None:
    client, _ = _client_with_service(FakeClientAuthService(error_code=code))

    response = client.post(
        "/api/client/v1/auth/login",
        headers={"Origin": "http://localhost:5174"},
        json={"email": "client@example.test", "password": "wrong"},
    )

    assert response.status_code == status
    assert response.json() == {"code": code, "message": message}


def test_client_openapi_has_frozen_s4_plus_s5_surface_after_s6() -> None:
    paths = create_app().openapi()["paths"]
    expected = {
        "/api/client/v1/auth/login",
        "/api/client/v1/auth/refresh",
        "/api/client/v1/auth/logout",
        "/api/client/v1/auth/logout-all",
        "/api/client/v1/auth/sessions",
        "/api/client/v1/auth/sessions/{session_id}",
        "/api/client/v1/auth/password-setup/confirm",
        "/api/client/v1/auth/password-reset/request",
        "/api/client/v1/auth/password-reset/confirm",
        "/api/client/v1/users/me",
        "/api/client/v1/auth/totp",
        "/api/client/v1/auth/totp/enrollment",
        "/api/client/v1/auth/totp/confirm",
        "/api/client/v1/auth/totp/disable",
        "/api/client/v1/auth/totp/verify",
    }

    assert {path for path in paths if path.startswith("/api/client/")} == expected


@pytest.mark.asyncio
async def test_client_dependency_reads_only_configured_client_access_cookie() -> None:
    service = FakeClientAuthService()
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/client/v1/users/me",
            "headers": [
                (
                    b"cookie",
                    b"otc_client_at=client-access; otc_admin_at=admin-access",
                )
            ],
        }
    )

    principal = await require_current_client(
        request=request,
        service=service,  # type: ignore[arg-type]
        settings=Settings(cookie_secure=False),
    )

    assert principal.identity == service.identity
    assert service.calls[0][1]["access_token"] == "client-access"


@pytest.mark.asyncio
async def test_client_service_dependency_owns_session_uow_and_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSession:
        def __init__(self) -> None:
            self.rolled_back = False

        async def rollback(self) -> None:
            self.rolled_back = True

    class SessionContext:
        def __init__(self, session: FakeSession) -> None:
            self.session = session

        async def __aenter__(self):
            return self.session

        async def __aexit__(self, *_):
            return False

    session = FakeSession()
    monkeypatch.setattr(
        client_dependencies,
        "get_session_factory",
        lambda: lambda: SessionContext(session),
    )
    generator = client_dependencies.get_client_auth_service(
        Settings(cookie_secure=False)
    )

    service = await anext(generator)
    assert service.settings.client_jwt_audience == "otc-client"
    with pytest.raises(RuntimeError, match="route failure"):
        await generator.athrow(RuntimeError("route failure"))
    assert session.rolled_back is True

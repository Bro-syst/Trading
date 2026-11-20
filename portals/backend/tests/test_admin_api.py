from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.jwt_tokens import AccessTokenClaims
from app.infrastructure.security.totp import StandardTOTPService
from app.main import create_app
from app.modules.admin.api.dependencies import get_admin_service, require_current_admin
from app.modules.admin.application.service import (
    AdminPrincipal,
    AdminSession,
    AdminTOTPRequired,
    AdminUser,
    IssuedAdminSession,
    TOTPEnrollment,
)

NOW = datetime(2026, 5, 23, tzinfo=UTC)


def _admin(admin_id=None) -> AdminUser:
    return AdminUser(
        id=admin_id or uuid4(),
        email="admin@example.test",
        role="platform_admin",
        status="active",
        created_at=NOW,
        updated_at=NOW,
        last_login_at=None,
    )


def _session(*, admin_id, session_id=None) -> AdminSession:
    return AdminSession(
        id=session_id or uuid4(),
        subject_id=admin_id,
        refresh_token_hash="refresh_hash",
        csrf_token_hash="csrf_hash",
        token_version=1,
        created_at=NOW,
        expires_at=NOW + timedelta(days=30),
        revoked_at=None,
    )


def _principal() -> AdminPrincipal:
    admin = _admin()
    session = _session(admin_id=admin.id)
    return AdminPrincipal(
        admin=admin,
        session=session,
        claims=AccessTokenClaims(
            subject_id=admin.id,
            session_id=session.id,
            contour=PortalContour.ADMIN_PANEL,
            expires_at=NOW + timedelta(minutes=15),
            issued_at=NOW,
            jwt_id="jwt-id",
        ),
    )


class FakeAdminService:
    def __init__(self) -> None:
        self.admin = _admin()
        self.session = _session(admin_id=self.admin.id)
        self.totp_service = StandardTOTPService(settings=Settings(cookie_secure=False))

    async def login(self, **kwargs) -> IssuedAdminSession:
        assert kwargs["email"] == "admin@example.test"
        assert kwargs["password"] == "StrongPass1"
        return IssuedAdminSession(
            admin=self.admin,
            session=self.session,
            access_token="admin-access",
            refresh_token="admin-refresh",
            csrf_token="admin-csrf",
        )

    async def verify_totp_login_challenge(self, **kwargs) -> IssuedAdminSession:
        assert kwargs["challenge_token"] == "opaque-admin-totp-challenge"
        assert kwargs["code"] == "123456"
        return IssuedAdminSession(
            admin=self.admin,
            session=self.session,
            access_token="admin-access-totp",
            refresh_token="admin-refresh-totp",
            csrf_token="admin-csrf-totp",
        )

    async def refresh(self, **kwargs) -> IssuedAdminSession:
        assert kwargs["refresh_token"] == "admin-refresh-cookie"
        return IssuedAdminSession(
            admin=self.admin,
            session=self.session,
            access_token="admin-access-2",
            refresh_token="admin-refresh-2",
            csrf_token="admin-csrf-2",
        )

    async def logout(self, principal) -> None:
        assert principal.admin.email == "admin@example.test"

    async def logout_all(self, principal) -> int:
        assert principal.admin.email == "admin@example.test"
        return 2

    async def list_sessions(self, principal) -> list[AdminSession]:
        return [
            principal.session,
            _session(admin_id=principal.admin.id, session_id=uuid4()),
        ]

    async def revoke_session(self, principal, session_id) -> int:
        assert session_id
        return 1

    async def totp_status(self, principal) -> str:
        assert principal.admin.email == "admin@example.test"
        return "enabled"

    async def confirm_totp_enrollment(self, **kwargs) -> str:
        assert kwargs["code"] == "123456"
        return "enabled"

    async def disable_totp(self, **kwargs) -> str:
        assert kwargs["code"] == "123456"
        return "disabled"

    async def list_admins(self) -> list[AdminUser]:
        return [self.admin]

    async def get_admin(self, admin_id) -> AdminUser:
        return _admin(admin_id)

    async def create_admin(self, **kwargs) -> AdminUser:
        return _admin()

    async def block_admin(self, **kwargs) -> AdminUser:
        return _admin(kwargs["admin_id"]).__class__(
            **{**_admin(kwargs["admin_id"]).__dict__, "status": "blocked"}
        )

    async def archive_admin(self, **kwargs) -> AdminUser:
        return _admin(kwargs["admin_id"]).__class__(
            **{**_admin(kwargs["admin_id"]).__dict__, "status": "archived"}
        )

    async def revoke_admin_sessions(self, **kwargs) -> int:
        assert kwargs["admin_id"]
        return 3

    async def confirm_password_setup(self, **kwargs) -> None:
        assert kwargs["origin"] == "http://localhost:5173"

    async def request_password_reset(self, **kwargs) -> None:
        assert kwargs["email"] == "admin@example.test"
        assert kwargs["origin"] == "http://localhost:5173"

    async def confirm_password_reset(self, **kwargs) -> int:
        assert kwargs["origin"] == "http://localhost:5173"
        return 2

    async def begin_totp_enrollment(self, principal) -> tuple[str, TOTPEnrollment]:
        return (
            "JBSWY3DPEHPK3PXP",
            TOTPEnrollment(
                id=uuid4(),
                admin_id=principal.admin.id,
                secret="JBSWY3DPEHPK3PXP",
                expires_at=NOW + timedelta(minutes=10),
                confirmed_at=None,
            ),
        )

def _client_with_fake_service(service: FakeAdminService) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_admin_service] = lambda: service
    app.dependency_overrides[require_current_admin] = _principal
    return TestClient(app)


def _admin_csrf() -> dict:
    return {
        "cookies": {"otc_admin_csrf": "csrf"},
        "headers": {"Origin": "http://localhost:5173", "X-CSRF-Token": "csrf"},
    }


def test_admin_login_sets_admin_cookies() -> None:
    client = _client_with_fake_service(FakeAdminService())

    response = client.post(
        "/api/admin/v1/auth/login",
        headers={"Origin": "http://localhost:5173"},
        json={"email": "admin@example.test", "password": "StrongPass1"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["admin"]["email"] == "admin@example.test"
    assert payload["admin"]["last_login_at"] is None
    assert payload["auth_state"] == "authenticated"
    assert payload["csrf_cookie_name"] == "otc_admin_csrf"

    set_cookie = response.headers.get("set-cookie", "")
    assert "otc_admin_at=admin-access" in set_cookie
    assert "otc_admin_rt=admin-refresh" in set_cookie
    assert "otc_admin_csrf=admin-csrf" in set_cookie


def test_admin_totp_login_requires_inline_verification_before_cookies() -> None:
    service = FakeAdminService()

    async def require_totp(**kwargs):
        assert kwargs["origin"] == "http://localhost:5173"
        return AdminTOTPRequired(
            challenge_token="opaque-admin-totp-challenge",
            expires_at=NOW + timedelta(minutes=5),
        )

    service.login = require_totp  # type: ignore[method-assign]
    client = _client_with_fake_service(service)
    headers = {"Origin": "http://localhost:5173"}

    password_step = client.post(
        "/api/admin/v1/auth/login",
        headers=headers,
        json={"email": "admin@example.test", "password": "StrongPass1"},
    )

    assert password_step.status_code == 200
    challenge_payload = password_step.json()
    assert challenge_payload["auth_state"] == "totp_required"
    assert challenge_payload["challenge_token"] == "opaque-admin-totp-challenge"
    assert challenge_payload["expires_at"].startswith("2026-05-23T00:05:00")
    assert set(challenge_payload) == {"auth_state", "challenge_token", "expires_at"}
    assert "otc_admin_at=" not in password_step.headers.get("set-cookie", "")
    assert "otc_admin_rt=" not in password_step.headers.get("set-cookie", "")
    assert "otc_admin_csrf=" not in password_step.headers.get("set-cookie", "")

    verified = client.post(
        "/api/admin/v1/auth/totp/verify",
        headers=headers,
        json={
            "challenge_token": "opaque-admin-totp-challenge",
            "code": "123456",
        },
    )

    assert verified.status_code == 200
    assert verified.json()["auth_state"] == "authenticated"
    assert verified.json()["admin"]["last_login_at"] is None
    set_cookie = verified.headers.get("set-cookie", "")
    assert "otc_admin_at=admin-access-totp" in set_cookie
    assert "otc_admin_rt=admin-refresh-totp" in set_cookie
    assert "otc_admin_csrf=admin-csrf-totp" in set_cookie


def test_admin_auth_session_and_totp_routes_are_covered() -> None:
    client = _client_with_fake_service(FakeAdminService())
    csrf = _admin_csrf()
    session_id = uuid4()
    enrollment_id = uuid4()

    current = client.get("/api/admin/v1/users/me")
    refresh = client.post(
        "/api/admin/v1/auth/refresh",
        cookies={"otc_admin_rt": "admin-refresh-cookie", **csrf["cookies"]},
        headers=csrf["headers"],
        json={},
    )
    logout = client.post("/api/admin/v1/auth/logout", json={}, **csrf)
    logout_all = client.post("/api/admin/v1/auth/logout-all", json={}, **csrf)
    sessions = client.get("/api/admin/v1/auth/sessions")
    revoke = client.delete(f"/api/admin/v1/auth/sessions/{session_id}", **csrf)
    totp = client.get("/api/admin/v1/auth/totp")
    confirm = client.post(
        "/api/admin/v1/auth/totp/confirm",
        json={"enrollment_id": str(enrollment_id), "code": "123456"},
        **csrf,
    )
    disable = client.post(
        "/api/admin/v1/auth/totp/disable",
        json={"code": "123456"},
        **csrf,
    )

    assert current.status_code == 200
    assert current.json()["admin"]["email"] == "admin@example.test"
    assert refresh.status_code == 200
    assert "otc_admin_at=admin-access-2" in refresh.headers.get("set-cookie", "")
    assert logout.status_code == 200
    assert logout.json() == {"status": "logged_out"}
    assert logout_all.status_code == 200
    assert logout_all.json()["revoked_sessions"] == 2
    assert sessions.status_code == 200
    assert len(sessions.json()["sessions"]) == 2
    assert revoke.status_code == 200
    assert revoke.json() == {"status": "revoked", "revoked_sessions": 1}
    assert totp.status_code == 200
    assert totp.json()["status"] == "enabled"
    assert confirm.status_code == 200
    assert confirm.json()["status"] == "enabled"
    assert disable.status_code == 200
    assert disable.json()["status"] == "disabled"


def test_admin_mutation_requires_csrf_and_same_origin() -> None:
    client = _client_with_fake_service(FakeAdminService())

    response = client.post(
        "/api/admin/v1/admins",
        json={"email": "next@example.test", "password": "StrongPass1"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"


def test_admin_mutation_accepts_matching_csrf_and_origin() -> None:
    client = _client_with_fake_service(FakeAdminService())

    response = client.post(
        "/api/admin/v1/admins",
        cookies={"otc_admin_csrf": "csrf"},
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "csrf"},
        json={"email": "next@example.test", "password": "StrongPass1"},
    )

    assert response.status_code == 200
    assert response.json()["admin"]["email"] == "admin@example.test"


def test_admin_management_routes_are_covered() -> None:
    client = _client_with_fake_service(FakeAdminService())
    csrf = _admin_csrf()
    admin_id = uuid4()

    list_admins = client.get("/api/admin/v1/admins")
    get_admin = client.get(f"/api/admin/v1/admins/{admin_id}")
    block_admin = client.post(f"/api/admin/v1/admins/{admin_id}/block", json={}, **csrf)
    archive_admin = client.post(f"/api/admin/v1/admins/{admin_id}/archive", json={}, **csrf)
    revoke_admin = client.post(
        f"/api/admin/v1/admins/{admin_id}/revoke-sessions",
        json={},
        **csrf,
    )

    assert list_admins.status_code == 200
    assert list_admins.json()["admins"][0]["email"] == "admin@example.test"
    assert get_admin.status_code == 200
    assert get_admin.json()["admin"]["id"] == str(admin_id)
    assert block_admin.json()["admin"]["status"] == "blocked"
    assert archive_admin.json()["admin"]["status"] == "archived"
    assert revoke_admin.json() == {"admin_id": str(admin_id), "sessions_revoked": True}


def test_totp_enrollment_returns_frontend_payload() -> None:
    client = _client_with_fake_service(FakeAdminService())

    response = client.post(
        "/api/admin/v1/auth/totp/enrollment",
        cookies={"otc_admin_csrf": "csrf"},
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "csrf"},
        json={},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "pending"
    assert payload["enrollment_id"]
    assert payload["otpauth_uri"].startswith("otpauth://totp/")
    assert payload["manual_setup_key"] == "JBSWY3DPEHPK3PXP"
    assert payload["issuer"] == "OTC Desk"
    assert payload["account_label"] == "admin@example.test"


def test_partner_management_routes_are_not_exposed_in_empty_portal() -> None:
    client = _client_with_fake_service(FakeAdminService())
    partner_id = uuid4()

    list_response = client.get("/api/admin/v1/partners")
    invite_response = client.post(
        f"/api/admin/v1/partners/{partner_id}/users",
        json={"email": "partner@example.test", "display_name": "Partner Admin"},
        **_admin_csrf(),
    )

    assert list_response.status_code == 404
    assert invite_response.status_code == 404


def test_admin_password_setup_and_reset_compatibility_routes() -> None:
    client = _client_with_fake_service(FakeAdminService())
    headers = {"Origin": "http://localhost:5173"}

    setup = client.post(
        "/api/admin/v1/auth/password-setup/confirm",
        headers=headers,
        json={"token": "opaque-admin-setup-token", "new_password": "StrongPass1"},
    )
    reset_request = client.post(
        "/api/admin/v1/auth/password-reset/request",
        headers=headers,
        json={"email": "admin@example.test"},
    )
    reset_confirm = client.post(
        "/api/admin/v1/auth/password-reset/confirm",
        headers=headers,
        json={"token": "opaque-admin-reset-token", "new_password": "StrongPass1"},
    )

    assert setup.status_code == 200
    assert setup.json() == {"status": "password_setup_completed"}
    assert reset_request.status_code == 200
    assert reset_request.json() == {"status": "password_reset_requested"}
    assert reset_confirm.status_code == 200
    assert reset_confirm.json() == {
        "status": "password_reset_completed",
        "revoked_sessions": 2,
    }


def test_admin_malformed_body_uses_safe_portal_validation_envelope() -> None:
    client = _client_with_fake_service(FakeAdminService())

    response = client.post(
        "/api/admin/v1/auth/login",
        headers={"Origin": "http://localhost:5173"},
        json={},
    )

    assert response.status_code == 422
    assert response.json() == {
        "code": "validation_error",
        "message": "Request validation failed.",
    }

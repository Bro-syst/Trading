from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.common.api_errors import REQUEST_ID_HEADER
from app.common.totp import TOTPProvisioningData
from app.infrastructure.config.settings import get_settings
from app.infrastructure.security.opaque_tokens import GeneratedOpaqueToken
from app.main import create_app
from app.modules.client_iam.api.dependencies import (
    get_client_auth_service,
    get_client_totp_service,
    require_current_client,
)
from app.modules.client_iam.api.schemas import (
    ClientLoginRequest,
    ClientPasswordResetConfirmRequest,
    ClientPasswordSetupConfirmRequest,
    ClientTOTPConfirmRequest,
    ClientTOTPDisableRequest,
    ClientTOTPRequiredResponse,
    ClientTOTPStateResponse,
    ClientTOTPVerifyRequest,
)
from app.modules.client_iam.application.auth_dto import (
    ClientAuthIdentity,
    ClientAuthSession,
    ClientPrincipal,
    ClientTOTPRequired,
    IssuedClientSession,
)
from app.modules.client_iam.application.errors import ClientAuthError
from app.modules.client_iam.application.totp_dto import (
    ClientTOTPDisabledState,
    ClientTOTPEnabledState,
    ClientTOTPEnrollment,
    ClientTOTPIdentity,
    ClientTOTPLoginChallenge,
    ClientTOTPPendingProvisioningState,
    ClientTOTPPendingSummaryState,
)
from app.modules.client_iam.infrastructure.security.refresh_tokens import (
    IssuedRefreshToken,
)

NOW = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)
ORIGIN = "http://localhost:5174"


def _identity(*, password_hash: str = "hash") -> ClientAuthIdentity:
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
        password_hash=password_hash,
        auth_status="active",
        totp_enabled=True,
    )


def _session(
    identity: ClientAuthIdentity,
    *,
    refresh_token_hash: str = "refresh-hash",
    csrf_token_hash: str = "csrf-hash",
) -> ClientAuthSession:
    return ClientAuthSession(
        id=uuid4(),
        subject_id=identity.user_id,
        refresh_token_hash=refresh_token_hash,
        csrf_token_hash=csrf_token_hash,
        token_version=1,
        created_at=NOW,
        expires_at=NOW + timedelta(days=1),
        revoked_at=None,
    )


class AuthService:
    def __init__(self) -> None:
        self.identity = _identity()
        self.session = _session(self.identity)
        self.result = ClientTOTPRequired(
            auth_state="totp_required",
            challenge_token="one-time-challenge-token",
            expires_at=NOW + timedelta(minutes=5),
        )

    async def login(self, **kwargs):
        self.login_kwargs = kwargs
        return self.result

    async def current_principal(self, access_token):
        del access_token
        return ClientPrincipal(identity=self.identity, session=self.session)


class TOTPService:
    def __init__(self, identity: ClientAuthIdentity, session: ClientAuthSession) -> None:
        self.identity = identity
        self.session = session
        self.state = ClientTOTPDisabledState()
        self.calls = []
        self.error_code: str | None = None

    def _error(self):
        if self.error_code:
            raise ClientAuthError(self.error_code)

    async def status(self, principal):
        self.calls.append(("status", principal))
        self._error()
        return self.state

    async def begin_enrollment(self, principal):
        self.calls.append(("begin", principal))
        self._error()
        return self.state

    async def confirm_enrollment(self, **kwargs):
        self.calls.append(("confirm", kwargs))
        self._error()
        return self.state

    async def disable(self, **kwargs):
        self.calls.append(("disable", kwargs))
        self._error()
        return self.state

    async def verify_login_challenge(self, **kwargs):
        self.calls.append(("verify", kwargs))
        self._error()
        return IssuedClientSession(
            identity=self.identity,
            session=self.session,
            access_token="client-access",
            refresh_token="client-refresh",
            csrf_token="client-csrf",
        )


def _client():
    auth = AuthService()
    totp = TOTPService(auth.identity, auth.session)
    principal = ClientPrincipal(identity=auth.identity, session=auth.session)
    app = create_app()
    app.dependency_overrides[get_client_auth_service] = lambda: auth
    app.dependency_overrides[get_client_totp_service] = lambda: totp
    app.dependency_overrides[require_current_client] = lambda: principal
    return TestClient(app), auth, totp


def _csrf():
    return {
        "cookies": {"otc_client_csrf": "csrf"},
        "headers": {"Origin": ORIGIN, "X-CSRF-Token": "csrf"},
    }


def test_totp_required_login_has_exact_shape_and_emits_no_auth_cookie() -> None:
    client, auth, _ = _client()
    response = client.post(
        "/api/client/v1/auth/login",
        headers={"Origin": ORIGIN},
        json={"email": auth.identity.email, "password": "StrongPass1"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "auth_state": "totp_required",
        "challenge_token": "one-time-challenge-token",
        "expires_at": "2026-08-27T12:05:00Z",
    }
    assert response.headers.get("set-cookie") is None


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (
            ClientTOTPDisabledState(),
            {
                "status": "disabled",
                "enrollment_id": None,
                "expires_at": None,
                "issuer": None,
                "account_label": None,
                "otpauth_uri": None,
                "manual_setup_key": None,
            },
        ),
        (
            ClientTOTPEnabledState(),
            {
                "status": "enabled",
                "enrollment_id": None,
                "expires_at": None,
                "issuer": None,
                "account_label": None,
                "otpauth_uri": None,
                "manual_setup_key": None,
            },
        ),
    ],
)
def test_get_totp_terminal_variants_have_all_explicit_null_fields(state, expected) -> None:
    client, _, service = _client()
    service.state = state
    response = client.get("/api/client/v1/auth/totp")
    assert response.status_code == 200
    assert response.json() == expected


def test_enrollment_create_is_only_provisioning_channel_and_get_is_summary() -> None:
    client, _, service = _client()
    enrollment_id = uuid4()
    service.state = ClientTOTPPendingProvisioningState(
        enrollment_id=enrollment_id,
        expires_at=NOW + timedelta(minutes=10),
        issuer="OTC Desk",
        account_label="client@example.test",
        otpauth_uri="otpauth://one-time",
        manual_setup_key="ONE-TIME-SECRET",
    )
    created = client.post("/api/client/v1/auth/totp/enrollment", **_csrf())
    assert created.status_code == 200
    assert created.json()["manual_setup_key"] == "ONE-TIME-SECRET"
    assert created.json()["otpauth_uri"] == "otpauth://one-time"

    service.state = ClientTOTPPendingSummaryState(
        enrollment_id=enrollment_id,
        expires_at=NOW + timedelta(minutes=10),
        issuer="OTC Desk",
        account_label="client@example.test",
    )
    summary = client.get("/api/client/v1/auth/totp")
    assert summary.json()["manual_setup_key"] is None
    assert summary.json()["otpauth_uri"] is None


def test_confirm_disable_require_csrf_and_map_typed_payloads() -> None:
    client, _, service = _client()
    enrollment_id = uuid4()
    for path, payload in (
        (
            "/api/client/v1/auth/totp/confirm",
            {"enrollment_id": str(enrollment_id), "code": "123456"},
        ),
        ("/api/client/v1/auth/totp/disable", {"code": "123456"}),
    ):
        service.state = (
            ClientTOTPEnabledState()
            if path.endswith("/confirm")
            else ClientTOTPDisabledState()
        )
        rejected = client.post(path, headers={"Origin": ORIGIN}, json=payload)
        assert rejected.status_code == 403
        accepted = client.post(path, json=payload, **_csrf())
        assert accepted.status_code == 200
    assert service.calls[-2][0] == "confirm"
    assert service.calls[-2][1]["enrollment_id"] == enrollment_id
    assert service.calls[-1][0] == "disable"


def test_verify_uses_public_origin_and_sets_only_client_cookies_after_success() -> None:
    client, _, service = _client()
    response = client.post(
        "/api/client/v1/auth/totp/verify",
        headers={"Origin": ORIGIN},
        json={"challenge_token": "challenge-token-long-enough", "code": "123456"},
    )
    assert response.status_code == 200
    assert response.json()["auth_state"] == "authenticated"
    cookies = response.headers.get("set-cookie", "")
    assert "otc_client_at=client-access" in cookies
    assert "otc_client_rt=client-refresh" in cookies
    assert "otc_client_csrf=client-csrf" in cookies
    assert "otc_admin_" not in cookies
    call = service.calls[-1]
    assert call[0] == "verify"
    assert call[1]["origin"] == ORIGIN
    assert call[1]["challenge_token"] == "challenge-token-long-enough"


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("totp_enrollment_invalid", 400),
        ("totp_code_invalid", 400),
        ("client_login_challenge_invalid", 401),
        ("client_login_challenge_expired", 401),
        ("client_login_challenge_attempts_exceeded", 401),
        ("client_login_challenge_consumed", 409),
    ],
)
def test_s5_error_codes_have_frozen_safe_transport_mapping(code, status) -> None:
    client, _, service = _client()
    service.error_code = code
    if code.startswith("totp_"):
        response = client.post("/api/client/v1/auth/totp/enrollment", **_csrf())
    else:
        response = client.post(
            "/api/client/v1/auth/totp/verify",
            headers={"Origin": ORIGIN},
            json={"challenge_token": "challenge-token-long-enough", "code": "123456"},
        )
    assert response.status_code == status
    assert response.json()["code"] == code
    assert set(response.json()) == {"code", "message"}


def test_s5_requests_reject_missing_and_extra_fields_with_client_envelope() -> None:
    client, _, _ = _client()
    for payload in (
        {"challenge_token": "challenge-token-long-enough"},
        {
            "challenge_token": "challenge-token-long-enough",
            "code": "123456",
            "secret": "must-not-pass",
        },
    ):
        response = client.post(
            "/api/client/v1/auth/totp/verify",
            headers={"Origin": ORIGIN},
            json=payload,
        )
        assert response.status_code == 422
        assert set(response.json()) == {"code", "message"}

    exact_state = {
        "status": "disabled",
        "enrollment_id": None,
        "expires_at": None,
        "issuer": None,
        "account_label": None,
        "otpauth_uri": None,
        "manual_setup_key": None,
    }
    assert ClientTOTPStateResponse.model_validate(exact_state).status == "disabled"
    with pytest.raises(ValidationError):
        ClientTOTPStateResponse.model_validate(
            {key: value for key, value in exact_state.items() if key != "issuer"}
        )
    with pytest.raises(ValidationError):
        ClientTOTPStateResponse.model_validate({**exact_state, "secret": "forbidden"})


def test_all_seventeen_sensitive_s5_carriers_have_safe_repr_and_keep_http_fields() -> None:
    marker = "SENSITIVE-MARKER-DO-NOT-REPR"
    identity = _identity(password_hash=marker)
    session = _session(
        identity,
        refresh_token_hash=marker,
        csrf_token_hash=marker,
    )
    totp_identity = ClientTOTPIdentity(
        user_id=identity.user_id,
        client_account_id=identity.client_account_id,
        email=identity.email,
        role_code=identity.role_code,
        user_status=identity.user_status,
        account_status=identity.account_status,
        auth_status=identity.auth_status,
        totp_enabled=True,
    )
    enrollment_id = uuid4()
    expires_at = NOW + timedelta(minutes=5)
    provisioning_state = ClientTOTPPendingProvisioningState(
        enrollment_id=enrollment_id,
        expires_at=expires_at,
        issuer="OTC Desk",
        account_label=identity.email,
        otpauth_uri=marker,
        manual_setup_key=marker,
    )
    state_response = ClientTOTPStateResponse.model_validate(
        {
            "status": "pending",
            "enrollment_id": enrollment_id,
            "expires_at": expires_at,
            "issuer": "OTC Desk",
            "account_label": identity.email,
            "otpauth_uri": marker,
            "manual_setup_key": marker,
        }
    )
    confirm_request = ClientTOTPConfirmRequest(
        enrollment_id=enrollment_id,
        code=marker,
    )
    disable_request = ClientTOTPDisableRequest(code=marker)
    required_response = ClientTOTPRequiredResponse(
        auth_state="totp_required",
        challenge_token=marker,
        expires_at=expires_at,
    )
    verify_request = ClientTOTPVerifyRequest(
        challenge_token=marker,
        code=marker,
    )
    login_request = ClientLoginRequest(email=identity.email, password=marker)
    setup_request = ClientPasswordSetupConfirmRequest(
        token=marker,
        new_password=marker,
    )
    reset_request = ClientPasswordResetConfirmRequest(
        token=marker,
        new_password=marker,
    )
    carriers = {
        "ClientAuthIdentity": identity,
        "ClientTOTPEnrollment": ClientTOTPEnrollment(
            id=enrollment_id,
            client_user_id=identity.user_id,
            secret=marker,
            expires_at=expires_at,
            confirmed_at=None,
            invalidated_at=None,
        ),
        "ClientTOTPLoginChallenge": ClientTOTPLoginChallenge(
            id=uuid4(),
            client_user_id=identity.user_id,
            expires_at=expires_at,
            attempt_count=0,
            max_attempts=3,
            consumed_at=None,
            invalidated_at=None,
            identity=totp_identity,
        ),
        "ClientTOTPRequired": ClientTOTPRequired(
            auth_state="totp_required",
            challenge_token=marker,
            expires_at=expires_at,
        ),
        "IssuedClientSession": IssuedClientSession(
            identity=identity,
            session=session,
            access_token=marker,
            refresh_token=marker,
            csrf_token=marker,
        ),
        "ClientTOTPState": provisioning_state,
        "ClientTOTPStateResponse": state_response,
        "ClientTOTPConfirmRequest": confirm_request,
        "ClientTOTPDisableRequest": disable_request,
        "ClientTOTPRequiredResponse": required_response,
        "ClientTOTPVerifyRequest": verify_request,
        "ClientLoginRequest": login_request,
        "ClientPasswordSetupConfirmRequest": setup_request,
        "ClientPasswordResetConfirmRequest": reset_request,
        "TOTPProvisioningData": TOTPProvisioningData(
            otpauth_uri=marker,
            manual_entry_key=marker,
            issuer="OTC Desk",
            account_label=identity.email,
        ),
        "GeneratedOpaqueToken": GeneratedOpaqueToken(raw=marker, token_hash=marker),
        "IssuedRefreshToken": IssuedRefreshToken(
            raw=marker,
            token_hash=marker,
            session_id=session.id,
        ),
    }
    assert len(carriers) == 17
    assert all(marker not in repr(carrier) for carrier in carriers.values())
    challenge = carriers["ClientTOTPLoginChallenge"]
    assert not hasattr(challenge, "token_hash")
    assert not hasattr(challenge.identity, "password_hash")
    assert not hasattr(challenge.identity, "secret")

    assert state_response.model_dump()["manual_setup_key"] == marker
    assert required_response.model_dump()["challenge_token"] == marker
    assert confirm_request.model_dump()["code"] == marker
    assert verify_request.model_dump()["challenge_token"] == marker
    assert login_request.model_dump()["password"] == marker


@pytest.mark.parametrize(
    "payload",
    [
        {
            "status": "disabled",
            "enrollment_id": None,
            "expires_at": None,
            "issuer": None,
            "account_label": None,
            "otpauth_uri": None,
            "manual_setup_key": None,
        },
        {
            "status": "enabled",
            "enrollment_id": None,
            "expires_at": None,
            "issuer": None,
            "account_label": None,
            "otpauth_uri": None,
            "manual_setup_key": None,
        },
        {
            "status": "pending",
            "enrollment_id": str(uuid4()),
            "expires_at": NOW.isoformat(),
            "issuer": "OTC Desk",
            "account_label": "client@example.test",
            "otpauth_uri": None,
            "manual_setup_key": None,
        },
        {
            "status": "pending",
            "enrollment_id": str(uuid4()),
            "expires_at": NOW.isoformat(),
            "issuer": "OTC Desk",
            "account_label": "client@example.test",
            "otpauth_uri": "otpauth://one-time",
            "manual_setup_key": "one-time-key",
        },
    ],
)
def test_totp_state_response_accepts_exactly_the_four_frozen_variants(payload) -> None:
    response = ClientTOTPStateResponse.model_validate(payload)
    assert set(response.model_dump()) == {
        "status",
        "enrollment_id",
        "expires_at",
        "issuer",
        "account_label",
        "otpauth_uri",
        "manual_setup_key",
    }


@pytest.mark.parametrize(
    "payload",
    [
        {
            "status": "disabled",
            "enrollment_id": None,
            "expires_at": None,
            "issuer": None,
            "account_label": None,
            "otpauth_uri": "otpauth://forbidden",
            "manual_setup_key": "forbidden",
        },
        {
            "status": "enabled",
            "enrollment_id": str(uuid4()),
            "expires_at": None,
            "issuer": None,
            "account_label": None,
            "otpauth_uri": None,
            "manual_setup_key": None,
        },
        {
            "status": "pending",
            "enrollment_id": None,
            "expires_at": None,
            "issuer": None,
            "account_label": None,
            "otpauth_uri": None,
            "manual_setup_key": None,
        },
        {
            "status": "pending",
            "enrollment_id": str(uuid4()),
            "expires_at": NOW.isoformat(),
            "issuer": "OTC Desk",
            "account_label": "client@example.test",
            "otpauth_uri": "otpauth://partial",
            "manual_setup_key": None,
        },
        {
            "status": "pending",
            "enrollment_id": str(uuid4()),
            "expires_at": NOW.isoformat(),
            "issuer": "OTC Desk",
            "account_label": "client@example.test",
            "otpauth_uri": None,
            "manual_setup_key": "partial",
        },
    ],
)
def test_totp_state_response_rejects_every_impossible_variant(payload) -> None:
    with pytest.raises(ValidationError):
        ClientTOTPStateResponse.model_validate(payload)


def test_route_guards_fail_closed_against_raw_provisioning_on_get() -> None:
    client, _, service = _client()
    safe_internal_error = {
        "code": "internal_error",
        "message": "An unexpected error occurred.",
    }
    service.state = ClientTOTPPendingProvisioningState(
        enrollment_id=uuid4(),
        expires_at=NOW + timedelta(minutes=5),
        issuer="OTC Desk",
        account_label="client@example.test",
        otpauth_uri="otpauth://must-not-leak-on-get",
        manual_setup_key="must-not-leak-on-get",
    )
    get_request_id = "d7031f4f-7a49-472a-a8c3-795f10591d9c"
    get_response = client.get(
        "/api/client/v1/auth/totp",
        headers={REQUEST_ID_HEADER: get_request_id},
    )

    assert get_response.status_code == 500
    assert get_response.json() == safe_internal_error
    assert get_response.headers[REQUEST_ID_HEADER] == get_request_id
    assert service.calls[-1][0] == "status"
    for raw_marker in (
        "otpauth://must-not-leak-on-get",
        "must-not-leak-on-get",
        "GET cannot expose provisioning",
    ):
        assert raw_marker not in get_response.text

    service.state = ClientTOTPPendingSummaryState(
        enrollment_id=uuid4(),
        expires_at=NOW + timedelta(minutes=5),
        issuer="OTC Desk",
        account_label="client@example.test",
    )
    post_request_id = "ecf52e1e-376d-49af-9468-e47623b70277"
    csrf = _csrf()
    csrf["headers"][REQUEST_ID_HEADER] = post_request_id
    post_response = client.post("/api/client/v1/auth/totp/enrollment", **csrf)

    assert post_response.status_code == 500
    assert post_response.json() == safe_internal_error
    assert post_response.headers[REQUEST_ID_HEADER] == post_request_id
    assert service.calls[-1][0] == "begin"
    assert "must return provisioning" not in post_response.text


def test_openapi_encodes_route_specific_exact_totp_variants() -> None:
    schemas = create_app().openapi()["components"]["schemas"]
    status_schema = schemas["ClientTOTPStatusResponse"]
    assert "oneOf" in status_schema and "anyOf" not in status_schema
    status_refs = {item["$ref"].rsplit("/", 1)[-1] for item in status_schema["oneOf"]}
    assert status_refs == {
        "ClientTOTPDisabledResponse",
        "ClientTOTPEnabledResponse",
        "ClientTOTPPendingSummaryResponse",
    }
    assert "ClientTOTPPendingProvisioningResponse" not in status_refs

    exact_fields = {
        "status",
        "enrollment_id",
        "expires_at",
        "issuer",
        "account_label",
        "otpauth_uri",
        "manual_setup_key",
    }
    for name in (
        "ClientTOTPDisabledResponse",
        "ClientTOTPEnabledResponse",
        "ClientTOTPPendingSummaryResponse",
        "ClientTOTPPendingProvisioningResponse",
    ):
        schema = schemas[name]
        assert set(schema["properties"]) == exact_fields
        assert set(schema["required"]) == exact_fields
        assert schema["additionalProperties"] is False

    paths = create_app().openapi()["paths"]
    enrollment_schema = paths["/api/client/v1/auth/totp/enrollment"]["post"][
        "responses"
    ]["200"]["content"]["application/json"]["schema"]
    assert enrollment_schema == {
        "$ref": "#/components/schemas/ClientTOTPPendingProvisioningResponse"
    }


def test_openapi_has_exact_s4_plus_s5_client_surface_after_s6() -> None:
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
    assert get_settings().client_csrf_cookie_name == "otc_client_csrf"

import inspect
from datetime import UTC, datetime, timedelta
from itertools import combinations
from uuid import uuid4

import jwt
import pytest
from starlette.responses import Response

from app.infrastructure.config.settings import Settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.cookies import (
    clear_auth_cookies,
    cookie_config_for,
    set_auth_cookies,
)
from app.infrastructure.security.csrf import CSRFValidationError, enforce_csrf_and_same_origin
from app.infrastructure.security.jwt_tokens import AccessTokenError, AccessTokenService
from app.modules.admin.api.dependencies import require_current_admin


@pytest.mark.parametrize("contour", list(PortalContour))
def test_jwt_tokens_round_trip_for_each_typed_contour(contour: PortalContour) -> None:
    settings = Settings()
    service = AccessTokenService(settings)
    token = service.issue(
        contour=contour,
        subject_id=uuid4(),
        session_id=uuid4(),
    )

    claims = service.decode(token, expected_contour=contour)

    assert claims.contour == contour


@pytest.mark.parametrize(
    ("issued_contour", "expected_contour"),
    [
        (PortalContour.ADMIN_PANEL, PortalContour.CLIENT_PANEL),
        (PortalContour.CLIENT_PANEL, PortalContour.ADMIN_PANEL),
    ],
)
def test_jwt_tokens_reject_opposite_contour_audience(
    issued_contour: PortalContour,
    expected_contour: PortalContour,
) -> None:
    service = AccessTokenService(Settings())
    token = service.issue(
        contour=issued_contour,
        subject_id=uuid4(),
        session_id=uuid4(),
    )

    with pytest.raises(AccessTokenError):
        service.decode(token, expected_contour=expected_contour)


def test_jwt_tokens_reject_tampered_contour_even_with_expected_audience() -> None:
    settings = Settings()
    service = AccessTokenService(settings)

    now = datetime.now(UTC)
    foreign_contour_token = jwt.encode(
        {
            "sub": str(uuid4()),
            "sid": str(uuid4()),
            "contour": "client_panel",
            "typ": "access",
            "jti": str(uuid4()),
            "iss": settings.jwt_issuer,
            "aud": settings.admin_jwt_audience,
            "iat": now,
            "nbf": now,
            "exp": now + timedelta(minutes=5),
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(AccessTokenError):
        service.decode(foreign_contour_token, expected_contour=PortalContour.ADMIN_PANEL)


@pytest.mark.parametrize(
    "claim_overrides",
    [
        {"typ": "refresh"},
        {"sub": "not-a-uuid"},
        {"sid": "not-a-uuid"},
        {"iss": "wrong-issuer"},
    ],
)
def test_jwt_tokens_reject_tampered_required_claims(claim_overrides) -> None:
    settings = Settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(uuid4()),
        "sid": str(uuid4()),
        "contour": PortalContour.CLIENT_PANEL.value,
        "typ": "access",
        "jti": str(uuid4()),
        "iss": settings.jwt_issuer,
        "aud": settings.client_jwt_audience,
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=5),
    }
    payload.update(claim_overrides)
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)

    with pytest.raises(AccessTokenError):
        AccessTokenService(settings).decode(
            token,
            expected_contour=PortalContour.CLIENT_PANEL,
        )


COOKIE_NAME_FIELDS = (
    "admin_access_cookie_name",
    "admin_refresh_cookie_name",
    "admin_csrf_cookie_name",
    "client_access_cookie_name",
    "client_refresh_cookie_name",
    "client_csrf_cookie_name",
)


@pytest.mark.parametrize("first,second", combinations(COOKIE_NAME_FIELDS, 2))
def test_settings_reject_every_pairwise_cookie_name_collision(first: str, second: str) -> None:
    with pytest.raises(ValueError):
        Settings(**{first: "same", second: "same"})


@pytest.mark.parametrize("field_name", COOKIE_NAME_FIELDS)
def test_settings_reject_every_blank_cookie_name(field_name: str) -> None:
    with pytest.raises(ValueError):
        Settings(**{field_name: " "})


def test_admin_csrf_cookie_is_readable() -> None:
    settings = Settings(cookie_secure=False)
    response = Response()

    set_auth_cookies(
        response,
        settings=settings,
        contour=PortalContour.ADMIN_PANEL,
        access_token="access",
        refresh_token="refresh",
        csrf_token="csrf",
        access_max_age=60,
        refresh_max_age=120,
    )

    config = cookie_config_for(settings, PortalContour.ADMIN_PANEL)
    set_cookie_headers = [
        value.decode("latin-1")
        for key, value in response.raw_headers
        if key.decode("latin-1").lower() == "set-cookie"
    ]

    assert any(f"{config.access_cookie_name}=access" in header for header in set_cookie_headers)
    assert any(f"{config.refresh_cookie_name}=refresh" in header for header in set_cookie_headers)
    csrf_headers = [
        header for header in set_cookie_headers if f"{config.csrf_cookie_name}=csrf" in header
    ]
    assert csrf_headers
    assert "HttpOnly" not in csrf_headers[0]


@pytest.mark.parametrize("contour", list(PortalContour))
def test_contour_cookies_use_isolated_names_paths_and_flags(contour: PortalContour) -> None:
    settings = Settings(cookie_secure=True, cookie_samesite="strict", cookie_domain="example.test")
    response = Response()

    set_auth_cookies(
        response,
        settings=settings,
        contour=contour,
        access_token="access",
        refresh_token="refresh",
        csrf_token="csrf",
        access_max_age=60,
        refresh_max_age=120,
    )

    config = cookie_config_for(settings, contour)
    headers = [
        value.decode("latin-1")
        for key, value in response.raw_headers
        if key.decode("latin-1").lower() == "set-cookie"
    ]
    by_name = {header.split("=", 1)[0]: header for header in headers}

    assert set(by_name) == {
        config.access_cookie_name,
        config.refresh_cookie_name,
        config.csrf_cookie_name,
    }
    assert f"Path={config.access_cookie_path}" in by_name[config.access_cookie_name]
    assert f"Path={config.refresh_cookie_path}" in by_name[config.refresh_cookie_name]
    assert f"Path={config.csrf_cookie_path}" in by_name[config.csrf_cookie_name]
    assert "HttpOnly" in by_name[config.access_cookie_name]
    assert "HttpOnly" in by_name[config.refresh_cookie_name]
    assert "HttpOnly" not in by_name[config.csrf_cookie_name]
    assert "Max-Age=60" in by_name[config.access_cookie_name]
    assert "Max-Age=120" in by_name[config.refresh_cookie_name]
    assert "Max-Age=120" in by_name[config.csrf_cookie_name]
    assert all("Secure" in header for header in headers)
    assert all("SameSite=strict" in header for header in headers)
    assert all("Domain=example.test" in header for header in headers)


def test_client_cookie_clear_uses_only_client_names_and_paths() -> None:
    settings = Settings(cookie_secure=False)
    response = Response()

    clear_auth_cookies(
        response,
        settings=settings,
        contour=PortalContour.CLIENT_PANEL,
    )

    config = cookie_config_for(settings, PortalContour.CLIENT_PANEL)
    headers = [
        value.decode("latin-1")
        for key, value in response.raw_headers
        if key.decode("latin-1").lower() == "set-cookie"
    ]
    assert len(headers) == 3
    assert any(
        header.startswith(f"{config.access_cookie_name}=")
        and f"Path={config.access_cookie_path}" in header
        for header in headers
    )
    assert any(
        header.startswith(f"{config.refresh_cookie_name}=")
        and f"Path={config.refresh_cookie_path}" in header
        for header in headers
    )
    assert any(
        header.startswith(f"{config.csrf_cookie_name}=")
        and f"Path={config.csrf_cookie_path}" in header
        for header in headers
    )
    assert all("otc_admin_" not in header for header in headers)


def test_cookie_and_jwt_dispatch_reject_untyped_contours() -> None:
    settings = Settings()

    with pytest.raises(ValueError, match="Unsupported contour"):
        cookie_config_for(settings, "admin_panel")  # type: ignore[arg-type]
    with pytest.raises(AccessTokenError, match="Unsupported contour"):
        AccessTokenService(settings).issue(
            contour="admin_panel",  # type: ignore[arg-type]
            subject_id=uuid4(),
            session_id=uuid4(),
        )


def test_current_admin_dependency_reads_only_admin_access_cookie_name() -> None:
    admin_source = inspect.getsource(require_current_admin)

    assert "settings.admin_access_cookie_name" in admin_source


def test_csrf_accepts_matching_token_and_allowed_origin() -> None:
    enforce_csrf_and_same_origin(
        method="POST",
        csrf_cookie="token",
        csrf_header="token",
        origin="http://localhost:5173",
        referer=None,
        allowed_origins=("http://localhost:5173",),
    )


@pytest.mark.parametrize(
    ("csrf_cookie", "csrf_header", "origin"),
    [
        (None, "token", "http://localhost:5173"),
        ("token", "different", "http://localhost:5173"),
        ("token", "token", "https://evil.test"),
    ],
)
def test_csrf_rejects_missing_mismatch_or_cross_origin(
    csrf_cookie,
    csrf_header,
    origin,
) -> None:
    with pytest.raises(CSRFValidationError):
        enforce_csrf_and_same_origin(
            method="POST",
            csrf_cookie=csrf_cookie,
            csrf_header=csrf_header,
            origin=origin,
            referer=None,
            allowed_origins=("http://localhost:5173",),
        )

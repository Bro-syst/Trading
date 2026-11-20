import logging
from itertools import combinations
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.infrastructure.config.settings import (
    ACCEPTED_PRODUCTION_COOKIE_POLICIES,
    COMMITTED_SECRET_PLACEHOLDER,
    DEVELOPMENT_IDEMPOTENCY_HMAC_KEY,
    DEVELOPMENT_JWT_SECRET_KEY,
    DEVELOPMENT_PASSWORD_DELIVERY_WRAP_KEY,
    DEVELOPMENT_TOTP_SECRET_WRAP_KEY,
    FORBIDDEN_PRODUCTION_SECRET_VALUES,
    Settings,
)

PRODUCTION_SETTINGS = {
    "app_env": "prod",
    "debug": False,
    "db_echo": False,
    "admin_panel_frontend_origin": "https://admin.portal.example",
    "client_panel_frontend_origin": "https://client.portal.example",
    "jwt_secret_key": "production-jwt-secret-0123456789abcdef",
    "totp_secret_wrap_key": "production-totp-wrap-key-0123456789abcdef",
    "idempotency_hmac_key": "production-idempotency-key-0123456789abcdef",
    "password_delivery_wrap_key": "production-delivery-key-0123456789abcdef",
    "email_delivery_provider": "smtp",
    "smtp_host": "smtp.portal.example",
    "smtp_username": "portal-worker",
    "smtp_password": "production-smtp-password",
    "smtp_from_address": "no-reply@portal.example",
    "cookie_secure": True,
    "cookie_samesite": "lax",
    "cors_allowed_origins": (
        "https://admin.portal.example",
        "https://client.portal.example",
    ),
}
SECRET_ENVIRONMENT_NAMES = {
    "jwt_secret_key": "OTC_JWT_SECRET_KEY",
    "totp_secret_wrap_key": "OTC_TOTP_SECRET_WRAP_KEY",
    "idempotency_hmac_key": "OTC_IDEMPOTENCY_HMAC_KEY",
    "password_delivery_wrap_key": "OTC_PASSWORD_DELIVERY_WRAP_KEY",
}
COOKIE_NAME_FIELDS = (
    "admin_access_cookie_name",
    "admin_refresh_cookie_name",
    "admin_csrf_cookie_name",
    "client_access_cookie_name",
    "client_refresh_cookie_name",
    "client_csrf_cookie_name",
)


def _production_settings(**overrides: object) -> Settings:
    values = {**PRODUCTION_SETTINGS, **overrides}
    return Settings(**values)


def test_settings_use_otc_prefix_and_frontend_origins(monkeypatch) -> None:
    monkeypatch.setenv("OTC_APP_NAME", "Custom OTC Desk Backend")
    monkeypatch.setenv(
        "OTC_CORS_ALLOWED_ORIGINS",
        "http://localhost:5173,http://localhost:5174,http://x.test",
    )

    settings = Settings()

    assert settings.app_name == "Custom OTC Desk Backend"
    assert settings.cors_allowed_origins == (
        "http://localhost:5173",
        "http://localhost:5174",
        "http://x.test",
    )
    assert "SOURCE_TEMPLATE" not in settings.model_config["env_prefix"]


def test_client_contour_settings_defaults_are_frozen() -> None:
    settings = Settings()

    assert settings.client_panel_frontend_origin == "http://localhost:5174"
    assert settings.client_jwt_audience == "otc-client"
    assert settings.client_access_cookie_name == "otc_client_at"
    assert settings.client_refresh_cookie_name == "otc_client_rt"
    assert settings.client_csrf_cookie_name == "otc_client_csrf"
    assert settings.client_access_cookie_path == "/api/client/v1"
    assert settings.client_refresh_cookie_path == "/api/client/v1/auth/refresh"
    assert settings.client_csrf_cookie_path == "/"
    assert settings.client_login_max_failed_attempts == 5
    assert settings.client_login_lock_seconds == 900
    assert settings.client_totp_login_challenge_ttl_seconds == 300
    assert settings.client_totp_login_challenge_max_attempts == 5
    assert settings.admin_totp_login_challenge_ttl_seconds == 300
    assert settings.admin_totp_login_challenge_max_attempts == 5
    assert settings.session_idle_timeout_seconds == 3_600
    assert settings.auth_retention_days == 30
    assert settings.auth_prune_batch_size == 500
    assert settings.auth_prune_max_batches == 100
    assert settings.log_level == "INFO"
    assert settings.idempotency_hmac_key.startswith(
        "otc-development-idempotency-hmac-key"
    )
    assert settings.totp_secret_previous_wrap_keys == ()
    assert settings.password_delivery_previous_wrap_keys == ()
    assert settings.email_delivery_provider == "disabled"
    assert settings.cors_allowed_origins == (
        "http://localhost:5173",
        "http://localhost:5174",
    )


@pytest.mark.parametrize("value", ["TRACE", "", 10, object()])
def test_log_level_rejects_unsupported_values(value: object) -> None:
    with pytest.raises(ValidationError):
        Settings(log_level=value)


def test_production_rejects_debug_log_level_and_accepts_bounded_levels() -> None:
    with pytest.raises(ValidationError) as exc_info:
        _production_settings(log_level="DEBUG")
    assert "OTC_LOG_LEVEL" in str(exc_info.value)
    assert _production_settings(log_level="warning").log_level == "WARNING"


@pytest.mark.parametrize(
    "overrides",
    [
        {"access_token_ttl_seconds": 901, "session_idle_timeout_seconds": 900},
        {
            "refresh_token_ttl_seconds": 3_599,
            "session_idle_timeout_seconds": 3_600,
        },
    ],
)
def test_session_idle_window_is_bounded_by_token_lifecycle(
    overrides: dict[str, int],
) -> None:
    with pytest.raises(ValidationError):
        Settings(**overrides)


def test_client_contour_settings_support_exact_environment_names(monkeypatch) -> None:
    monkeypatch.setenv("OTC_CLIENT_PANEL_FRONTEND_ORIGIN", "https://client.test/")
    monkeypatch.setenv("OTC_CLIENT_JWT_AUDIENCE", "client-audience")
    monkeypatch.setenv("OTC_CLIENT_ACCESS_COOKIE_NAME", "client_at")
    monkeypatch.setenv("OTC_CLIENT_REFRESH_COOKIE_NAME", "client_rt")
    monkeypatch.setenv("OTC_CLIENT_CSRF_COOKIE_NAME", "client_csrf")
    monkeypatch.setenv("OTC_CLIENT_ACCESS_COOKIE_PATH", "/client")
    monkeypatch.setenv("OTC_CLIENT_REFRESH_COOKIE_PATH", "/client/refresh")
    monkeypatch.setenv("OTC_CLIENT_CSRF_COOKIE_PATH", "/")
    monkeypatch.setenv("OTC_CLIENT_LOGIN_MAX_FAILED_ATTEMPTS", "8")
    monkeypatch.setenv("OTC_CLIENT_LOGIN_LOCK_SECONDS", "1200")
    monkeypatch.setenv("OTC_CLIENT_TOTP_LOGIN_CHALLENGE_TTL_SECONDS", "600")
    monkeypatch.setenv("OTC_CLIENT_TOTP_LOGIN_CHALLENGE_MAX_ATTEMPTS", "7")
    monkeypatch.setenv(
        "OTC_CORS_ALLOWED_ORIGINS",
        "http://localhost:5173,https://client.test/",
    )

    settings = Settings()

    assert settings.client_panel_frontend_origin == "https://client.test"
    assert settings.client_jwt_audience == "client-audience"
    assert settings.client_access_cookie_name == "client_at"
    assert settings.client_refresh_cookie_name == "client_rt"
    assert settings.client_csrf_cookie_name == "client_csrf"
    assert settings.client_access_cookie_path == "/client"
    assert settings.client_refresh_cookie_path == "/client/refresh"
    assert settings.client_login_max_failed_attempts == 8
    assert settings.client_login_lock_seconds == 1200
    assert settings.client_totp_login_challenge_ttl_seconds == 600
    assert settings.client_totp_login_challenge_max_attempts == 7
    assert settings.cors_allowed_origins == (
        "http://localhost:5173",
        "https://client.test",
    )


def test_admin_totp_challenge_settings_use_dedicated_environment_names(monkeypatch) -> None:
    monkeypatch.setenv("OTC_ADMIN_TOTP_LOGIN_CHALLENGE_TTL_SECONDS", "600")
    monkeypatch.setenv("OTC_ADMIN_TOTP_LOGIN_CHALLENGE_MAX_ATTEMPTS", "7")

    settings = Settings()

    assert settings.admin_totp_login_challenge_ttl_seconds == 600
    assert settings.admin_totp_login_challenge_max_attempts == 7


@pytest.mark.parametrize(
    "overrides",
    [
        {"client_panel_frontend_origin": "not-an-origin"},
        {"client_panel_frontend_origin": "http://localhost:5173"},
        {"client_jwt_audience": ""},
        {"client_jwt_audience": "otc-admin"},
        {"client_access_cookie_path": "api/client/v1"},
        {"client_refresh_cookie_path": "/api/other/refresh"},
        {"client_csrf_cookie_path": "/api/client/v1"},
        {"cors_allowed_origins": ("http://localhost:5173",)},
    ],
)
def test_client_contour_settings_reject_unsafe_cross_field_values(overrides) -> None:
    with pytest.raises(ValueError):
        Settings(**overrides)


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("client_login_max_failed_attempts", 2),
        ("client_login_max_failed_attempts", 21),
        ("client_login_lock_seconds", 59),
        ("client_login_lock_seconds", 86_401),
        ("client_totp_login_challenge_ttl_seconds", 59),
        ("client_totp_login_challenge_ttl_seconds", 901),
        ("client_totp_login_challenge_max_attempts", 2),
        ("client_totp_login_challenge_max_attempts", 11),
        ("admin_totp_login_challenge_ttl_seconds", 59),
        ("admin_totp_login_challenge_ttl_seconds", 901),
        ("admin_totp_login_challenge_max_attempts", 2),
        ("admin_totp_login_challenge_max_attempts", 11),
    ],
)
def test_client_login_protection_bounds_are_enforced(field_name: str, value: int) -> None:
    with pytest.raises(ValueError):
        Settings(**{field_name: value})


def test_idempotency_hmac_key_uses_exact_environment_name(monkeypatch) -> None:
    monkeypatch.setenv(
        "OTC_IDEMPOTENCY_HMAC_KEY",
        "production-idempotency-hmac-key-minimum-32-bytes",
    )

    settings = Settings()
    assert settings.idempotency_hmac_key == (
        "production-idempotency-hmac-key-minimum-32-bytes"
    )
    assert "production-idempotency-hmac-key-minimum-32-bytes" not in repr(settings)


def test_idempotency_hmac_key_is_required_strength_and_prod_safe() -> None:
    with pytest.raises(ValueError, match="IDEMPOTENCY_HMAC_KEY"):
        Settings(idempotency_hmac_key="short")
    with pytest.raises(ValueError, match="deployment-specific value"):
        _production_settings(idempotency_hmac_key=DEVELOPMENT_IDEMPOTENCY_HMAC_KEY)


@pytest.mark.parametrize(
    "field_name",
    tuple(SECRET_ENVIRONMENT_NAMES),
)
@pytest.mark.parametrize("placeholder", sorted(FORBIDDEN_PRODUCTION_SECRET_VALUES))
def test_production_rejects_every_committed_secret_for_every_secret_field_safely(
    field_name: str,
    placeholder: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ValidationError) as exc_info:
        _production_settings(**{field_name: placeholder})

    assert any(error["loc"] == (field_name,) for error in exc_info.value.errors())
    assert SECRET_ENVIRONMENT_NAMES[field_name] in str(exc_info.value)
    assert placeholder not in str(exc_info.value)
    assert placeholder not in repr(exc_info.value)
    assert placeholder not in repr(exc_info.value.args)
    assert placeholder not in caplog.text


def test_forbidden_production_secret_registry_covers_defaults_and_env_sample() -> None:
    assert FORBIDDEN_PRODUCTION_SECRET_VALUES == {
        DEVELOPMENT_JWT_SECRET_KEY,
        DEVELOPMENT_TOTP_SECRET_WRAP_KEY,
        DEVELOPMENT_IDEMPOTENCY_HMAC_KEY,
        DEVELOPMENT_PASSWORD_DELIVERY_WRAP_KEY,
        COMMITTED_SECRET_PLACEHOLDER,
    }
    assert Settings.model_fields["jwt_secret_key"].default == DEVELOPMENT_JWT_SECRET_KEY
    assert (
        Settings.model_fields["totp_secret_wrap_key"].default
        == DEVELOPMENT_TOTP_SECRET_WRAP_KEY
    )
    assert (
        Settings.model_fields["idempotency_hmac_key"].default
        == DEVELOPMENT_IDEMPOTENCY_HMAC_KEY
    )
    assert (
        Settings.model_fields["password_delivery_wrap_key"].default
        == DEVELOPMENT_PASSWORD_DELIVERY_WRAP_KEY
    )

    env_example = (Path(__file__).resolve().parents[1] / ".env.example").read_text(
        encoding="utf-8"
    )
    for environment_name in SECRET_ENVIRONMENT_NAMES.values():
        assert f"{environment_name}={COMMITTED_SECRET_PLACEHOLDER}" in env_example


@pytest.mark.parametrize("field_name", tuple(SECRET_ENVIRONMENT_NAMES))
@pytest.mark.parametrize("committed_value", sorted(FORBIDDEN_PRODUCTION_SECRET_VALUES))
def test_production_secret_detection_is_exact_not_substring_based(
    field_name: str,
    committed_value: str,
) -> None:
    near_match = f"{committed_value}-deployment-unique"

    settings = _production_settings(**{field_name: near_match})

    assert getattr(settings, field_name) == near_match


def test_production_accepts_injected_secrets_without_repr_or_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    injected_secrets = {
        "jwt_secret_key": "injected-jwt-secret-8f7e6d5c4b3a0123456789",
        "totp_secret_wrap_key": "injected-totp-secret-8f7e6d5c4b3a0123456789",
        "idempotency_hmac_key": "injected-idempotency-secret-8f7e6d5c4b3a",
        "password_delivery_wrap_key": "injected-delivery-secret-8f7e6d5c4b3a012",
    }
    caplog.set_level(logging.DEBUG)

    settings = _production_settings(**injected_secrets)

    for field_name, injected_secret in injected_secrets.items():
        assert getattr(settings, field_name) == injected_secret
        assert injected_secret not in repr(settings)
        assert injected_secret not in caplog.text


@pytest.mark.parametrize(
    ("field_name", "unsafe_value", "environment_name"),
    [
        ("debug", True, "OTC_DEBUG"),
        ("db_echo", True, "OTC_DB_ECHO"),
        ("cookie_secure", False, "OTC_COOKIE_SECURE"),
    ],
)
def test_production_rejects_unsafe_runtime_flags_at_the_field(
    field_name: str,
    unsafe_value: bool,
    environment_name: str,
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        _production_settings(**{field_name: unsafe_value})

    assert any(error["loc"] == (field_name,) for error in exc_info.value.errors())
    assert environment_name in str(exc_info.value)


@pytest.mark.parametrize(
    ("raw_app_env", "expected_app_env"),
    [
        ("dev", "dev"),
        (" TEST ", "test"),
        ("PrOd", "prod"),
    ],
)
def test_app_env_accepts_only_case_normalized_canonical_profiles(
    raw_app_env: str,
    expected_app_env: str,
) -> None:
    settings = _production_settings(app_env=raw_app_env)

    assert settings.app_env == expected_app_env


@pytest.mark.parametrize(
    "invalid_app_env",
    [
        "",
        " ",
        "production",
        "prd",
        "stage",
        "staging",
        "development",
        "qa",
        "unknown",
    ],
)
def test_app_env_rejects_empty_aliases_and_unknown_profiles(
    invalid_app_env: str,
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        Settings(app_env=invalid_app_env)

    app_env_errors = [
        error for error in exc_info.value.errors() if error["loc"] == ("app_env",)
    ]
    assert len(app_env_errors) == 1
    assert app_env_errors[0]["msg"] == (
        "Value error, OTC_APP_ENV must be one of: dev, test, prod."
    )


@pytest.mark.parametrize("app_env", ["dev", "test"])
def test_non_production_profiles_keep_local_http_defaults_usable(app_env: str) -> None:
    settings = Settings(app_env=app_env, cookie_secure=False)

    assert settings.debug is False
    assert settings.db_echo is False
    assert settings.cookie_secure is False
    assert settings.admin_panel_frontend_origin == "http://localhost:5173"
    assert settings.client_panel_frontend_origin == "http://localhost:5174"


@pytest.mark.parametrize(
    ("field_name", "origin"),
    [
        ("admin_panel_frontend_origin", "http://admin.portal.example"),
        ("client_panel_frontend_origin", "http://client.portal.example"),
        ("admin_panel_frontend_origin", "https://localhost"),
        ("client_panel_frontend_origin", "https://api.localhost"),
        ("admin_panel_frontend_origin", "https://127.0.0.2"),
        ("client_panel_frontend_origin", "https://[::1]"),
    ],
)
def test_production_rejects_http_and_loopback_frontend_origins_at_the_field(
    field_name: str,
    origin: str,
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        _production_settings(**{field_name: origin})

    assert any(error["loc"] == (field_name,) for error in exc_info.value.errors())
    environment_name = {
        "admin_panel_frontend_origin": "OTC_ADMIN_PANEL_FRONTEND_ORIGIN",
        "client_panel_frontend_origin": "OTC_CLIENT_PANEL_FRONTEND_ORIGIN",
    }[field_name]
    assert environment_name in str(exc_info.value)


@pytest.mark.parametrize(
    "unsafe_origin",
    [
        "http://extra.portal.example",
        "https://localhost",
        "https://worker.localhost",
        "https://127.0.0.10",
        "https://[::1]",
    ],
)
def test_production_rejects_every_unsafe_cors_origin(unsafe_origin: str) -> None:
    trusted_origins = (
        "https://admin.portal.example",
        "https://client.portal.example",
    )
    origins = (*trusted_origins, unsafe_origin)

    with pytest.raises(ValidationError) as exc_info:
        _production_settings(cors_allowed_origins=origins)

    assert any(
        error["loc"] == ("cors_allowed_origins",)
        for error in exc_info.value.errors()
    )
    assert "OTC_CORS_ALLOWED_ORIGINS" in str(exc_info.value)


@pytest.mark.parametrize("wildcard_origin", ["*", "https://*.portal.example"])
def test_cors_rejects_wildcards_in_every_environment(wildcard_origin: str) -> None:
    with pytest.raises(ValidationError, match="must not contain wildcard origins"):
        Settings(
            cors_allowed_origins=(
                "http://localhost:5173",
                "http://localhost:5174",
                wildcard_origin,
            )
        )


@pytest.mark.parametrize("samesite", ["lax", "strict", "none"])
def test_production_accepts_only_documented_secure_cookie_policies(samesite: str) -> None:
    settings = _production_settings(cookie_secure=True, cookie_samesite=samesite)

    assert (settings.cookie_secure, settings.cookie_samesite) in (
        ACCEPTED_PRODUCTION_COOKIE_POLICIES
    )


def test_samesite_none_requires_secure_cookies_in_non_production_too() -> None:
    secret_marker = "same-site-validation-secret-marker-0123456789"
    with pytest.raises(ValidationError, match="SameSite=None requires") as exc_info:
        Settings(
            app_env="dev",
            cookie_secure=False,
            cookie_samesite="none",
            jwt_secret_key=secret_marker,
        )

    cookie_samesite_errors = [
        error
        for error in exc_info.value.errors()
        if error["loc"] == ("cookie_samesite",)
    ]
    assert len(cookie_samesite_errors) == 1
    assert cookie_samesite_errors[0]["msg"] == (
        "Value error, SameSite=None requires Secure cookies."
    )
    assert secret_marker not in str(exc_info.value)


@pytest.mark.parametrize(("left", "right"), combinations(COOKIE_NAME_FIELDS, 2))
def test_every_admin_and_client_cookie_name_pair_must_be_distinct(
    left: str,
    right: str,
) -> None:
    duplicate_name = "duplicate_cookie_name"

    with pytest.raises(ValidationError, match="cookie names must be globally unique"):
        Settings(**{left: duplicate_name, right: duplicate_name})


@pytest.mark.parametrize(
    "overrides",
    [
        {"admin_refresh_cookie_path": "/api/client/v1/auth/refresh"},
        {"admin_refresh_cookie_path": "/api/admin/v10/auth/refresh"},
        {"admin_csrf_cookie_path": "/api/admin/v1"},
        {"client_refresh_cookie_path": "/api/admin/v1/auth/refresh"},
        {"client_refresh_cookie_path": "/api/client/v10/auth/refresh"},
        {"client_csrf_cookie_path": "/api/client/v1"},
    ],
)
def test_cookie_paths_preserve_contour_containment(overrides: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        Settings(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {"jwt_secret_key": "short"},
        {"totp_secret_wrap_key": "short"},
        {"cookie_samesite": "invalid"},
        {"cors_allowed_origins": ()},
        {"cors_allowed_origins": 42},
        {"client_panel_frontend_origin": "http://localhost:invalid-port"},
        {"client_panel_frontend_origin": "http://user:password@client.test"},
        {"client_panel_frontend_origin": "http://client.test/path"},
        {"client_panel_frontend_origin": "http://client.test///"},
        {"client_panel_frontend_origin": "http://client.test."},
        {"client_panel_frontend_origin": "http://client\n.test"},
        {"client_panel_frontend_origin": "http://client..test"},
        {"client_panel_frontend_origin": "http://[fe80::1%25en0]"},
        {"client_panel_frontend_origin": "http://example.test\\unsafe"},
        {"client_panel_frontend_origin": "http://127.1"},
        {"client_panel_frontend_origin": "http://0177.0.0.1"},
        {"client_panel_frontend_origin": "http://0x7f000001"},
        {"client_panel_frontend_origin": "http://2130706433"},
        {
            "cors_allowed_origins": (
                "http://localhost:5174",
            )
        },
    ],
)
def test_settings_reject_additional_unsafe_security_values(overrides) -> None:
    with pytest.raises(ValueError):
        Settings(**overrides)


def test_totp_previous_wrap_keys_support_rotation_from_environment(monkeypatch) -> None:
    first = "previous-totp-wrap-key-one-0123456789abcdef"
    second = "previous-totp-wrap-key-two-0123456789abcdef"
    monkeypatch.setenv(
        "OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS",
        f" {first}, {second} ",
    )

    settings = Settings()

    assert settings.totp_secret_previous_wrap_keys == (first, second)


@pytest.mark.parametrize(
    "previous_keys",
    [
        "short",
        "valid-previous-totp-wrap-key-0123456789abcdef,",
        (
            "duplicate-previous-totp-wrap-key-0123456789abcdef",
            "duplicate-previous-totp-wrap-key-0123456789abcdef",
        ),
        tuple(
            f"previous-totp-wrap-key-{index}-0123456789abcdef"
            for index in range(5)
        ),
    ],
)
def test_totp_previous_wrap_keys_fail_closed(previous_keys: object) -> None:
    with pytest.raises(ValidationError):
        Settings(totp_secret_previous_wrap_keys=previous_keys)


def test_active_totp_wrap_key_cannot_also_be_previous() -> None:
    active = "active-and-previous-totp-wrap-key-0123456789abcdef"

    with pytest.raises(ValidationError, match="must not also be configured"):
        Settings(
            totp_secret_wrap_key=active,
            totp_secret_previous_wrap_keys=(active,),
        )


def test_password_delivery_previous_keys_support_bounded_rotation_from_environment(
    monkeypatch,
) -> None:
    first = "previous-delivery-wrap-key-one-0123456789abcdef"
    second = "previous-delivery-wrap-key-two-0123456789abcdef"
    monkeypatch.setenv(
        "OTC_PASSWORD_DELIVERY_PREVIOUS_WRAP_KEYS",
        f" {first}, {second} ",
    )

    settings = Settings()

    assert settings.password_delivery_previous_wrap_keys == (first, second)


@pytest.mark.parametrize(
    "previous_keys",
    [
        "short",
        "valid-previous-delivery-wrap-key-0123456789abcdef,",
        (
            "duplicate-previous-delivery-wrap-key-0123456789abcdef",
            "duplicate-previous-delivery-wrap-key-0123456789abcdef",
        ),
        tuple(
            f"previous-delivery-wrap-key-{index}-0123456789abcdef"
            for index in range(5)
        ),
    ],
)
def test_password_delivery_previous_keys_fail_closed(previous_keys: object) -> None:
    with pytest.raises(ValidationError):
        Settings(password_delivery_previous_wrap_keys=previous_keys)


def test_active_password_delivery_key_cannot_also_be_previous() -> None:
    active = "active-and-previous-delivery-wrap-key-0123456789abcdef"

    with pytest.raises(ValidationError, match="must not also be configured"):
        Settings(
            password_delivery_wrap_key=active,
            password_delivery_previous_wrap_keys=(active,),
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"email_delivery_provider": "disabled"},
        {"smtp_security": "none"},
        {"smtp_host": ""},
        {"smtp_username": ""},
        {"smtp_password": ""},
        {"smtp_from_address": ""},
        {"smtp_from_address": "invalid-address"},
    ],
)
def test_production_password_delivery_configuration_fails_closed(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        _production_settings(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {"email_delivery_retry_base_seconds": 61, "email_delivery_retry_max_seconds": 60},
        {"email_provider_timeout_seconds": 15, "email_delivery_lease_seconds": 20},
    ],
)
def test_email_delivery_timing_invariants_fail_closed(
    overrides: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        Settings(**overrides)


@pytest.mark.parametrize(
    "duplicate_field",
    ["jwt_secret_key", "totp_secret_wrap_key", "idempotency_hmac_key"],
)
def test_password_delivery_key_is_isolated_from_other_security_keys(
    duplicate_field: str,
) -> None:
    delivery_key = "shared-delivery-security-key-0123456789abcdef"

    with pytest.raises(ValidationError, match="must be distinct"):
        Settings(
            password_delivery_wrap_key=delivery_key,
            **{duplicate_field: delivery_key},
        )


def test_cors_origins_are_normalized_and_deduplicated() -> None:
    settings = Settings(
        cors_allowed_origins=(
            "HTTP://LOCALHOST:5173/",
            "http://localhost:5174/",
            "http://localhost:5173",
        )
    )

    assert settings.cors_allowed_origins == (
        "http://localhost:5173",
        "http://localhost:5174",
    )


def test_cors_origins_deduplicate_default_port_equivalents() -> None:
    settings = Settings(
        admin_panel_frontend_origin="http://example.test",
        cors_allowed_origins=(
            "HTTP://EXAMPLE.TEST:80/",
            "http://example.test",
            "http://localhost:5174",
        ),
    )

    assert settings.cors_allowed_origins == (
        "http://example.test",
        "http://localhost:5174",
    )


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("HTTP://EXAMPLE.TEST:80/", "http://example.test"),
        ("HTTPS://BÜCHER.EXAMPLE:443/", "https://xn--bcher-kva.example"),
        ("http://127.0.0.1:80/", "http://127.0.0.1"),
        ("https://[2001:0DB8:0:0::1]:443/", "https://[2001:db8::1]"),
        ("https://EXAMPLE.TEST:8443", "https://example.test:8443"),
    ],
)
def test_frontend_origins_use_canonical_browser_spelling(origin: str, expected: str) -> None:
    settings = Settings(
        admin_panel_frontend_origin=origin,
        cors_allowed_origins=(origin, "http://localhost:5174"),
    )

    assert settings.admin_panel_frontend_origin == expected
    assert settings.cors_allowed_origins == (expected, "http://localhost:5174")


@pytest.mark.parametrize("ignored_code_point", ["\u2064", "\u180f"])
def test_uts46_ignored_code_points_match_browser_origin_serialization(
    ignored_code_point: str,
) -> None:
    unicode_alias = f"http://exa{ignored_code_point}mple.test"
    settings = Settings(
        admin_panel_frontend_origin=unicode_alias,
        cors_allowed_origins=(
            unicode_alias,
            "http://example.test",
            "http://localhost:5174",
        ),
    )

    assert settings.admin_panel_frontend_origin == "http://example.test"
    assert settings.cors_allowed_origins == (
        "http://example.test",
        "http://localhost:5174",
    )


def test_capital_sharp_s_matches_browser_origin_and_deduplicates_cors() -> None:
    unicode_alias = "http://exa\u1e9emple.test"
    settings = Settings(
        admin_panel_frontend_origin=unicode_alias,
        cors_allowed_origins=(
            unicode_alias,
            "http://exassmple.test",
            "http://localhost:5174",
        ),
    )

    assert settings.admin_panel_frontend_origin == "http://exassmple.test"
    assert settings.cors_allowed_origins == (
        "http://exassmple.test",
        "http://localhost:5174",
    )


def test_lowercase_sharp_s_preserves_punycode_and_differs_from_plain_ss() -> None:
    unicode_origin = "http://exa\u00dfmple.test"
    alabel_origin = "http://xn--example-2va.test"
    plain_ss_origin = "http://exassmple.test"
    settings = Settings(
        admin_panel_frontend_origin=unicode_origin,
        client_panel_frontend_origin=plain_ss_origin,
        cors_allowed_origins=(unicode_origin, alabel_origin, plain_ss_origin),
    )

    assert settings.admin_panel_frontend_origin == alabel_origin
    assert settings.client_panel_frontend_origin == plain_ss_origin
    assert settings.cors_allowed_origins == (alabel_origin, plain_ss_origin)


@pytest.mark.parametrize(
    ("admin_origin", "client_origin"),
    [
        ("http://EXAMPLE.test", "http://example.test"),
        ("HTTP://example.test", "http://example.test"),
        ("http://example.test:80", "http://example.test"),
        ("https://example.test:443", "https://example.test"),
        ("https://bücher.example", "https://xn--bcher-kva.example:443"),
        ("https://[2001:0DB8::1]", "https://[2001:db8:0:0:0:0:0:1]:443"),
        ("http://exa\u2064mple.test", "http://example.test"),
        ("http://exa\u180fmple.test", "http://example.test"),
        ("http://exa\u1e9emple.test", "http://exassmple.test"),
    ],
)
def test_equivalent_browser_origins_cannot_cross_contours(
    admin_origin: str,
    client_origin: str,
) -> None:
    with pytest.raises(ValueError, match="frontend origins must be different"):
        Settings(
            admin_panel_frontend_origin=admin_origin,
            client_panel_frontend_origin=client_origin,
            cors_allowed_origins=(admin_origin, client_origin),
        )


@pytest.mark.parametrize(
    "origin",
    [
        "http://\u2603.example",
        "http://\u0378.example",
        "http://xn--.example",
    ],
)
def test_frontend_origins_reject_invalid_idna_fail_closed(origin: str) -> None:
    with pytest.raises(ValueError, match="valid HTTP\\(S\\) origins"):
        Settings(client_panel_frontend_origin=origin)


@pytest.mark.parametrize(
    "origin",
    [
        "http://[::ffff:127.0.0.1]",
        "http://[::ffff:7f00:1]",
    ],
)
def test_frontend_origins_reject_ipv4_mapped_ipv6_fail_closed(origin: str) -> None:
    with pytest.raises(ValueError, match="valid HTTP\\(S\\) origins"):
        Settings(client_panel_frontend_origin=origin)


def test_blank_cookie_domain_is_host_only() -> None:
    settings = Settings(cookie_domain="")

    assert settings.cookie_domain is None

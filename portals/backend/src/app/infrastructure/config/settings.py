from functools import cache
from ipaddress import IPv6Address, ip_address
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import idna
from pydantic import Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[4]
DEVELOPMENT_JWT_SECRET_KEY = "otc-development-secret-minimum-32-bytes"
DEVELOPMENT_TOTP_SECRET_WRAP_KEY = (
    "otc-development-totp-wrap-key-minimum-32-bytes"
)
DEVELOPMENT_IDEMPOTENCY_HMAC_KEY = (
    "otc-development-idempotency-hmac-key-minimum-32-bytes"
)
DEVELOPMENT_PASSWORD_DELIVERY_WRAP_KEY = (
    "otc-development-password-delivery-wrap-key-minimum-32-bytes"
)
COMMITTED_SECRET_PLACEHOLDER = "replace-with-at-least-32-characters"
FORBIDDEN_PRODUCTION_SECRET_VALUES = frozenset(
    {
        DEVELOPMENT_JWT_SECRET_KEY,
        DEVELOPMENT_TOTP_SECRET_WRAP_KEY,
        DEVELOPMENT_IDEMPOTENCY_HMAC_KEY,
        DEVELOPMENT_PASSWORD_DELIVERY_WRAP_KEY,
        COMMITTED_SECRET_PLACEHOLDER,
    }
)
ACCEPTED_PRODUCTION_COOKIE_POLICIES = frozenset(
    {
        (True, "lax"),
        (True, "strict"),
        (True, "none"),
    }
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OTC_",
        case_sensitive=False,
        extra="ignore",
        env_file=str(PROJECT_ROOT / ".env"),
        hide_input_in_errors=True,
        validate_default=True,
    )

    app_name: str = "OTC Desk Backend"
    app_version: str = "0.1.0"
    app_env: str = "dev"
    debug: bool = False
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://db_user:password@127.0.0.1:5432/otc"
    database_schema: Literal["public", "auth"] = "public"
    db_echo: bool = False
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout_seconds: int = Field(default=10, ge=1, le=120)
    db_connect_timeout_seconds: int = Field(default=5, ge=1, le=60)
    db_statement_timeout_ms: int = Field(default=30_000, ge=1_000, le=300_000)
    operational_readiness_timeout_seconds: int = Field(default=3, ge=1, le=30)

    admin_panel_frontend_origin: str = "http://localhost:5173"
    client_panel_frontend_origin: str = "http://localhost:5174"
    password_setup_token_ttl_seconds: int = Field(default=604_800, ge=300)

    jwt_secret_key: str = Field(default=DEVELOPMENT_JWT_SECRET_KEY, repr=False)
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "otc-backend"
    admin_jwt_audience: str = "otc-admin"
    client_jwt_audience: str = "otc-client"
    access_token_ttl_seconds: int = Field(default=900, ge=60)
    refresh_token_ttl_seconds: int = Field(default=2_592_000, ge=300)
    session_idle_timeout_seconds: int = Field(default=3_600, ge=300, le=604_800)
    auth_retention_days: int = Field(default=30, ge=1, le=365)
    auth_prune_batch_size: int = Field(default=500, ge=1, le=5_000)
    auth_prune_max_batches: int = Field(default=100, ge=1, le=10_000)

    cookie_secure: bool = True
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cookie_domain: str | None = None
    csrf_header_name: str = "X-CSRF-Token"

    admin_access_cookie_name: str = "otc_admin_at"
    admin_refresh_cookie_name: str = "otc_admin_rt"
    admin_csrf_cookie_name: str = "otc_admin_csrf"
    admin_access_cookie_path: str = "/api/admin/v1"
    admin_refresh_cookie_path: str = "/api/admin/v1/auth/refresh"
    admin_csrf_cookie_path: str = "/"

    client_access_cookie_name: str = "otc_client_at"
    client_refresh_cookie_name: str = "otc_client_rt"
    client_csrf_cookie_name: str = "otc_client_csrf"
    client_access_cookie_path: str = "/api/client/v1"
    client_refresh_cookie_path: str = "/api/client/v1/auth/refresh"
    client_csrf_cookie_path: str = "/"

    client_login_max_failed_attempts: int = Field(default=5, ge=3, le=20)
    client_login_lock_seconds: int = Field(default=900, ge=60, le=86_400)
    client_totp_login_challenge_ttl_seconds: int = Field(default=300, ge=60, le=900)
    client_totp_login_challenge_max_attempts: int = Field(default=5, ge=3, le=10)
    admin_totp_login_challenge_ttl_seconds: int = Field(default=300, ge=60, le=900)
    admin_totp_login_challenge_max_attempts: int = Field(default=5, ge=3, le=10)

    totp_issuer_name: str = "OTC Desk"
    totp_digits: int = Field(default=6, ge=6, le=8)
    totp_period_seconds: int = Field(default=30, ge=15, le=120)
    totp_allowed_drift_steps: int = Field(default=1, ge=0, le=3)
    totp_secret_num_bytes: int = Field(default=20, ge=10, le=64)
    totp_pending_enrollment_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    totp_secret_wrap_key: str = Field(
        default=DEVELOPMENT_TOTP_SECRET_WRAP_KEY,
        repr=False,
    )
    totp_secret_previous_wrap_keys: Annotated[tuple[str, ...], NoDecode] = Field(
        default=(),
        repr=False,
    )
    idempotency_hmac_key: str = Field(
        default=DEVELOPMENT_IDEMPOTENCY_HMAC_KEY,
        repr=False,
    )
    password_delivery_wrap_key: str = Field(
        default=DEVELOPMENT_PASSWORD_DELIVERY_WRAP_KEY,
        repr=False,
    )
    password_delivery_previous_wrap_keys: Annotated[tuple[str, ...], NoDecode] = Field(
        default=(),
        repr=False,
    )

    email_delivery_provider: str = "disabled"
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65_535)
    smtp_username: str = ""
    smtp_password: str = Field(default="", repr=False)
    smtp_from_address: str = ""
    smtp_security: str = "starttls"
    email_provider_timeout_seconds: int = Field(default=15, ge=1, le=120)
    email_delivery_batch_size: int = Field(default=25, ge=1, le=200)
    email_delivery_max_attempts: int = Field(default=6, ge=1, le=20)
    email_delivery_lease_seconds: int = Field(default=60, ge=10, le=600)
    email_delivery_retry_base_seconds: int = Field(default=30, ge=1, le=3600)
    email_delivery_retry_max_seconds: int = Field(default=3600, ge=1, le=86_400)
    email_delivery_poll_seconds: float = Field(default=2.0, ge=0.1, le=60.0)

    cors_allowed_origins: Annotated[tuple[str, ...], NoDecode] = (
        "http://localhost:5173",
        "http://localhost:5174",
    )

    @field_validator("app_env", mode="before")
    @classmethod
    def validate_app_env(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError(
                "OTC_APP_ENV must be one of: dev, test, prod."
            )
        candidate = value.strip().lower()
        if candidate not in {"dev", "test", "prod"}:
            raise ValueError(
                "OTC_APP_ENV must be one of: dev, test, prod."
            )
        return candidate

    @field_validator("debug", "db_echo")
    @classmethod
    def reject_verbose_production_flags(
        cls,
        value: bool,
        info: ValidationInfo,
    ) -> bool:
        if info.data.get("app_env") == "prod" and value:
            field_name = info.field_name
            if field_name not in {"debug", "db_echo"}:
                raise ValueError("Unsupported verbose production flag.")
            environment_name = {
                "debug": "OTC_DEBUG",
                "db_echo": "OTC_DB_ECHO",
            }[field_name]
            raise ValueError(f"{environment_name} must be false in production.")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def validate_log_level(cls, value: object, info: ValidationInfo) -> str:
        if not isinstance(value, str):
            raise ValueError("OTC_LOG_LEVEL must be a supported level.")
        candidate = value.strip().upper()
        if candidate not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ValueError("OTC_LOG_LEVEL must be a supported level.")
        if info.data.get("app_env") == "prod" and candidate == "DEBUG":
            raise ValueError("OTC_LOG_LEVEL must not be DEBUG in production.")
        return candidate

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def parse_cors_allowed_origins(cls, value: object) -> tuple[str, ...]:
        if isinstance(value, str):
            parts = [item.strip() for item in value.split(",") if item.strip()]
        elif isinstance(value, (list, tuple, set)):
            parts = [str(item).strip() for item in value if str(item).strip()]
        else:
            parts = []

        unique_parts: list[str] = []
        for part in parts:
            if "*" in part:
                raise ValueError(
                    "OTC_CORS_ALLOWED_ORIGINS must not contain wildcard origins."
                )
            normalized = _normalize_origin(part)
            if normalized not in unique_parts:
                unique_parts.append(normalized)

        if not unique_parts:
            raise ValueError("OTC_CORS_ALLOWED_ORIGINS must contain at least one origin.")
        return tuple(unique_parts)

    @field_validator("cors_allowed_origins")
    @classmethod
    def validate_production_cors_origins(
        cls,
        value: tuple[str, ...],
        info: ValidationInfo,
    ) -> tuple[str, ...]:
        if info.data.get("app_env") == "prod":
            for origin in value:
                _validate_production_origin(
                    origin,
                    environment_name="OTC_CORS_ALLOWED_ORIGINS",
                )
        return value

    @field_validator("admin_panel_frontend_origin", "client_panel_frontend_origin")
    @classmethod
    def normalize_origin(cls, value: str, info: ValidationInfo) -> str:
        normalized = _normalize_origin(value)
        if info.data.get("app_env") == "prod":
            field_name = info.field_name
            if field_name not in {
                "admin_panel_frontend_origin",
                "client_panel_frontend_origin",
            }:
                raise ValueError("Unsupported frontend origin field.")
            environment_name = {
                "admin_panel_frontend_origin": (
                    "OTC_ADMIN_PANEL_FRONTEND_ORIGIN"
                ),
                "client_panel_frontend_origin": (
                    "OTC_CLIENT_PANEL_FRONTEND_ORIGIN"
                ),
            }[field_name]
            _validate_production_origin(
                normalized,
                environment_name=environment_name,
            )
        return normalized

    @field_validator("admin_jwt_audience", "client_jwt_audience")
    @classmethod
    def normalize_jwt_audience(cls, value: str) -> str:
        candidate = value.strip()
        if not candidate:
            raise ValueError("Portal JWT audiences must be non-empty.")
        return candidate

    @field_validator(
        "admin_access_cookie_name",
        "admin_refresh_cookie_name",
        "admin_csrf_cookie_name",
        "client_access_cookie_name",
        "client_refresh_cookie_name",
        "client_csrf_cookie_name",
    )
    @classmethod
    def normalize_cookie_name(cls, value: str) -> str:
        candidate = value.strip()
        if not candidate:
            raise ValueError("Portal cookie names must be non-empty.")
        return candidate

    @field_validator(
        "admin_access_cookie_path",
        "admin_refresh_cookie_path",
        "admin_csrf_cookie_path",
        "client_access_cookie_path",
        "client_refresh_cookie_path",
        "client_csrf_cookie_path",
    )
    @classmethod
    def validate_cookie_path(cls, value: str) -> str:
        candidate = value.strip()
        if not candidate.startswith("/") or "?" in candidate or "#" in candidate:
            raise ValueError("Portal cookie paths must be absolute paths.")
        return candidate

    @field_validator("jwt_secret_key")
    @classmethod
    def validate_jwt_secret_key(cls, value: str, info: ValidationInfo) -> str:
        return _validate_secret(
            value,
            environment_name="OTC_JWT_SECRET_KEY",
            app_env=info.data.get("app_env"),
        )

    @field_validator("totp_secret_wrap_key")
    @classmethod
    def validate_totp_secret_wrap_key(cls, value: str, info: ValidationInfo) -> str:
        return _validate_secret(
            value,
            environment_name="OTC_TOTP_SECRET_WRAP_KEY",
            app_env=info.data.get("app_env"),
        )

    @field_validator("totp_secret_previous_wrap_keys", mode="before")
    @classmethod
    def parse_totp_secret_previous_wrap_keys(cls, value: object) -> tuple[str, ...]:
        if value is None or value == "":
            return ()
        if isinstance(value, str):
            candidates = value.split(",")
        elif isinstance(value, (list, tuple, set)):
            candidates = list(value)
        else:
            raise ValueError(
                "OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS must be a "
                "comma-separated key list."
            )
        keys = tuple(str(candidate).strip() for candidate in candidates)
        if any(not key for key in keys):
            raise ValueError(
                "OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS must not contain "
                "empty keys."
            )
        if len(keys) > 4:
            raise ValueError(
                "OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS must contain at "
                "most four keys."
            )
        return keys

    @field_validator("totp_secret_previous_wrap_keys")
    @classmethod
    def validate_totp_secret_previous_wrap_keys(
        cls,
        value: tuple[str, ...],
        info: ValidationInfo,
    ) -> tuple[str, ...]:
        validated = tuple(
            _validate_secret(
                key,
                environment_name="OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS",
                app_env=info.data.get("app_env"),
            )
            for key in value
        )
        if len(set(validated)) != len(validated):
            raise ValueError(
                "OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS must contain "
                "distinct keys."
            )
        return validated

    @field_validator("password_delivery_wrap_key")
    @classmethod
    def validate_password_delivery_wrap_key(
        cls,
        value: str,
        info: ValidationInfo,
    ) -> str:
        return _validate_secret(
            value,
            environment_name="OTC_PASSWORD_DELIVERY_WRAP_KEY",
            app_env=info.data.get("app_env"),
        )

    @field_validator("password_delivery_previous_wrap_keys", mode="before")
    @classmethod
    def parse_password_delivery_previous_wrap_keys(
        cls,
        value: object,
    ) -> tuple[str, ...]:
        return _parse_bounded_previous_keys(
            value,
            environment_name="OTC_PASSWORD_DELIVERY_PREVIOUS_WRAP_KEYS",
        )

    @field_validator("password_delivery_previous_wrap_keys")
    @classmethod
    def validate_password_delivery_previous_wrap_keys(
        cls,
        value: tuple[str, ...],
        info: ValidationInfo,
    ) -> tuple[str, ...]:
        return _validate_previous_keys(
            value,
            environment_name="OTC_PASSWORD_DELIVERY_PREVIOUS_WRAP_KEYS",
            app_env=info.data.get("app_env"),
        )

    @field_validator("email_delivery_provider")
    @classmethod
    def validate_email_delivery_provider(cls, value: str) -> str:
        candidate = value.strip().lower()
        if candidate not in {"disabled", "smtp"}:
            raise ValueError("OTC_EMAIL_DELIVERY_PROVIDER must be disabled or smtp.")
        return candidate

    @field_validator("smtp_security")
    @classmethod
    def validate_smtp_security(cls, value: str) -> str:
        candidate = value.strip().lower()
        if candidate not in {"none", "starttls", "tls"}:
            raise ValueError("OTC_SMTP_SECURITY must be none, starttls or tls.")
        return candidate

    @field_validator("idempotency_hmac_key")
    @classmethod
    def validate_idempotency_hmac_key(cls, value: str, info: ValidationInfo) -> str:
        return _validate_secret(
            value,
            environment_name="OTC_IDEMPOTENCY_HMAC_KEY",
            app_env=info.data.get("app_env"),
        )

    @field_validator("cookie_secure")
    @classmethod
    def validate_production_cookie_secure(
        cls,
        value: bool,
        info: ValidationInfo,
    ) -> bool:
        if info.data.get("app_env") == "prod" and not value:
            raise ValueError("OTC_COOKIE_SECURE must be true in production.")
        return value

    @field_validator("cookie_samesite")
    @classmethod
    def validate_cookie_samesite(cls, value: str, info: ValidationInfo) -> str:
        candidate = value.strip().lower()
        if candidate not in {"lax", "strict", "none"}:
            raise ValueError("OTC_COOKIE_SAMESITE must be lax, strict or none.")
        cookie_secure = info.data.get("cookie_secure")
        if candidate == "none" and cookie_secure is False:
            raise ValueError("SameSite=None requires Secure cookies.")
        if (
            info.data.get("app_env") == "prod"
            and (cookie_secure, candidate) not in ACCEPTED_PRODUCTION_COOKIE_POLICIES
        ):
            raise ValueError(
                "Production cookies require Secure=true with SameSite lax, strict or none."
            )
        return candidate

    @field_validator("cookie_domain", mode="before")
    @classmethod
    def normalize_cookie_domain(cls, value: object) -> str | None:
        if value is None:
            return None
        candidate = str(value).strip()
        return candidate or None

    @model_validator(mode="after")
    def validate_security_isolation(self) -> "Settings":
        if self.totp_secret_wrap_key in self.totp_secret_previous_wrap_keys:
            raise ValueError(
                "The active TOTP wrap key must not also be configured as a "
                "previous key."
            )
        if self.password_delivery_wrap_key in self.password_delivery_previous_wrap_keys:
            raise ValueError(
                "The active password-delivery wrap key must not also be configured as a "
                "previous key."
            )
        security_keys = (
            self.jwt_secret_key,
            self.totp_secret_wrap_key,
            self.idempotency_hmac_key,
            self.password_delivery_wrap_key,
        )
        if len(set(security_keys)) != len(security_keys):
            raise ValueError("JWT, TOTP, idempotency and password-delivery keys must be distinct.")

        if self.email_delivery_retry_base_seconds > self.email_delivery_retry_max_seconds:
            raise ValueError("Email retry base must not exceed the retry maximum.")
        if self.email_delivery_lease_seconds <= self.email_provider_timeout_seconds + 5:
            raise ValueError(
                "Email delivery lease must exceed the provider timeout by more than 5 seconds."
            )
        if self.session_idle_timeout_seconds < self.access_token_ttl_seconds:
            raise ValueError(
                "Session idle timeout must not be shorter than the access-token TTL."
            )
        if self.session_idle_timeout_seconds > self.refresh_token_ttl_seconds:
            raise ValueError(
                "Session idle timeout must not exceed the absolute session TTL."
            )
        if self.app_env == "prod":
            if self.email_delivery_provider != "smtp":
                raise ValueError("Production requires the SMTP email delivery provider.")
            if self.smtp_security not in {"starttls", "tls"}:
                raise ValueError("Production SMTP delivery requires TLS or STARTTLS.")
            if not all(
                value.strip()
                for value in (
                    self.smtp_host,
                    self.smtp_username,
                    self.smtp_password,
                    self.smtp_from_address,
                )
            ):
                raise ValueError("Production SMTP delivery configuration is incomplete.")
            if "@" not in self.smtp_from_address or any(
                character.isspace() for character in self.smtp_from_address
            ):
                raise ValueError("Production SMTP from address is invalid.")

        cookie_names = (
            self.admin_access_cookie_name,
            self.admin_refresh_cookie_name,
            self.admin_csrf_cookie_name,
            self.client_access_cookie_name,
            self.client_refresh_cookie_name,
            self.client_csrf_cookie_name,
        )
        if len(set(cookie_names)) != len(cookie_names):
            raise ValueError("All Admin and Client portal cookie names must be globally unique.")

        if self.admin_panel_frontend_origin == self.client_panel_frontend_origin:
            raise ValueError("Admin and Client portal frontend origins must be different.")
        if self.admin_jwt_audience == self.client_jwt_audience:
            raise ValueError("Admin and Client JWT audiences must be different.")
        if self.admin_panel_frontend_origin not in self.cors_allowed_origins:
            raise ValueError("Admin portal frontend origin must be allowed by CORS.")
        if self.client_panel_frontend_origin not in self.cors_allowed_origins:
            raise ValueError("Client portal frontend origin must be allowed by CORS.")

        if not _refresh_path_is_contained(
            access_path=self.admin_access_cookie_path,
            refresh_path=self.admin_refresh_cookie_path,
        ):
            raise ValueError("Admin refresh cookie path must be contained by the access path.")
        if self.admin_csrf_cookie_path != "/":
            raise ValueError("Admin CSRF cookie path must be exactly '/'.")

        if not _refresh_path_is_contained(
            access_path=self.client_access_cookie_path,
            refresh_path=self.client_refresh_cookie_path,
        ):
            raise ValueError("Client refresh cookie path must be contained by the access path.")
        if self.client_csrf_cookie_path != "/":
            raise ValueError("Client CSRF cookie path must be exactly '/'.")
        return self


@cache
def get_settings() -> Settings:
    return Settings()


def _validate_secret(
    value: str,
    *,
    environment_name: str,
    app_env: object,
) -> str:
    secret = value.strip()
    if len(secret) < 32:
        raise ValueError(f"{environment_name} must be at least 32 characters long.")
    if app_env == "prod" and secret in FORBIDDEN_PRODUCTION_SECRET_VALUES:
        raise ValueError(
            f"{environment_name} must use a deployment-specific value in production."
        )
    return secret


def _parse_bounded_previous_keys(
    value: object,
    *,
    environment_name: str,
) -> tuple[str, ...]:
    if value is None or value == "":
        return ()
    if isinstance(value, str):
        candidates = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        candidates = list(value)
    else:
        raise ValueError(f"{environment_name} must be a comma-separated key list.")
    keys = tuple(str(candidate).strip() for candidate in candidates)
    if any(not key for key in keys):
        raise ValueError(f"{environment_name} must not contain empty keys.")
    if len(keys) > 4:
        raise ValueError(f"{environment_name} must contain at most four keys.")
    return keys


def _validate_previous_keys(
    value: tuple[str, ...],
    *,
    environment_name: str,
    app_env: object,
) -> tuple[str, ...]:
    validated = tuple(
        _validate_secret(
            key,
            environment_name=environment_name,
            app_env=app_env,
        )
        for key in value
    )
    if len(set(validated)) != len(validated):
        raise ValueError(f"{environment_name} must contain distinct keys.")
    return validated


def _validate_production_origin(origin: str, *, environment_name: str) -> None:
    parsed = urlsplit(origin)
    hostname = parsed.hostname
    if parsed.scheme != "https":
        raise ValueError(f"{environment_name} must contain only HTTPS origins in production.")
    if hostname is None or _is_loopback_hostname(hostname):
        raise ValueError(
            f"{environment_name} must not contain localhost or loopback origins in production."
        )


def _is_loopback_hostname(hostname: str) -> bool:
    normalized = hostname.lower()
    if normalized == "localhost" or normalized.endswith(".localhost"):
        return True
    try:
        return ip_address(normalized).is_loopback
    except ValueError:
        return False


def _refresh_path_is_contained(*, access_path: str, refresh_path: str) -> bool:
    normalized_access_path = access_path.rstrip("/") or "/"
    return normalized_access_path == "/" or refresh_path.startswith(
        f"{normalized_access_path}/"
    )


def _normalize_origin(value: str) -> str:
    candidate = value.strip()
    has_control_character = any(
        ord(character) < 32 or ord(character) == 127 for character in candidate
    )
    if not candidate or has_control_character:
        raise ValueError("Portal frontend origins must be valid HTTP(S) origins.")

    # WHATWG maps capital sharp S to ``ss`` before host IDNA processing, while
    # UTS #46 non-transitional processing intentionally preserves lowercase ß.
    candidate = candidate.replace("\u1e9e", "ss")

    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Portal frontend origins must be valid HTTP(S) origins.") from exc
    scheme = parsed.scheme.lower()
    if (
        scheme not in {"http", "https"}
        or parsed.hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Portal frontend origins must be valid HTTP(S) origins.")

    hostname = _normalize_origin_hostname(parsed.hostname)
    if ":" in hostname:
        hostname = f"[{hostname}]"
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        hostname = f"{hostname}:{port}"
    return f"{scheme}://{hostname}"


def _normalize_origin_hostname(hostname: str) -> str:
    if "%" in hostname:
        raise ValueError("Portal frontend origins must be valid HTTP(S) origins.")
    try:
        address = ip_address(hostname)
    except ValueError:
        pass
    else:
        if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
            raise ValueError("Portal frontend origins must be valid HTTP(S) origins.")
        return address.compressed.lower()

    if _is_ambiguous_numeric_hostname(hostname):
        raise ValueError("Portal frontend origins must be valid HTTP(S) origins.")

    try:
        canonical = idna.encode(
            hostname,
            uts46=True,
            transitional=False,
            std3_rules=True,
        ).decode("ascii").lower()
    except idna.IDNAError as exc:
        raise ValueError("Portal frontend origins must be valid HTTP(S) origins.") from exc
    contains_forbidden_character = any(
        character in " #%/:<>?@[\\]^|" for character in canonical
    )
    if (
        not canonical
        or len(canonical) > 253
        or any(not label for label in canonical.split("."))
        or contains_forbidden_character
    ):
        raise ValueError("Portal frontend origins must be valid HTTP(S) origins.")
    return canonical


def _is_ambiguous_numeric_hostname(hostname: str) -> bool:
    labels = hostname.removesuffix(".").split(".")
    for label in labels:
        normalized = label.lower()
        if normalized.startswith("0x"):
            digits = normalized[2:]
            base = 16
        elif len(normalized) > 1 and normalized.startswith("0"):
            digits = normalized[1:]
            base = 8
        else:
            digits = normalized
            base = 10
        try:
            int(digits, base)
        except ValueError:
            return False
    return True

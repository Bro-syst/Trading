from __future__ import annotations

import re
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
SHA256_IMAGE = re.compile(r"^FROM [^\s]+@sha256:[0-9a-f]{64}(?: AS \w+)?$", re.MULTILINE)


def read(relative_path: str) -> str:
    return (WORKSPACE / relative_path).read_text(encoding="utf-8")


def test_backend_image_is_locked_multistage_and_non_root() -> None:
    dockerfile = read("backend/Dockerfile")

    assert len(SHA256_IMAGE.findall(dockerfile)) == 2
    assert " AS dependencies" in dockerfile
    assert " AS runtime" in dockerfile
    assert "poetry install --only main --no-root --no-ansi" in dockerfile
    assert "COPY --from=dependencies" in dockerfile
    assert "USER 10001:10001" in dockerfile
    assert 'ENTRYPOINT []' in dockerfile
    assert '"--no-access-log"' in dockerfile
    assert "/api/v1/health/readiness" in dockerfile
    assert "WORKDIR /app" in dockerfile
    assert "/build/.venv" not in dockerfile
    assert "/app/.venv /app/.venv" in dockerfile
    assert ".env" not in dockerfile
    assert "--reload" not in dockerfile


def test_static_images_are_locked_build_only_and_non_root() -> None:
    for relative_path, portal_name in (
        ("admin-portal/Dockerfile", "admin-portal"),
        ("client-portal/Dockerfile", "client-portal"),
    ):
        dockerfile = read(relative_path)

        assert len(SHA256_IMAGE.findall(dockerfile)) == 2
        assert " AS build" in dockerfile
        assert " AS runtime" in dockerfile
        assert "RUN npm ci --ignore-scripts" in dockerfile
        assert "RUN npm run build" in dockerfile
        assert f"/workspace/{portal_name}/dist /usr/share/nginx/html" in dockerfile
        assert "USER 101:101" in dockerfile
        assert 'ENTRYPOINT []' in dockerfile
        assert 'CMD ["nginx", "-g", "daemon off;"]' in dockerfile
        assert ".env" not in dockerfile
        assert "vite preview" not in dockerfile
        assert "npm run dev" not in dockerfile


def test_static_server_contract_has_spa_health_proxy_and_security_headers() -> None:
    nginx = read("deployment/nginx/nginx.conf")

    assert "listen 8080 default_server;" in nginx
    assert "location = /health" in nginx
    assert "location /api/" in nginx
    assert "proxy_pass http://api:8011;" in nginx
    assert "try_files $uri $uri/ /index.html;" in nginx
    assert "error_log /dev/stderr crit;" in nginx
    assert "deny all;" not in nginx
    dotfile_policy = nginx.split("location ~ /\\.", maxsplit=1)[1]
    assert "access_log off;" in dotfile_policy
    assert "return 404;" in dotfile_policy
    for header in (
        "Content-Security-Policy",
        "Cross-Origin-Opener-Policy",
        "Cross-Origin-Resource-Policy",
        "Permissions-Policy",
        "Referrer-Policy",
        "Strict-Transport-Security",
        "X-Content-Type-Options",
        "X-Frame-Options",
    ):
        assert f"add_header {header} " in nginx

    safe_log = nginx.split("log_format portal_safe", maxsplit=1)[1].split(";", maxsplit=1)[0]
    assert "$request_uri" not in safe_log
    assert re.search(r"\$request(?!_)", safe_log) is None
    assert "$http_referer" not in safe_log
    assert "$http_cookie" not in safe_log


def test_compose_defines_hardened_digest_pinned_processes() -> None:
    compose = read("deployment/compose.production.yaml")

    for portal in ("BACKEND", "ADMIN", "CLIENT"):
        assert f"OTC_{portal}_IMAGE_REPOSITORY:?" in compose
        assert f"@sha256:${{OTC_{portal}_IMAGE_SHA256:?" in compose
    assert compose.count("@sha256:") == 3
    assert "OTC_ENV_FILE:?" in compose
    assert 'user: "10001:10001"' in compose
    assert 'user: "101:101"' in compose
    assert compose.count("read_only: true") == 2
    assert compose.count("no-new-privileges:true") == 2
    assert compose.count("cap_drop:") == 2
    assert 'command: ["uvicorn"' in compose
    assert 'scripts/password_delivery_worker.py", "run", "--env", "prod"' in compose
    assert 'command: ["alembic", "-c", "alembic.ini", "upgrade", "head"]' in compose
    assert "/api/v1/health/readiness" in compose
    assert "volumes:" not in compose
    assert "build:" not in compose


def test_production_environment_template_fails_closed_until_secrets_are_injected() -> None:
    template = read("deployment/production.env.example")

    assert "OTC_APP_ENV=prod" in template
    assert "OTC_DEBUG=false" in template
    assert "OTC_DB_ECHO=false" in template
    assert "OTC_COOKIE_SECURE=true" in template
    assert "OTC_EMAIL_DELIVERY_PROVIDER=smtp" in template
    for setting in (
        "OTC_DATABASE_URL",
        "OTC_JWT_SECRET_KEY",
        "OTC_TOTP_SECRET_WRAP_KEY",
        "OTC_IDEMPOTENCY_HMAC_KEY",
        "OTC_PASSWORD_DELIVERY_WRAP_KEY",
        "OTC_SMTP_HOST",
        "OTC_SMTP_USERNAME",
        "OTC_SMTP_PASSWORD",
        "OTC_SMTP_FROM_ADDRESS",
    ):
        assert f"{setting}=\n" in template

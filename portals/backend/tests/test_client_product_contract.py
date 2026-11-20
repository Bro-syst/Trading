from __future__ import annotations

import json
from pathlib import Path

from app.main import create_app

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
CLIENT_PORTAL_ROOT = PROJECT_ROOT / "client-portal"

EXPECTED_CLIENT_API = {
    ("POST", "/api/client/v1/auth/login"),
    ("POST", "/api/client/v1/auth/refresh"),
    ("POST", "/api/client/v1/auth/logout"),
    ("POST", "/api/client/v1/auth/logout-all"),
    ("GET", "/api/client/v1/auth/sessions"),
    ("DELETE", "/api/client/v1/auth/sessions/{session_id}"),
    ("POST", "/api/client/v1/auth/password-setup/confirm"),
    ("POST", "/api/client/v1/auth/password-reset/request"),
    ("POST", "/api/client/v1/auth/password-reset/confirm"),
    ("GET", "/api/client/v1/users/me"),
    ("GET", "/api/client/v1/auth/totp"),
    ("POST", "/api/client/v1/auth/totp/enrollment"),
    ("POST", "/api/client/v1/auth/totp/confirm"),
    ("POST", "/api/client/v1/auth/totp/disable"),
    ("POST", "/api/client/v1/auth/totp/verify"),
}

REQUIRED_CONTRACT_TESTS = (
    BACKEND_ROOT / "tests/test_client_auth_api.py",
    BACKEND_ROOT / "tests/test_client_totp_api.py",
    CLIENT_PORTAL_ROOT / "src/securityBoundary.test.ts",
)

REQUIRED_CLIENT_SCRIPTS = {
    "dev",
    "build",
    "lint",
    "test",
    "test:coverage",
}


def _client_api_method_paths() -> set[tuple[str, str]]:
    operations = {"get", "post", "put", "patch", "delete"}
    return {
        (method.upper(), path)
        for path, path_item in create_app().openapi()["paths"].items()
        if path.startswith("/api/client/")
        for method in path_item
        if method in operations
    }


def test_client_api_exposes_only_the_supported_method_path_contract() -> None:
    assert _client_api_method_paths() == EXPECTED_CLIENT_API


def test_client_contract_suites_and_package_commands_are_present() -> None:
    assert all(
        path.is_file() and not path.is_symlink() for path in REQUIRED_CONTRACT_TESTS
    )

    package_path = CLIENT_PORTAL_ROOT / "package.json"
    assert package_path.is_file() and not package_path.is_symlink()
    package = json.loads(package_path.read_text(encoding="utf-8"))

    assert package["name"] == "@otc/client-portal"
    assert package["private"] is True
    assert package["type"] == "module"
    assert REQUIRED_CLIENT_SCRIPTS <= package["scripts"].keys()

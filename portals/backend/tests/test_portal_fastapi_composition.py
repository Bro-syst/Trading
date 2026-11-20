from __future__ import annotations

import inspect

import app.main
from app.main import create_app

EXPECTED_ROUTE_INVENTORY = {
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/health/readiness"),
    ("GET", "/api/v1/metrics"),
    ("POST", "/api/admin/v1/auth/login"),
    ("POST", "/api/admin/v1/auth/totp/verify"),
    ("GET", "/api/admin/v1/users/me"),
    ("GET", "/api/admin/v1/admins"),
    ("POST", "/api/admin/v1/admins"),
    ("GET", "/api/admin/v1/admins/{admin_id}"),
}


FORBIDDEN_ROUTE_PREFIXES = (
    "/api/v1/domain-specific",
    "/api/v1/partner",
    "/api/admin/v1/domain-specific",
    "/api/admin/v1/partners",
)


def test_portal_route_inventory_preserves_empty_admin_portal_routes() -> None:
    inventory = {
        (method, route.path)
        for route in _iter_effective_routes(create_app().routes)
        for method in getattr(route, "methods", set())
    }

    assert EXPECTED_ROUTE_INVENTORY.issubset(inventory)
    assert not any(
        path.startswith(prefix)
        for _, path in inventory
        for prefix in FORBIDDEN_ROUTE_PREFIXES
    )


def test_main_uses_api_router_as_top_level_composition_point() -> None:
    source = inspect.getsource(app.main)

    assert "from app.api.router import api_router" in source
    assert "application.include_router(api_router)" in source
    assert "from app.modules.admin.api.router import" not in source
    assert "from app.modules.admin_product.api.router import" not in source
    assert "from app.modules.client.api.router import" not in source
    assert "from app.modules.client_product.api.router import" not in source
    assert "from app.modules.partner.api.router import" not in source


def _iter_effective_routes(routes):
    for route in routes:
        if hasattr(route, "effective_candidates"):
            yield from _iter_effective_routes(route.effective_candidates())
        else:
            yield route

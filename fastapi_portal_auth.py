"""Compose the existing portal IAM with the Trading FastAPI application."""
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.engine import make_url

from app.api.dependencies import SettingsDep
from app.common.api_errors import (
    APIError, PortalRequestContextMiddleware, is_portal_api_path, register_api_error_handlers,
)
from app.infrastructure.config.settings import get_settings
from app.infrastructure.db.engine import dispose_engine
from app.infrastructure.db.readiness import evaluate_runtime_readiness
from app.modules.admin.api.router import admin_api_router
from app.modules.client_iam.api.admin_router import admin_client_api_router
from app.modules.client_iam.api.dependencies import require_client_csrf, require_current_client
from app.modules.client_iam.api.errors import register_client_auth_error_handler
from app.modules.client_iam.api.router import client_api_router

from fastapi_trading_routes import CLIENT_PREFIX as TRADING_PREFIX


def is_portal_iam_path(path):
    return is_portal_api_path(path) and not (
        path == TRADING_PREFIX or path.startswith(TRADING_PREFIX + "/")
    )


def validate_portal_database(trading_url, settings):
    """Keep both migration histories inside the same PostgreSQL database."""
    portal_url = make_url(settings.database_url)

    def target(url):
        return (url.host, url.port or 5432, url.database,
                url.normalized_query.get("host"), url.normalized_query.get("port"))

    if settings.database_schema != "auth" or target(portal_url) != target(trading_url):
        raise ValueError("Portal auth requires OTC_DATABASE_SCHEMA=auth in the Trading database")


async def portal_database_readiness():
    return await evaluate_runtime_readiness(get_settings())


def integrated_lifespan(trading_lifespan):
    @asynccontextmanager
    async def lifespan(application):
        try:
            async with trading_lifespan(application):
                ready = await portal_database_readiness()
                if not ready.ready:
                    raise RuntimeError(f"Portal database is not ready: {ready.reason}")
                yield
        finally:
            await dispose_engine()

    return lifespan


def install_portal_auth(application, port):
    get_settings()
    register_api_error_handlers(application, portal_path=is_portal_iam_path)
    register_client_auth_error_handler(application)
    application.add_middleware(PortalRequestContextMiddleware, portal_path=is_portal_iam_path)

    application.include_router(admin_api_router)
    application.include_router(admin_client_api_router)
    application.include_router(client_api_router)

    async def require_trading_host(request: Request):
        if request.headers.get("host") != f"127.0.0.1:{port}":
            raise APIError(status_code=403, code="invalid_host", message="Недопустимый адрес")

    async def client_trading_access(
        request: Request,
        settings: SettingsDep,
        _host: Annotated[None, Depends(require_trading_host)],
        _principal: Annotated[object, Depends(require_current_client)],
    ):
        await require_client_csrf(request, settings)
        request.state.trading_actor = {"id": str(_principal.identity.user_id), "name": _principal.identity.email}

    return client_trading_access

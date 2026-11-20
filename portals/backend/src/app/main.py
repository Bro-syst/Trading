from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.common.api_errors import (
    REQUEST_ID_HEADER,
    PortalRequestContextMiddleware,
    register_api_error_handlers,
)
from app.infrastructure.config.settings import get_settings
from app.infrastructure.db.engine import dispose_engine
from app.infrastructure.observability.events import configure_operational_logging
from app.modules.client_iam.api.errors import register_client_auth_error_handler


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_operational_logging(settings.log_level)
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        lifespan=lifespan,
    )
    register_api_error_handlers(application)
    register_client_auth_error_handler(application)
    application.add_middleware(PortalRequestContextMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_allowed_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER],
    )
    application.include_router(api_router)
    return application


app = create_app()

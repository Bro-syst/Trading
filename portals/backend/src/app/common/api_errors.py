from __future__ import annotations

import logging
from collections.abc import Callable
from time import perf_counter
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.infrastructure.observability.events import (
    log_http_outcome,
    log_unhandled_portal_failure,
)
from app.infrastructure.observability.metrics import portal_metrics

REQUEST_ID_HEADER = "X-Request-ID"

_PORTAL_API_PREFIXES = ("/api/admin/v1", "/api/client/v1")
_VALIDATION_ERROR_CODE = "validation_error"
_VALIDATION_ERROR_MESSAGE = "Request validation failed."
_INTERNAL_ERROR_CODE = "internal_error"
_INTERNAL_ERROR_MESSAGE = "An unexpected error occurred."

logger = logging.getLogger(__name__)


class APIError(Exception):
    def __init__(self, *, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message


class PortalRequestContextMiddleware:
    """Attach a safe request id and contain unexpected Portal API failures.

    This is pure ASGI middleware so it does not buffer request or response bodies.
    It deliberately does not inspect or log request headers, cookies, or bodies.
    """

    def __init__(self, app: ASGIApp, portal_path: Callable[[str], bool] | None = None) -> None:
        self.app = app
        self.portal_path = portal_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (
            self.portal_path is not None and not self.portal_path(scope.get("path", ""))
        ):
            await self.app(scope, receive, send)
            return

        request_id = _request_id_from_scope(scope)
        scope.setdefault("state", {})["request_id"] = request_id
        surface = _http_surface(scope.get("path", ""))
        method = str(scope.get("method", "OTHER"))
        started_at = perf_counter()
        response_started = False
        response_status = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal response_started, response_status
            if message["type"] == "http.response.start":
                response_started = True
                response_status = int(message["status"])
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            if response_started or not is_portal_api_path(scope.get("path", "")):
                raise

            # Keep the operational signal useful without serializing the exception or
            # any attacker-controlled request data into logs.
            log_unhandled_portal_failure(
                logger,
                request_id=request_id,
                surface=surface,
            )
            response = _error_response(
                status_code=500,
                code=_INTERNAL_ERROR_CODE,
                message=_INTERNAL_ERROR_MESSAGE,
                request_id=request_id,
            )
            await response(scope, receive, send)
        finally:
            duration = perf_counter() - started_at
            portal_metrics.observe_http(
                surface=surface,
                method=method,
                status_code=response_status,
                duration_seconds=duration,
            )
            log_http_outcome(
                request_id=request_id,
                surface=surface,
                method=method,
                status_code=response_status,
                duration_seconds=duration,
            )


def register_api_error_handlers(
    app: FastAPI, portal_path: Callable[[str], bool] | None = None,
) -> None:
    portal_path = portal_path or is_portal_api_path
    @app.exception_handler(APIError)
    async def handle_api_error(request: Request, exc: APIError) -> JSONResponse:
        return _error_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            request_id=request_id_from_request(request),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        _exc: RequestValidationError,
    ) -> JSONResponse:
        if not portal_path(request.url.path):
            # Validation outside the two Portal APIs keeps FastAPI's established
            # transport shape. The current health/readiness routes have no body DTOs.
            from fastapi.exception_handlers import request_validation_exception_handler

            return await request_validation_exception_handler(request, _exc)
        return _error_response(
            status_code=422,
            code=_VALIDATION_ERROR_CODE,
            message=_VALIDATION_ERROR_MESSAGE,
            request_id=request_id_from_request(request),
        )


def is_portal_api_path(path: str) -> bool:
    return any(
        path == prefix or path.startswith(f"{prefix}/")
        for prefix in _PORTAL_API_PREFIXES
    )


def _http_surface(path: str) -> str:
    if path == "/api/admin/v1" or path.startswith("/api/admin/v1/"):
        return "admin"
    if path == "/api/client/v1" or path.startswith("/api/client/v1/"):
        return "client"
    if path == "/api/v1/health/readiness":
        return "readiness"
    if path == "/api/v1/health":
        return "health"
    if path == "/api/v1/metrics":
        return "metrics"
    return "other"


def request_id_from_request(request: Request) -> str:
    request_id = getattr(request.state, "request_id", None)
    if isinstance(request_id, str):
        return request_id
    # Exception handlers remain safe if the application is composed without the
    # middleware in a small unit test or another ASGI host.
    return str(uuid4())


def _request_id_from_scope(scope: Scope) -> str:
    headers = Headers(scope=scope)
    candidates = headers.getlist(REQUEST_ID_HEADER)
    if len(candidates) == 1:
        candidate = candidates[0]
        try:
            parsed = UUID(candidate)
        except (AttributeError, ValueError):
            pass
        else:
            canonical = str(parsed)
            if candidate == canonical:
                return canonical
    return str(uuid4())


def _error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message},
        headers={REQUEST_ID_HEADER: request_id},
    )

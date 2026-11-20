"""Process health, PostgreSQL readiness and safe HTTP request logs."""
import json
import logging
from time import perf_counter
from uuid import uuid4

from anyio import fail_after
from fastapi.responses import JSONResponse


logger = logging.getLogger('uvicorn.error.trading.requests')
METHODS = frozenset({'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'})


class RequestLogMiddleware:
    def __init__(self, app, skip_path=None):
        self.app = app
        self.skip_path = skip_path

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or (self.skip_path and self.skip_path(scope.get('path', ''))):
            await self.app(scope, receive, send)
            return
        request_id = uuid4().hex
        scope.setdefault('state', {})['request_id'] = request_id
        started = perf_counter()
        status = 500

        async def emit(message):
            nonlocal status
            if message['type'] == 'http.response.start':
                status = message['status']
                headers = [(name, value) for name, value in message.get('headers', ())
                           if name.lower() != b'x-request-id']
                headers.append((b'x-request-id', request_id.encode('ascii')))
                message = {**message, 'headers': headers}
            await send(message)

        try:
            await self.app(scope, receive, emit)
        finally:
            route = getattr(scope.get('route'), 'path', None)
            method = scope['method']
            event = {
                'event': 'http_request',
                'request_id': request_id,
                'method': method if method in METHODS else 'OTHER',
                'route': route or '<unmatched>',
                'status': status,
                'duration_ms': round((perf_counter() - started) * 1000, 2),
            }
            logger.info('%s', json.dumps(event, separators=(',', ':')))


def install_diagnostics(app, pg_sessions=None, *, skip_path=None, portal_ready=None):
    app.add_middleware(RequestLogMiddleware, skip_path=skip_path)

    @app.get('/health/live', include_in_schema=False)
    async def live():
        return health_response(True)

    if pg_sessions is None:
        return

    from asyncpg import PostgresError
    from sqlalchemy.exc import SQLAlchemyError

    from platform_pg_migrate import SchemaError, check_schema

    @app.get('/health/ready', include_in_schema=False)
    async def ready():
        try:
            with fail_after(2):
                async with pg_sessions() as session:
                    await check_schema(session)
                if portal_ready is not None and not (await portal_ready()).ready:
                    return health_response(False)
        except (SchemaError, SQLAlchemyError, PostgresError, OSError, TimeoutError):
            return health_response(False)
        return health_response(True)


def health_response(ok):
    return JSONResponse(
        {'status': 'ok' if ok else 'unavailable'},
        status_code=200 if ok else 503,
        headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'},
    )

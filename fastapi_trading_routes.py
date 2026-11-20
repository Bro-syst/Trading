"""Shared route registration and legacy access checks for the trading API."""
import hmac

from fastapi import APIRouter, Depends, Request

import web_http


LEGACY_PREFIX = '/api'
CLIENT_PREFIX = '/api/client/v1/trading'


class TradingRoutes:
    def __init__(self, port, session, response, client_access):
        self.port = port
        self.session = session
        self.response = response
        self.client = client_access is not None
        self.prefix = CLIENT_PREFIX if self.client else LEGACY_PREFIX
        dependencies = [Depends(client_access)] if self.client else []
        self.router = APIRouter(dependencies=dependencies)

    def add(self, method, path, handler, action=None):
        async def endpoint(request: Request):
            return await handler(request, action)

        self.router.add_api_route(
            self.prefix + path, endpoint, methods=[method], name=handler.__name__ + ':' + path,
        )

    def origin_error(self, request, *, writing=False, flexible_host=False):
        if self.client:
            return None
        host = request.headers.get('host')
        host_ok = (web_http.local_host_matches(host, self.port) if flexible_host
                   else host == f'127.0.0.1:{self.port}')
        if not host_ok or (writing and request.headers.get('origin') != f'http://127.0.0.1:{self.port}'):
            error = 'Недопустимый источник запроса' if writing else 'Недопустимый адрес'
            return self.response(403, {'error': error})
        return None

    def authenticated(self, request):
        return self.client or bool(self.session(request)[0])

    def session_error(self, request, *, writing=False):
        if self.client:
            return None
        value, _ = self.session(request)
        if not value:
            return self.response(401, {'error': 'Требуется вход'})
        if writing and not hmac.compare_digest(request.headers.get('x-csrf-token', ''), value['csrf']):
            return self.response(403, {'error': 'Ошибка защиты запроса'})
        return None

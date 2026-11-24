"""Informational company check by ИНН or ОГРН through DaData (read-only, nothing is stored)."""
import asyncio
import os

from fastapi import Request

import platform_pg_company_queries
from fastapi_trading_routes import TradingRoutes


def pg_company_check(port, *, session, response, read_body, client_access=None):
    routes = TradingRoutes(port, session, response, client_access)

    async def check(request: Request, action):
        # A lookup spends the paid provider quota, so it is a protected write-class request (CSRF in the legacy mode).
        if denied := routes.origin_error(request, writing=True):
            return denied
        try:
            data = await read_body(request, 4096)
        except (ValueError, TypeError):
            return response(409, {'error': 'Неверный запрос'})
        if denied := routes.session_error(request, writing=True):
            return denied
        if not isinstance(data, dict) or set(data) != {'query'}:
            return response(409, {'error': 'Неверный запрос'})
        try:
            result = await asyncio.to_thread(
                platform_pg_company_queries.check_company, data['query'], os.environ.get('DADATA_API_KEY', ''))
        except ValueError as error:
            return response(409, {'error': str(error)})
        return response(200, result)

    routes.add('POST', '/company-check', check, 'check')
    return routes.router

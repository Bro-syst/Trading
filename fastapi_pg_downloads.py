"""Private and public PostgreSQL document download routes."""
from fastapi import Request
from sqlalchemy.exc import SQLAlchemyError

import platform_pg_documents
from fastapi_trading_routes import TradingRoutes
from platform_pg_migrate import SchemaError, check_schema


def pg_downloads(port, pg_sessions, pg_source_root, *, session, response, document_response, client_access=None):
    routes = TradingRoutes(port, session, response, client_access)

    async def download_pg_private(request: Request, action):
        if denied := routes.origin_error(request, flexible_host=True) or routes.session_error(request):
            return denied
        rest = request.path_params['rest']
        try:
            async with pg_sessions() as db:
                await check_schema(db)
                name, data = await platform_pg_documents.private_download(db, pg_source_root, int(rest.split('/')[0]))
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError, StopIteration) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})
        return document_response(name, data, public=False)

    async def download_pg_public(rest: str):
        try:
            async with pg_sessions() as db:
                await check_schema(db)
                name, data = await platform_pg_documents.public_download(db, pg_source_root, rest)
        except (SchemaError, SQLAlchemyError, ValueError, TypeError, KeyError, OSError):
            return response(404, {'error': 'Документ недоступен'})
        return document_response(name, data, public=True)

    routes.add('GET', '/documents/{rest:path}', download_pg_private)
    if not routes.client:
        routes.router.add_api_route('/public/documents/{rest:path}', download_pg_public, methods=['GET'])
    return routes.router

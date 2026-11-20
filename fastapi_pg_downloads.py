"""Private and public PostgreSQL document download routes."""
from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError

import platform_pg_documents
from platform_pg_migrate import SchemaError, check_schema
import web_http


def pg_downloads(port, pg_sessions, pg_source_root, *, session, response, document_response):
    router = APIRouter()

    @router.get('/api/documents/{rest:path}')
    async def download_pg_private(rest: str, request: Request):
        if not web_http.local_host_matches(request.headers.get('host'), port):
            return response(403, {'error': 'Недопустимый адрес'})
        if not session(request)[0]:
            return response(401, {'error': 'Требуется вход'})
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

    @router.get('/public/documents/{rest:path}')
    async def download_pg_public(rest: str):
        try:
            async with pg_sessions() as db:
                await check_schema(db)
                name, data = await platform_pg_documents.public_download(db, pg_source_root, rest)
        except (SchemaError, SQLAlchemyError, ValueError, TypeError, KeyError, OSError):
            return response(404, {'error': 'Документ недоступен'})
        return document_response(name, data, public=True)

    return router

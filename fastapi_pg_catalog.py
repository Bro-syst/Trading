"""PostgreSQL cabinet catalog, source metadata, and chat management routes."""
import hmac
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

import platform_pg_chats
import platform_pg_companies
import platform_pg_messages
from platform_pg_migrate import SchemaError, check_schema
import trading
import web_core as core


def pg_catalog(port, pg_sessions, pg_source_root, *, session, response, read_body):
    router = APIRouter()

    @router.get('/api/chat-directory')
    @router.get('/api/companies')
    @router.get('/api/sources')
    async def read_pg_directory(request: Request):
        if request.headers.get('host') != f'127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый адрес'})
        if not session(request)[0]:
            return response(401, {'error': 'Требуется вход'})
        try:
            async with pg_sessions() as db:
                await check_schema(db)
                if request.url.path == '/api/companies':
                    query = parse_qs(request.url.query).get('q', [''])[0]
                    if len(query) > 500:
                        return response(409, {'error': 'Неверный поиск компании'})
                    return response(200, {'companies': await platform_pg_companies.directory(db, query)})
                if request.url.path == '/api/sources':
                    day = parse_qs(request.url.query).get('date', [None])[0]
                    try:
                        trading.valid_date(day)
                    except ValueError as error:
                        return response(409, {'error': str(error)})
                    return response(200, {'sources': await platform_pg_chats.sources(db, day)})
                return response(200, {'chats': await platform_pg_chats.directory(db)})
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, SQLAlchemyError):
            return response(500, {'error': 'Внутренняя ошибка API'})

    @router.get('/api/product-groups')
    @router.get('/api/vat-options')
    async def read_pg_metadata(request: Request):
        if request.headers.get('host') != f'127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый адрес'})
        if not session(request)[0]:
            return response(401, {'error': 'Требуется вход'})
        try:
            async with pg_sessions() as db:
                await check_schema(db)
                path = request.url.path
                if path == '/api/product-groups':
                    return response(200, {'groups': await run_in_threadpool(core.product_groups)})
                if path == '/api/vat-options':
                    return response(200, {'values': list(core.VAT_VALUES)})
                identifier = int(path.split('/')[3])
                return response(200, await platform_pg_messages.browser_message_show(db, pg_source_root, identifier))
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    @router.post('/api/recipient')
    @router.post('/api/chat-platform')
    @router.post('/api/chat')
    @router.post('/api/chat-visibility')
    async def update_chat(request: Request):
        if request.headers.get('host') != f'127.0.0.1:{port}' or request.headers.get('origin') != f'http://127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый источник запроса'})
        try:
            data = await read_body(request)
            value, _ = session(request)
            if not value:
                return response(401, {'error': 'Требуется вход'})
            if not hmac.compare_digest(request.headers.get('x-csrf-token', ''), value['csrf']):
                return response(403, {'error': 'Ошибка защиты запроса'})
            async with pg_sessions() as db, db.begin():
                await check_schema(db)
                path = request.url.path
                if path == '/api/chat':
                    result = await platform_pg_chats.create_chat(db, data, browser=True)
                elif path == '/api/chat-platform':
                    result = await platform_pg_chats.set_platform(db, data)
                elif path == '/api/chat-visibility':
                    result = await platform_pg_chats.set_visibility(db, data)
                else:
                    result = await platform_pg_chats.set_recipient(db, data)
            return response(200, result)
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})


    if pg_source_root is not None:
        router.add_api_route('/api/messages/{rest:path}', read_pg_metadata, methods=['GET'])
    return router

"""PostgreSQL cabinet catalog, source metadata, and chat management routes."""
from urllib.parse import parse_qs

from fastapi import Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

import platform_pg_chats
import platform_pg_companies
import platform_pg_messages
from fastapi_trading_routes import TradingRoutes
from platform_pg_migrate import SchemaError, check_schema
import trading
import platform_pg_write_gateway
import web_core as core


def pg_catalog(port, pg_sessions, pg_source_root, *, session, response, read_body, client_access=None):
    routes = TradingRoutes(port, session, response, client_access)

    async def read_pg_directory(request: Request, action):
        if denied := routes.origin_error(request) or routes.session_error(request):
            return denied
        try:
            async with pg_sessions() as db:
                await check_schema(db)
                if action == 'companies':
                    query = parse_qs(request.url.query).get('q', [''])[0]
                    if len(query) > 500:
                        return response(409, {'error': 'Неверный поиск компании'})
                    return response(200, {'companies': await platform_pg_companies.directory(db, query)})
                if action == 'sources':
                    day = parse_qs(request.url.query).get('date', [None])[0]
                    try:
                        trading.valid_date(day)
                    except ValueError as error:
                        return response(409, {'error': str(error)})
                    return response(200, {'sources': await platform_pg_chats.sources(db, day)})
                if action == 'chat-directory':
                    return response(200, {'chats': await platform_pg_chats.directory(db)})
                return response(500, {'error': 'Внутренняя ошибка API'})
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, SQLAlchemyError):
            return response(500, {'error': 'Внутренняя ошибка API'})

    async def read_pg_metadata(request: Request, action):
        if denied := routes.origin_error(request) or routes.session_error(request):
            return denied
        try:
            async with pg_sessions() as db:
                await check_schema(db)
                if action == 'product-groups':
                    return response(200, {'groups': await run_in_threadpool(core.product_groups)})
                if action == 'vat-options':
                    return response(200, {'values': list(core.VAT_VALUES)})
                if action == 'messages':
                    identifier = int(request.path_params['rest'].split('/')[0])
                    return response(200, await platform_pg_messages.browser_message_show(db, pg_source_root, identifier))
                return response(500, {'error': 'Внутренняя ошибка API'})
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    async def update_chat(request: Request, action):
        if denied := routes.origin_error(request, writing=True):
            return denied
        try:
            data = await read_body(request)
            if denied := routes.session_error(request, writing=True):
                return denied
            async with pg_sessions() as db, db.begin():
                await platform_pg_write_gateway.acquire(db)
                await check_schema(db)
                if action == 'chat':
                    result = await platform_pg_chats.create_chat(db, data, browser=True)
                elif action == 'chat-platform':
                    result = await platform_pg_chats.set_platform(db, data)
                elif action == 'chat-visibility':
                    result = await platform_pg_chats.set_visibility(db, data)
                elif action == 'recipient':
                    result = await platform_pg_chats.set_recipient(db, data)
                else:
                    return response(500, {'error': 'Внутренняя ошибка API'})
            return response(200, result)
        except platform_pg_write_gateway.WriteGatewayBusy:
            return response(503, {'error': 'write_gateway_busy'})
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    for action in ('chat-directory', 'companies', 'sources'):
        routes.add('GET', '/' + action, read_pg_directory, action)
    for action in ('product-groups', 'vat-options'):
        routes.add('GET', '/' + action, read_pg_metadata, action)
    for action in ('recipient', 'chat-platform', 'chat', 'chat-visibility'):
        routes.add('POST', '/' + action, update_chat, action)
    if pg_source_root is not None:
        routes.add('GET', '/messages/{rest:path}', read_pg_metadata, 'messages')
    return routes.router

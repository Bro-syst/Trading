"""PostgreSQL recipient queues, previews, transfers, and history routes."""
from urllib.parse import parse_qs

from fastapi import Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

from fastapi_trading_routes import TradingRoutes
from platform_pg_migrate import SchemaError, check_schema
import trading
import platform_pg_write_gateway


def pg_transfers(port, pg_sessions, pg_source_root, *, session, response, read_body, client_access=None):
    routes = TradingRoutes(port, session, response, client_access)

    async def read_pg_queue(request: Request, action):
        import platform_pg_queue

        if denied := routes.origin_error(request) or routes.session_error(request):
            return denied
        if action not in ('chats', 'tasks'):
            return response(500, {'error': 'Внутренняя ошибка API'})
        try:
            query = parse_qs(request.url.query)
            day = query.get('date', [None])[0]
            chat_id = None
            if action == 'tasks':
                chat_id = int(query.get('chat_id', ['0'])[0])
                trading.require(-(2**63) <= chat_id < 2**63, f'chats {chat_id} not found')
            result = await platform_pg_queue.browser_queue(pg_sessions, pg_source_root, day, chat_id)
            return response(200, result)
        except platform_pg_write_gateway.WriteGatewayBusy:
            return response(503, {'error': 'write_gateway_busy'})
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    async def read_pg_audit(request: Request, action):
        from sqlalchemy import text

        import platform_pg_history
        import platform_pg_review

        if denied := routes.origin_error(request) or routes.session_error(request):
            return denied
        if action not in ('history', 'review'):
            return response(500, {'error': 'Внутренняя ошибка API'})
        try:
            async with pg_sessions.begin() as db:
                await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
                await check_schema(db)
                if action == 'review':
                    result = await platform_pg_review.review(db, pg_source_root)
                else:
                    result = await platform_pg_history.history(db)
                return response(200, result)
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    async def block_pg(request: Request, action):
        from sqlalchemy import text
        from sqlalchemy.exc import DBAPIError

        import platform_pg_blocks
        import platform_pg_documents
        import platform_pg_confirm

        writing = request.method == 'POST'
        confirming = action == 'confirm'
        correcting = action == 'correction'
        creation = action == 'prepare'
        if denied := routes.origin_error(request, writing=writing):
            return denied
        if action not in ('read', 'prepare', 'confirm', 'correction'):
            return response(500, {'error': 'Внутренняя ошибка API'})
        try:
            payload = await read_body(request, 1000000) if writing else None
            if denied := routes.session_error(request, writing=writing):
                return denied
            gateway = (await platform_pg_write_gateway.applies(pg_sessions)
                       if writing and not (confirming or correcting) else None)
            for attempt in range(3):
                try:
                    async with pg_sessions.begin() as db:
                        isolation = ('READ COMMITTED' if confirming or correcting else 'REPEATABLE READ'
                                     if creation else 'REPEATABLE READ, READ ONLY')
                        if writing:
                            await platform_pg_write_gateway.acquire(db, isolation=isolation, applies=gateway)
                        else:
                            await db.execute(text('SET TRANSACTION ISOLATION LEVEL ' + isolation))
                        await check_schema(db)
                        if correcting:
                            result = await platform_pg_confirm.correction(db, payload)
                        elif confirming:
                            result = await platform_pg_confirm.confirm(db, pg_source_root, int(request.path_params['block_id']), payload)
                        elif creation:
                            result = await platform_pg_blocks.prepare(db, pg_source_root, payload)
                        else:
                            result = await platform_pg_blocks.block(db, pg_source_root, int(request.path_params['block_id']))
                            await platform_pg_documents.decorate_shares(db, result['items'])
                    return response(200, result)
                except DBAPIError as error:
                    if not writing or attempt == 2 or getattr(error.orig, 'sqlstate', None) not in {'40001', '40P01'}:
                        raise
        except platform_pg_write_gateway.WriteGatewayBusy:
            return response(503, {'error': 'write_gateway_busy'})
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError, ClientDisconnect) as error:
            result = {'error': str(error)}
            if confirming and routes.authenticated(request):
                try:
                    async with pg_sessions.begin() as db:
                        await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                        await check_schema(db)
                        result['current'] = await platform_pg_confirm.current(db, pg_source_root, int(request.path_params['block_id']))
                except (ValueError, TypeError, KeyError, OSError, SchemaError, SQLAlchemyError):
                    pass
            return response(409, result)
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    async def preview_pg(request: Request, action):
        from sqlalchemy import text

        import platform_pg_preview

        if denied := routes.origin_error(request, writing=True):
            return denied
        try:
            payload = await read_body(request, 1000000)
            if denied := routes.session_error(request, writing=True):
                return denied
            async with pg_sessions() as db:
                await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                await check_schema(db)
                result = await platform_pg_preview.common_preview(db, pg_source_root, payload)
            return response(200, result)
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError, ClientDisconnect) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    for action in ('chats', 'tasks'):
        routes.add('GET', '/' + action, read_pg_queue, action)
    for action in ('history', 'review'):
        routes.add('GET', '/' + action, read_pg_audit, action)
    routes.add('GET', '/blocks/{block_id}', block_pg, 'read')
    routes.add('POST', '/blocks', block_pg, 'prepare')
    routes.add('POST', '/blocks/{block_id}/send', block_pg, 'confirm')
    routes.add('POST', '/correction', block_pg, 'correction')
    routes.add('POST', '/common-preview', preview_pg)
    return routes.router

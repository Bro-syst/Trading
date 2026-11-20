"""PostgreSQL recipient queues, previews, transfers, and history routes."""
import hmac
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

from platform_pg_migrate import SchemaError, check_schema
import trading


def pg_transfers(port, pg_sessions, pg_source_root, *, session, response, read_body):
    router = APIRouter()

    @router.get('/api/chats')
    @router.get('/api/tasks')
    async def read_pg_queue(request: Request):
        import platform_pg_queue

        if request.headers.get('host') != f'127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый адрес'})
        if not session(request)[0]:
            return response(401, {'error': 'Требуется вход'})
        try:
            query = parse_qs(request.url.query)
            day = query.get('date', [None])[0]
            chat_id = None
            if request.url.path == '/api/tasks':
                chat_id = int(query.get('chat_id', ['0'])[0])
                trading.require(-(2**63) <= chat_id < 2**63, f'chats {chat_id} not found')
            result = await platform_pg_queue.browser_queue(pg_sessions, pg_source_root, day, chat_id)
            return response(200, result)
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    @router.get('/api/history')
    @router.get('/api/review')
    async def read_pg_audit(request: Request):
        from sqlalchemy import text

        import platform_pg_history
        import platform_pg_review

        if request.headers.get('host') != f'127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый адрес'})
        if not session(request)[0]:
            return response(401, {'error': 'Требуется вход'})
        try:
            async with pg_sessions.begin() as db:
                await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
                await check_schema(db)
                if request.url.path == '/api/review':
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

    @router.get('/api/blocks/{block_id}')
    @router.post('/api/blocks')
    @router.post('/api/blocks/{block_id}/send')
    @router.post('/api/correction')
    async def block_pg(request: Request):
        from sqlalchemy import text
        from sqlalchemy.exc import DBAPIError

        import platform_pg_blocks
        import platform_pg_documents
        import platform_pg_confirm

        writing = request.method == 'POST'
        confirming = writing and 'block_id' in request.path_params
        correcting = request.url.path == '/api/correction'
        creation = writing and not confirming and not correcting
        expected_origin = f'http://127.0.0.1:{port}'
        if request.headers.get('host') != f'127.0.0.1:{port}' or (writing and request.headers.get('origin') != expected_origin):
            return response(403, {'error': 'Недопустимый источник запроса' if writing else 'Недопустимый адрес'})
        try:
            payload = await read_body(request, 1000000) if writing else None
            value, _ = session(request)
            if not value:
                return response(401, {'error': 'Требуется вход'})
            if writing and not hmac.compare_digest(request.headers.get('x-csrf-token', ''), value['csrf']):
                return response(403, {'error': 'Ошибка защиты запроса'})
            for attempt in range(3):
                try:
                    async with pg_sessions.begin() as db:
                        isolation = ('READ COMMITTED' if confirming or correcting else 'REPEATABLE READ'
                                     if creation else 'REPEATABLE READ, READ ONLY')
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
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError, ClientDisconnect) as error:
            result = {'error': str(error)}
            if confirming and session(request)[0]:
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

    @router.post('/api/common-preview')
    async def preview_pg(request: Request):
        from sqlalchemy import text

        import platform_pg_preview

        if request.headers.get('host') != f'127.0.0.1:{port}' or request.headers.get('origin') != f'http://127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый источник запроса'})
        try:
            payload = await read_body(request, 1000000)
            value, _ = session(request)
            if not value:
                return response(401, {'error': 'Требуется вход'})
            if not hmac.compare_digest(request.headers.get('x-csrf-token', ''), value['csrf']):
                return response(403, {'error': 'Ошибка защиты запроса'})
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

    return router

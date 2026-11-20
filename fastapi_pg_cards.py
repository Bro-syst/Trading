"""PostgreSQL search and card editing routes."""
import hmac
from urllib.parse import parse_qs

from anyio import CancelScope
from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError

from platform_pg_migrate import SchemaError, check_schema
import search_service
import trading


def pg_cards(port, pg_sessions, pg_source_root, *, session, response, read_body):
    router = APIRouter()

    @router.get('/api/search')
    @router.get('/api/withdrawn')
    async def read_pg_search(request: Request):
        from sqlalchemy import text

        import platform_pg_card_search
        import platform_pg_documents

        if request.headers.get('host') != f'127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый адрес'})
        if not session(request)[0]:
            return response(401, {'error': 'Требуется вход'})
        try:
            filters = search_service.filters_from_query(parse_qs(request.url.query))
            async with pg_sessions() as db:
                await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                await check_schema(db)
                if request.url.path == '/api/withdrawn':
                    import platform_pg_lifecycle

                    day = filters.get('date')
                    return response(200, await platform_pg_lifecycle.withdrawn_offers(db, day))
                found = await platform_pg_card_search.search(db, pg_source_root, filters)
                await platform_pg_documents.decorate_shares(db, found['items'])
                return response(200, {'results': found['items'], 'coverage_warning': found['coverage_warning']})
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    @router.post('/api/terms/{term_id}/review')
    @router.post('/api/terms/{term_id}/vat-classification')
    @router.post('/api/terms/{term_id}/client-fields')
    @router.post('/api/terms/{term_id}/classification')
    @router.post('/api/terms/{term_id}/client-comment')
    @router.post('/api/terms/{term_id}/offer-type')
    @router.post('/api/terms/{term_id}/invoice')
    @router.post('/api/terms/{term_id}/documents/{document_id}/share')
    @router.post('/api/terms/{term_id}/card')
    @router.post('/api/terms/{term_id}/public-text')
    @router.post('/api/terms/{term_id}/lifecycle')
    @router.post('/api/terms/{term_id}/documents')
    @router.post('/api/offers/create')
    async def write_pg_card(request: Request):
        from sqlalchemy import text

        import platform_pg_card_edit
        import platform_pg_card_routes

        if request.headers.get('host') != f'127.0.0.1:{port}' or request.headers.get('origin') != f'http://127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый источник запроса'})
        try:
            action = request.url.path.rsplit('/', 1)[-1]
            upload = action == 'documents'
            data = await read_body(request, 28 * 1024 * 1024 if upload else 1000000)
            value, _ = session(request)
            if not value:
                return response(401, {'error': 'Требуется вход'})
            if not hmac.compare_digest(request.headers.get('x-csrf-token', ''), value['csrf']):
                return response(403, {'error': 'Ошибка защиты запроса'})
            term_id = request.path_params.get('term_id')
            saved = []
            async with pg_sessions() as db:
                await db.begin()
                try:
                    # Recheck history against commits from any writer we wait for.
                    await db.execute(text('SET TRANSACTION ISOLATION LEVEL READ COMMITTED'))
                    await check_schema(db)
                    if term_id is None:
                        import platform_pg_manual_offer

                        result = await platform_pg_manual_offer.create(db, pg_source_root, data, saved)
                    elif upload:
                        from platform_pg_document_upload import upload as upload_documents

                        result = await upload_documents(db, pg_source_root, int(term_id), data, saved)
                    elif request.url.path.endswith('/share'):
                        import platform_pg_documents

                        document_id = int(request.path_params['document_id'])
                        result = await platform_pg_documents.set_document_share(
                            db, pg_source_root, int(term_id), document_id, data,
                        )
                    elif request.url.path.endswith('/public-text'):
                        result = await platform_pg_card_edit.save_public_text(db, pg_source_root, int(term_id), data)
                    elif request.url.path.endswith('/lifecycle'):
                        result = await platform_pg_card_edit.offer_lifecycle(db, pg_source_root, int(term_id), data)
                    elif action in platform_pg_card_routes.ROUTES:
                        route = platform_pg_card_routes.ROUTES[action]
                        result = await route(db, pg_source_root, int(term_id), data)
                    else:
                        result = await platform_pg_card_edit.save_card(db, pg_source_root, int(term_id), data)
                except BaseException:
                    try:
                        with CancelScope(shield=True):
                            await db.rollback()
                    finally:
                        for relative in saved:
                            try:
                                trading.safe(pg_source_root, relative).unlink(missing_ok=True)
                            except (OSError, ValueError):
                                pass
                    raise
                try:
                    await db.commit()
                except Exception as error:
                    # A lost commit response may leave a valid source file and result.
                    raise SQLAlchemyError('PostgreSQL transaction outcome is unknown') from error
            return response(200, result)
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    return router

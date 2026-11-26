"""PostgreSQL search and card editing routes."""
from urllib.parse import parse_qs

from anyio import CancelScope
from fastapi import Request
from sqlalchemy.exc import SQLAlchemyError

from fastapi_trading_routes import TradingRoutes
from platform_pg_migrate import SchemaError, check_schema
from platform_pg_card_routes import ROUTES as CARD_OPERATIONS
import search_service
import trading
import platform_pg_write_gateway


def pg_cards(port, pg_sessions, pg_source_root, *, session, response, read_body, client_access=None):
    routes = TradingRoutes(port, session, response, client_access)

    async def read_pg_search(request: Request, action):
        from sqlalchemy import text

        import platform_pg_card_search
        import platform_pg_documents

        if denied := routes.origin_error(request) or routes.session_error(request):
            return denied
        try:
            filters = search_service.filters_from_query(parse_qs(request.url.query))
            async with pg_sessions() as db:
                await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                await check_schema(db)
                if action == 'withdrawn':
                    import platform_pg_lifecycle

                    day = filters.get('date')
                    return response(200, await platform_pg_lifecycle.withdrawn_offers(db, day))
                if action == 'search':
                    found = await platform_pg_card_search.search(db, pg_source_root, filters)
                    await platform_pg_documents.decorate_shares(db, found['items'])
                    return response(200, {'results': found['items'], 'coverage_warning': found['coverage_warning']})
                return response(500, {'error': 'Внутренняя ошибка API'})
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    async def write_pg_card(request: Request, action):
        from sqlalchemy import text

        import platform_pg_card_edit

        if denied := routes.origin_error(request, writing=True):
            return denied
        try:
            upload = action == 'documents'
            data = await read_body(request, 28 * 1024 * 1024 if upload else 1000000)
            if denied := routes.session_error(request, writing=True):
                return denied
            term_id = request.path_params.get('term_id')
            if action == 'create':
                valid = term_id is None
            else:
                valid = term_id is not None and (
                    action in CARD_OPERATIONS or action in {'card', 'public-text', 'lifecycle', 'documents', 'share'}
                )
            if not valid:
                return response(500, {'error': 'Внутренняя ошибка API'})
            saved = []
            async with pg_sessions() as db:
                await db.begin()
                try:
                    # Recheck history against commits from any writer we wait for.
                    await platform_pg_write_gateway.acquire(db)
                    await check_schema(db)
                    if action == 'create':
                        import platform_pg_manual_offer

                        result = await platform_pg_manual_offer.create(db, pg_source_root, data, saved)
                    elif upload:
                        from platform_pg_document_upload import upload as upload_documents

                        result = await upload_documents(db, pg_source_root, int(term_id), data, saved)
                    elif action == 'share':
                        import platform_pg_documents

                        document_id = int(request.path_params['document_id'])
                        result = await platform_pg_documents.set_document_share(
                            db, pg_source_root, int(term_id), document_id, data,
                        )
                    elif action == 'public-text':
                        result = await platform_pg_card_edit.save_public_text(db, pg_source_root, int(term_id), data)
                    elif action == 'lifecycle':
                        result = await platform_pg_card_edit.offer_lifecycle(db, pg_source_root, int(term_id), data)
                    elif action == 'card':
                        result = await platform_pg_card_edit.save_card(db, pg_source_root, int(term_id), data)
                    else:
                        result = await CARD_OPERATIONS[action](db, pg_source_root, int(term_id), data)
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
        except platform_pg_write_gateway.WriteGatewayBusy:
            return response(503, {'error': 'write_gateway_busy'})
        except SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError) as error:
            return response(409, {'error': str(error)})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})

    for action in ('search', 'withdrawn'):
        routes.add('GET', '/' + action, read_pg_search, action)
    for action in (*CARD_OPERATIONS, 'card', 'public-text', 'lifecycle', 'documents'):
        routes.add('POST', '/terms/{term_id}/' + action, write_pg_card, action)
    routes.add('POST', '/terms/{term_id}/documents/{document_id}/share', write_pg_card, 'share')
    routes.add('POST', '/offers/create', write_pg_card, 'create')
    return routes.router

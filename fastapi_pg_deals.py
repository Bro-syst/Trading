"""Authenticated client-only HTTP adapter for deal operations."""
from urllib.parse import quote

from fastapi import Request
from starlette.responses import Response
from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeout

from fastapi_trading_routes import TradingRoutes
from platform_pg_migrate import SchemaError, check_schema
import platform_pg_deal_source
import platform_pg_deals as deals
import platform_pg_write_gateway


def pg_deals(port, sessions, root, *, session, response, read_body, client_access):
    if client_access is None or root is None:
        raise ValueError('Deals require portal authentication and a file root')
    routes = TradingRoutes(port, session, response, client_access)

    async def handler(request: Request, action):
        try:
            actor = request.state.trading_actor
            if request.method == 'POST':
                length = request.headers.get('content-length', '0')
                try: too_large = int(length) > 28 * 1024 * 1024
                except ValueError: too_large = False
                if too_large: return response(413, {'code':'deal_file_too_large','message':'Request too large'})
                try: payload = await read_body(request, 28 * 1024 * 1024 if action == 'documents' else 1000000)
                except (ValueError, TypeError): return response(400, {'code':'deal_validation','message':'Invalid request'})
            async with sessions() as db:
                published = []
                try:
                    try:
                        if request.method == 'POST':
                            await platform_pg_write_gateway.acquire(db)
                        await check_schema(db)
                    except (OSError, TimeoutError, PoolTimeout) as exc:
                        raise SchemaError('Deal storage unavailable') from exc
                    except DBAPIError as exc:
                        sqlstate = getattr(exc.orig, 'sqlstate', None) or ''
                        if exc.connection_invalidated or sqlstate.startswith('08') or sqlstate in ('57P01', '57P02', '57P03'):
                            raise SchemaError('Deal storage unavailable') from exc
                        raise
                    if action == 'source':
                        result = await platform_pg_deal_source.read(db, deals.ident(int(request.path_params['term_id'])))
                        if result is None: deals.fail('deal_not_found', 404)
                        result = {'item': result}
                    elif action == 'list':
                        if any(len(request.query_params.getlist(k)) != 1 for k in request.query_params): deals.fail()
                        result = await deals.list_deals(db, dict(request.query_params))
                    elif action == 'detail': result = await deals.detail(db, int(request.path_params['deal_id']))
                    elif action == 'create': result = await deals.create(db, payload, actor)
                    elif action == 'edit': result = await deals.edit(db, int(request.path_params['deal_id']), payload, actor)
                    elif action == 'transition': result = await deals.change_status(db, int(request.path_params['deal_id']), payload, actor)
                    elif action == 'documents': result = await deals.upload(db, root, int(request.path_params['deal_id']), payload, actor, published)
                    elif action == 'download':
                        name, data = await deals.download(db, root, int(request.path_params['deal_id']), int(request.path_params['document_id']))
                        return Response(data, media_type='application/octet-stream', headers={'X-Content-Type-Options':'nosniff', 'Content-Disposition': "attachment; filename*=UTF-8''" + quote(name, safe='')})
                    else: deals.fail()
                except BaseException:
                    # Only a confirmed rollback permits deleting published files.
                    await db.rollback()
                    for path in published:
                        try: path.unlink(missing_ok=True)
                        except OSError: pass
                    raise
                # Commit failure can have an unknown outcome: retain files for reconciliation.
                await db.commit()
            return response(200, result)
        except platform_pg_write_gateway.WriteGatewayBusy:
            return response(503, {'code': 'write_gateway_busy', 'message': 'Write gateway busy'})
        except deals.DealError as exc:
            return response(exc.status, {'code':exc.code,'message':'Deal request failed'})
        except (ValueError, TypeError, KeyError):
            return response(400, {'code':'deal_validation','message':'Invalid request'})
        except SchemaError:
            return response(503, {'code':'deal_unavailable','message':'Deal service unavailable'})
        except Exception:
            return response(500, {'code':'deal_internal','message':'Deal service error'})

    for method, path, action in (
        ('GET','/terms/{term_id}/deal-source','source'), ('GET','/deals','list'), ('GET','/deals/{deal_id}','detail'),
        ('POST','/deals','create'), ('POST','/deals/{deal_id}/edit','edit'), ('POST','/deals/{deal_id}/transition','transition'),
        ('POST','/deals/{deal_id}/documents','documents'), ('GET','/deals/{deal_id}/documents/{document_id}','download')):
        routes.add(method, path, handler, action)
    return routes.router

"""Local FastAPI adapter for authentication and search."""
import argparse
import hmac
import json
import mimetypes
import sqlite3
from pathlib import Path
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, quote

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from fastapi_browser_auth import browser_auth
from fastapi_diagnostics import install_diagnostics
import file_service
import trading
import write_service
import agent_api
import read_service
import search_service
import web_core as core
import web_http


def create_app(root, port, sessions=None, *, pg_sessions=None, source_root=None, owned_engine=None, portal_auth=False):
    sessions = sessions if sessions is not None else {}
    session_mode = {'mode': 'postgres-chats'} if pg_sessions is not None else {}
    if pg_sessions is not None and source_root is not None:
        session_mode['offer_search'] = True
        session_mode['offer_queue'] = True
        session_mode['offer_prepare'] = True
        session_mode['offer_confirm'] = True
        session_mode['offer_correction'] = True
        session_mode['offer_history'] = True
        session_mode['offer_review'] = True
        session_mode['offer_common_preview'] = True
        session_mode['offer_public_text'] = True
        session_mode['offer_lifecycle'] = True
        session_mode['offer_file_download'] = True
        session_mode['offer_file_upload'] = True
        session_mode['offer_file_share'] = True
        session_mode['offer_edit'] = True
        session_mode['offer_full_edit'] = True
        session_mode['offer_create'] = True
    session_cookie = 'pg_chat_session' if pg_sessions is not None else 'session'
    lifespan = None
    if pg_sessions is not None:
        from platform_database import postgres_lifespan

        lifespan = postgres_lifespan(pg_sessions, owned_engine=owned_engine)
    portal_path = portal_ready = None
    if portal_auth:
        if pg_sessions is None or source_root is None:
            raise ValueError('Portal authentication requires PostgreSQL and source files')
        from fastapi_portal_auth import integrated_lifespan, is_portal_iam_path, portal_database_readiness
        lifespan = integrated_lifespan(lifespan)
        portal_path = is_portal_iam_path
        portal_ready = portal_database_readiness
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False, lifespan=lifespan)
    install_diagnostics(app, pg_sessions, skip_path=portal_path, portal_ready=portal_ready)

    def response(status, data, extra=None):
        headers = {
            'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
            'Content-Type': 'application/json; charset=utf-8',
        }
        headers.update(extra or {})
        return Response(web_http.encode_json_response(data), status_code=status, headers=headers)

    def document_response(name, data, *, public):
        headers = {
            'Content-Type':'application/octet-stream',
            'Content-Disposition':"attachment; filename*=UTF-8''"+quote(name, safe=''),
            'X-Content-Type-Options':'nosniff',
        }
        if public:
            headers.update({'Cache-Control':'no-store', 'Content-Security-Policy':"default-src 'none'; sandbox"})
        return Response(data, headers=headers)

    def perform(path, query):
        db = core.connect(root)
        try:
            db.execute('BEGIN IMMEDIATE')
            result = (search_service.search(db, root, query) if path == '/api/search'
                      else read_service.read(db, root, path, query))
            db.commit()
            return core.decorate_shares(db, result)
        finally:
            db.close()

    async def read_body(request, limit=1000000):
        if request.headers.get('content-type', '').split(';')[0] != 'application/json':
            raise ValueError('Требуется JSON')
        length = int(request.headers.get('content-length', '0'))
        if not 0 < length <= limit:
            raise ValueError('Неверный размер запроса')
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > length:
                raise ValueError('Неверный размер запроса')
            body.extend(chunk)
        if len(body) != length:
            raise ValueError('Неверный размер запроса')
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError('Требуется объект')
        return data

    auth_router, session = browser_auth(
        root, port, sessions, session_cookie, session_mode, response=response, read_body=read_body,
    )
    app.include_router(auth_router)
    if portal_auth:
        from fastapi_portal_auth import install_portal_auth
        client_access = install_portal_auth(app, port)


    @app.get('/')
    @app.get('/index.html')
    @app.get('/style.css')
    @app.get('/app.js')
    async def static(request: Request):
        if not web_http.local_host_matches(request.headers.get('host'), port):
            return response(403, {'error': 'Недопустимый адрес'})
        name = request.url.path.lstrip('/') or 'index.html'
        asset = Path(__file__).resolve().parent / 'web_static' / name
        try:
            data = await run_in_threadpool(asset.read_bytes)
        except (FileNotFoundError, IsADirectoryError):
            message, explanation = BaseHTTPRequestHandler.responses[404]
            body = BaseHTTPRequestHandler.error_message_format % {
                'code':404, 'message':message, 'explain':explanation,
            }
            return Response(body, status_code=404, headers={
                'Content-Type':BaseHTTPRequestHandler.error_content_type, 'Connection':'close',
            })
        return Response(data, headers={
            'Content-Type': mimetypes.guess_type(name)[0] or 'application/octet-stream',
            'Content-Security-Policy': "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            'X-Content-Type-Options': 'nosniff',
        })

    if pg_sessions is not None:
        from fastapi_pg_cards import pg_cards
        from fastapi_pg_catalog import pg_catalog
        from fastapi_pg_downloads import pg_downloads
        from fastapi_pg_transfers import pg_transfers
        from platform_pg_api import register_agent_routes

        register_agent_routes(app, pg_sessions, source_root=source_root)

        if portal_auth:
            from fastapi_pg_telegram import pg_telegram
            app.include_router(pg_telegram(pg_sessions, client_access, Path(source_root).expanduser().resolve() if source_root is not None else None))

        pg_source_root = Path(source_root).expanduser().resolve() if source_root is not None else None
        access_options = (None, client_access) if portal_auth else (None,)
        for access in access_options:
            common = {'session': session, 'response': response, 'client_access': access}
            app.include_router(pg_catalog(
                port, pg_sessions, pg_source_root, read_body=read_body, **common,
            ))
            from fastapi_pg_company_check import pg_company_check
            app.include_router(pg_company_check(port, read_body=read_body, **common))
            if pg_source_root is not None:
                app.include_router(pg_transfers(
                    port, pg_sessions, pg_source_root, read_body=read_body, **common,
                ))
                app.include_router(pg_cards(
                    port, pg_sessions, pg_source_root, read_body=read_body, **common,
                ))
                app.include_router(pg_downloads(
                    port, pg_sessions, pg_source_root,
                    document_response=document_response, **common,
                ))
        if portal_auth and pg_source_root is not None:
            from fastapi_pg_deals import pg_deals
            app.include_router(pg_deals(port, pg_sessions, pg_source_root, session=session, response=response,
                                        read_body=read_body, client_access=client_access))
        return app

    @app.post('/agent/{rest:path}')
    async def agent(rest: str, request: Request):
        from email.message import Message
        from types import SimpleNamespace

        headers = Message()
        for name, value in request.headers.raw:
            headers.add_header(name.decode('latin-1'), value.decode('latin-1'))
        path = request.scope.get('raw_path', request.url.path.encode()).decode('latin-1')
        query_string = request.scope.get('query_string', b'')
        if query_string:
            path += '?' + query_string.decode('latin-1')
        handler = SimpleNamespace(headers=headers, path=path,
                                  server=SimpleNamespace(root=root))
        handler.reply = lambda status, data: (status, data)
        if not agent_api.authorize(handler):
            return response(401, {'error':'Доступ к API агента не разрешён'})
        if path not in ('/agent/v1/query', '/agent/v1/execute'):
            return response(404, {'error':'Не найдено'})

        try:
            body = await read_body(request, 28*1024*1024)
        except (ValueError, TypeError, ClientDisconnect):
            return response(422, {'error':'Запрос не прошёл проверку или не может быть выполнен'})
        handler.body = lambda limit: body
        status, data = await run_in_threadpool(agent_api.handle_post, handler)
        return response(status, data)

    @app.post('/api/{operation:path}')
    async def write(request: Request):
        if request.headers.get('host') != f'127.0.0.1:{port}' or request.headers.get('origin') != f'http://127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый источник запроса'})
        path = request.url.path
        parts = path.split('/')
        upload = len(parts) == 5 and path.startswith('/api/terms/') and parts[-1] == 'documents'
        try:
            data = await read_body(request, 28*1024*1024 if upload else 1000000)
            value, _ = session(request)
            if not value:
                return response(401, {'error': 'Требуется вход'})
            if not hmac.compare_digest(request.headers.get('x-csrf-token', ''), value['csrf']):
                return response(403, {'error': 'Ошибка защиты запроса'})
            if not write_service.matches(path):
                return response(404, {'error': 'Не найдено'})
            def save():
                db = core.connect(root)
                saved = []
                try:
                    db.execute('BEGIN IMMEDIATE')
                    result = write_service.write(db, root, path, data, saved)
                    db.commit()
                    return result
                except Exception:
                    db.rollback()
                    for rel in saved:
                        trading.safe(root, rel).unlink(missing_ok=True)
                    raise
                finally:
                    db.close()
            return response(200, await run_in_threadpool(save))
        except (ValueError, TypeError, KeyError, sqlite3.Error, OSError) as error:
            result = {'error': str(error)}
            if path.startswith('/api/blocks/') and path.endswith('/send') and session(request)[0]:
                def current():
                    db = core.connect(root)
                    try:
                        bid = int(parts[3])
                        block = trading.row(db, 'blocks', bid)
                        return {'block':core.block(db, root, bid),
                                'tasks':core.queue(db, root, block['chat_id'], block['date'], False)}
                    finally:
                        db.close()

                try:
                    result['current'] = await run_in_threadpool(current)
                except (ValueError, TypeError, KeyError, sqlite3.Error, OSError):
                    pass
            return response(409, result)

    @app.get('/api/documents/{rest:path}')
    @app.get('/public/documents/{rest:path}')
    async def download(rest: str, request: Request):
        public = request.url.path.startswith('/public/')
        if not public:
            if not web_http.local_host_matches(request.headers.get('host'), port):
                return response(403, {'error': 'Недопустимый адрес'})
            if not session(request)[0]:
                return response(401, {'error': 'Требуется вход'})

        def fetch():
            db = core.connect(root)
            try:
                if public:
                    return file_service.public_download(db, root, rest)
                db.execute('BEGIN IMMEDIATE')
                result = file_service.download(db, root, int(rest.split('/')[0]))
                db.commit()
                return result
            finally:
                db.close()

        try:
            name, data = await run_in_threadpool(fetch)
        except (ValueError, TypeError, KeyError, sqlite3.Error, OSError, StopIteration) as error:
            if public:
                return response(404, {'error': 'Документ недоступен'})
            return response(409, {'error': str(error)})
        return document_response(name, data, public=public)

    @app.get('/api/search')
    async def search(request: Request):
        if request.headers.get('host') != f'127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый адрес'})
        value, _ = session(request)
        if not value:
            return response(401, {'error': 'Требуется вход'})
        try:
            result = await run_in_threadpool(perform, request.url.path, parse_qs(request.url.query))
            return response(200, result)
        except (ValueError, TypeError, KeyError, sqlite3.Error, OSError) as error:
            return response(409, {'error': str(error)})

    for path in sorted(read_service.ROUTES | {'/api/messages/{rest:path}', '/api/blocks/{rest:path}'}):
        app.add_api_route(path, search, methods=['GET'])

    return app


def main():
    import uvicorn
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True)
    parser.add_argument('--port', type=int, default=18765)
    parser.add_argument('--postgres-chats', action='store_true')
    parser.add_argument('--source-root', type=Path, help='Отдельный каталог файлов исходных сообщений PostgreSQL')
    parser.add_argument('--portal-auth', action='store_true', help='Подключить авторизацию React-порталов')
    args = parser.parse_args()
    if args.portal_auth and (not args.postgres_chats or args.source_root is None):
        parser.error('--portal-auth требует --postgres-chats и --source-root')
    if args.source_root is not None and not args.postgres_chats:
        parser.error('--source-root требует --postgres-chats')
    root = Path(args.root).expanduser().resolve()
    if not (root/'local-auth.json').is_file():
        parser.error('Сначала установите пароль через web.py --setup-password')
    if args.postgres_chats:
        import platform_database

        url = platform_database.database_url()
        if args.portal_auth:
            from fastapi_portal_auth import get_settings, validate_portal_database
            try:
                validate_portal_database(url, get_settings())
            except ValueError:
                parser.error('Авторизации порталов нужна схема auth в той же базе PostgreSQL')
        engine, pg_sessions = platform_database.create_database(url)
        app = create_app(root, args.port, pg_sessions=pg_sessions,
                         source_root=args.source_root, owned_engine=engine, portal_auth=args.portal_auth)
    else:
        db = core.connect(root)
        db.close()
        app = create_app(root, args.port)
    uvicorn.run(app, host='127.0.0.1', port=args.port, proxy_headers=False, access_log=False)


if __name__ == '__main__':
    main()

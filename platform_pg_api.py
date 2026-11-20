"""Explicitly selected, isolated PostgreSQL agent chat API."""
import argparse
import json
from email.message import Message
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

import agent_api
from fastapi_diagnostics import install_diagnostics
import platform_database
import platform_pg_agent_operations
import platform_pg_card_search
import platform_pg_chats
import platform_pg_documents
import platform_pg_entity_versions
import platform_pg_history
import platform_pg_import
import platform_pg_invoices
import platform_pg_messages
import platform_pg_migrate
import platform_pg_preview
import platform_pg_review
import trading
import web_http


def register_agent_routes(app, session_factory, *, source_root=None):
    source_root = Path(source_root).expanduser().resolve() if source_root is not None else None
    query_commands = {'entity-version', 'operation-status', 'sources', 'history'}
    write_commands = {'chat', 'chat-platform', 'recipient', 'company-create', 'invoice-create', 'invoice-update', 'invoice-link-offer', 'invoice-link-document', 'document-classify'}
    write_commands.update(('pricing', 'company-vat'))
    if source_root is not None:
        query_commands.update(('message-show', 'source-read', 'import-preview', 'search', 'card-search',
                               'common-preview', 'document-read', 'invoice-show', 'status', 'list', 'review'))
        write_commands.update(('ingest', 'ingest-attachment', 'import', 'queue', 'prepare', 'card-save', 'document-upload', 'invoice-offer-to-company', 'update'))

    def response(status, data):
        return Response(web_http.encode_json_response(data), status_code=status, headers={
            'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
            'Content-Type': 'application/json; charset=utf-8'})

    @app.post('/agent/{rest:path}')
    async def agent(rest: str, request: Request):
        headers = Message()
        for name, value in request.headers.raw:
            headers.add_header(name.decode('latin-1'), value.decode('latin-1'))
        if not agent_api.authorize(SimpleNamespace(headers=headers)):
            return response(401, {'error': 'Доступ к API агента не разрешён'})
        path = request.scope.get('raw_path', b'').decode('latin-1')
        if request.scope.get('query_string') or path not in ('/agent/v1/query', '/agent/v1/execute'):
            return response(404, {'error': 'Не найдено'})
        try:
            trading.require(headers.get('Content-Type', '').split(';')[0] == 'application/json', 'invalid content type')
            lengths = headers.get_all('Content-Length', [])
            trading.require(len(lengths) == 1, 'invalid length')
            length = int(lengths[0])
            maximum = 28 * 1024 * 1024 if source_root is not None and path.endswith('/execute') else 1000000
            trading.require(0 < length <= maximum, 'invalid length')
            body = bytearray()
            async for chunk in request.stream():
                trading.require(len(body) + len(chunk) <= length, 'invalid length')
                body.extend(chunk)
            trading.require(len(body) == length, 'invalid length')
            payload = json.loads(body)
            trading.require(isinstance(payload, dict) and set(payload) == {'command', 'payload'} and isinstance(payload['command'], str) and isinstance(payload['payload'], dict), 'invalid request')
            command, data = payload['command'], payload['payload']
            query = path.endswith('/query')
            trading.require(command in (query_commands if query else write_commands), 'unsupported command')
            trading.require(command in ('ingest-attachment', 'document-upload') or length <= 1000000, 'request too large')
            if query:
                async with session_factory() as session:
                    if command in ('import-preview', 'search', 'card-search', 'common-preview', 'history',
                                             'invoice-show', 'status', 'list', 'review'):
                        # Keep each composed read in one snapshot.
                        await session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                    await platform_pg_migrate.check_schema(session)
                    if command == 'operation-status':
                        return response(200, await platform_pg_agent_operations.operation_status(session, data))
                    if command == 'sources':
                        trading.require(set(data) == {'date'}, 'date required')
                        trading.valid_date(data['date'])
                        result = {'sources': await platform_pg_chats.sources(session, data['date'])}
                        return response(200, agent_api.redact_shares(result))
                    if command == 'message-show':
                        return response(200, await platform_pg_messages.message_show(session, source_root, data))
                    if command == 'source-read':
                        return response(200, await platform_pg_messages.source_read(session, source_root, data))
                    if command == 'import-preview':
                        return response(200, await platform_pg_import.preview(session, source_root, data))
                    if command in ('search', 'card-search'):
                        result = await platform_pg_card_search.search(session, source_root, data)
                        return response(200, agent_api.redact_shares(result))
                    if command == 'common-preview':
                        return response(200, await platform_pg_preview.common_preview(session, source_root, data))
                    if command == 'document-read':
                        return response(200, await platform_pg_documents.agent_document_read(session, source_root, data))
                    if command == 'history':
                        return response(200, agent_api.redact_shares(await platform_pg_history.agent_history(session)))
                    if command == 'invoice-show':
                        invoice_id = data.get('invoice_id')
                        result = await platform_pg_invoices.invoice_show(session, source_root, invoice_id)
                        result['version'] = await platform_pg_entity_versions.entity_version(session, 'invoice', invoice_id)
                        return response(200, agent_api.redact_shares(result))
                    if command in ('status', 'list', 'review'):
                        project = platform_pg_review.review if command == 'review' else platform_pg_review.status
                        return response(200, agent_api.redact_shares(await project(session, source_root)))
                    trading.require(set(data) == {'entity', 'id'}, 'entity and id required')
                    version = await platform_pg_entity_versions.entity_version(session, data['entity'], data['id'])
                    return response(200, {'entity': data['entity'], 'id': data['id'], 'version': version})
            ids = headers.get_all('Idempotency-Key', [])
            key = ids[0] if len(ids) == 1 else None
            result = await platform_pg_agent_operations.execute(
                session_factory, command, data, key, source_root=source_root,
            )
            return response(200, result)
        except agent_api.Conflict as exc:
            message = 'Ключ операции уже использован для других данных' if str(exc) == 'idempotency key reused' else 'Данные изменились; прочитайте текущую версию и повторите'
            return response(409, {'error': message})
        except platform_pg_migrate.SchemaError:
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError, OverflowError, ClientDisconnect):
            return response(422, {'error': 'Запрос не прошёл проверку или не может быть выполнен'})
        except SQLAlchemyError:
            return response(500, {'error': 'Внутренняя ошибка API'})
        except Exception:
            return response(500, {'error': 'Внутренняя ошибка API'})


def create_app(session_factory, *, source_root=None, owned_engine=None):
    lifespan = platform_database.postgres_lifespan(session_factory, owned_engine=owned_engine)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False, lifespan=lifespan)
    install_diagnostics(app, session_factory)
    register_agent_routes(app, session_factory, source_root=source_root)
    return app


def main():
    import uvicorn
    parser = argparse.ArgumentParser(description='Изолированный PostgreSQL API чатов')
    parser.add_argument('--port', type=int, default=18765)
    parser.add_argument('--source-root', type=Path, help='Отдельный каталог файлов исходных сообщений')
    args = parser.parse_args()
    engine, sessions = platform_database.create_database(platform_database.database_url())
    app = create_app(sessions, source_root=args.source_root, owned_engine=engine)
    uvicorn.run(app, host='127.0.0.1', port=args.port, access_log=False)


if __name__ == '__main__':
    main()

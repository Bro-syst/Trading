"""Explicitly selected, isolated PostgreSQL agent chat API."""
import argparse
import json
import os
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

import agent_api
from fastapi_diagnostics import install_diagnostics
import platform_database
import platform_pg_agent_operations
import platform_pg_write_gateway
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
import platform_pg_sources_v1
import trading
import web_http


def register_agent_routes(app, session_factory, *, source_root=None, _synthetic_wa=False):
    source_root = Path(source_root).expanduser().resolve() if source_root is not None else None
    query_commands = {'entity-version', 'operation-status', 'sources', 'history'}
    v3_queries = {'capabilities', 'company-find', 'company-dadata-lookup', 'company-dadata-suggest', 'company-dadata-details', 'prior-card-find'}
    experimental = source_root is not None and os.environ.get('TRADING_S1_EXPERIMENTAL') == '1'
    v3_writes = set()
    v2_queries = {'capabilities'}
    v2_writes = set()
    # Only an isolated test harness may construct this provisional dispatcher.
    # create_app never enables it and no environment variable enables writes.
    wa_preview = _synthetic_wa
    wa_queries = {'wa-source-mapping-get-v2', 'wa-source-operation-get-v2', 'wa-source-event-get-v2', 'wa-source-observation-get-v2',
                  'wa-source-find-v2', 'wa-source-history-v2'} if wa_preview else set()
    wa_writes = {'wa-source-mapping-set-v2'} if wa_preview else set()
    if wa_preview and source_root is not None:
        wa_queries.update(('wa-source-file-get-v2', 'wa-source-file-read-v2'))
        wa_writes.update(('wa-source-event-register-v2', 'wa-source-file-stage-v2', 'wa-source-file-publish-v2', 'wa-source-attachment-register-v2'))
    if experimental:
        v2_queries.update(('position-show', 'position-decisions-list', 'position-provenance-history'))
        v2_writes.update(('position-confirm', 'position-text-save', 'position-update', 'position-links-update'))
        v3_queries.update(('position-show', 'position-enrichment-history'))
        v3_writes.update(('position-confirm', 'position-text-save', 'position-update', 'position-links-update'))
    query_commands.update(v3_queries | v2_queries)
    query_commands.update(wa_queries)
    v1_queries = {'source-mapping-list', 'source-event-find'}
    v1_writes = set()
    if source_root is not None:
        v1_queries.update(('source-find', 'source-file-find', 'source-file-read'))
    if experimental:
        v1_writes.update(('source-mapping-set', 'source-event-register', 'source-order-decide', 'source-file-stage', 'source-file-publish'))
    query_commands.update(v1_queries)
    write_commands = {'chat', 'chat-platform', 'recipient', 'company-create', 'invoice-create', 'invoice-update', 'invoice-link-offer', 'invoice-link-document', 'document-classify'}
    write_commands.update(('pricing', 'company-vat'))
    write_commands.update(v1_writes)
    write_commands.update(v3_writes | v2_writes)
    write_commands.update(wa_writes)

    command_versions = {}
    for version, commands in ((1, v1_queries | v1_writes), (2, v2_queries | v2_writes), (3, v3_queries | v3_writes)):
        for command in commands:
            command_versions.setdefault(command, []).append(version)
    features = ['operator-decisions-v2', 'company-enrichment-v3'] if experimental else []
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
        resolved_v3 = False
        resolved_v2 = False
        resolved_v1 = False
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
            resolved_v2 = command in (v2_queries if query else v2_writes) and type(data.get('schema_version')) is int and data['schema_version'] == 2
            resolved_v3 = command in (v3_queries if query else v3_writes) and type(data.get('schema_version')) is int and data['schema_version'] == 3
            resolved_v1 = command in (v1_queries if query else v1_writes) and type(data.get('schema_version')) is int and data['schema_version'] == 1
            resolved_wa = command in (wa_queries if query else wa_writes)
            if resolved_v1 or resolved_v2 or resolved_v3 or resolved_wa:
                def reject_duplicates(pairs):
                    obj = {}
                    for name, value in pairs:
                        trading.require(name not in obj, 'duplicate JSON key')
                        obj[name] = value
                    return obj
                json.loads(body, object_pairs_hook=reject_duplicates, parse_constant=lambda value: (_ for _ in ()).throw(ValueError('invalid JSON number')))
            trading.require(command in ('ingest-attachment', 'document-upload', 'source-file-stage', 'wa-source-file-stage-v2') or length <= 1000000, 'request too large')
            if resolved_wa:
                import platform_pg_wa_mapping as wa_mapping
                import platform_pg_wa_operations as wa_operations
                import platform_pg_wa_events as wa_events
                import platform_pg_wa_files as wa_files
                import platform_pg_wa_queries as wa_pages

                def wa_error(status, code):
                    return response(status, {'schema_version': 2, 'error': {'code': code,
                        'message': 'Операция недоступна или не прошла проверку', 'fields': None,
                        'request_id': str(uuid4())}})

                try:
                    if type(data.get('schema_version')) is not int or data['schema_version'] != 2:
                        return wa_error(400, 'unsupported_version')
                    # The draft has not been registered in the released schema.
                    # A v19 database must never be modified by these handlers.
                    if query:
                        async with session_factory() as wa_session:
                            await wa_session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                            version = await wa_session.scalar(text('SELECT version FROM platform_schema_version'))
                            if version != 20:
                                return wa_error(400, 'capability_missing')
                            if command == 'wa-source-mapping-get-v2':
                                result = await wa_mapping.mapping_get(wa_session, data)
                            elif command == 'wa-source-event-get-v2':
                                result = await wa_events.event_get(wa_session, data)
                                encoded = await wa_events.event_response_bytes(wa_session, result, data['event_id'])
                                if len(encoded) > 1000000:
                                    raise platform_pg_sources_v1.ResultTooLarge('event exceeds response limit')
                                return Response(encoded, status_code=200, headers={
                                    'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                                    'Content-Type': 'application/json; charset=utf-8'})
                            elif command == 'wa-source-observation-get-v2':
                                result = await wa_events.observation_get(wa_session, data)
                            elif command in ('wa-source-file-get-v2', 'wa-source-file-read-v2'):
                                result = await wa_files.read_file(wa_session, source_root, {'command': command, 'payload': data})
                            elif command in ('wa-source-find-v2', 'wa-source-history-v2'):
                                result = await wa_pages.pages(wa_session, {'command': command, 'payload': data})
                            else:
                                result = await wa_operations.operation_get(wa_session, data)
                            maximum = 28 * 1024 * 1024 if command == 'wa-source-file-read-v2' else 1000000
                            if len(web_http.encode_json_response(result)) > maximum:
                                raise platform_pg_sources_v1.ResultTooLarge('response exceeds limit')
                            return response(200, result)
                    ids = headers.get_all('Idempotency-Key', [])
                    trading.require(len(ids) == 1, 'idempotency key required')
                    if command == 'wa-source-event-register-v2':
                        result = await wa_operations.execute_event(session_factory, source_root, bytes(body), ids[0])
                    elif command in ('wa-source-file-stage-v2', 'wa-source-file-publish-v2', 'wa-source-attachment-register-v2'):
                        result = await wa_operations.execute_file(session_factory, source_root, bytes(body), ids[0])
                    else:
                        result = await wa_operations.execute_mapping(session_factory, bytes(body), ids[0], actor_ref='agent')
                    return response(200, result)
                except platform_pg_write_gateway.WriteGatewayBusy:
                    return wa_error(503, 'write_gateway_busy')
                except wa_operations.UnsupportedSchema:
                    return wa_error(400, 'capability_missing')
                except wa_mapping.InstanceMismatch:
                    return wa_error(409, 'instance_mismatch')
                except wa_mapping.ChatPlatformConflict:
                    return wa_error(409, 'chat_platform_conflict')
                except wa_events.UnsupportedSourceFormat:
                    return wa_error(422, 'unsupported_source_format')
                except agent_api.Conflict as exc:
                    code = {'idempotency conflict': 'idempotency_conflict', 'mapping conflict': 'mapping_conflict',
                            'source uncertain': 'source_uncertain', 'precondition failed': 'precondition_failed'}.get(str(exc), 'precondition_failed')
                    return wa_error(409, code)
                except LookupError:
                    return wa_error(404, 'not_found')
                except platform_pg_sources_v1.ResultTooLarge:
                    return wa_error(422, 'result_too_large')
                except (ValueError, TypeError, KeyError) as exc:
                    code = {'raw hash mismatch': 'hash_mismatch', 'file mismatch': 'file_mismatch',
                            'file manifest mismatch': 'file_mismatch'}.get(str(exc), 'invalid_source')
                    return wa_error(422, code)
            if query:
                async with session_factory() as session:
                    if resolved_v3 or resolved_v2 or resolved_v1 or command in ('import-preview', 'search', 'card-search', 'common-preview', 'history',
                                             'invoice-show', 'status', 'list', 'review'):
                        # Keep each composed read in one snapshot.
                        await session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
                    await platform_pg_migrate.check_schema(session)
                    if command == 'capabilities' and (resolved_v3 or resolved_v2):
                        trading.require(set(data) == {'schema_version'}, 'invalid capabilities request')
                        instance = await session.scalar(text('SELECT instance_ref FROM platform_instance WHERE singleton'))
                        version = data['schema_version']
                        versions_for_client = [
                            {'command': command, 'versions': [item for item in supported if item <= version]}
                            for command, supported in sorted(command_versions.items()) if min(supported) <= version
                        ]
                        return response(200, {'schema_version': version, 'instance_ref': str(instance),
                            'commands': versions_for_client, 'max_upload_bytes': 20 * 1024 * 1024 if experimental else 0,
                            'max_download_bytes': 20 * 1024 * 1024 if source_root else 0,
                            'max_file_json_bytes': 28 * 1024 * 1024 if source_root else 0,
                            'max_json_bytes': 1000000, 'max_page_items': 100,
                            'max_attachments_per_event': 20 if experimental else 0,
                            'max_links_per_position': 100 if experimental else 0,
                            'features': features if version == 3 else [item for item in features if item == 'operator-decisions-v2']})
                    if resolved_v2:
                        import platform_pg_positions
                        try:
                            if command == 'position-show':
                                import platform_pg_positions_v2
                                result = await platform_pg_positions_v2.position_show(session, data, root=source_root)
                            else:
                                result = await platform_pg_positions.position_audit_history(session, command, data)
                        except platform_pg_sources_v1.ResultTooLarge:
                            return response(422, {'schema_version': 2, 'error': {'code': 'result_too_large',
                                'message': 'Результат превышает транспортный предел', 'fields': None, 'request_id': str(uuid4())}})
                        return response(200, result)
                    if resolved_v3:
                        if command == 'position-enrichment-history':
                            import platform_pg_positions
                            result = await platform_pg_positions.position_enrichment_history(session, data)
                            if len(web_http.encode_json_response(result)) > 1000000:
                                return response(422, {'schema_version': 3, 'error': {'code': 'result_too_large',
                                    'message': 'Результат превышает транспортный предел', 'fields': None,
                                    'request_id': str(uuid4())}})
                            return response(200, result)
                        if command == 'position-show':
                            import platform_pg_positions
                            return response(200, await platform_pg_positions.position_show(session, data, root=source_root))
                        if command == 'prior-card-find':
                            import platform_pg_prior_card
                            try:
                                result = await platform_pg_prior_card.find(session, data)
                            except platform_pg_sources_v1.ResultTooLarge:
                                return response(422, {'schema_version': 3, 'error': {'code': 'result_too_large',
                                    'message': 'Результат превышает транспортный предел', 'fields': None, 'request_id': str(uuid4())}})
                            return response(200, result)
                        import platform_pg_company_queries
                        try:
                            result = await platform_pg_company_queries.dispatch(session, command, data)
                        except platform_pg_company_queries.ResultTooLarge:
                            return response(422, {'schema_version': 3, 'error': {'code': 'result_too_large',
                                'message': 'Результат превышает транспортный предел', 'fields': None,
                                'request_id': str(uuid4())}})
                        return response(200, result)
                    if resolved_v1:
                        try:
                            if command == 'source-mapping-list':
                                result = await platform_pg_sources_v1.mapping_list(session, data)
                            elif command == 'source-event-find':
                                result = await platform_pg_sources_v1.event_find(session, data)
                            else:
                                operation = {'source-find': platform_pg_sources_v1.source_find,
                                    'source-file-find': platform_pg_sources_v1.file_find,
                                    'source-file-read': platform_pg_sources_v1.file_read}[command]
                                result = await operation(session, source_root, data)
                        except platform_pg_sources_v1.ResultTooLarge:
                            return response(422, {'schema_version': 1, 'error': {'code': 'result_too_large',
                                'message': 'Результат превышает транспортный предел', 'fields': None, 'request_id': str(uuid4())}})
                        response_limit = 28 * 1024 * 1024 if command == 'source-file-read' else 1000000
                        if len(web_http.encode_json_response(result)) > response_limit:
                            return response(422, {'schema_version': 1, 'error': {'code': 'result_too_large',
                                'message': 'Результат превышает транспортный предел', 'fields': None, 'request_id': str(uuid4())}})
                        return response(200, result)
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
        except platform_pg_write_gateway.WriteGatewayBusy:
            if resolved_v1 or resolved_v2 or resolved_v3:
                version = 1 if resolved_v1 else 2 if resolved_v2 else 3
                return response(503, {'schema_version': version, 'error': {'code': 'unavailable',
                    'message': 'Данные временно недоступны', 'fields': None, 'request_id': str(uuid4())}})
            return response(503, {'error': 'write_gateway_busy'})
        except agent_api.Conflict as exc:
            if str(exc) == 'Изменение позиции этой версией не поддерживается':
                return response(409, {'error': str(exc)})
            if resolved_v3 or resolved_v2:
                code = {'idempotency key reused': 'idempotency_conflict', 'position conflict': 'position_conflict',
                        'source uncertain': 'source_uncertain',
                        'unsupported_position_version': 'unsupported_position_version'}.get(str(exc), 'stale_revision')
                return response(409, {'schema_version': 3 if resolved_v3 else 2, 'error': {'code': code, 'message': 'Конфликт операции или ревизии', 'fields': None, 'request_id': str(uuid4())}})
            if resolved_v1:
                code = 'idempotency_conflict' if str(exc) == 'idempotency key reused' else 'stale_revision'
                return response(409, {'schema_version': 1, 'error': {'code': code,
                    'message': 'Конфликт операции или ревизии', 'fields': None, 'request_id': str(uuid4())}})
            message = 'Ключ операции уже использован для других данных' if str(exc) == 'idempotency key reused' else 'Данные изменились; прочитайте текущую версию и повторите'
            return response(409, {'error': message})
        except platform_pg_sources_v1.AmbiguousLink:
            if resolved_v3 or resolved_v2:
                return response(422, {'schema_version': 3 if resolved_v3 else 2, 'error': {'code': 'ambiguous_link',
                    'message': 'Связь исходников требует подтверждения', 'fields': None, 'request_id': str(uuid4())}})
            return response(422, {'error': 'Связь исходников требует подтверждения'})
        except platform_pg_sources_v1.FileNotReady:
            if resolved_v1 or resolved_v2 or resolved_v3:
                return response(422, {'schema_version': 3 if resolved_v3 else 2 if resolved_v2 else 1, 'error': {'code': 'file_not_ready',
                    'message': 'Файл не готов к использованию', 'fields': None, 'request_id': str(uuid4())}})
            return response(422, {'error': 'Файл не готов к использованию'})
        except LookupError as exc:
            if resolved_v2:
                return response(404, {'schema_version': 2, 'error': {'code': 'not_found', 'message': 'Позиция не найдена', 'fields': None, 'request_id': str(uuid4())}})
            if resolved_v3:
                if isinstance(exc, KeyError):
                    return response(422, {'schema_version': 3, 'error': {'code': 'invalid_input', 'message': 'Запрос не прошёл проверку', 'fields': None, 'request_id': str(uuid4())}})
                return response(404, {'schema_version': 3, 'error': {'code': 'not_found', 'message': 'Позиция не найдена', 'fields': None, 'request_id': str(uuid4())}})
            return response(422, {'error': 'Запрос не прошёл проверку или не может быть выполнен'})
        except platform_pg_migrate.SchemaError:
            if resolved_v2:
                return response(503, {'schema_version': 2, 'error': {'code': 'unavailable', 'message': 'Схема недоступна', 'fields': None, 'request_id': str(uuid4())}})
            if resolved_v1:
                return response(503, {'schema_version': 1, 'error': {'code': 'unavailable', 'message': 'Схема недоступна', 'fields': None, 'request_id': str(uuid4())}})
            if resolved_v3:
                return response(503, {'schema_version': 3, 'error': {'code': 'unavailable',
                    'message': 'Схема PostgreSQL недоступна или требует миграции', 'fields': None,
                    'request_id': str(uuid4())}})
            return response(503, {'error': 'Схема PostgreSQL недоступна или требует миграции'})
        except (ValueError, TypeError, KeyError, OSError, OverflowError, ClientDisconnect):
            if resolved_v2:
                return response(422, {'schema_version': 2, 'error': {'code': 'invalid_input', 'message': 'Запрос не прошёл проверку', 'fields': None, 'request_id': str(uuid4())}})
            if resolved_v1:
                return response(422, {'schema_version': 1, 'error': {'code': 'invalid_input', 'message': 'Запрос не прошёл проверку', 'fields': None, 'request_id': str(uuid4())}})
            if resolved_v3:
                return response(422, {'schema_version': 3, 'error': {'code': 'invalid_input',
                    'message': 'Запрос не прошёл проверку', 'fields': None, 'request_id': str(uuid4())}})
            return response(422, {'error': 'Запрос не прошёл проверку или не может быть выполнен'})
        except SQLAlchemyError as exc:
            if resolved_v2:
                return response(503, {'schema_version': 2, 'error': {'code': 'unavailable', 'message': 'Данные временно недоступны', 'fields': None, 'request_id': str(uuid4())}})
            if getattr(getattr(exc, 'orig', None), 'sqlstate', None) == 'P0409':
                if resolved_v3:
                    return response(409, {'schema_version': 3, 'error': {'code': 'unsupported_position_version', 'message': 'Изменение позиции этой версией не поддерживается', 'fields': None, 'request_id': str(uuid4())}})
                return response(409, {'error': 'Изменение позиции этой версией не поддерживается'})
            if resolved_v1:
                return response(503, {'schema_version': 1, 'error': {'code': 'unavailable', 'message': 'Данные временно недоступны', 'fields': None, 'request_id': str(uuid4())}})
            if resolved_v3:
                return response(503, {'schema_version': 3, 'error': {'code': 'unavailable',
                    'message': 'Данные временно недоступны', 'fields': None, 'request_id': str(uuid4())}})
            return response(500, {'error': 'Внутренняя ошибка API'})
        except Exception:
            if resolved_v2:
                return response(500, {'schema_version': 2, 'error': {'code': 'internal_error', 'message': 'Внутренняя ошибка API', 'fields': None, 'request_id': str(uuid4())}})
            if resolved_v1:
                return response(500, {'schema_version': 1, 'error': {'code': 'internal_error', 'message': 'Внутренняя ошибка API', 'fields': None, 'request_id': str(uuid4())}})
            if resolved_v3:
                return response(500, {'schema_version': 3, 'error': {'code': 'internal_error',
                    'message': 'Внутренняя ошибка API', 'fields': None, 'request_id': str(uuid4())}})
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

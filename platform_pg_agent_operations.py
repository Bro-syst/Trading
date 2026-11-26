"""Transactional PostgreSQL agent operations and idempotency journal."""
import hmac
import json

from anyio import CancelScope
from sqlalchemy import text

import agent_api
import platform_pg_chats
import platform_pg_companies
import platform_pg_import
import platform_pg_invoices
import platform_pg_messages
import platform_pg_write_gateway
from platform_pg_migrate import check_schema
import trading as t


async def operation_status(session, payload):
    t.require(
        set(payload) == {'idempotency_key'} and isinstance(payload['idempotency_key'], str)
        and agent_api.ID_FORMAT.fullmatch(payload['idempotency_key']), 'invalid operation key',
    )
    row = (await session.execute(
        text('SELECT payload_hash, result FROM operations WHERE key=:key'),
        {'key': 'agent:' + payload['idempotency_key']},
    )).mappings().one_or_none()
    if row is None:
        return {'found': False}
    return {'found': True, 'payload_hash': row['payload_hash'], 'result': json.loads(row['result'])}


async def execute(session_factory, command, payload, idempotency_key, *, source_root=None):
    """Execute a supported agent command atomically; identical retries replay result."""
    t.require(isinstance(command, str) and isinstance(payload, dict), 'invalid request')
    saved = []
    async with session_factory() as session:
        await session.begin()
        try:
            await platform_pg_write_gateway.acquire(session)
            await check_schema(session)
            t.require(isinstance(idempotency_key, str) and agent_api.ID_FORMAT.fullmatch(idempotency_key), 'idempotency key required')
            key = 'agent:' + idempotency_key
            digest = t.sha(t.canonical({'command': command, 'payload': payload}).encode())
            # The gateway serializes writers; this existing key lock also protects
            # the idempotency record under the legacy lock convention.
            await session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))'), {'key': key})
            old = (await session.execute(text('SELECT payload_hash,result FROM operations WHERE key=:key'), {'key': key})).mappings().first()
            if old:
                if not hmac.compare_digest(old['payload_hash'], digest):
                    raise agent_api.Conflict('idempotency key reused')
                await session.rollback()
                return json.loads(old['result'])
            if command in ('ingest', 'ingest-attachment'):
                t.require(source_root is not None, 'source storage is not configured')
                operation = platform_pg_messages.ingest if command == 'ingest' else platform_pg_messages.ingest_attachment
                result = agent_api.redact_shares(await operation(session, source_root, payload, saved))
            elif command in ('source-mapping-set', 'source-event-register', 'source-order-decide', 'source-file-stage', 'source-file-publish'):
                import platform_pg_sources_v1

                if command == 'source-mapping-set':
                    result = await platform_pg_sources_v1.mapping_set(session, payload)
                elif command == 'source-order-decide':
                    result = await platform_pg_sources_v1.order_decide(session, payload)
                elif command == 'source-event-register':
                    t.require(source_root is not None, 'source storage is not configured')
                    result = await platform_pg_sources_v1.event_register(session, source_root, payload, saved)
                else:
                    t.require(source_root is not None, 'source storage is not configured')
                    operation = platform_pg_sources_v1.file_stage if command == 'source-file-stage' else platform_pg_sources_v1.file_publish
                    result = await operation(session, source_root, payload, saved) if command == 'source-file-stage' else await operation(session, source_root, payload)
            elif command in ('position-confirm', 'position-text-save', 'position-update', 'position-links-update'):
                t.require(source_root is not None, 'source storage is not configured')
                if type(payload.get('schema_version')) is int and payload['schema_version'] == 2:
                    import platform_pg_positions_v2 as positions
                else:
                    import platform_pg_positions as positions
                if command == 'position-confirm':
                    result = await positions.position_confirm(session, source_root, payload, saved)
                elif command == 'position-text-save':
                    result = await positions.position_text_save(session, source_root, payload)
                elif command == 'position-update':
                    result = await positions.position_update(session, source_root, payload, saved)
                else:
                    result = await positions.position_links_update(session, source_root, payload, saved)
            elif command == 'import':
                t.require(source_root is not None, 'source storage is not configured')
                result = await platform_pg_import.apply_import(session, source_root, payload)
            elif command in ('queue', 'prepare'):
                import platform_pg_blocks
                import platform_pg_queue

                t.require(source_root is not None, 'source storage is not configured')
                if command == 'queue':
                    t.require(set(payload) == {'chat_id', 'date'}, 'chat and date required')
                    items = await platform_pg_queue.queue(session, source_root, payload['chat_id'], payload['date'])
                    result = agent_api.redact_shares({'items': items})
                else:
                    # Legacy agent prepare is an explicitly authorized preview and returns its links.
                    result = await platform_pg_blocks.prepare(session, source_root, payload)
            elif command == 'update':
                from platform_pg_updates import update

                t.require(source_root is not None, 'source storage is not configured')
                result = agent_api.redact_shares(await update(session, source_root, payload))
            elif command == 'document-classify':
                from platform_pg_updates import classify_document

                result = agent_api.redact_shares(await classify_document(session, payload))
            elif command == 'invoice-update':
                result = agent_api.redact_shares(await platform_pg_invoices.agent_update(session, payload))
            elif command == 'invoice-link-offer':
                result = agent_api.redact_shares(await platform_pg_invoices.agent_link_offer(session, payload))
            elif command == 'invoice-link-document':
                result = agent_api.redact_shares(await platform_pg_invoices.agent_link_document(session, payload))
            elif command == 'invoice-offer-to-company':
                t.require(source_root is not None, 'source storage is not configured')
                result = agent_api.redact_shares(await platform_pg_invoices.agent_invoice_to_company(session, source_root, payload))
            elif command == 'card-save':
                import platform_pg_card_edit

                t.require(source_root is not None, 'source storage is not configured')
                t.require(set(payload) == {'term_id', 'card'}, 'term_id and card required')
                result = agent_api.redact_shares(await platform_pg_card_edit.save_card(
                    session, source_root, payload['term_id'], payload['card'],
                ))
            elif command == 'document-upload':
                import platform_pg_document_upload

                t.require(source_root is not None, 'source storage is not configured')
                t.require(set(payload) == {'term_id', 'date', 'version', 'files'}, 'invalid document upload')
                upload = {key: payload[key] for key in ('date', 'version', 'files')}
                result = agent_api.redact_shares(await platform_pg_document_upload.upload(
                    session, source_root, payload['term_id'], upload, saved, upload_source='Загрузка через API агента',
                ))
            elif command in ('pricing', 'company-vat'):
                import platform_pg_pricing

                operation = platform_pg_pricing.pricing if command == 'pricing' else platform_pg_pricing.company_vat
                result = await operation(session, payload)
            elif command == 'company-create':
                result = await platform_pg_companies.create(session, payload)
            elif command == 'invoice-create':
                result = await platform_pg_invoices.create(session, payload)
            elif command == 'chat':
                result = await platform_pg_chats.create_chat(session, payload)
            else:
                result = await platform_pg_chats.apply_agent_change(session, command, payload)
            await session.execute(text('INSERT INTO operations(key,payload_hash,result) VALUES (:key,:digest,:result)'), {'key': key, 'digest': digest, 'result': t.canonical(result)})
        except BaseException:
            # Commit has not started. Shield rollback from request cancellation
            # and unpublish any files recorded by the failed transaction.
            try:
                with CancelScope(shield=True):
                    await session.rollback()
            finally:
                for relative in saved:
                    try:
                        t.safe(source_root, relative).unlink(missing_ok=True)
                    except (OSError, ValueError):
                        pass
            raise
        # A failed or cancelled commit can already have committed remotely.
        # Do not delete files after entering this stage.
        try:
            await session.commit()
        except Exception as exc:
            raise RuntimeError('PostgreSQL transaction outcome is unknown') from exc
        return result

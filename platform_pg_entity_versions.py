"""Agent entity revisions with SQLite-compatible snapshots."""
import json

from sqlalchemy import text

import agent_api
import platform_pg_chats
import platform_pg_messages
import trading


_EXTRA = {
    'company': """
        (SELECT COALESCE(jsonb_agg(jsonb_build_object('id', d.id, 'status', d.status) ORDER BY d.id), '[]')
         FROM documents d WHERE d.company_id=e.id)
    """,
    'document': '(SELECT to_jsonb(c) FROM document_classification c WHERE c.document_id=e.id)',
    'term': '(SELECT to_jsonb(p) FROM pricing p WHERE p.term_id=e.id ORDER BY p.id DESC LIMIT 1)',
    'offer': """
        jsonb_build_object(
            'invoice_link', (SELECT to_jsonb(io) FROM invoice_offers io WHERE io.offer_id=e.id),
            'invoice', (SELECT to_jsonb(i) FROM invoice_offers io
                        JOIN invoices i ON i.id=io.invoice_id WHERE io.offer_id=e.id),
            'terms', (SELECT COALESCE(jsonb_agg(to_jsonb(t) - 'offer_id' ORDER BY t.id), '[]')
                      FROM terms t WHERE t.offer_id=e.id)
        )
    """,
}


async def entity_version(session, entity, identifier):
    table = agent_api.ENTITY_TABLES.get(entity)
    trading.require(table is not None, 'unknown entity')
    trading.require(type(identifier) is int, f'{table} id required')
    trading.require(-(2**63) <= identifier < 2**63, f'{table} {identifier} not found')
    if entity == 'chat':
        return await platform_pg_chats.entity_version(session, identifier)
    if entity in ('document', 'request', 'invoice', 'offer'):
        message_id = await session.scalar(text(f'SELECT message_id FROM {table} WHERE id=:id'), {'id': identifier})
        trading.require(message_id is not None, f'{table} {identifier} not found')
        await platform_pg_messages._require_legacy_message(session, message_id)
        if entity == 'offer':
            term_ids = (await session.scalars(text('SELECT id FROM terms WHERE offer_id=:id'), {'id': identifier})).all()
            await platform_pg_messages.require_legacy_terms_and_documents(session, term_ids, [])
    elif entity == 'term':
        message_id = await session.scalar(text('SELECT o.message_id FROM terms t JOIN offers o ON o.id=t.offer_id WHERE t.id=:id'), {'id': identifier})
        trading.require(message_id is not None, f'{table} {identifier} not found')
        await platform_pg_messages._require_legacy_message(session, message_id)
        await platform_pg_messages.require_legacy_terms_and_documents(session, [identifier], [])
    # Both parts of the hash use one database snapshot, even within a write transaction.
    extra = _EXTRA.get(entity, 'NULL::jsonb')
    if entity == 'company':
        predicate = await platform_pg_messages.legacy_message_filter(session, 'd.message_id')
        extra = extra.replace('WHERE d.company_id=e.id', 'WHERE d.company_id=e.id' + predicate)
    result = (await session.execute(text(f"""
        SELECT CAST(to_jsonb(e) AS text) AS entity_row, CAST({extra} AS text) AS extra
        FROM {table} e WHERE e.id=:id
    """), {'id': identifier})).mappings().one_or_none()
    trading.require(result is not None, f'{table} {identifier} not found')
    return agent_api.entity_version_hash(
        entity, json.loads(result['entity_row']),
        json.loads(result['extra']) if result['extra'] is not None else None,
    )

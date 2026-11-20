"""Agent entity revisions with SQLite-compatible snapshots."""
import json

from sqlalchemy import text

import agent_api
import platform_pg_chats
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
    # Both parts of the hash use one database snapshot, even within a write transaction.
    extra = _EXTRA.get(entity, 'NULL::jsonb')
    result = (await session.execute(text(f"""
        SELECT CAST(to_jsonb(e) AS text) AS entity_row, CAST({extra} AS text) AS extra
        FROM {table} e WHERE e.id=:id
    """), {'id': identifier})).mappings().one_or_none()
    trading.require(result is not None, f'{table} {identifier} not found')
    return agent_api.entity_version_hash(
        entity, json.loads(result['entity_row']),
        json.loads(result['extra']) if result['extra'] is not None else None,
    )

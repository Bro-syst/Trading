"""Projection helpers for excluding WhatsApp provenance from legacy APIs.

WA-origin position writers must set transaction-local trading.wa_position_write
before mutations, so history of shared companies/invoices is marked atomically.
"""
import json

from sqlalchemy import text


# The WhatsApp draft migration is not registered yet. When it is, it takes the next
# free number (v20-v26 are Telegram, v27 is reserved for the product-groups package). WA paths are therefore keyed to the presence of the WA objects, never to a
# version number, so they stay off on every database without the draft applied.
# One schema (current_schema) and the catalog itself: information_schema hides
# columns the role has no rights on, which would silently switch the filters off.
WA_SCHEMA_SQL = """SELECT to_regclass(format('%I.s1_wa_history_provenance', current_schema())) IS NOT NULL
    AND EXISTS (SELECT 1 FROM pg_attribute
        WHERE attrelid=to_regclass(format('%I.s1_source_event', current_schema()))
          AND attname='platform' AND NOT attisdropped)"""


async def wa_schema(session):
    """True only on a database where the WhatsApp objects exist."""
    return bool(await session.scalar(text(WA_SCHEMA_SQL)))


async def excluded(session):
    if not await wa_schema(session):
        return None
    ids = {}
    for name, statement in (
        ('messages', "SELECT message_id FROM s1_source_event WHERE platform='whatsapp'"),
        ('offers', "SELECT o.id FROM offers o JOIN s1_source_event e ON e.message_id=o.message_id WHERE e.platform='whatsapp'"),
        ('terms', "SELECT t.id FROM terms t JOIN offers o ON o.id=t.offer_id JOIN s1_source_event e ON e.message_id=o.message_id WHERE e.platform='whatsapp'"),
        ('documents', "SELECT d.id FROM documents d JOIN s1_source_event e ON e.message_id=d.message_id WHERE e.platform='whatsapp'"),
        ('requests', "SELECT q.id FROM requests q JOIN s1_source_event e ON e.message_id=q.message_id WHERE e.platform='whatsapp'"),
        ('tasks', "SELECT q.id FROM tasks q JOIN terms t ON t.id=q.term_id JOIN offers o ON o.id=t.offer_id JOIN s1_source_event e ON e.message_id=o.message_id WHERE e.platform='whatsapp'"),
        ('marked_history', 'SELECT history_id FROM s1_wa_history_provenance'),
    ):
        ids[name] = set((await session.scalars(text(statement))).all())
    ids['terms'].update((await session.scalars(text('SELECT term_id FROM s1_position WHERE contract_version=4'))).all())
    ids['offers'].update((await session.scalars(text('SELECT offer_id FROM s1_position WHERE contract_version=4'))).all())
    if ids['terms']:
        ids['tasks'].update((await session.scalars(text('SELECT id FROM tasks WHERE term_id=ANY(:terms)'),
                                                  {'terms': list(ids['terms'])})).all())
    ids['blocks'] = set()
    for row in (await session.execute(text('SELECT id,items,documents FROM blocks'))).mappings():
        try:
            items, documents = json.loads(row['items']), json.loads(row['documents'])
            if not isinstance(items, list) or not isinstance(documents, list):
                raise ValueError('invalid block')
            if any(item['term_id'] in ids['terms'] for item in items) or any(doc['id'] in ids['documents'] for doc in documents):
                ids['blocks'].add(row['id'])
        except (ValueError, TypeError, KeyError):
            # An unclassifiable snapshot cannot be proven safe in a mixed DB.
            if ids['messages']:
                ids['blocks'].add(row['id'])
    ids['sends'] = set()
    for row in (await session.execute(text('SELECT id,block_id,term_id,document_id FROM sends'))).mappings():
        if row['block_id'] in ids['blocks'] or row['term_id'] in ids['terms'] or row['document_id'] in ids['documents']:
            ids['sends'].add(row['id'])
    return ids


def history_visible(row, ids):
    if ids is None:
        return True
    if row['id'] in ids['marked_history']:
        return False
    groups = {
        'message': 'messages', 'offer': 'offers', 'term': 'terms', 'client_fields': 'terms',
        'public_text': 'terms', 'request_type': 'terms', 'client_comment': 'terms', 'offer_review': 'terms',
        'document': 'documents', 'document_share': 'documents', 'request': 'requests',
        'task': 'tasks', 'block': 'blocks', 'send': 'sends',
    }
    group = groups.get(row['entity'])
    return group is None or row['entity_id'] not in ids[group]

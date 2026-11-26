"""Preparation and versioned reading of browser recipient blocks."""
import json

from sqlalchemy import text

import platform_pg_card_search
import platform_pg_chats
import platform_pg_documents
import platform_pg_messages
import platform_pg_preview
import platform_pg_queue
import trading as t
import web_core as core


async def _share_rows(session, task):
    return await platform_pg_preview.selected_documents(
        session, task['term_id'], [doc['id'] for doc in task['documents']],
    )


def _share_snapshot(rows):
    return {str(row['id']): json.loads(row['data']) for row in rows}


async def require_legacy_block(session, block_id):
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    if version < 20:
        return
    row = (await session.execute(text('SELECT items,documents FROM blocks WHERE id=:id'), {'id': block_id})).mappings().one_or_none()
    if row is None:
        return
    items, documents = json.loads(row['items']), json.loads(row['documents'])
    await platform_pg_messages.require_legacy_terms_and_documents(
        session, [item['term_id'] for item in items], [item['id'] for item in documents])


async def prepare(session, root, payload):
    chat_id, day, ids, versions = core.prepare_request(payload)
    queue = await platform_pg_queue.queue(session, root, chat_id, day)
    tasks = {item['id']: item for item in queue}
    selected = []
    shares = {}
    offer_ids = {}
    for task_id in ids:
        item = core.prepare_task(tasks, task_id, versions)
        company_ids = [item['company_id']]
        if t.valid_inn(item['inn']):
            company_ids = (await session.scalars(text('SELECT id FROM companies WHERE inn=:inn'),
                                                 {'inn': item['inn']})).all()
        offer_ids[task_id] = await session.scalar(text('SELECT offer_id FROM terms WHERE id=:id'),
                                                  {'id': item['term_id']})
        for prior in selected:
            if prior['company_id'] in company_ids and (prior.get('invoice') or {}).get('id') == (item.get('invoice') or {}).get('id'):
                t.require(offer_ids[prior['id']] == offer_ids[task_id], 'Выберите один источник для компании в блоке')
        rows = await _share_rows(session, item)
        shares[task_id] = rows
        item['share_snapshot'] = _share_snapshot(rows)
        item['share_base_snapshot'] = core.optional_public_base() if rows else None
        selected.append(item)

    found = await platform_pg_card_search.search(session, root, {'date': day})
    cards = {card['term_id']: card for card in found['items']}
    pieces = []
    warnings = []
    for item in selected:
        card = cards.get(item['term_id'])
        item['public_snapshot'] = core.block_public_snapshot(card)
        public = card['public_text']
        links, share_warnings = platform_pg_preview.document_links(item['documents'], shares[item['id']])
        pieces.append(core.compose_client_text(public, card['client_comment']) + links)
        warnings.extend({'term_id': item['term_id'], 'reason': warning}
                        for warning in public['warnings'] + share_warnings)

    docs = list({doc['id']: doc for item in selected for doc in item['documents'] if doc['ready']}.values())
    message = '\n\n──────────────\n\n'.join(pieces)
    snapshot = t.canonical(selected)
    version = t.sha(snapshot.encode())
    block_id = await session.scalar(text("""
        INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at)
        VALUES (:chat,:date,:items,:documents,:items,:version,:message,:at) RETURNING id
    """), {'chat': chat_id, 'date': day, 'items': snapshot, 'documents': t.canonical(docs),
           'version': version, 'message': message, 'at': t.now()})
    await session.execute(text('INSERT INTO web_blocks(block_id,version) VALUES (:id,:version)'),
                          {'id': block_id, 'version': version})
    await session.execute(text("""
        INSERT INTO history(entity,entity_id,action,data,at) VALUES ('block',:id,'draft',:data,:at)
    """), {'id': block_id, 'data': t.canonical({'template_version': '1', 'plan_hash': version}), 'at': t.now()})
    return {'id': block_id, 'text': message, 'task_ids': ids, 'documents': docs,
            'version': version, 'stale': False, 'warnings': warnings}


async def block(session, root, block_id):
    # A CLI block can be referenced from incoming source messages, but is not a browser draft.
    t.require(type(block_id) is int and -(2**63) <= block_id < 2**63, f'blocks {block_id} not found')
    row = (await session.execute(text("""
        SELECT b.*,wb.version FROM blocks b LEFT JOIN web_blocks wb ON wb.block_id=b.id WHERE b.id=:id
    """), {'id': block_id})).mappings().one_or_none()
    t.require(row is not None, f'blocks {block_id} not found')
    t.require(row['version'] is not None, 'Блок не относится к веб-приложению')
    items = json.loads(row['items'])
    documents = json.loads(row['documents'])
    await platform_pg_messages.require_legacy_terms_and_documents(
        session, [item['term_id'] for item in items], [item['id'] for item in documents])
    queue = await platform_pg_queue.queue(session, root, row['chat_id'], row['date'], create=False)
    tasks = {item['id']: item for item in queue}
    stale = any(item['id'] not in tasks or tasks[item['id']]['version'] != item['version'] for item in items)
    if not stale:
        for item in items:
            if 'share_snapshot' in item and item['share_snapshot'] != _share_snapshot(await _share_rows(session, tasks[item['id']])):
                stale = True
                break
    if not stale:
        stale = any(item['share_base_snapshot'] != core.optional_public_base() for item in items
                    if item.get('share_snapshot') and 'share_base_snapshot' in item)
    if not stale and any('public_snapshot' in item for item in items):
        found = await platform_pg_card_search.search(session, root, {'date': row['date']})
        cards = {card['term_id']: card for card in found['items']}
        stale = any(core.block_public_changed(cards.get(item['term_id']), item['public_snapshot'])
                    for item in items if 'public_snapshot' in item)

    candidates = {}
    for item in items:
        docs = await platform_pg_documents.documents(
            session, root, item['company_id'], (item.get('invoice') or {}).get('id'), False,
            term_id=item['term_id'],
        )
        candidates.update({doc['id']: doc for doc in docs})
    chat = await platform_pg_chats._chat(session, row['chat_id'])
    return {'id': block_id, 'chat_id': row['chat_id'], 'chat': chat['name'], 'date': row['date'],
            'items': items, 'text': row['text'], 'task_ids': [item['id'] for item in items],
            'documents': documents, 'document_candidates': list(candidates.values()),
            'version': row['version'], 'stale': stale,
            'warnings': [{'term_id': item['term_id'], 'reason': core.SHARE_ADDRESS_WARNING}
                         for item in items if item.get('share_snapshot') and not item.get('share_base_snapshot')]}

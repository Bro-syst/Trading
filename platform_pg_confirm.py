"""Record a browser operator's observed transmission in PostgreSQL."""
import json

from sqlalchemy import text

import platform_pg_blocks
import platform_pg_chats
import platform_pg_queue
import trading as t
import web_core as core


async def confirm(session, root, block_id, payload):
    key, digest = core.confirmation_operation(block_id, payload)
    await platform_pg_blocks.require_legacy_block(session, block_id)
    await session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))'), {'key': key})
    existing = (await session.execute(text('SELECT payload_hash,result FROM operations WHERE key=:key'),
                                      {'key': key})).mappings().first()
    if existing:
        t.require(existing['payload_hash'] == digest, 'Идентификатор операции использован с другими данными')
        return json.loads(existing['result'])

    t.require(type(block_id) is int and -(2**63) <= block_id < 2**63, f'blocks {block_id} not found')
    row = (await session.execute(text('SELECT chat_id,items FROM blocks WHERE id=:id'),
                                 {'id': block_id})).mappings().first()
    t.require(row is not None, f'blocks {block_id} not found')
    # Different operation keys must serialize on the same recipient before checking prior facts.
    await platform_pg_chats._chat(session, row['chat_id'], lock=True)
    items = json.loads(row['items'])
    # Match the card writer's company -> term order so edits and recorded facts cannot cross.
    await session.execute(text('SELECT id FROM companies WHERE id=ANY(:ids) ORDER BY id FOR NO KEY UPDATE'),
                          {'ids': list({item['company_id'] for item in items})})
    # Terms keep their keys. Permit FK checks while excluding competing term edits.
    await session.execute(text('SELECT id FROM terms WHERE id=ANY(:ids) ORDER BY id FOR NO KEY UPDATE'),
                          {'ids': list({item['term_id'] for item in items})})
    snapshot = await platform_pg_blocks.block(session, root, block_id)
    terms, documents, exceptional = core.confirmation_selection(snapshot, payload)
    repeated = await session.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM sends s JOIN blocks b ON b.id=s.block_id
            WHERE b.chat_id=:chat AND (s.term_id=ANY(:terms) OR s.document_id=ANY(:documents))
            AND NOT EXISTS (SELECT 1 FROM corrections c WHERE c.send_id=s.id AND c.cancels=1)
        )
    """), {'chat': row['chat_id'], 'terms': terms, 'documents': documents})
    actual, actual_time, warning = core.confirmation_actual(snapshot, repeated, exceptional, payload)
    actual_hash = t.sha(actual.encode()) if actual is not None else None
    send_ids = []
    for field, ids in (('term_id', terms), ('document_id', documents)):
        for identifier in ids:
            send_ids.append(await session.scalar(text(f"""
                INSERT INTO sends(block_id,{field},actual_text,actual_hash,recorded_at,actual_time)
                VALUES (:block,:id,:actual,:digest,:at,:actual_time) RETURNING id
            """), {'block': block_id, 'id': identifier, 'actual': actual, 'digest': actual_hash,
                   'at': t.now(), 'actual_time': actual_time}))
    result = {'id': send_ids[0], 'send_ids': send_ids, 'warning': warning}
    audit = {'send_ids': send_ids, 'warning': warning, 'actual_time': actual_time,
             'exceptional_document_ids': exceptional, 'actual_document_reason':
             payload.get('actual_document_reason') if exceptional else None}
    await session.execute(text("""
        INSERT INTO history(entity,entity_id,action,data,at) VALUES ('block',:block,'actual_send',:data,:at)
    """), {'block': block_id, 'data': t.canonical(audit), 'at': t.now()})
    await session.execute(text('INSERT INTO operations(key,payload_hash,result) VALUES (:key,:digest,:result)'),
                          {'key': key, 'digest': digest, 'result': t.canonical(result)})
    return result


async def current(session, root, block_id):
    snapshot = await platform_pg_blocks.block(session, root, block_id)
    tasks = await platform_pg_queue.queue(session, root, snapshot['chat_id'], snapshot['date'], create=False)
    return {'block': snapshot, 'tasks': tasks}


async def correction(session, payload):
    send_id = payload.get('send_id')
    t.require(type(send_id) is int, 'sends id required')
    t.require(-(2**63) <= send_id < 2**63, f'sends {send_id} not found')
    recipient = await session.scalar(text("""
        SELECT blocks.chat_id FROM sends JOIN blocks ON blocks.id=sends.block_id
        WHERE sends.id=:send_id
    """), {'send_id': send_id})
    t.require(recipient is not None, f'sends {send_id} not found')
    block_id = await session.scalar(text('SELECT block_id FROM sends WHERE id=:id'), {'id': send_id})
    await platform_pg_blocks.require_legacy_block(session, block_id)
    t.validate_correction(payload)
    await platform_pg_chats._chat(session, recipient, lock=True)
    correction_id = await session.scalar(text("""
        INSERT INTO corrections(send_id,reason,cancels,recorded_at)
        VALUES (:send_id,:reason,:cancels,:at) RETURNING id
    """), {'send_id': send_id, 'reason': payload['reason'], 'cancels': int(payload['cancels']), 'at': t.now()})
    await session.execute(text("""
        INSERT INTO history(entity,entity_id,action,data,at) VALUES ('send',:id,'correction',:data,:at)
    """), {'id': send_id, 'data': t.canonical(payload), 'at': t.now()})
    return {'correction_id': correction_id}

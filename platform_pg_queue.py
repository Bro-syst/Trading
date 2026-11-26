"""PostgreSQL recipient queue persistence."""
import json

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from starlette.concurrency import run_in_threadpool

import platform_pg_card_search
import platform_pg_chats
import platform_pg_documents
import platform_pg_invoices
import platform_pg_messages
import platform_pg_offer_fields
import platform_pg_risk_decisions
import platform_pg_risks
import platform_pg_write_gateway
import trading as t
import web_core as core


async def browser_queue(sessions, root, day, chat_id=None):
    """Use one snapshot for task creation, audit and projection.

    With the WA schema the write gateway serializes this against participating writers
    instead (READ COMMITTED, platform_pg_write_gateway).
    """
    from platform_pg_migrate import check_schema

    gateway = await platform_pg_write_gateway.applies(sessions)
    for attempt in range(3):
        try:
            async with sessions.begin() as session:
                await platform_pg_write_gateway.acquire(session, isolation='REPEATABLE READ', applies=gateway)
                await check_schema(session)
                if chat_id is None:
                    return await recipients(session, root, day)
                tasks = await queue(session, root, chat_id, day)
                await platform_pg_documents.decorate_shares(session, tasks)
                return {'tasks': tasks, 'coverage': core.SEARCH_COVERAGE_WARNING}
        except DBAPIError as error:
            # These errors prove that PostgreSQL rolled the transaction back.
            if attempt == 2 or getattr(error.orig, 'sqlstate', None) not in {'40001', '40P01'}:
                raise


async def sync_tasks(session, chat_id, day):
    """Create missing tasks and audit entries in the caller's transaction."""
    t.valid_date(day)
    chat = await platform_pg_chats._chat(session, chat_id, lock=True)
    if not chat['recipient']:
        return
    created_at = t.now()
    predicate = await platform_pg_messages.legacy_message_filter(session, 'm.id')
    predicate += await platform_pg_messages.legacy_term_filter(session, 't.id')
    statement = """
        INSERT INTO tasks(chat_id, term_id, date, created_at)
        SELECT :chat, t.id, :day, :at FROM terms t
        JOIN offers o ON o.id=t.offer_id JOIN messages m ON m.id=o.message_id
        WHERE m.date=:day {predicate} AND NOT EXISTS (
            SELECT 1 FROM tasks q WHERE q.chat_id=:chat AND q.term_id=t.id AND q.date=:day
        )
        ORDER BY t.id
        ON CONFLICT (chat_id, term_id, date) DO NOTHING
        RETURNING id, term_id
    """.replace('{predicate}', predicate)
    tasks = (await session.execute(text(statement), {'chat': chat_id, 'day': day, 'at': created_at})).mappings().all()
    if tasks:
        await session.execute(text("""
            INSERT INTO history(entity, entity_id, action, data, at)
            VALUES ('task', :id, 'create', :data, :at)
        """), [
            {'id': task['id'], 'data': t.canonical({'chat_id': chat_id, 'term_id': task['term_id'], 'date': day}),
             'at': t.now()}
            for task in sorted(tasks, key=lambda task: task['id'])
        ])


async def queue(session, root, chat_id, day, *, create=True, card_cache=None):
    """Project tasks using the same rules and ordering as the SQLite cabinet."""
    if create:
        await sync_tasks(session, chat_id, day)
    else:
        t.valid_date(day)
    chat = await platform_pg_chats._chat(session, chat_id)
    predicate = await platform_pg_messages.legacy_message_filter(session, 'm.id')
    predicate += await platform_pg_messages.legacy_term_filter(session, 't.id')
    statement = """
        SELECT q.id,t.id AS term_id,t.data,c.id AS company_id,c.name,c.inn,c.inn_status,
               m.id AS message_id,m.chat_id,m.path,m.text,m.sha256,m.time,ch.name AS source_chat
        FROM tasks q JOIN terms t ON t.id=q.term_id JOIN offers o ON o.id=t.offer_id
        JOIN companies c ON c.id=o.company_id JOIN messages m ON m.id=o.message_id
        JOIN chats ch ON ch.id=m.chat_id
        WHERE q.chat_id=:chat AND q.date=:day AND m.date=:day {predicate} ORDER BY t.id
    """.replace('{predicate}', predicate)
    rows = (await session.execute(text(statement), {'chat': chat_id, 'day': day})).mappings().all()
    if not rows:
        return []
    risks = await platform_pg_risks.reasons(session, root, chat_id, day)
    risks = await platform_pg_risk_decisions.apply_decisions(session, chat_id, day, risks)
    result = []
    fields_by_term = {}
    revisions = {}
    for row in rows:
        item, fields, item_revisions = await _project_task(session, root, row, day, chat['recipient'], risks)
        result.append(item)
        fields_by_term[item['term_id']] = fields
        revisions[item['term_id']] = item_revisions
    core.queue_compare(result, fields_by_term)
    if card_cache is not None and day in card_cache:
        cards = card_cache[day]
    else:
        found = await platform_pg_card_search.search(session, root, {'date': day})
        cards = {card['term_id']: card for card in found['items']}
        if card_cache is not None:
            card_cache[day] = cards
    for item in result:
        term_id = item['term_id']
        _, comment = await platform_pg_card_search._dated_events(session, term_id, day)
        core.queue_finalize_item(item, cards.get(term_id), *revisions[term_id], comment['id'] if comment else None)
    return core.queue_sorted(result)


async def _project_task(session, root, row, day, recipient, risks):
    term_id, company_id = row['term_id'], row['company_id']
    term = json.loads(row['data'])
    invoice = await platform_pg_invoices.invoice_for_term(session, term_id)
    invoice_id = invoice['id'] if invoice else None
    vat = await platform_pg_offer_fields.company_vat(session, company_id)
    price = await platform_pg_offer_fields.price_info(session, term_id, term)
    docs = await platform_pg_documents.documents(session, root, company_id, invoice_id, False, term_id=term_id)
    _, reviewed, invoice_flags = await platform_pg_card_search._invoice_flags(session, root, invoice_id, docs)
    edits = await platform_pg_card_search._revisions(session, term_id)
    fields = json.loads(edits['fields_data'])['after'] if edits['fields_data'] is not None else {}
    intact = await run_in_threadpool(core.search_source_intact, root, row)
    base_reasons = risks[term_id]
    reasons, status = core.queue_reasons(
        base_reasons, term, price, vat, invoice, reviewed, 'invoice_document_review' in invoice_flags,
        fields, intact, recipient, 'already_sent' in base_reasons, day,
    )
    event = None
    if 'inactive' in reasons:
        event = (await session.execute(text("""
            SELECT action,data,at FROM history WHERE entity='term' AND entity_id=:id
            AND action IN ('withdraw','replace') ORDER BY id DESC LIMIT 1
        """), {'id': term_id})).mappings().first()
    withdrawal = None
    if event:
        data = json.loads(event['data'])
        withdrawal = {'action': event['action'], 'reason': data.get('reason'),
                      'new_term_id': data.get('new_term_id'), 'at': event['at']}
    identity_filter = await platform_pg_messages.legacy_history_filter(session, 'h.id')
    identity = (await session.execute(text("""
        SELECT h.data,h.at FROM history h WHERE h.entity='company' AND h.entity_id=:id
        AND h.action='identity_decision' {predicate} ORDER BY h.id DESC LIMIT 1
    """.replace('{predicate}', identity_filter)), {'id': company_id})).mappings().first()
    return {
        'id': row['id'], 'term_id': term_id, 'company_id': company_id, 'company': row['name'],
        'inn': row['inn'], 'terms': term, 'reason': reasons[0] if reasons else 'ok', 'reasons': reasons,
        'message_id': row['message_id'], 'source_path': row['path'], 'source_chat_id': row['chat_id'],
        'source_chat': row['source_chat'], 'inn_status': row['inn_status'], 'date': day,
        'field_provenance': await platform_pg_messages.field_provenance(session, term),
        'source_platform': await platform_pg_chats._platform(session, row['chat_id']),
        'source_time': row['time'] if intact else None, 'status': status, 'withdrawal': withdrawal,
        'company_vat': vat, 'identity_confirmation': core.confirmation_metadata(identity), **price,
        'offer_type': 'invoice' if invoice else 'company', 'invoice': invoice,
        'possible_invoice_matches': await platform_pg_invoices.invoice_matches(session, invoice_id) if invoice else [],
        'documents': docs, 'company_documents': await platform_pg_documents.documents(session, root, company_id, term_id=term_id),
    }, fields, (edits['classification_revision'], edits['edit_revision'])


async def recipients(session, root, day):
    t.valid_date(day)
    chats = await platform_pg_chats.directory(session)
    eligible = [chat['id'] for chat in chats if chat['recipient'] and not chat['hidden']]
    # Within the overview's repeatable-read snapshot (or under the WA write gateway), a
    # complete queue can be read without locking its recipient. Queues with missing tasks
    # still use sync_tasks.
    predicate = await platform_pg_messages.legacy_message_filter(session, 'm.id')
    predicate += await platform_pg_messages.legacy_term_filter(session, 't.id')
    statement = """
        SELECT c.id FROM chats c WHERE c.id=ANY(:eligible) AND EXISTS (
            SELECT 1 FROM terms t JOIN offers o ON o.id=t.offer_id
            JOIN messages m ON m.id=o.message_id
            WHERE m.date=:day {predicate} AND NOT EXISTS (
                SELECT 1 FROM tasks q WHERE q.chat_id=c.id AND q.term_id=t.id AND q.date=:day
            )
        )
    """.replace('{predicate}', predicate)
    missing = set(await session.scalars(text(statement), {'eligible': eligible, 'day': day}))
    # Recipient counts share one snapshot. Task creation does not change card data.
    card_cache = {}
    for chat in chats:
        items = await queue(session, root, chat['id'], day, create=chat['id'] in missing,
                            card_cache=card_cache)
        chat['counts'] = {status: sum(item['status'] == status for item in items)
                          for status in ('pending', 'review', 'sent', 'excluded', 'withdrawn')}
    dates = (await session.scalars(text(
        'SELECT DISTINCT date FROM tasks WHERE date<:day ORDER BY date DESC'), {'day': day})).all()
    past = []
    for previous in dates:
        card_cache.clear()
        count = 0
        for chat in chats:
            if not chat['hidden']:
                count += sum(item['status'] in ('pending', 'review') for item in
                             await queue(session, root, chat['id'], previous, create=False,
                                         card_cache=card_cache))
        if count:
            past.append({'date': previous, 'count': count})
    return {'chats': chats, 'past_dates': past}

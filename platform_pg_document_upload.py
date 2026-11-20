"""Transactional cabinet document uploads for PostgreSQL offer cards."""
import json
from pathlib import Path

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

import file_service
import platform_pg_card_edit
import platform_pg_card_search
import platform_pg_invoices
import platform_pg_risks
import trading as t
import web_core as core


async def upload(session, root, term_id, payload, saved, upload_source='Загрузка пользователем через веб'):
    core.validate_document_upload(payload)
    t.require(session.in_transaction(), 'Загрузка требует транзакцию записи')
    day = payload['date']
    decode_error = None
    try:
        decoded = await run_in_threadpool(core.decode_document_upload, payload['files'])
    except ValueError as error:
        # Verify the current version first when both the card and the files are invalid.
        decode_error = error
    company_id = await platform_pg_card_edit._lock_card(session, term_id)
    item = await platform_pg_card_edit._current_card(session, root, day, term_id) if company_id is not None else None
    t.require(item is not None and item['version'] == payload['version'],
              'Данные изменились или предложение снято; обновите список')
    if decode_error is not None:
        raise decode_error
    company = (await session.execute(text('SELECT inn,inn_status FROM companies WHERE id=:id'),
                                     {'id': company_id})).mappings().one()
    company_folder = company['inn'] if company['inn_status'] == 'verified' else f'id-{company_id}'
    folder = f'компании/{company_folder}/документы'
    dates = (await session.execute(text("""
        SELECT m.date FROM terms t JOIN offers o ON o.id=t.offer_id
        JOIN messages m ON m.id=o.message_id WHERE t.active=1 AND o.company_id=:company GROUP BY m.date ORDER BY MIN(t.id)
    """), {'company': company_id})).scalars().all()
    before, risks_before = await _cards_and_risks(session, root, company_id, dates)
    tracked = {identifier: await _non_document_state(session, root, card, set(), risks_before)
               for identifier, card in before.items()
               if card['public_text']['revision'] is not None and not card['public_text']['stale']}
    invoice = item['invoice']
    invoice_id = invoice['id'] if invoice else None
    classification = 'invoice' if invoice else 'company'
    if invoice:
        owned = await session.scalar(text('SELECT 1 FROM invoices WHERE id=:id AND company_id=:company'),
                                     {'id': invoice_id, 'company': company_id})
        t.require(owned is not None, 'invoice belongs to another company')
    results = []
    for name, data in decoded:
        path, digest = await _save_tracked(root, folder, name, data, saved)
        document_id = await session.scalar(text("""
            INSERT INTO documents(message_id,company_id,name,path,sha256)
            VALUES (:message,:company,:name,:path,:digest) RETURNING id
        """), {'message': item['message_id'], 'company': company_id, 'name': name, 'path': path, 'digest': digest})
        await session.execute(text("""
            INSERT INTO document_classification(document_id,classification,invoice_id)
            VALUES (:id,:classification,:invoice)
        """), {'id': document_id, 'classification': classification, 'invoice': invoice_id})
        await platform_pg_card_edit._history(session, 'document', document_id, 'classification', {
            'classification': classification, 'invoice_id': invoice_id,
        })
        await platform_pg_card_edit._history(session, 'document', document_id, 'upload', {
            'term_id': term_id, 'message_id': item['message_id'], 'name': name,
            'source': upload_source,
        })
        results.append({'document_id': document_id, 'path': path, 'status': 'unverified'})

    if tracked:
        added = {result['document_id'] for result in results}
        after, risks_after = await _cards_and_risks(session, root, company_id, dates)
        for identifier, state in tracked.items():
            old, new = before[identifier], after.get(identifier)
            public = old['public_text']
            if (new and new['version'] != old['version'] and new['public_text']['revision'] == public['revision']
                    and await _non_document_state(session, root, new, added, risks_after) == state):
                await platform_pg_card_edit._history(session, 'public_text', identifier, 'save', {
                    'version': new['version'], 'text': public['text'], 'reason': 'document_upload',
                    'previous_revision': public['revision'], 'document_ids': sorted(added),
                })
    updated = await platform_pg_card_edit._current_card(session, root, day, term_id)
    return {'documents': results, 'version': updated['version']}


async def _save_tracked(root, folder, name, data, saved):
    return await file_service.wait_file_worker(run_in_threadpool(_save, root, folder, name, data, saved))


def _save(root, folder, name, data, saved):
    path = t.save_file(root, folder, Path(name).suffix, data)
    saved.append(path)
    return path, t.sha(data)


async def _cards_and_risks(session, root, company_id, dates):
    cards, risks = {}, {}
    for day in dates:
        found = await platform_pg_card_search.search(session, root, {'date': day})
        items = found['items']
        if items:
            risks.update(await platform_pg_risks.reasons(session, root, items[0]['source_chat_id'], day))
        cards.update((item['term_id'], item) for item in items if item['company_id'] == company_id)
    return cards, risks


async def _non_document_state(session, root, item, added, risks):
    term = item['term_id']
    invoice = item['invoice']
    issues, offers = [], []
    if invoice:
        issues = await platform_pg_invoices.invoice_issues(session, root, invoice['id'])
        offers = [list(row) for row in (await session.execute(text("""
            SELECT o.id,o.message_id,io.reason FROM offers o JOIN invoice_offers io ON io.offer_id=o.id
            WHERE io.invoice_id=:id ORDER BY o.id
        """), {'id': invoice['id']})).all()]
    state = (await session.execute(text("""
        SELECT CAST(to_jsonb(m) AS text) AS message_row, CAST(to_jsonb(t) AS text) AS term_row,
               (SELECT MAX(h.id) FROM history h WHERE h.entity='term' AND h.entity_id=t.id
                AND h.action='classification') AS classification_event
        FROM terms t JOIN offers o ON o.id=t.offer_id JOIN messages m ON m.id=o.message_id
        WHERE t.id=:id
    """), {'id': term})).mappings().one()
    return core.upload_non_document_state(item, added, {
        'invoice_issues': issues, 'invoice_offers': offers,
        'message_row': json.loads(state['message_row']), 'term_row': json.loads(state['term_row']),
        'classification_event': state['classification_event'], 'risks': risks.get(term, []),
    })

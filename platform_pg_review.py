"""PostgreSQL registry review and status using the established SQLite projections."""
from collections import defaultdict
import json

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

import platform_pg_card_search
import platform_pg_chats
import platform_pg_documents
import platform_pg_import
import platform_pg_invoices
import platform_pg_legacy_visibility as visibility
import platform_pg_messages
import platform_pg_offer_fields
import trading as t
import web_core as core


_REVIEW_TERMS = text("""
    SELECT t.id AS term_id,t.data,c.id AS company_id,c.name,c.inn,c.inn_status,
           m.id AS message_id,m.chat_id,m.date,m.path,m.text,m.sha256,ch.name AS source_chat,
           EXISTS (
               SELECT 1 FROM messages newer
               WHERE newer.chat_id=m.chat_id AND newer.source_id=m.source_id AND newer.id<>m.id
                 AND (newer.version>m.version OR EXISTS (
                     SELECT 1 FROM offers o2 JOIN terms t2 ON t2.offer_id=o2.id
                     WHERE o2.message_id=newer.id AND t2.active=1
                 ))
           ) AS version_conflict
    FROM terms t JOIN offers o ON o.id=t.offer_id JOIN companies c ON c.id=o.company_id
    JOIN messages m ON m.id=o.message_id JOIN chats ch ON ch.id=m.chat_id
    WHERE t.active=1 ORDER BY t.id
""")


async def review(session, root):
    predicate = await platform_pg_messages.legacy_message_filter(session, 'm.id')
    term_predicate = predicate + await platform_pg_messages.legacy_term_filter(session, 't.id')
    hidden = await visibility.excluded(session)
    companies = (await session.execute(text('SELECT id,name,inn,inn_status FROM companies'))).mappings().all()
    chats_by_company = defaultdict(set)
    for company_id, chat_id in await session.execute(text("""
        SELECT DISTINCT o.company_id,m.chat_id FROM offers o JOIN messages m ON m.id=o.message_id
        LEFT JOIN terms t ON t.offer_id=o.id
        WHERE TRUE {predicate}
    """.replace('{predicate}', term_predicate))):
        chats_by_company[company_id].add(chat_id)

    items = []
    checked_messages = {}
    statement = text(str(_REVIEW_TERMS).replace('WHERE t.active=1', 'WHERE t.active=1' + term_predicate))
    for row in (await session.execute(statement)).mappings():
        company_id = row['company_id']
        term = json.loads(row['data'])
        related = set(chats_by_company[company_id])
        if t.valid_inn(row['inn']):
            for company in companies:
                if row['inn'] == company['inn']:
                    related.update(chats_by_company[company['id']])
        invalid_source = False
        try:
            await platform_pg_import._validate_provenance(session, root, term, checked_messages)
        except (ValueError, TypeError, KeyError, OSError):
            invalid_source = True
        price = await platform_pg_offer_fields.price_info(session, row['term_id'], term)
        vat = await platform_pg_offer_fields.company_vat(session, company_id)
        intact = await run_in_threadpool(core.search_source_intact, root, row)
        reasons = t.review_reasons(
            row, term, multiple_sources=len(related) > 1,
            has_identity_conflict=t.identity_conflict_against(row, (c for c in companies if c['id'] != company_id)),
            version_conflict=row['version_conflict'], invalid_source=invalid_source,
            price=price, vat_conflict=vat['conflict'], source_intact=intact,
        )
        invoice = await platform_pg_invoices.invoice_for_term(session, row['term_id'])
        if invoice:
            docs = await platform_pg_documents.documents(session, root, company_id, invoice['id'], False, term_id=row['term_id'])
            _, _, invoice_reasons = await platform_pg_card_search._invoice_flags(session, root, invoice['id'], docs)
            reasons.extend(invoice_reasons)
        if reasons:
            items.append({
                'offer_type': 'invoice' if invoice else 'company', 'invoice': invoice,
                'term_id': row['term_id'], 'company_id': company_id, 'company': row['name'],
                'inn': row['inn'], 'inn_status': row['inn_status'], 'message_id': row['message_id'],
                'source_path': row['path'], 'source_chat_id': row['chat_id'], 'source_chat': row['source_chat'],
                'date': row['date'], 'terms': term, 'reasons': reasons,
                'field_provenance': await platform_pg_messages.field_provenance(session, term),
            })

    requests = []
    for row in (await session.execute(text("""
        SELECT q.id,q.data,m.id AS message_id,m.path AS source_path,m.chat_id AS source_chat_id,
               ch.name AS source_chat,m.date FROM requests q
        JOIN messages m ON m.id=q.message_id JOIN chats ch ON ch.id=m.chat_id WHERE TRUE {predicate} ORDER BY q.id
    """.replace('{predicate}', predicate)))).mappings():
        data = json.loads(row['data'])
        if data.get('kind') == 'ambiguous':
            item = dict(row)
            item.update(request_id=item.pop('id'), data=data, reasons=['classification_review'])
            requests.append(item)

    open_filter = await platform_pg_messages.legacy_history_filter(session, 'h.id')
    resolve_filter = await platform_pg_messages.legacy_history_filter(session, 'x.id')
    issues = (await session.execute(text("""
        SELECT h.id,h.data,h.at FROM history h
        WHERE h.entity='document_issue' AND h.action='open' {open_filter} AND NOT EXISTS (
            SELECT 1 FROM history x WHERE x.entity='document_issue' AND x.action='resolve'
            AND x.entity_id=h.id {resolve_filter}
        ) ORDER BY h.id
    """.replace('{open_filter}', open_filter).replace('{resolve_filter}', resolve_filter)))).mappings()
    return {
        'items': items, 'documents': await _review_documents(session, root), 'requests': requests,
        'document_issues': [{'id': r['id'], **json.loads(r['data']), 'recorded_at': r['at']} for r in issues
                            if hidden is None or r['id'] not in hidden['marked_history']],
    }


async def _review_documents(session, root):
    docs = []
    predicate = await platform_pg_messages.legacy_message_filter(session, 'm.id')
    rows = (await session.execute(text("""
        SELECT d.id,d.company_id,c.name AS company,c.inn,c.inn_status,d.status,d.path,d.name,d.sha256,
               m.id AS message_id,m.path AS source_path,m.chat_id AS source_chat_id,ch.name AS source_chat,m.date
        FROM documents d JOIN companies c ON c.id=d.company_id JOIN messages m ON m.id=d.message_id
        JOIN chats ch ON ch.id=m.chat_id WHERE TRUE {predicate} ORDER BY (d.status='verified'),d.id
    """.replace('{predicate}', predicate)))).mappings()
    for row in rows:
        if row['status'] == 'verified':
            if await run_in_threadpool(core.document_file_intact, root, row):
                continue
            reason = 'document_missing_or_changed'
        else:
            reason = 'document_' + row['status']
        doc = dict(row)
        doc.pop('sha256')
        docs.append({**doc, 'reasons': [reason]})
    return docs


async def status(session, root):
    hidden = await visibility.excluded(session)
    result = {}
    for table in ('chats', 'companies', 'blocks', 'sends', 'coverage'):
        columns = 'id,name,recipient' if table == 'chats' else '*'
        rows = (await session.execute(text(f'SELECT {columns} FROM {table} ORDER BY id'))).mappings()
        result[table] = [dict(row) for row in rows if hidden is None or table not in ('blocks', 'sends') or row['id'] not in hidden[table]]
    for chat in result['chats']:
        chat['platform'] = await platform_pg_chats._platform(session, chat['id'])
    for record in result['coverage']:
        record['data'] = json.loads(record['data'])
    for block in result['blocks']:
        for field in ('items', 'documents', 'plan_data'):
            block[field] = json.loads(block[field])
    checks = await review(session, root)
    counts = {key: len(checks[key]) for key in ('items', 'documents', 'requests', 'document_issues')}
    result['open_reviews'] = {**counts, 'total': sum(counts.values())}
    result['coverage_warning'] = 'Наличие сообщений не доказывает полноту интервала.'
    return result

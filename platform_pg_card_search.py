"""Read-only PostgreSQL card search with SQLite-compatible card versions."""
import json

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

import platform_pg_documents
import platform_pg_invoices
import platform_pg_messages
import platform_pg_offer_fields
import platform_pg_risks
import trading as t
import web_core as core


_CARD_ROWS = text("""
    SELECT t.id AS term_id, t.data, c.id AS company_id, c.name, c.inn, c.inn_status,
           m.id AS message_id, m.chat_id, m.date, m.path AS source_path, ch.name AS source_chat,
           CAST(to_jsonb(m) AS text) AS message_data, CAST(to_jsonb(t) AS text) AS term_data,
           platform.data AS platform_data, identity.data AS identity_data, identity.at AS identity_at
    FROM terms t JOIN offers o ON o.id=t.offer_id
    JOIN companies c ON c.id=o.company_id JOIN messages m ON m.id=o.message_id
    JOIN chats ch ON ch.id=m.chat_id
    LEFT JOIN LATERAL (
        SELECT data FROM history WHERE entity='chat' AND entity_id=ch.id AND action='platform'
        ORDER BY id DESC LIMIT 1
    ) platform ON true
    LEFT JOIN LATERAL (
        SELECT h.data,h.at FROM history h WHERE h.entity='company' AND h.entity_id=c.id AND h.action='identity_decision'
        {identity_filter} ORDER BY h.id DESC LIMIT 1
    ) identity ON true
    WHERE t.active=1 AND m.date=:date ORDER BY c.name COLLATE "C", t.id
""")


async def search(session, root, payload):
    """Return complete, undecorated cards using the caller's single read snapshot."""
    filters = core.parse_search_filters(payload)
    day = filters['date']
    predicate = await platform_pg_messages.legacy_message_filter(session, 'm.id')
    predicate += await platform_pg_messages.legacy_term_filter(session, 't.id')
    identity_filter = await platform_pg_messages.legacy_history_filter(session, 'h.id')
    statement = text(str(_CARD_ROWS).replace('WHERE t.active=1', 'WHERE t.active=1' + predicate)
                     .replace('{identity_filter}', identity_filter))
    rows = (await session.execute(statement, {'date': day})).mappings().all()
    risks = await platform_pg_risks.reasons(session, root, rows[0]['chat_id'], day) if rows else {}
    t.require(filters['offer_type'] in (None, '', 'all', 'company', 'invoice'), 'invalid offer type')
    result = []
    for row in rows:
        if filters['source'] not in (None, '') and filters['source'] != row['chat_id']:
            continue
        invoice = await platform_pg_invoices.invoice_for_term(session, row['term_id'])
        if not core.search_target_matches(filters, row, invoice):
            continue
        item = await _card(session, root, filters, row, invoice, risks.get(row['term_id'], []))
        if item is not None:
            result.append(item)
    return {'items': result, 'coverage_warning': core.SEARCH_COVERAGE_WARNING}


async def _card(session, root, filters, row, invoice, risks):
    term_id = row['term_id']
    company_id = row['company_id']
    invoice_id = invoice['id'] if invoice else None
    term = json.loads(row['data'])
    edits = await _revisions(session, term_id)
    fields = json.loads(edits['fields_data'])['after'] if edits['fields_data'] is not None else {}
    groups_stale = edits['subject_revision'] is not None and (
        edits['group_revision'] is None or edits['group_revision'] < edits['subject_revision'])
    condition = core.vat_condition(term)
    docs = await platform_pg_documents.documents(session, root, company_id, invoice_id, False, term_id=term_id)
    state, reviewed, invoice_unknowns = await _invoice_flags(session, root, invoice_id, docs)
    mismatch, unknown = core.search_filter_term(filters, term, fields, condition, groups_stale, invoice_unknowns, risks)
    message = json.loads(row['message_data'])
    intact = await run_in_threadpool(core.search_source_intact, root, message)
    if not intact:
        unknown.append('source_missing_or_changed')
    if mismatch:
        return None
    identity = {'data': row['identity_data'], 'at': row['identity_at']} if row['identity_data'] is not None else None
    item = {
        'term_id': term_id, 'company_id': company_id, 'company': row['name'],
        'inn': row['inn'], 'inn_status': row['inn_status'],
        'identity_confirmation': core.confirmation_metadata(identity),
        'company_vat': await platform_pg_offer_fields.company_vat(session, company_id),
        'vat_condition': condition, 'terms': term, 'client_fields': fields,
        'request_type': core.request_type_value(edits['request_type_data']), 'groups_stale': groups_stale,
        **await platform_pg_offer_fields.price_info(session, term_id, term),
        'message_id': row['message_id'], 'source_path': row['source_path'],
        'source_chat_id': row['chat_id'], 'source_chat': row['source_chat'],
        'source_platform': json.loads(row['platform_data']).get('platform') if row['platform_data'] is not None else None,
        'date': row['date'], 'offer_type': 'invoice' if invoice else 'company', 'invoice': invoice,
        'possible_invoice_matches': await platform_pg_invoices.invoice_matches(session, invoice_id) if invoice else [],
        'documents': docs, 'company_documents': await platform_pg_documents.documents(session, root, company_id, term_id=term_id),
        'match': 'possible' if unknown else 'full', 'unknown': list(dict.fromkeys(unknown)),
    }
    item['version'] = core.search_item_version(
        item, state, reviewed, intact, risks, message,
        json.loads(row['term_data']), edits['classification_revision'], edits['edit_revision'],
    )
    item['bank_key_status'] = core.bank_key_status(fields)
    review, comment = await _dated_events(session, term_id, row['date'])
    item['operator_review'] = core.operator_review_projection(review, item['version'])
    item['public_text'] = await public_text(session, item, message['text'])
    item['client_comment'] = core.client_comment_projection(comment)
    return item


async def _revisions(session, term_id):
    return (await session.execute(text("""
        SELECT
            MAX(id) FILTER (WHERE entity='term' AND action='classification') AS classification_revision,
            MAX(id) FILTER (WHERE entity='term' AND action='classification'
                        AND CAST(data AS jsonb)->'groups_changed' IN ('true'::jsonb,'1'::jsonb)) AS group_revision,
            MAX(id) FILTER (WHERE entity='client_fields' AND action='edit') AS edit_revision,
            MAX(id) FILTER (WHERE entity='client_fields' AND action='edit'
                        AND CAST(data AS jsonb)#>'{changes,subject}' IS NOT NULL) AS subject_revision,
            (SELECT data FROM history WHERE entity='client_fields' AND entity_id=:id AND action='edit'
             ORDER BY id DESC LIMIT 1) AS fields_data,
            (SELECT data FROM history WHERE entity='request_type' AND entity_id=:id AND action='set'
             ORDER BY id DESC LIMIT 1) AS request_type_data
        FROM history WHERE entity_id=:id AND entity IN ('term','client_fields')
    """), {'id': term_id})).mappings().one()


async def _invoice_flags(session, root, invoice_id, docs):
    if invoice_id is None:
        return None, False, []
    state = await platform_pg_invoices.invoice_state(session, root, invoice_id)
    reviewed = await session.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM history WHERE entity='invoice' AND entity_id=:id AND action='review'
              AND CAST(data AS jsonb)->'state_hash'=to_jsonb(CAST(:state AS text))
        )
    """), {'id': invoice_id, 'state': state})
    unknown = [] if reviewed else ['invoice_review']
    if await platform_pg_invoices.invoice_issues(session, root, invoice_id) or any(not doc['ready'] for doc in docs):
        unknown.append('invoice_document_review')
    return state, reviewed, unknown


async def _dated_events(session, term_id, day):
    rows = (await session.execute(text("""
        SELECT DISTINCT ON (entity) entity,id,data,at FROM history
        WHERE entity_id=:id AND (entity='offer_review' OR (entity='client_comment' AND action='save'))
          AND CAST(data AS jsonb)->'date'=to_jsonb(CAST(:day AS text))
        ORDER BY entity,id DESC
    """), {'id': term_id, 'day': day})).mappings()
    events = {row['entity']: row for row in rows}
    return events.get('offer_review'), events.get('client_comment')


async def public_text(session, item, source):
    term_id = item['term_id']
    rows = (await session.execute(text("""
        SELECT id,data FROM history WHERE entity='public_text' AND entity_id=:id AND action='save'
        ORDER BY id DESC
    """), {'id': term_id})).mappings().all()
    auto, warnings = core.render_public_projection(item, source)
    if not rows:
        return core.public_text_projection(item, None, None, None, auto, warnings, False, False)
    latest = rows[0]
    data = json.loads(latest['data'])
    revisions = {row['id']: row for row in rows}
    origin = core.public_text_origin_projection(latest['id'], data, revisions.get)
    vat_changed = fields_changed = False
    if data['version'] != item['version']:
        flags = (await session.execute(text("""
            SELECT
                EXISTS (SELECT 1 FROM history WHERE entity='term' AND entity_id=:id AND action='classification'
                    AND id>:revision AND CAST(data AS jsonb)->>'field'='vat_classification') AS vat,
                EXISTS (SELECT 1 FROM history WHERE entity='client_fields' AND entity_id=:id AND action='edit'
                    AND id>:revision) AS fields
        """), {'id': term_id, 'revision': latest['id']})).mappings().one()
        vat_changed, fields_changed = flags['vat'], flags['fields']
    return core.public_text_projection(item, latest, data, origin, auto, warnings, vat_changed, fields_changed)

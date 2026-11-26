"""Read-only risk reasons that contribute to PostgreSQL card versions."""
import json

from sqlalchemy import text

import platform_pg_import
import platform_pg_invoices
import platform_pg_messages
import platform_pg_legacy_visibility as visibility
import trading as t


# This snapshot contains the SQL-backed inputs to trading.plan_risk_reasons.
# Decisions are deliberately not applied: search includes the unfiltered reasons in its revision.
_FACTS = text("""
    WITH RECURSIVE ancestors(id, previous_id) AS (
        SELECT id,previous_id FROM terms WHERE id=:term AND id<>ALL(CAST(:hidden_terms AS bigint[]))
        UNION ALL
        SELECT t.id,t.previous_id FROM terms t JOIN ancestors a ON t.id=a.previous_id
        WHERE t.id<>ALL(CAST(:hidden_terms AS bigint[]))
    ), related_offers AS (
        SELECT o.id,m.chat_id,m.date FROM offers o JOIN messages m ON m.id=o.message_id
        WHERE o.company_id=ANY(CAST(:related AS bigint[])) AND o.id<>ALL(CAST(:hidden_offers AS bigint[]))
    ), receiver_sends AS (
        SELECT s.block_id,s.term_id FROM sends s JOIN blocks b ON b.id=s.block_id
        WHERE b.chat_id=:chat AND s.id<>ALL(CAST(:hidden_sends AS bigint[]))
          AND b.id<>ALL(CAST(:hidden_blocks AS bigint[])) AND NOT EXISTS (
            SELECT 1 FROM corrections c WHERE c.send_id=s.id AND c.cancels=1
        )
    ), invoice_sources AS (
        SELECT o.id,m.chat_id,m.date FROM invoice_offers io
        JOIN offers o ON o.id=io.offer_id JOIN messages m ON m.id=o.message_id
        WHERE io.invoice_id=:invoice AND o.id<>ALL(CAST(:hidden_offers AS bigint[]))
    )
    SELECT
        CASE WHEN CAST(:invoice AS bigint) IS NULL THEN EXISTS (
            SELECT 1 FROM related_offers o WHERE o.chat_id=:chat AND o.date=:day
        ) ELSE EXISTS (
            SELECT 1 FROM invoice_sources o WHERE o.chat_id=:chat
            UNION ALL
            SELECT 1 FROM offers o JOIN messages m ON m.id=o.message_id
            JOIN history h ON h.entity='offer' AND h.entity_id=o.id AND h.action='invoice_to_company'
            WHERE m.chat_id=:chat AND o.id<>ALL(CAST(:hidden_offers AS bigint[]))
              AND h.id<>ALL(CAST(:hidden_history AS bigint[])) AND (
                CAST(h.data AS jsonb)->'previous_invoice_id'=to_jsonb(CAST(:invoice AS bigint))
                OR (:invoice=1 AND CAST(h.data AS jsonb)->'previous_invoice_id'='true'::jsonb)
                OR (:invoice=0 AND CAST(h.data AS jsonb)->'previous_invoice_id'='false'::jsonb)
            )
        ) END AS own,
        EXISTS (
            SELECT 1 FROM related_offers o WHERE o.chat_id=:chat AND o.date=:day
            AND NOT EXISTS (SELECT 1 FROM invoice_offers io WHERE io.offer_id=o.id)
        ) AS own_company,
        CASE WHEN CAST(:invoice AS bigint) IS NOT NULL THEN FALSE ELSE EXISTS (
            SELECT 1 FROM history h
            JOIN history issue ON issue.entity='document_issue' AND issue.action='open'
            CROSS JOIN LATERAL (
                SELECT CAST(issue.data AS jsonb)->'invoice_id' AS document_invoice,
                       CAST(h.data AS jsonb)->'previous_invoice_id' AS previous_invoice
            ) link
            WHERE h.entity='offer' AND h.action='invoice_to_company' AND h.entity_id=:offer
            AND h.id<>ALL(CAST(:hidden_history AS bigint[])) AND issue.id<>ALL(CAST(:hidden_history AS bigint[]))
            AND (NULLIF(link.document_invoice, 'null'::jsonb)=NULLIF(link.previous_invoice, 'null'::jsonb)
                 OR (link.document_invoice IN ('true'::jsonb,'1'::jsonb) AND link.previous_invoice IN ('true'::jsonb,'1'::jsonb))
                 OR (link.document_invoice IN ('false'::jsonb,'0'::jsonb) AND link.previous_invoice IN ('false'::jsonb,'0'::jsonb)))
            AND NOT EXISTS (
                SELECT 1 FROM history resolved WHERE resolved.entity='document_issue'
                AND resolved.action='resolve' AND resolved.entity_id=issue.id
                AND resolved.id<>ALL(CAST(:hidden_history AS bigint[]))
            )
        ) END AS reclassified_issue,
        EXISTS (SELECT 1 FROM receiver_sends s WHERE s.term_id=:term) AS sent,
        CASE WHEN CAST(:invoice AS bigint) IS NULL THEN EXISTS (
            SELECT 1 FROM receiver_sends s JOIN terms t ON t.id=s.term_id
            JOIN related_offers o ON o.id=t.offer_id
            WHERE t.offer_id<>:offer AND s.block_id IS DISTINCT FROM :exclude_block
        ) ELSE EXISTS (
            SELECT 1 FROM receiver_sends s JOIN terms t ON t.id=s.term_id
            JOIN invoice_sources o ON o.id=t.offer_id
            WHERE t.id<>:term AND s.block_id IS DISTINCT FROM :exclude_block
        ) END AS sent_company,
        EXISTS (
            SELECT 1 FROM ancestors a JOIN receiver_sends s ON s.term_id=a.id
            WHERE s.block_id IS DISTINCT FROM :exclude_block
        ) AS sent_previous,
        CASE WHEN CAST(:invoice AS bigint) IS NULL THEN (
            SELECT COUNT(DISTINCT o.chat_id) FROM related_offers o WHERE o.date=:day
        ) ELSE (SELECT COUNT(DISTINCT o.chat_id) FROM invoice_sources o WHERE o.date=:day)
        END AS sources,
        EXISTS (
            SELECT 1 FROM related_offers o WHERE o.chat_id=:chat AND o.date<:day
        ) AS past,
        EXISTS (
            SELECT 1 FROM offers o JOIN companies c ON c.id=o.company_id
            JOIN messages m ON m.id=o.message_id
            WHERE m.chat_id=:chat AND m.date=:day AND o.id<>ALL(CAST(:hidden_offers AS bigint[]))
              AND c.id<>ALL(CAST(:related AS bigint[]))
              AND (
                translate(btrim(c.name), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')
                =translate(btrim(CAST(:name AS text)), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')
                OR (c.inn IS NOT NULL AND c.inn=:inn)
              )
        ) AS suspicious,
        EXISTS (
            SELECT 1 FROM messages m1 JOIN messages m2
              ON m1.chat_id=m2.chat_id AND m1.source_id=m2.source_id AND m1.id<>m2.id
            WHERE m1.id=:message AND m1.source_id IS NOT NULL AND m2.id<>ALL(CAST(:hidden_messages AS bigint[])) AND (
                m2.version>m1.version OR EXISTS (
                    SELECT 1 FROM offers o JOIN terms t ON t.offer_id=o.id
                    WHERE o.message_id=m2.id AND t.active=1 AND o.id<>ALL(CAST(:hidden_offers AS bigint[]))
                )
            )
        ) AS version_conflict,
        EXISTS (
            SELECT 1 FROM history h WHERE h.entity='client_fields' AND h.entity_id=:term AND h.action='edit'
            AND h.id<>ALL(CAST(:hidden_history AS bigint[]))
        ) AS client_fields,
        ARRAY(SELECT id FROM ancestors) AS ancestors
""")


async def reasons(session, root, chat_id, day, *, exclude_block=None):
    """Return each term's SQLite-compatible ordered risk reasons for the search view."""
    t.require(type(chat_id) is int and -(2**63) <= chat_id < 2**63, 'chats id required')
    existing = await session.scalar(text('SELECT id FROM chats WHERE id=:chat'), {'chat': chat_id})
    t.require(existing is not None, f'chats {chat_id} not found')
    t.valid_date(day)
    hidden = await visibility.excluded(session)
    hidden = hidden or {key: set() for key in ('terms','offers','sends','blocks','messages','marked_history')}
    message_filter = await platform_pg_messages.legacy_message_filter(session, 'm.id')
    term_filter = await platform_pg_messages.legacy_term_filter(session, 't.id')
    records = (await session.execute(text("""
        SELECT t.id AS term_id,t.data,t.active,o.id AS offer_id,o.company_id,o.message_id,
               c.name,c.inn,c.inn_status,io.invoice_id
        FROM terms t JOIN offers o ON o.id=t.offer_id JOIN companies c ON c.id=o.company_id
        JOIN messages m ON m.id=o.message_id
        LEFT JOIN invoice_offers io ON io.offer_id=o.id
        WHERE m.date=:day {message_filter} {term_filter} ORDER BY t.id
    """.replace('{message_filter}', message_filter).replace('{term_filter}', term_filter)), {'day': day})).mappings().all()
    if not records:
        return {}
    companies = (await session.execute(text('SELECT id,name,inn,inn_status FROM companies'))).mappings().all()
    requests = [
        (json.loads(row['data']), row['reply_block_id']) for row in (await session.execute(text("""
            SELECT q.data,m.reply_block_id FROM requests q JOIN messages m ON m.id=q.message_id
            WHERE m.chat_id=:chat AND m.date<=:day {message_filter}
        """.replace('{message_filter}', message_filter)), {'chat': chat_id, 'day': day})).mappings()
    ]
    block_terms = {}
    invoice_matches = {}
    checked_messages = {}
    results = {}
    for record in records:
        term = json.loads(record['data'])
        company = record['company_id']
        related = [company]
        if t.valid_inn(record['inn']):
            related.extend(row['id'] for row in companies if row['id']!=company and row['inn']==record['inn'])
        invoice = record['invoice_id']
        facts = (await session.execute(_FACTS, {
            'term': record['term_id'], 'offer': record['offer_id'], 'chat': chat_id, 'related': related,
            'invoice': invoice, 'day': day, 'exclude_block': exclude_block, 'name': record['name'],
            'inn': record['inn'], 'message': record['message_id'],
            'hidden_terms': list(hidden['terms']), 'hidden_offers': list(hidden['offers']),
            'hidden_sends': list(hidden['sends']), 'hidden_blocks': list(hidden['blocks']),
            'hidden_messages': list(hidden['messages']), 'hidden_history': list(hidden['marked_history']),
        })).mappings().one()
        if invoice is not None and invoice not in invoice_matches:
            invoice_matches[invoice] = await platform_pg_invoices.invoice_matches(session, invoice)
        mentions, negotiation = await _request_risks(
            session, requests, block_terms, chat_id, record, set(facts['ancestors']), hidden['blocks'],
        )
        invalid_source = False
        try:
            await platform_pg_import._validate_provenance(session, root, term, checked_messages)
        except (OSError, ValueError, TypeError, KeyError):
            invalid_source = True
        results[record['term_id']] = t.plan_risk_reasons(
            record, term, version2=True, own=facts['own'], own_invoice_company=invoice is not None and facts['own_company'],
            possible_invoice_matches=invoice_matches.get(invoice, []), reclassified_issue=facts['reclassified_issue'],
            sent=facts['sent'], suspicious=facts['suspicious'], sent_before=facts['sent_previous'] or facts['sent_company'],
            identity_conflict=t.identity_conflict_against(record, (row for row in companies if row['id']!=company)),
            version_conflict=facts['version_conflict'], multiple_sources=facts['sources']>1, past=facts['past'],
            mentions=mentions, negotiation=negotiation, invalid_source=invalid_source, client_fields=facts['client_fields'],
        )
    return results


async def _request_risks(session, requests, block_terms, chat_id, record, ancestors, hidden_blocks):
    mentions = negotiation = False
    for request, parent_block in requests:
        body = str(request.get('text', '')).casefold()
        if ((len(record['name'].strip()) >= 3 and record['name'].casefold() in body)
                or (record['inn'] and record['inn'] in body)):
            mentions = True
        if request.get('kind') not in ('negotiation', 'counteroffer', 'clarification', 'withdrawal', 'ambiguous'):
            continue
        term_id = request.get('term_id')
        if type(term_id) is int and term_id in ancestors:
            negotiation = True
        elif term_id is None:
            block_id = request.get('block_id')
            if block_id is None:
                block_id = parent_block
            if type(block_id) is int and -(2**63) <= block_id < 2**63:
                if block_id in hidden_blocks:
                    continue
                if block_id not in block_terms:
                    items = await session.scalar(text(
                        'SELECT items FROM blocks WHERE id=:block AND chat_id=:chat'
                    ), {'block': block_id, 'chat': chat_id})
                    block_terms[block_id] = {item['term_id'] for item in json.loads(items)} if items is not None else set()
                if ancestors.intersection(block_terms[block_id]):
                    negotiation = True
    return mentions, negotiation

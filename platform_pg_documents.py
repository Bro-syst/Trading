"""Read-only document metadata for PostgreSQL offer cards."""
import json
import re
import secrets

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

import file_service
import platform_pg_messages
import trading
import web_core

# Shared by card projection and snapshotting: an S1 card exposes only its
# active document links; legacy cards retain the company-wide view.
S1_DOCUMENT_VISIBILITY = '''(CAST(:term_id AS bigint) IS NULL
    OR NOT EXISTS (SELECT 1 FROM s1_position p WHERE p.term_id=:term_id)
    OR EXISTS (SELECT 1 FROM s1_position p JOIN s1_position_document pd
        ON pd.installation_namespace=p.installation_namespace AND pd.position_id=p.position_id
        WHERE p.term_id=:term_id AND pd.document_id=d.id AND pd.active))'''


async def documents(session, root, company_id, invoice_id=None, all_company=True, *, term_id=None):
    predicate = await platform_pg_messages.legacy_message_filter(session, 'd.message_id')
    history_filter = await platform_pg_messages.legacy_history_filter(session, 'h.id')
    statement = """
        SELECT d.id, d.name, d.path, d.sha256, d.status,
               COALESCE(dc.classification,'legacy') AS classification, dc.invoice_id,
               (owned_invoice.id IS NOT NULL) AS owned_invoice,
               review.data AS review_data, review.at AS reviewed_at, upload.at AS uploaded_at
        FROM documents d
        LEFT JOIN document_classification dc ON dc.document_id=d.id
        LEFT JOIN invoices owned_invoice ON owned_invoice.id=dc.invoice_id AND owned_invoice.company_id=d.company_id
        LEFT JOIN LATERAL (
            SELECT h.data,h.at FROM history h
            WHERE h.entity='document' AND h.entity_id=d.id AND h.action='review' {history_filter}
            ORDER BY h.id DESC LIMIT 1
        ) review ON true
        LEFT JOIN LATERAL (
            SELECT h.at FROM history h
            WHERE h.entity='document' AND h.entity_id=d.id AND h.action='upload' {history_filter}
            ORDER BY h.id LIMIT 1
        ) upload ON true
        WHERE d.company_id=:company_id {predicate}
          AND {visibility}
        ORDER BY d.id
    """.replace('{predicate}', predicate).replace('{history_filter}', history_filter).replace(
        '{visibility}', S1_DOCUMENT_VISIBILITY)
    rows = (await session.execute(text(statement), {'company_id': company_id, 'term_id': term_id})).mappings().all()
    return await run_in_threadpool(_project, root, rows, invoice_id, all_company)


def _project(root, rows, invoice_id, all_company):
    result = []
    for row in rows:
        classification, document_invoice = row['classification'], row['invoice_id']
        if not all_company and not web_core.document_in_scope(classification, document_invoice, invoice_id):
            continue
        review = {'data': row['review_data'], 'at': row['reviewed_at']} if row['review_data'] is not None else None
        result.append(web_core.document_metadata(
            root, row, classification, document_invoice, not document_invoice or row['owned_invoice'],
            web_core.confirmation_metadata(review), row['uploaded_at'],
        ))
    return result


async def decorate_shares(session, cards):
    """Decorate browser card documents after computing card versions."""
    targets = {}
    for card in cards:
        term_id = card['term_id']
        for key in ('documents', 'company_documents'):
            for document in card[key]:
                targets.setdefault((term_id, document['id']), []).append(document)
    if not targets:
        return

    term_ids, document_ids = zip(*targets)
    history_filter = await platform_pg_messages.legacy_history_filter(session, 'h.id')
    selected = (await session.execute(text("""
        SELECT pairs.term_id, pairs.document_id, latest.data
        FROM unnest(CAST(:term_ids AS bigint[]), CAST(:document_ids AS bigint[]))
            AS pairs(term_id, document_id)
        JOIN LATERAL (
            SELECT h.action, h.data FROM history h
            WHERE h.entity='document_share' AND h.entity_id=pairs.document_id
              AND h.data::jsonb -> 'term_id' = to_jsonb(pairs.term_id)
              {history_filter}
            ORDER BY h.id DESC LIMIT 1
        ) latest ON latest.action='enable'
    """.replace('{history_filter}', history_filter)), {'term_ids': list(term_ids), 'document_ids': list(document_ids)})).mappings()
    enabled = {(row['term_id'], row['document_id']): json.loads(row['data']) for row in selected}
    base = web_core.optional_public_base() if enabled else None
    for pair, documents_for_term in targets.items():
        state = enabled.get(pair)
        url = base + '/public/documents/' + state['token'] if base and state else None
        for document in documents_for_term:
            document.update(share_selected=bool(state), share_url=url)


async def _private_document_record(session, document_id):
    trading.require(type(document_id) is int, 'documents id required')
    trading.require(-(2**63) <= document_id < 2**63, f'documents {document_id} not found')
    row = (await session.execute(text("""
        SELECT d.id,d.name,d.path,d.sha256,d.message_id,dc.invoice_id,(owned_invoice.id IS NOT NULL) AS owned_invoice
        FROM documents d
        LEFT JOIN document_classification dc ON dc.document_id=d.id
        LEFT JOIN invoices owned_invoice ON owned_invoice.id=dc.invoice_id AND owned_invoice.company_id=d.company_id
        WHERE d.id=:id
    """), {'id': document_id})).mappings().one_or_none()
    trading.require(row is not None, f'documents {document_id} not found')
    await platform_pg_messages._require_legacy_message(session, row['message_id'])
    return row


async def agent_document_read(session, root, payload):
    import agent_api

    trading.require(set(payload) == {'document_id'}, 'document id required')
    row = await _private_document_record(session, payload['document_id'])
    return await run_in_threadpool(agent_api.document_read, root, row, not row['invoice_id'] or row['owned_invoice'])


async def private_download(session, root, document_id):
    row = await _private_document_record(session, document_id)

    def read():
        intact = web_core.document_file_intact(root, row)
        return file_service.read_private_download(root, row, intact, not row['invoice_id'] or row['owned_invoice'])

    return await run_in_threadpool(read)


async def public_download(session, root, token):
    unavailable = 'Документ недоступен'
    trading.require(re.fullmatch(r'[A-Za-z0-9_-]{43}', token) is not None, unavailable)
    doc_predicate = await platform_pg_messages.legacy_message_filter(session, 'd.message_id')
    offer_predicate = await platform_pg_messages.legacy_message_filter(session, 'o.message_id')
    history_filter = await platform_pg_messages.legacy_history_filter(session, 'h.id')
    later_filter = await platform_pg_messages.legacy_history_filter(session, 'later.id')
    statement = """
        SELECT h.data AS share, d.name, d.path, d.sha256, d.company_id, d.status,
               o.company_id AS offer_company, io.invoice_id AS offer_invoice,
               COALESCE(dc.classification, 'legacy') AS classification, dc.invoice_id,
               owned_invoice.id AS owned_invoice, revisions.document_revision, revisions.offer_revision
        FROM history h
        JOIN documents d ON d.id=h.entity_id
        JOIN terms t ON h.data::jsonb -> 'term_id'=to_jsonb(t.id)
        JOIN offers o ON o.id=t.offer_id
        LEFT JOIN invoice_offers io ON io.offer_id=o.id
        LEFT JOIN document_classification dc ON dc.document_id=d.id
        LEFT JOIN invoices owned_invoice ON owned_invoice.id=dc.invoice_id AND owned_invoice.company_id=d.company_id
        CROSS JOIN LATERAL (
            SELECT
                (SELECT MAX(rev.id) FROM history rev
                 WHERE rev.entity='document' AND rev.entity_id=d.id AND rev.action IN ('classification', 'invoice_relink') {revision_filter}) AS document_revision,
                (SELECT MAX(rev.id) FROM history rev
                 WHERE rev.entity='offer' AND rev.entity_id=o.id AND rev.action IN ('invoice_relink', 'invoice_to_company') {revision_filter}) AS offer_revision
        ) revisions
        WHERE h.entity='document_share' AND h.action='enable' AND h.data::jsonb -> 'token'=to_jsonb(CAST(:token AS text))
          {doc_predicate} {offer_predicate} {history_filter}
          AND NOT EXISTS (
              SELECT 1 FROM history later
              WHERE later.entity='document_share' AND later.entity_id=h.entity_id AND later.id>h.id
                AND later.data::jsonb -> 'term_id'=h.data::jsonb -> 'term_id'
                {later_filter}
          )
        ORDER BY h.id LIMIT 1
    """.replace('{doc_predicate}', doc_predicate).replace('{offer_predicate}', offer_predicate).replace('{history_filter}', history_filter).replace('{later_filter}', later_filter)
    statement = statement.replace('{revision_filter}', await platform_pg_messages.legacy_history_filter(session, 'rev.id'))
    row = (await session.execute(text(statement), {'token': token})).mappings().one_or_none()
    trading.require(row is not None, unavailable)
    share = json.loads(row['share'])
    classification, invoice = row['classification'], row['invoice_id']
    trading.require(
        row['company_id'] == row['offer_company']
        and web_core.document_in_scope(classification, invoice, row['offer_invoice'])
        and (not invoice or row['owned_invoice'] is not None)
        and row['status'] in ('verified', 'unverified')
        and share.get('link_revision') == [row['document_revision'], row['offer_revision']]
        and share['sha256'] == row['sha256'] and share['company_id'] == row['company_id']
        and share['classification'] == classification and share['invoice_id'] == invoice,
        unavailable,
    )

    def read():
        data = trading.safe(root, row['path']).read_bytes()
        trading.require(trading.sha(data) == row['sha256'], unavailable)
        return row['name'], data

    return await run_in_threadpool(read)


async def set_document_share(session, root, term_id, document_id, payload):
    """Set the term-scoped share selection, retaining existing links on repeat."""
    from platform_pg_card_edit import _lock_card

    trading.require(set(payload) == {'selected'} and type(payload['selected']) is bool, 'Нужна отметка selected')
    trading.require(type(document_id) is int and -(2**63) <= document_id < 2**63, 'documents id required')
    trading.require(type(term_id) is int and -(2**63) <= term_id < 2**63, 'terms id required')
    params = {'term_id': term_id, 'document_id': document_id}
    found = await session.scalar(text('SELECT id FROM documents WHERE id=:document_id'), params)
    trading.require(found is not None, f'documents {document_id} not found')
    trading.require(await _lock_card(session, term_id, active=None) is not None, f'terms {term_id} not found')

    document = (await session.execute(text("""
        SELECT d.name, d.path, d.sha256, d.company_id, d.status,
               COALESCE(dc.classification,'legacy') AS classification, dc.invoice_id,
               owned_invoice.id AS owned_invoice, o.company_id AS offer_company,
               io.invoice_id AS offer_invoice,
               (SELECT MAX(id) FROM history
                WHERE entity='document' AND entity_id=d.id AND action IN ('classification', 'invoice_relink')) AS document_revision,
               (SELECT MAX(id) FROM history
                WHERE entity='offer' AND entity_id=o.id AND action IN ('invoice_relink', 'invoice_to_company')) AS offer_revision
        FROM documents d
        LEFT JOIN document_classification dc ON dc.document_id=d.id
        LEFT JOIN invoices owned_invoice ON owned_invoice.id=dc.invoice_id AND owned_invoice.company_id=d.company_id
        JOIN terms t ON t.id=:term_id
        JOIN offers o ON o.id=t.offer_id
        LEFT JOIN invoice_offers io ON io.offer_id=o.id
        WHERE d.id=:document_id FOR NO KEY UPDATE OF d
    """), params)).mappings().one_or_none()
    trading.require(document is not None, f'documents {document_id} not found')
    last = (await session.execute(text("""
        SELECT action,data FROM history WHERE entity='document_share' AND entity_id=:document_id
        AND data::jsonb -> 'term_id'=to_jsonb(CAST(:term_id AS bigint)) ORDER BY id DESC LIMIT 1
    """), params)).mappings().one_or_none()
    selected = payload['selected']
    state = json.loads(last['data']) if last and last['action'] == 'enable' else None
    base = None
    if selected:
        base = web_core.optional_public_base()
        classification, invoice = document['classification'], document['invoice_id']
        allowed = (document['company_id'] == document['offer_company']
                   and web_core.document_in_scope(classification, invoice, document['offer_invoice'])
                   and (not invoice or document['owned_invoice'] is not None)
                   and document['status'] in ('verified', 'unverified'))
        trading.require(allowed and await run_in_threadpool(web_core.document_file_intact, root, document),
                        'Для отправки нужен целый документ, связанный с предложением, без конфликта')
        revision = [document['document_revision'], document['offer_revision']]
        if not state:
            state = {'term_id': term_id, 'token': secrets.token_urlsafe(32), 'sha256': document['sha256'],
                     'company_id': document['company_id'], 'classification': classification,
                     'invoice_id': invoice, 'link_revision': revision}
            await _share_history(session, document_id, 'enable', state)
        trading.require(state.get('link_revision') == revision,
                        'Связь документа изменилась; снимите отметку и выберите заново')
    elif state:
        await _share_history(session, document_id, 'disable', {'term_id': term_id})
    return {**params, 'selected': selected,
            'url': base + '/public/documents/' + state['token'] if selected and base else None}


async def _share_history(session, document_id, action, data):
    await session.execute(text("""
        INSERT INTO history(entity,entity_id,action,data,at)
        VALUES ('document_share',:id,:action,:data,:at)
    """), {'id': document_id, 'action': action, 'data': trading.canonical(data), 'at': trading.now()})


async def lock_document(session, document_id):
    """Acquire company then document locks before changing a document."""
    trading.require(type(document_id) is int, 'documents id required')
    trading.require(-(2**63) <= document_id < 2**63, f'documents {document_id} not found')
    locked_company = await session.scalar(text("""
        SELECT c.id FROM companies c JOIN documents d ON d.company_id=c.id
        WHERE d.id=:id FOR NO KEY UPDATE OF c
    """), {'id': document_id})
    trading.require(locked_company is not None, f'documents {document_id} not found')
    doc = (await session.execute(text("""
        SELECT d.status, d.path, d.sha256, d.message_id, dc.classification, dc.invoice_id
        FROM documents d LEFT JOIN document_classification dc ON dc.document_id=d.id
        WHERE d.id=:id FOR NO KEY UPDATE OF d
    """), {'id': document_id})).mappings().one()
    await platform_pg_messages._require_legacy_message(session, doc['message_id'])
    return locked_company, doc

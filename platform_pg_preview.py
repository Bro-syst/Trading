"""Read-only client preview for selected PostgreSQL cards."""
import json

from sqlalchemy import text

import platform_pg_card_search
import platform_pg_messages
import trading
import web_core as core


async def selected_documents(session, term_id, document_ids):
    """Read active selections for the documents applicable to one term."""
    if not document_ids:
        return []
    history_filter = await platform_pg_messages.legacy_history_filter(session, 'h.id')
    revision_filter = await platform_pg_messages.legacy_history_filter(session, 'rev.id')
    return (await session.execute(text("""
        SELECT d.id, d.sha256, d.company_id, latest.data,
            (SELECT MAX(rev.id) FROM history rev WHERE rev.entity='document' AND rev.entity_id=d.id
              AND rev.action IN ('classification','invoice_relink') {revision_filter}) AS document_revision,
            (SELECT MAX(rev.id) FROM history rev WHERE rev.entity='offer' AND rev.entity_id=t.offer_id
              AND rev.action IN ('invoice_relink','invoice_to_company') {revision_filter}) AS offer_revision,
            (SELECT id FROM invoices WHERE id=dc.invoice_id
              AND company_id=d.company_id) AS owned_invoice
        FROM documents d JOIN terms t ON t.id=:term_id
        LEFT JOIN document_classification dc ON dc.document_id=d.id
        JOIN LATERAL (
            SELECT h.action,h.data FROM history h
            WHERE h.entity='document_share' AND h.entity_id=d.id AND
              h.data::jsonb -> 'term_id'=to_jsonb(t.id) {history_filter}
            ORDER BY h.id DESC LIMIT 1
        ) latest ON latest.action='enable'
        WHERE d.id=ANY(:document_ids)
    """.replace('{history_filter}', history_filter).replace('{revision_filter}', revision_filter)),
        {'term_id': term_id, 'document_ids': document_ids})).mappings().all()


def document_links(docs, selected):
    """Compose links from active selections and check their stored revisions."""
    docs = {document['id']: document for document in docs}
    states = {}
    for row in selected:
        doc = docs[row['id']]
        state = json.loads(row['data'])
        trading.require(
            state.get('link_revision') == [row['document_revision'], row['offer_revision']]
            and doc['intact'] and doc['status'] in ('verified', 'unverified')
            and (not doc['invoice_id'] or row['owned_invoice'] is not None)
            and state['sha256'] == row['sha256'] and state['company_id'] == row['company_id']
            and state['classification'] == doc['classification'] and state['invoice_id'] == doc['invoice_id'],
            'Отмеченный файл недоступен или изменил связь; снимите отметку и проверьте файл',
        )
        states[row['id']] = state
    if not states:
        return '', []
    base = core.optional_public_base()
    if not base:
        return '', [core.SHARE_ADDRESS_WARNING]
    lines = []
    for document_id, doc in docs.items():
        if document_id in states:
            label = 'Счёт' if doc['classification'] == 'invoice' else 'Документ'
            lines.append(f"{label}: {doc['name']} — {base}/public/documents/{states[document_id]['token']}")
    return '\n' + '\n'.join(lines), []


async def common_preview(session, root, payload):
    date, ids, versions, revisions, comment_revisions = core.validate_common_preview(payload)
    found = await platform_pg_card_search.search(session, root, {'date': date})
    current = {card['term_id']: card for card in found['items']}
    pieces = []
    warnings = []
    for term_id in ids:
        card = core.preview_card(current, term_id, versions, revisions, comment_revisions)
        docs = card['documents']
        selected = await selected_documents(session, term_id, [doc['id'] for doc in docs])
        links, share_warnings = document_links(docs, selected)
        public = card['public_text']
        pieces.append(core.compose_client_text(public, card['client_comment']) + links)
        warnings.extend({'term_id': term_id, 'reason': warning} for warning in public['warnings'] + share_warnings)
    return {'text': '\n\n──────────────\n\n'.join(pieces), 'term_ids': ids, 'warnings': warnings}

"""Validation of imports on the PostgreSQL platform."""
import json

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

import agent_api
import platform_pg_companies
import platform_pg_messages
import trading as t


async def _row(session, table, identifier, columns):
    t.require(type(identifier) is int and -(2**63) <= identifier < 2**63, f'{table} id required')
    # Table and column names come exclusively from fixed module call sites.
    row = (await session.execute(
        text(f'SELECT {columns} FROM {table} WHERE id=:id'), {'id': identifier},
    )).mappings().one_or_none()
    t.require(row is not None, f'{table} {identifier} not found')
    return row


async def _validate_provenance(session, root, term, checked_messages):
    provenance = term.get('field_provenance', {})
    t.require(isinstance(provenance, dict), 'field_provenance must be an object')
    for field, evidence in provenance.items():
        t.require(field in term and field != 'field_provenance', 'provenance field must exist in terms')
        t.require(isinstance(evidence, dict) and set(evidence) <= {'message_id', 'quote'},
                  'invalid field provenance')
        identifier = evidence.get('message_id')
        t.require(type(identifier) is int and -(2**63) <= identifier < 2**63, 'message id required')
        if identifier not in checked_messages:
            source = await platform_pg_messages._message(session, identifier)
            # The agent's existing source reader verifies the immutable file and DB text.
            checked_messages[identifier] = await run_in_threadpool(agent_api.message_show, root, source)
        if 'quote' in evidence:
            quote = evidence['quote']
            t.require(isinstance(quote, str) and quote.strip() and quote in checked_messages[identifier]['text'],
                      'quote must be an exact substring of source')


async def _validate_request(session, message, request):
    t.require(isinstance(request, dict) and isinstance(request.get('text'), str)
              and request['text'].strip(), 'request text required')
    t.require(request.get('kind', 'request') in t.REQUEST_KINDS, 'invalid request kind')
    reply = message['reply_block_id']
    if reply is not None:
        t.require('kind' in request, 'reply items require explicit kind')
    block_id = request.get('block_id')
    if block_id is None:
        block_id = reply
    if reply is not None:
        t.require(block_id == reply, 'request block differs from reply block')
    if block_id is not None:
        block = await _row(session, 'blocks', block_id, 'chat_id, items')
        t.require(block['chat_id'] == message['chat_id'], 'block belongs to another chat')
    term_id = request.get('term_id')
    if term_id is not None:
        await _row(session, 'terms', term_id, 'id')
        if block_id is not None:
            t.require(term_id in {item['term_id'] for item in json.loads(block['items'])},
                      'term not in referenced block')


async def prepare_import(session, root, payload, *, lock=False):
    """Validate a preview or lock and prepare the same input for an import."""
    message = await platform_pg_messages._message(session, payload.get('message_id'), lock=lock)
    offers = payload.get('offers', [])
    requests = payload.get('requests', [])
    t.require(isinstance(offers, list) and isinstance(requests, list), 'offers and requests must be arrays')
    imported = await session.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM offers WHERE message_id=:id
            UNION ALL
            SELECT 1 FROM requests WHERE message_id=:id
        )
    """), {'id': message['id']})
    t.require(not imported, 'message already imported')
    reply = message['reply_block_id']
    if reply is not None:
        block = await _row(session, 'blocks', reply, 'chat_id')
        t.require(block['chat_id'] == message['chat_id'], 'reply block belongs to another chat')
    prepared = []
    checked_messages = {}
    for offer in offers:
        t.require(isinstance(offer, dict), 'offer must be object')
        terms = offer.get('terms')
        t.require(isinstance(terms, list) and terms, 'terms required')
        normalized = [t.normalize_term(term) for term in terms]
        t.require(offer.get('kind', 'offer') == 'offer', 'only offer items can enter offers')
        if reply is not None:
            t.require(offer.get('kind') == 'offer', 'reply offers require explicit kind')
        for term in normalized:
            await _validate_provenance(session, root, term, checked_messages)
        if 'invoice_id' in offer:
            t.require('company_id' in offer, 'invoice requires existing company_id')
            invoice = await _row(session, 'invoices', offer['invoice_id'], 'company_id')
            t.require(invoice['company_id'] == offer['company_id'], 'invoice belongs to another company')
            reason = offer.get('invoice_link_reason')
            t.require(isinstance(reason, str) and reason.strip(), 'explicit invoice link reason required')
        if 'company_id' in offer:
            await _row(session, 'companies', offer['company_id'], 'id')
        else:
            t.company_create_identity(offer)
        prepared.append((offer, normalized))
    for request in requests:
        await _validate_request(session, message, request)
    return message['id'], prepared, requests


async def preview(session, root, payload):
    t.require('preview' not in payload or payload['preview'] is True, 'preview must be true')
    _, offers, requests = await prepare_import(session, root, payload)
    return {'preview': True, 'offers': len(offers), 'terms': sum(len(terms) for _, terms in offers),
            'requests': len(requests)}


async def apply_import(session, root, payload):
    t.require('preview' not in payload or payload['preview'] is False, 'use import-preview for preview')
    message_id, offers, requests = await prepare_import(session, root, payload, lock=True)
    await platform_pg_companies.lock_verified_identities(session, (
        offer['company']['inn'] for offer, _ in offers
        if 'company_id' not in offer and offer['company'].get('inn_status') == 'verified'
    ))

    company_ids = []
    term_ids = []
    request_ids = []
    for offer, terms in offers:
        company_id = offer.get('company_id')
        if company_id is None:
            company = await platform_pg_companies.create(session, offer, record_create=False)
            company_id = company['company_id']
        company_ids.append(company_id)
        offer_id = await session.scalar(text("""
            INSERT INTO offers(company_id, message_id) VALUES (:company, :message) RETURNING id
        """), {'company': company_id, 'message': message_id})
        if 'invoice_id' in offer:
            invoice_id = offer['invoice_id']
            reason = offer['invoice_link_reason']
            await session.execute(text("""
                INSERT INTO invoice_offers(offer_id, invoice_id, reason) VALUES (:offer, :invoice, :reason)
            """), {'offer': offer_id, 'invoice': invoice_id, 'reason': reason})
            await _history(session, 'invoice', invoice_id, 'link_offer', {'offer_id': offer_id, 'reason': reason})
        for term in terms:
            term_id = await session.scalar(text("""
                INSERT INTO terms(offer_id, data) VALUES (:offer, :data) RETURNING id
            """), {'offer': offer_id, 'data': t.canonical(term)})
            term_ids.append(term_id)
            await _history(session, 'term', term_id, 'import', term)
    for request in requests:
        request_id = await session.scalar(text("""
            INSERT INTO requests(message_id, data) VALUES (:message, :data) RETURNING id
        """), {'message': message_id, 'data': t.canonical(request)})
        request_ids.append(request_id)
    return {'company_ids': company_ids, 'term_ids': term_ids, 'request_ids': request_ids}


async def _history(session, entity, identifier, action, data):
    await session.execute(text("""
        INSERT INTO history(entity, entity_id, action, data, at)
        VALUES (:entity, :id, :action, :data, :at)
    """), {'entity': entity, 'id': identifier, 'action': action, 'data': t.canonical(data), 'at': t.now()})

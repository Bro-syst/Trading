"""Legacy pricing and company VAT commands on PostgreSQL."""
import hmac
import json
import re

from sqlalchemy import text

import agent_api
import platform_pg_entity_versions
import trading as t


async def _history(session, entity, identifier, action, data):
    return await session.scalar(text("""
        INSERT INTO history(entity,entity_id,action,data,at)
        VALUES (:entity,:id,:action,:data,:at) RETURNING id
    """), {'entity': entity, 'id': identifier, 'action': action,
           'data': t.canonical(data), 'at': t.now()})


async def pricing(session, payload, *, check_versions=True):
    group = 'term_ids' in payload
    reason, source = payload.get('reason'), payload.get('source')
    if not check_versions:
        t.require(isinstance(reason, str) and reason.strip(), 'reason required')
        t.require(not (group and 'term_id' in payload), 'provide term_id or term_ids, not both')
    identifiers = payload.get('term_ids') if group else [payload.get('term_id')]
    t.require(isinstance(identifiers, list) and identifiers
              and all(type(value) is int and -(2**63) <= value < 2**63
                      and (not check_versions or value > 0) for value in identifiers)
              and len(identifiers) == len(set(identifiers)), 'distinct term_ids required')
    if not check_versions:
        t.require(isinstance(source, str) and source.strip(), 'pricing confirmation source required')
    expected = payload.get('expected_versions')
    if check_versions:
        t.require(isinstance(expected, dict) and set(expected) == {str(value) for value in identifiers}
                  and all(isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)
                          for value in expected.values()), 'expected versions required')
    await session.execute(text("""
        SELECT c.id FROM companies c WHERE EXISTS (
            SELECT FROM terms t JOIN offers o ON o.id=t.offer_id
            WHERE t.id=ANY(:ids) AND o.company_id=c.id
        ) ORDER BY c.id FOR NO KEY UPDATE
    """), {'ids': identifiers})
    terms = {row['id']: row for row in (await session.execute(text("""
        SELECT id,data,active FROM terms WHERE id=ANY(:ids) ORDER BY id FOR UPDATE
    """), {'ids': identifiers})).mappings()}
    for identifier in identifiers:
        t.require(identifier in terms, f'terms {identifier} not found')
    if check_versions:
        for identifier in identifiers:
            t.require(terms[identifier]['active'], 'inactive term')
            actual = await platform_pg_entity_versions.entity_version(session, 'term', identifier)
            if not hmac.compare_digest(expected[str(identifier)], actual):
                raise agent_api.Conflict('stale entity')
    t.require(not (group and 'term_id' in payload), 'provide term_id or term_ids, not both')
    t.require(isinstance(reason, str) and reason.strip(), 'reason required')
    t.require(isinstance(source, str) and source.strip(), 'pricing confirmation source required')
    markup = str(t.pricing_markup(payload, (json.loads(terms[value]['data']) for value in identifiers)))
    event = {'markup': markup, 'reason': reason, 'source': source}
    rule_id = await _history(session, 'pricing_rule', None, 'set', {'term_ids': identifiers, **event}) if group else None
    pricing_ids = []
    for identifier in identifiers:
        pricing_id = await session.scalar(text("""
            INSERT INTO pricing(term_id,markup,reason,recorded_at)
            VALUES (:id,:markup,:reason,:at) RETURNING id
        """), {'id': identifier, 'markup': markup, 'reason': reason, 'at': t.now()})
        await _history(session, 'pricing', pricing_id, 'set',
                       {'term_id': identifier, **event, 'pricing_rule_id': rule_id})
        pricing_ids.append(pricing_id)
    return {'pricing_rule_id': rule_id, 'pricing_ids': pricing_ids} if group else {'pricing_id': pricing_ids[0]}


async def company_vat(session, payload):
    identifier = payload.get('company_id')
    t.require(type(identifier) is int and -(2**63) <= identifier < 2**63, 'companies id required')
    company = await session.scalar(text('SELECT id FROM companies WHERE id=:id FOR NO KEY UPDATE'),
                                   {'id': identifier})
    t.require(company is not None, f'companies {identifier} not found')
    t.valid_date(payload.get('date'))
    t.require(all(isinstance(payload.get(key), str) and payload[key].strip()
                  for key in ('value', 'source', 'status')), 'value, source and status required')
    t.require(payload['status'] in ('unverified', 'user_confirmed', 'document_or_external', 'conflict'),
              'invalid VAT confirmation status')
    vat_id = await session.scalar(text("""
        INSERT INTO company_vat(company_id,value,source,date,status,recorded_at)
        VALUES (:company_id,:value,:source,:date,:status,:at) RETURNING id
    """), {**payload, 'at': t.now()})
    await _history(session, 'company_vat', vat_id, 'record', payload)
    return {'company_vat_id': vat_id}

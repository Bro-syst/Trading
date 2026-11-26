"""Registration and card metadata for PostgreSQL invoices."""
import json
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from platform_pg_documents import documents, lock_document
import platform_pg_messages
import platform_pg_legacy_visibility as visibility
import trading
import web_core


async def create(session, payload):
    reason = payload.get('reason')
    trading.require(isinstance(reason, str) and reason.strip(), 'reason required')
    company_id = payload.get('company_id')
    message_id = payload.get('message_id')
    for identifier in (company_id, message_id):
        trading.require(type(identifier) is int and -(2**63) <= identifier < 2**63, 'invalid invoice reference')
    await platform_pg_messages._require_legacy_message(session, message_id)
    params = {'company_id': company_id, 'message_id': message_id}
    references = await session.scalar(text("""
        SELECT 1 FROM companies, messages
        WHERE companies.id=:company_id AND messages.id=:message_id
        FOR KEY SHARE OF companies, messages
    """), params)
    trading.require(references is not None, 'invoice source and company required')
    data = trading.normalize_invoice_data(payload.get('data'))
    # In SQLite provenance on creation cannot belong to the not-yet-created invoice.
    trading.require(not data.get('field_provenance'), 'provenance document must belong to invoice')
    trading.validate_invoice_discrepancies(data)
    invoice_id = await session.scalar(text("""
        INSERT INTO invoices(company_id, message_id, data, created_at)
        VALUES (:company_id, :message_id, :data, :created_at)
        RETURNING id
    """), {**params, 'data': trading.canonical(data), 'created_at': trading.now()})
    await session.execute(text("""
        INSERT INTO history(entity,entity_id,action,data,at)
        VALUES ('invoice', :invoice_id, 'create', :data, :at)
    """), {'invoice_id': invoice_id, 'data': trading.canonical({**params, 'data': data, 'reason': reason}),
           'at': trading.now()})
    return {'invoice_id': invoice_id}


async def invoice_for_term(session, term_id):
    record = (await session.execute(text("""
        SELECT i.id, i.data FROM invoices i
        JOIN invoice_offers io ON io.invoice_id=i.id
        JOIN terms t ON t.offer_id=io.offer_id
        WHERE t.id=:term_id
    """), {'term_id': term_id})).mappings().one_or_none()
    return {'id': record['id'], **json.loads(record['data'])} if record else None


async def invoice_matches(session, invoice_id):
    trading.require(type(invoice_id) is int and -(2**63) <= invoice_id < 2**63, 'invoices id required')
    doc_predicate = await platform_pg_messages.legacy_message_filter(session, 'd.message_id')
    invoice_predicate = await platform_pg_messages.legacy_message_filter(session, 'i.message_id')
    invoice = (await session.execute(text("""
        SELECT i.data, i.company_id, i.message_id, c.inn,
               ARRAY(SELECT DISTINCT d.sha256 FROM documents d
                     JOIN document_classification dc ON dc.document_id=d.id
                     WHERE dc.invoice_id=i.id {doc_predicate}) AS hashes
        FROM invoices i JOIN companies c ON c.id=i.company_id
        WHERE i.id=:id
    """.replace('{doc_predicate}', doc_predicate)), {'id': invoice_id})).mappings().one_or_none()
    trading.require(invoice is not None, f'invoices {invoice_id} not found')
    await platform_pg_messages._require_legacy_message(session, invoice['message_id'])
    inn = invoice['inn'] if trading.valid_inn(invoice['inn']) else None
    candidates = (await session.execute(text("""
        SELECT i.id, i.data,
               ARRAY(SELECT DISTINCT d.sha256 FROM documents d
                     JOIN document_classification dc ON dc.document_id=d.id
                     WHERE dc.invoice_id=i.id {doc_predicate}) AS hashes
        FROM invoices i JOIN companies c ON c.id=i.company_id
        WHERE i.id<>:id {invoice_predicate} AND (i.company_id=:company_id OR c.inn=:inn)
          AND CASE WHEN EXISTS (SELECT 1 FROM invoice_offers io WHERE io.invoice_id=i.id)
                   THEN TRUE ELSE NOT EXISTS (
                       SELECT 1 FROM history h
                       WHERE h.entity='invoice' AND h.entity_id=i.id AND h.action='identified_as'
                         AND (
                            CAST(h.data AS jsonb)->'invoice_id'=to_jsonb(CAST(:id AS bigint))
                            OR (:id=1 AND CAST(h.data AS jsonb)->'invoice_id'=CAST('true' AS jsonb))
                            OR (:id=0 AND CAST(h.data AS jsonb)->'invoice_id'=CAST('false' AS jsonb))
                         )
                   ) END
        ORDER BY i.id
    """.replace('{doc_predicate}', doc_predicate).replace('{invoice_predicate}', invoice_predicate)),
        {'id': invoice_id, 'company_id': invoice['company_id'], 'inn': inn})).mappings().all()

    data = json.loads(invoice['data'])
    hashes = set(invoice['hashes'])
    result = []
    for candidate in candidates:
        reasons = web_core.invoice_match_reasons(data, json.loads(candidate['data']), hashes, set(candidate['hashes']))
        if reasons:
            result.append({'id': candidate['id'], 'reasons': reasons})
    return result


async def invoice_issues(session, root, invoice_id):
    open_filter = await platform_pg_messages.legacy_history_filter(session, 'h.id')
    resolve_filter = await platform_pg_messages.legacy_history_filter(session, 'resolved.id')
    rows = (await session.execute(text("""
        SELECT h.id, h.data FROM history h
        WHERE h.entity='document_issue' AND h.action='open' {open_filter}
          AND NOT EXISTS (
              SELECT 1 FROM history resolved
              WHERE resolved.entity='document_issue' AND resolved.action='resolve' AND resolved.entity_id=h.id
              {resolve_filter}
          )
        ORDER BY h.id
    """.replace('{open_filter}', open_filter).replace('{resolve_filter}', resolve_filter)))).mappings().all()
    hidden = await visibility.excluded(session)
    if hidden is not None:
        rows = [row for row in rows if row['id'] not in hidden['marked_history']]
    return await run_in_threadpool(web_core.invoice_issue_projection, root, invoice_id, rows)


async def invoice_state(session, root, invoice_id):
    """Build the SQLite-compatible hash within the caller's read snapshot."""
    invoice, docs, offers, issues, matches = await _invoice_details(session, root, invoice_id)
    links = [[offer['id'], offer['message_id'], offer['reason']] for offer in offers]
    return web_core.invoice_state_hash(invoice, docs, links, issues, matches)


async def invoice_show(session, root, invoice_id):
    invoice, docs, offers, issues, matches = await _invoice_details(session, root, invoice_id)
    history = (await session.execute(text("""
        SELECT * FROM history WHERE entity='invoice' AND entity_id=:id ORDER BY id
    """), {'id': invoice_id})).mappings()
    hidden = await visibility.excluded(session)
    return {
        'invoice': {'id': invoice['id'], 'company_id': invoice['company_id'],
                    'message_id': invoice['message_id'], **json.loads(invoice['data'])},
        'documents': docs, 'offers': [dict(offer) for offer in offers],
        'possible_invoice_matches': matches, 'issues': issues,
        'history': [dict(event) for event in history if visibility.history_visible(event, hidden)],
    }


async def _invoice_details(session, root, invoice_id):
    trading.require(type(invoice_id) is int and -(2**63) <= invoice_id < 2**63, 'invoices id required')
    invoice = (await session.execute(text("""
        SELECT id, company_id, message_id, data, created_at FROM invoices WHERE id=:id
    """), {'id': invoice_id})).mappings().one_or_none()
    trading.require(invoice is not None, f'invoices {invoice_id} not found')
    await platform_pg_messages._require_legacy_message(session, invoice['message_id'])
    docs = await documents(session, root, invoice['company_id'], invoice_id, False)
    predicate = await platform_pg_messages.legacy_message_filter(session, 'o.message_id')
    if await session.scalar(text('SELECT version FROM platform_schema_version')) >= 20:
        predicate += ' AND NOT EXISTS (SELECT 1 FROM s1_position p WHERE p.offer_id=o.id AND p.contract_version=4)'
    offers = (await session.execute(text("""
        SELECT o.id, o.message_id, io.reason FROM offers o
        JOIN invoice_offers io ON io.offer_id=o.id
        WHERE io.invoice_id=:id {predicate} ORDER BY o.id
    """.replace('{predicate}', predicate)), {'id': invoice_id})).mappings().all()
    issues = await invoice_issues(session, root, invoice_id)
    matches = await invoice_matches(session, invoice_id)
    return invoice, docs, offers, issues, matches


async def _validate_invoice_data(session, invoice, data):
    for field, evidence in data.get('field_provenance', {}).items():
        trading.require(field in data and field not in ('field_provenance', 'discrepancies')
                        and isinstance(evidence, dict) and set(evidence) == {'document_id', 'operator_text'}
                        and isinstance(evidence['operator_text'], str) and evidence['operator_text'].strip(),
                        'invalid invoice field provenance')
        document_id = evidence['document_id']
        trading.require(type(document_id) is int and -(2**63) <= document_id < 2**63,
                        'documents id required')
        link = (await session.execute(text("""
            SELECT d.company_id, d.message_id, dc.classification, dc.invoice_id
            FROM documents d LEFT JOIN document_classification dc ON dc.document_id=d.id
            WHERE d.id=:id
        """), {'id': document_id})).mappings().one_or_none()
        trading.require(link is not None, f'documents {document_id} not found')
        await platform_pg_messages._require_legacy_message(session, link['message_id'])
        trading.require(link['company_id'] == invoice['company_id'], 'provenance document company mismatch')
        trading.require(link['classification'] == 'invoice' and link['invoice_id'] == invoice['id'],
                        'provenance document must belong to invoice')
    trading.validate_invoice_discrepancies(data)


async def edit_manual_fields(session, term_id, payload):
    fields = web_core.validate_manual_invoice_fields(payload)
    invoice = (await session.execute(text("""
        SELECT i.* FROM invoices i JOIN invoice_offers io ON io.invoice_id=i.id
        JOIN terms t ON t.offer_id=io.offer_id WHERE t.id=:id
    """), {'id': term_id})).mappings().one_or_none()
    trading.require(invoice is not None, 'У предложения нет счёта')
    import platform_pg_sources_v1
    await session.execute(text('SELECT id FROM companies WHERE id=:id FOR NO KEY UPDATE'), {'id': invoice['company_id']})
    await platform_pg_sources_v1._lock(session, 's1:invoice:' + str(invoice['id']))
    invoice = (await session.execute(text('SELECT * FROM invoices WHERE id=:id FOR UPDATE'),
                                     {'id': invoice['id']})).mappings().one()
    await _require_legacy_invoice_write(session, invoice)
    direct = await session.scalar(text('SELECT 1 FROM s1_position WHERE term_id=:term'), {'term': term_id})
    if direct:
        import agent_api
        raise agent_api.Conflict('unsupported_position_version')
    before = json.loads(invoice['data'])
    changed, data = web_core.manual_invoice_field_changes(before, fields)
    if not changed:
        return False
    data = trading.normalize_invoice_data(data)
    await _validate_invoice_data(session, invoice, data)
    await session.execute(text("SELECT set_config('trading.position_v3_write','on',true)"))
    await session.execute(text('UPDATE invoices SET data=:data WHERE id=:id'),
                          {'id': invoice['id'], 'data': trading.canonical(data)})
    import platform_pg_positions
    await platform_pg_positions.propagate_shared_invoice(session, invoice['id'], before, data,
                                                          'Ручное изменение пользователем в карточке')
    await _history(session, 'invoice', invoice['id'], 'update', {
        'before': before, 'after': data, 'reason': 'Ручное изменение пользователем в карточке',
    })
    await _history(session, 'invoice', invoice['id'], 'manual_fields', {
        'fields': list(changed), 'source': 'пользователь',
    })
    return True


async def _legacy_link_write(session, offer_id, invoice_id):
    """Permit a legacy offer to change its own link to a shared invoice."""
    import platform_pg_sources_v1

    await platform_pg_sources_v1._lock(session, 's1:invoice:' + str(invoice_id))
    is_v3 = await session.scalar(text('SELECT 1 FROM s1_position WHERE offer_id=:offer'), {'offer': offer_id})
    if is_v3:
        return False
    v3_linked = await session.scalar(text('SELECT 1 FROM s1_position WHERE invoice_id=:invoice LIMIT 1'),
                                    {'invoice': invoice_id})
    current = await session.scalar(text("SELECT current_setting('trading.position_v3_write', true)"))
    if v3_linked and current != 'on':
        await session.execute(text("SELECT set_config('trading.position_v3_write','on',true)"))
        return True
    return False


async def change_offer_type(session, item, target):
    trading.require(target in ('company', 'invoice'), 'Выберите тип предложения')
    trading.require(item['offer_type'] != target, 'Тип предложения не изменился')
    term_id = item['term_id']
    offer = (await session.execute(text("""
        SELECT o.* FROM offers o JOIN terms t ON t.offer_id=o.id WHERE t.id=:term_id
    """), {'term_id': term_id})).mappings().one()
    if target == 'company':
        await _invoice_to_company(session, offer, term_id)
        return

    await _require_single_unsent_term(
        session, offer['id'], 'Нельзя изменить тип предложения с зафиксированной отправкой',
        'Для предложения с несколькими вариантами требуется отдельная проверка',
    )
    previous = await session.scalar(text("""
        SELECT data FROM history WHERE entity='offer' AND entity_id=:id
        AND action='invoice_to_company' ORDER BY id DESC LIMIT 1
    """), {'id': offer['id']})
    previous_id = json.loads(previous).get('previous_invoice_id') if previous else None
    reason, source = 'Исправление типа пользователем', 'Пользователь веб-кабинета'
    if previous_id is None:
        result = await create(session, {
            'company_id': offer['company_id'], 'message_id': offer['message_id'],
            'data': {}, 'reason': reason,
        })
        invoice_id = result['invoice_id']
    else:
        trading.require(type(previous_id) is int and -(2**63) <= previous_id < 2**63, 'invoices id required')
        company = await session.scalar(text('SELECT company_id FROM invoices WHERE id=:id'), {'id': previous_id})
        trading.require(company is not None, f'invoices {previous_id} not found')
        trading.require(company == offer['company_id'], 'Ранее связанный счёт относится к другой компании')
        invoice_id = previous_id
    restore_guard = await _legacy_link_write(session, offer['id'], invoice_id)
    await session.execute(text("""
        INSERT INTO invoice_offers (offer_id, invoice_id, reason) VALUES (:offer, :invoice, :reason)
    """), {'offer': offer['id'], 'invoice': invoice_id, 'reason': reason})
    if restore_guard:
        await session.execute(text("SELECT set_config('trading.position_v3_write','off',true)"))
    await _history(session, 'offer', offer['id'], 'company_to_invoice', {
        'invoice_id': invoice_id, 'restored_previous_invoice': previous_id is not None,
        'term_id': term_id, 'source': source,
    })


async def _require_single_unsent_term(session, offer_id, sent_error, terms_error):
    params = {'offer_id': offer_id}
    sent = await session.scalar(text("""
        SELECT EXISTS (SELECT 1 FROM sends s JOIN terms t ON t.id=s.term_id WHERE t.offer_id=:offer_id)
    """), params)
    trading.require(not sent, sent_error)
    count = await session.scalar(text('SELECT COUNT(*) FROM terms WHERE offer_id=:offer_id'), params)
    trading.require(count == 1, terms_error)


async def _invoice_to_company(
    session, offer, term_id, *, root=None, reason='Исправление типа пользователем',
    source='Пользователь веб-кабинета', source_condition=None, dismiss=None, issue_reason=None,
):
    previous = (await session.execute(text("""
        SELECT io.invoice_id, io.reason, i.data
        FROM invoice_offers io JOIN invoices i ON i.id=io.invoice_id WHERE io.offer_id=:id
    """), {'id': offer['id']})).mappings().one_or_none()
    trading.require(previous is not None, 'offer is not an invoice offer')
    await _require_single_unsent_term(
        session, offer['id'], 'cannot reclassify an offer with recorded sends',
        'reclassification requires exactly one term; applicability of invoice data is ambiguous',
    )
    dismiss = [] if dismiss is None else dismiss
    if dismiss:
        trading.require(all(-(2**63) <= issue < 2**63 for issue in dismiss),
                        'issue must be open and linked to the previous invoice')
        await session.execute(text('SELECT id FROM history WHERE id=ANY(:ids) ORDER BY id FOR UPDATE'),
                              {'ids': dismiss})
        current = await invoice_issues(session, root, previous['invoice_id'])
        trading.require(set(dismiss) <= {issue['id'] for issue in current},
                        'issue must be open and linked to the previous invoice')
        count = await session.scalar(text('SELECT count(*) FROM invoice_offers WHERE invoice_id=:id'),
                                     {'id': previous['invoice_id']})
        trading.require(count == 1, 'cannot dismiss an issue for an invoice shared by other offers')
    source_text = None
    if source_condition is not None:
        source_text = await session.scalar(text('SELECT text FROM messages WHERE id=:id'),
                                           {'id': offer['message_id']})
    invoice_data = json.loads(previous['data'])
    term_data = await session.scalar(text('SELECT data FROM terms WHERE id=:id'), {'id': term_id})
    before = json.loads(term_data)
    after, conflicts = trading.invoice_to_company_terms(before, invoice_data, source_condition, source_text)
    affected = (await session.execute(text("""
        SELECT id FROM blocks WHERE items::jsonb @> jsonb_build_array(jsonb_build_object('term_id', CAST(:id AS bigint)))
        ORDER BY id
    """), {'id': term_id})).scalars().all()
    await session.execute(text('UPDATE terms SET data=:data WHERE id=:id'),
                          {'id': term_id, 'data': trading.canonical(after)})
    restore_guard = await _legacy_link_write(session, offer['id'], previous['invoice_id'])
    await session.execute(text('DELETE FROM invoice_offers WHERE offer_id=:id'), {'id': offer['id']})
    if restore_guard:
        await session.execute(text("SELECT set_config('trading.position_v3_write','off',true)"))
    for issue_id in dismiss:
        await _history(session, 'document_issue', issue_id, 'resolve', {
            'document_id': None, 'disposition': 'not_applicable', 'reason': issue_reason,
            'source': source, 'offer_id': offer['id'], 'previous_invoice_id': previous['invoice_id'],
        })
    await _history(session, 'offer', offer['id'], 'invoice_to_company', {
        'previous_invoice_id': previous['invoice_id'], 'previous_link_reason': previous['reason'],
        'reason': reason, 'source': source, 'term_id': term_id, 'before': before, 'after': after,
        'invoice_data': invoice_data, 'source_condition': source_condition, 'affected_block_ids': affected,
        'dismissed_issue_ids': dismiss, 'conflicting_fields': conflicts,
    })
    await _history(session, 'invoice', previous['invoice_id'], 'offer_reclassified', {
        'offer_id': offer['id'], 'reason': reason, 'source': source,
    })
    return {'offer_id': offer['id'], 'term_id': term_id, 'previous_invoice_id': previous['invoice_id'],
            'offer_type': 'company', 'affected_block_ids': affected, 'invoice_retained': True}


async def _history(session, entity, entity_id, action, data):
    await session.execute(text("""
        INSERT INTO history (entity,entity_id,action,data,at) VALUES (:entity,:id,:action,:data,:at)
    """), {'entity': entity, 'id': entity_id, 'action': action, 'data': trading.canonical(data),
           'at': trading.now()})


async def _require_legacy_invoice_write(session, invoice):
    await platform_pg_messages._require_legacy_message(session, invoice['message_id'])
    version = await session.scalar(text('SELECT version FROM platform_schema_version'))
    if version >= 20 and await session.scalar(text("SELECT current_setting('trading.wa_position_write', true)")) != 'on':
        if await session.scalar(text('SELECT EXISTS(SELECT 1 FROM s1_position WHERE invoice_id=:id AND contract_version=4)'),
                                {'id': invoice['id']}):
            import agent_api
            raise agent_api.Conflict('unsupported_position_version')


async def _lock_invoice(session, invoice_id):
    trading.require(type(invoice_id) is int, 'invoices id required')
    trading.require(-(2**63) <= invoice_id < 2**63, f'invoices {invoice_id} not found')
    company_id = await session.scalar(text("""
        SELECT c.id FROM companies c JOIN invoices i ON i.company_id=c.id
        WHERE i.id=:id FOR NO KEY UPDATE OF c
    """), {'id': invoice_id})
    trading.require(company_id is not None, f'invoices {invoice_id} not found')
    invoice = (await session.execute(text('SELECT * FROM invoices WHERE id=:id FOR NO KEY UPDATE'),
                                     {'id': invoice_id})).mappings().one()
    await _require_legacy_invoice_write(session, invoice)
    return invoice


async def _require_version(session, entity, identifier, expected):
    import hmac
    import re
    import agent_api
    import platform_pg_entity_versions

    trading.require(isinstance(expected, str) and re.fullmatch(r'[0-9a-f]{64}', expected), 'expected version required')
    actual = await platform_pg_entity_versions.entity_version(session, entity, identifier)
    if not hmac.compare_digest(expected, actual):
        raise agent_api.Conflict('stale entity')


async def agent_update(session, payload, *, check_version=True):
    import agent_api

    reason = payload.get('reason')
    if not check_version:
        trading.require(isinstance(reason, str) and reason.strip(), 'reason required')
    identifier = payload.get('invoice_id')
    import platform_pg_sources_v1
    await session.execute(text("""SELECT c.id FROM companies c JOIN invoices i ON i.company_id=c.id
        WHERE i.id=:id FOR NO KEY UPDATE OF c"""), {'id': identifier})
    await platform_pg_sources_v1._lock(session, 's1:invoice:' + str(identifier))
    invoice = await _lock_invoice(session, identifier)
    if check_version:
        await _require_version(session, 'invoice', identifier, payload.get('expected_version'))
    before = json.loads(invoice['data'])
    raw_data = payload.get('data')
    if check_version:
        raw_data = agent_api.merge_invoice_patch(before, raw_data)
    trading.require(isinstance(reason, str) and reason.strip(), 'reason required')
    data = trading.normalize_invoice_data(raw_data)
    await _validate_invoice_data(session, invoice, data)
    has_legacy = await session.scalar(text("""SELECT 1 FROM invoice_offers io
        LEFT JOIN s1_position p ON p.offer_id=io.offer_id
        WHERE io.invoice_id=:invoice AND p.offer_id IS NULL LIMIT 1"""), {'invoice': identifier})
    if has_legacy:
        await session.execute(text("SELECT set_config('trading.position_v3_write','on',true)"))
    await session.execute(text('UPDATE invoices SET data=:data WHERE id=:id'),
                          {'id': identifier, 'data': trading.canonical(data)})
    if has_legacy:
        import platform_pg_positions
        await platform_pg_positions.propagate_shared_invoice(session, identifier, before, data, reason)
    await _history(session, 'invoice', identifier, 'update', {'before': before, 'after': data, 'reason': reason})
    return {'invoice_id': identifier}


async def _target_invoice_company(session, identifier):
    trading.require(type(identifier) is int, 'invoices id required')
    trading.require(-(2**63) <= identifier < 2**63, f'invoices {identifier} not found')
    invoice = (await session.execute(text('SELECT * FROM invoices WHERE id=:id'), {'id': identifier})).mappings().one_or_none()
    trading.require(invoice is not None, f'invoices {identifier} not found')
    await _require_legacy_invoice_write(session, invoice)
    return invoice['company_id']


async def _offer_for_version(session, payload, *, check_version=True):
    from platform_pg_card_edit import _lock_card

    term_id = payload.get('term_id')
    trading.require(type(term_id) is int, 'terms id required')
    trading.require(-(2**63) <= term_id < 2**63, f'terms {term_id} not found')
    company = await _lock_card(session, term_id, active=None)
    trading.require(company is not None, f'terms {term_id} not found')
    offer = (await session.execute(text("""
        SELECT o.* FROM offers o JOIN terms t ON t.offer_id=o.id WHERE t.id=:id
    """), {'id': term_id})).mappings().one()
    if check_version:
        await _require_version(session, 'offer', offer['id'], payload.get('expected_version'))
    return offer, term_id


def _reason_and_source(payload):
    reason, source = payload.get('reason'), payload.get('source')
    trading.require(isinstance(reason, str) and reason.strip() and isinstance(source, str) and source.strip(),
                    'reason and source required')
    return reason, source


async def agent_link_offer(session, payload, *, check_version=True):
    offer, _ = await _offer_for_version(session, payload, check_version=check_version)
    identifier, invoice_id = offer['id'], payload.get('invoice_id')
    company = await _target_invoice_company(session, invoice_id)
    sent = await session.scalar(text("""
        SELECT EXISTS (SELECT 1 FROM sends s JOIN terms t ON t.id=s.term_id WHERE t.offer_id=:id)
    """), {'id': identifier})
    trading.require(not sent, 'cannot relink an offer with recorded sends')
    trading.require(company == offer['company_id'], 'invoice belongs to another company')
    reason, source = _reason_and_source(payload)
    prior = await session.scalar(text('SELECT invoice_id FROM invoice_offers WHERE offer_id=:id'), {'id': identifier})
    trading.require(prior is not None, 'offer is not an invoice offer')
    trading.require(prior != invoice_id, 'offer already linked to invoice')
    count = await session.scalar(text('SELECT count(*) FROM invoice_offers WHERE invoice_id=:invoice'), {'invoice': prior})
    trading.require(count == 1, 'relink requires the old invoice to have exactly one offer')
    restore_guard = await _legacy_link_write(session, identifier, invoice_id)
    await session.execute(text('UPDATE invoice_offers SET invoice_id=:invoice,reason=:reason WHERE offer_id=:id'),
                          {'id': identifier, 'invoice': invoice_id, 'reason': reason})
    if restore_guard:
        await session.execute(text("SELECT set_config('trading.position_v3_write','off',true)"))
    await _history(session, 'offer', identifier, 'invoice_relink', {
        'previous_invoice_id': prior, 'invoice_id': invoice_id, 'reason': reason, 'source': source,
    })
    await _history(session, 'invoice', prior, 'identified_as', {
        'invoice_id': invoice_id, 'reason': reason, 'source': source,
    })
    return {'offer_id': identifier, 'previous_invoice_id': prior, 'invoice_id': invoice_id}


async def agent_link_document(session, payload, *, check_version=True):
    document_id, invoice_id = payload.get('document_id'), payload.get('invoice_id')
    locked_company, doc = await lock_document(session, document_id)
    if check_version:
        await _require_version(session, 'document', document_id, payload.get('expected_version'))
    company = await _target_invoice_company(session, invoice_id)
    trading.require(locked_company == company, 'invoice belongs to another company')
    sent = await session.scalar(text('SELECT EXISTS (SELECT 1 FROM sends WHERE document_id=:id)'), {'id': document_id})
    trading.require(not sent, 'cannot relink a document with recorded sends')
    prior = doc['invoice_id']
    trading.require(doc['classification'] == 'invoice' and prior != invoice_id, 'document must belong to another invoice')
    old_invoice = (await session.execute(text('SELECT * FROM invoices WHERE id=:id'), {'id': prior})).mappings().one_or_none()
    trading.require(old_invoice is not None, f'invoices {prior} not found')
    await _require_legacy_invoice_write(session, old_invoice)
    provenance = json.loads(old_invoice['data']).get('field_provenance', {})
    trading.require(not any(isinstance(evidence, dict) and evidence.get('document_id') == document_id
                           for evidence in provenance.values()), 'update old invoice provenance before relinking document')
    reason, source = _reason_and_source(payload)
    await session.execute(text('UPDATE document_classification SET invoice_id=:invoice WHERE document_id=:id'),
                          {'id': document_id, 'invoice': invoice_id})
    await session.execute(text("UPDATE documents SET status='unverified' WHERE id=:id"), {'id': document_id})
    await _history(session, 'document', document_id, 'invoice_relink', {
        'previous_invoice_id': prior, 'invoice_id': invoice_id, 'previous_status': doc['status'],
        'reason': reason, 'source': source,
    })
    return {'document_id': document_id, 'previous_invoice_id': prior, 'invoice_id': invoice_id, 'status': 'unverified'}


async def agent_invoice_to_company(session, root, payload, *, check_version=True):
    offer, term_id = await _offer_for_version(session, payload, check_version=check_version)
    reason, source = _reason_and_source(payload)
    dismiss, issue_reason = payload.get('dismiss_issue_ids', []), payload.get('issue_reason')
    trading.require(isinstance(dismiss, list) and all(type(issue_id) is int for issue_id in dismiss)
                    and len(dismiss) == len(set(dismiss)), 'invalid issue ids')
    trading.require(not dismiss or isinstance(issue_reason, str) and issue_reason.strip(), 'issue reason required')
    return await _invoice_to_company(
        session, offer, term_id, root=root, reason=reason, source=source,
        source_condition=payload.get('source_condition'), dismiss=dismiss, issue_reason=issue_reason,
    )


async def review(session, root, payload):
    reason = payload.get('reason')
    trading.require(isinstance(reason, str) and reason.strip(), 'reason required')
    identifier = payload.get('invoice_id')
    await _lock_invoice(session, identifier)
    source = payload.get('source')
    trading.require(isinstance(source, str) and source.strip(), 'review source required')
    state = await invoice_state(session, root, identifier)
    await _history(session, 'invoice', identifier, 'review', {'state_hash': state, 'source': source, 'reason': reason})
    return {'invoice_id': identifier, 'state_hash': state}

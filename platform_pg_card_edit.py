"""Transactional edits for the supported sections of a PostgreSQL card."""
import json
import agent_api

from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

import platform_pg_card_search
import platform_pg_invoices
import platform_pg_lifecycle
from platform_pg_legacy_visibility import wa_schema
import trading as t
import web_core as core


CARD_SECTIONS = {'source_rate', 'markup', 'client_fields', 'request_type', 'vat_condition', 'classification', 'client_comment', 'review', 'company', 'company_vat', 'invoice', 'offer_type'}


class UnsupportedPositionVersion(agent_api.Conflict, ValueError):
    pass


async def save_card(session, root, term_id, payload):
    t.require(session.in_transaction(), 'Сохранение карточки требует транзакцию записи')
    changes = core.validate_card_save(term_id, payload, CARD_SECTIONS)
    company_id = await _lock_card(session, term_id)
    item = await _current_card(session, root, payload['date'], term_id) if company_id is not None else None
    core.require_card_revisions(item, payload)

    if 'source_rate' in changes:
        item = await _edit_source_rate(session, root, item, changes['source_rate'])
    if 'company' in changes:
        item = await _edit_company(session, root, item, changes['company'])
    if 'company_vat' in changes:
        value = changes['company_vat']
        t.require(isinstance(value, str) and value in core.VAT_VALUES, 'Неверный НДС компании')
        await _history(session, 'company', company_id, 'manual_vat', {
            'value': value, 'date': item['date'], 'source': 'пользователь',
        })
        item = await _current_card(session, root, item['date'], term_id)
    if 'markup' in changes:
        item = await _edit_markup(session, root, item, changes['markup'])
    invoice_fields = 'invoice' in changes
    target = changes.get('offer_type')
    if invoice_fields and target == 'company' and item['offer_type'] == 'invoice':
        await platform_pg_invoices.edit_manual_fields(session, term_id, changes['invoice'])
    if 'offer_type' in changes:
        await platform_pg_invoices.change_offer_type(session, item, target)
        item = await _current_card(session, root, item['date'], term_id)
    if invoice_fields and not (target == 'company' and item['offer_type'] == 'company'):
        if await platform_pg_invoices.edit_manual_fields(session, term_id, changes['invoice']):
            item = await _current_card(session, root, item['date'], term_id)
    if 'client_fields' in changes:
        fields = changes['client_fields']
        t.require(isinstance(fields, dict), 'Неверные изменяемые поля')
        fields = core.normalize_client_field_changes(dict(fields))
        item = await _edit_fields(session, root, item, fields)
    if 'request_type' in changes:
        item = await _edit_request_type(session, root, item, core.validate_request_type(changes['request_type']))
    if 'vat_condition' in changes:
        value = changes['vat_condition']
        t.require(isinstance(value, str) and value in core.VAT_VALUES, 'Неверное условие НДС')
        item = await _edit_vat(session, root, item, value)
    if 'classification' in changes:
        classification = changes['classification']
        t.require(isinstance(classification, dict) and
                  set(classification) == {'groups', 'color', 'groups_changed', 'color_changed'},
                  'Неверные поля классификации')
        item = await _edit_classification(session, root, item, classification)
    if 'client_comment' in changes:
        item = await _edit_comment(session, root, item, changes['client_comment'])
    if 'review' in changes:
        item = await _edit_review(session, root, item, changes['review'])
    core.validate_calculated_card_price(item, changes)
    return {'item': item}


async def save_public_text(session, root, term_id, payload):
    t.require(session.in_transaction(), 'Сохранение карточки требует транзакцию записи')
    core.validate_public_text_save(term_id, payload)
    company_id = await _lock_card(session, term_id)
    current = await _current_card(session, root, payload['date'], term_id) if company_id is not None else None
    core.require_public_text_revision(current, payload)
    data = core.public_text_entry(current, payload)
    await _history(session, 'public_text', term_id, 'save', data)
    source = await session.scalar(text('SELECT text FROM messages WHERE id=:id'), {'id': current['message_id']})
    latest = await platform_pg_card_search.public_text(session, current, source)
    return {'term_id': term_id, 'version': current['version'], **latest}


async def offer_lifecycle(session, root, term_id, payload):
    t.require(session.in_transaction(), 'Операция требует транзакцию записи')
    core.validate_offer_lifecycle(term_id, payload)
    active = payload['action'] == 'withdraw'
    company_id = await _lock_card(session, term_id, active=active)
    current = None
    if company_id is not None:
        if active:
            current = await _current_card(session, root, payload['date'], term_id)
        else:
            withdrawn = await platform_pg_lifecycle.withdrawn_offers(session, payload['date'])
            current = next((item for item in withdrawn['items'] if item['term_id'] == term_id), None)
    core.require_offer_lifecycle_revision(current, payload)
    if not active:
        t.require(current['reopenable'], 'replaced term cannot be reopened')
    await session.execute(text('UPDATE terms SET active=:active WHERE id=:id'),
                          {'active': int(not active), 'id': term_id})
    event = ({'new_term_id': None, 'reason': payload['reason']} if active else
             {'reason': payload['reason'], 'source': 'Пользователь веб-кабинета'})
    await _history(session, 'term', term_id, payload['action'], event)
    return {'active': not active, 'term_id': term_id}


async def _lock_card(session, term_id, *, active=True):
    # Acquire before composing the version. At READ COMMITTED a waiting writer
    # sees the previous writer's newly inserted history even for fields-only edits.
    # Serialize updates for cards that share company and invoice data, in company
    # then term order. NO KEY UPDATE is compatible with the FK checks in import.
    if not -(2**63) <= term_id < 2**63:
        return None
    params = {'id': term_id}
    predicate = ''
    if active is not None:
        predicate = ' AND t.active=:active'
        params['active'] = int(active)
    company_id = await session.scalar(text("""
        SELECT c.id FROM terms t JOIN offers o ON o.id=t.offer_id JOIN companies c ON c.id=o.company_id
        WHERE t.id=:id""" + predicate + ' FOR NO KEY UPDATE OF c'), params)
    locked = await session.scalar(text('SELECT t.id FROM terms t WHERE t.id=:id' + predicate + ' FOR UPDATE'),
                                  params) if company_id is not None else None
    if locked is not None and await wa_schema(session):
        import platform_pg_messages
        message_id = await session.scalar(text('SELECT o.message_id FROM offers o JOIN terms t ON t.offer_id=o.id WHERE t.id=:id'), {'id': term_id})
        await platform_pg_messages._require_legacy_message(session, message_id)
    if locked is not None and await session.scalar(text('SELECT 1 FROM s1_position WHERE term_id=:id'), {'id': term_id}):
        raise UnsupportedPositionVersion('Изменение позиции этой версией не поддерживается')
    return company_id if locked is not None else None


async def _current_card(session, root, date, term_id):
    found = await platform_pg_card_search.search(session, root, {'date': date})
    return next((item for item in found['items'] if item['term_id'] == term_id), None)


async def _history(session, entity, term_id, action, data):
    await session.execute(text("""
        INSERT INTO history (entity,entity_id,action,data,at) VALUES (:entity,:id,:action,:data,:at)
    """), {'entity': entity, 'id': term_id, 'action': action, 'data': t.canonical(data), 'at': t.now()})


async def _public_prior(session, card):
    revision = card['public_text']['revision']
    if revision is None:
        return {}
    rows = (await session.execute(text("""
        SELECT id,data FROM history WHERE entity='public_text' AND entity_id=:id AND action='save'
        AND id<=:revision
    """), {'id': card['term_id'], 'revision': revision})).mappings()
    known = {row['id']: row for row in rows}
    if revision not in known:
        return {}
    return core.public_text_origin_projection(revision, json.loads(known[revision]['data']), known.get)


async def _edit_source_rate(session, root, item, rate):
    term_id = item['term_id']
    previous = item['terms']
    updated = core.source_rate_update(previous, rate)
    if updated == previous:
        return item
    sent = await session.scalar(text('SELECT 1 FROM sends WHERE term_id=:id LIMIT 1'), {'id': term_id})
    t.require(sent is None, 'Ставку ранее отправленного предложения нельзя менять; требуется новый вариант')
    await session.execute(text('UPDATE terms SET data=:data WHERE id=:id'),
                          {'data': t.canonical(updated), 'id': term_id})
    await _history(session, 'term', term_id, 'source_rate_edit', {
        'before': previous, 'after': updated, 'source': 'пользователь',
    })
    return await _current_card(session, root, item['date'], term_id)


async def _edit_markup(session, root, item, markup):
    t.require(isinstance(markup, str) and markup.strip(), 'Укажите наценку числом')
    t.require(item['terms'].get('rate') is not None, 'Для наценки сначала нужна ставка источника')
    value = str(t.pricing_markup({'markup': markup}, (item['terms'],)))
    term_id = item['term_id']
    reason = 'Ручное изменение наценки'
    pricing_id = await session.scalar(text("""
        INSERT INTO pricing(term_id,markup,reason,recorded_at) VALUES (:id,:markup,:reason,:at)
        RETURNING id
    """), {'id': term_id, 'markup': value, 'reason': reason, 'at': t.now()})
    await _history(session, 'pricing', pricing_id, 'set', {
        'term_id': term_id, 'markup': value, 'reason': reason,
        'source': 'Пользователь веб-кабинета', 'pricing_rule_id': None,
    })
    return await _current_card(session, root, item['date'], term_id)


async def _edit_fields(session, root, item, fields):
    before = item['client_fields']
    after = {**before, **fields}
    if before == after:
        return item
    term_id, date = item['term_id'], item['date']
    public = item['public_text']
    await _history(session, 'client_fields', term_id, 'edit', {
        'date': date, 'before': before, 'after': after, 'changes': fields, 'source': 'пользователь',
    })
    updated = await _current_card(session, root, date, term_id)
    if public['revision'] is not None and not public['stale']:
        source = await session.scalar(text('SELECT text FROM messages WHERE id=:id'), {'id': item['message_id']})
        old_auto, _ = core.render_public_projection(item, source)
        new_auto, _ = core.render_public_projection(updated, source)
        prior = await _public_prior(session, item)
        revision = core.client_field_text_revision(item, fields, old_auto, new_auto, prior, updated['version'])
        if revision is not None:
            await _history(session, 'public_text', term_id, 'save', revision)
            updated = await _current_card(session, root, date, term_id)
    return updated


async def _edit_request_type(session, root, item, value):
    # An internal mark of the card: it neither changes nor stales the text that is sent to clients.
    if value == item['request_type']:
        return item
    await _history(session, 'request_type', item['term_id'], 'set', core.request_type_event(item, value))
    return await _current_card(session, root, item['date'], item['term_id'])


async def _edit_vat(session, root, item, value):
    term_id, date = item['term_id'], item['date']
    public = item['public_text']
    prior = await _public_prior(session, item) if public['revision'] is not None and not public['stale'] else {}
    replacement, added_line, auto_fields = core.vat_text_replacement(public, value, prior)
    term, classification = core.vat_classification_update(item['terms'], value)
    await session.execute(text('UPDATE terms SET data=:data WHERE id=:id'),
                          {'data': t.canonical(term), 'id': term_id})
    await _history(session, 'term', term_id, 'classification', classification)
    updated = await _current_card(session, root, date, term_id)
    if replacement is not None:
        await _history(session, 'public_text', term_id, 'save', {
            'version': updated['version'], 'text': replacement, 'reason': 'vat_classification',
            'previous_revision': public['revision'], 'added_line': added_line, 'auto_fields': auto_fields,
        })
        updated = await _current_card(session, root, date, term_id)
    return updated


async def _edit_classification(session, root, item, classification, *, allowed=None):
    term_id, date = item['term_id'], item['date']
    fields = {'date': date, **classification}
    if allowed is None:
        allowed = await run_in_threadpool(core.validate_term_classification, fields)
    public = item['public_text']
    replacement = core.classification_text_replacement(public, fields)
    term, audit = core.term_classification_update(item['terms'], fields, allowed)
    if audit is None:
        return item
    await session.execute(text('UPDATE terms SET data=:data WHERE id=:id'),
                          {'data': t.canonical(term), 'id': term_id})
    await _history(session, 'term', term_id, 'classification', audit)
    updated = await _current_card(session, root, date, term_id)
    if replacement is not None:
        t.require(isinstance(replacement, str) and bool(replacement.strip()) and len(replacement) <= 20000,
                  'Нужен непустой текст до 20000 символов')
        prior = await _public_prior(session, item)
        await _history(session, 'public_text', term_id, 'save', {
            'version': updated['version'], 'text': replacement,
            **core.classification_text_origin(public, fields, prior),
        })
        updated = await _current_card(session, root, date, term_id)
    return updated


async def _edit_comment(session, root, item, value):
    core.validate_client_comment_text(value)
    value = value if value.strip() else ''
    if value == item['client_comment']['text']:
        return item
    await _history(session, 'client_comment', item['term_id'], 'save', {
        'date': item['date'], 'version': item['version'], 'text': value,
        'previous_revision': item['client_comment']['revision'],
    })
    return await _current_card(session, root, item['date'], item['term_id'])


async def _edit_review(session, root, item, accepted):
    core.validate_review_choice(accepted)
    await _history(session, 'offer_review', item['term_id'], 'accept' if accepted else 'revoke', {
        'date': item['date'], 'state_hash': item['version'], 'accepted': accepted, 'source': 'user',
    })
    return await _current_card(session, root, item['date'], item['term_id'])


async def _edit_company(session, root, item, changes):
    details = core.validate_card_company(changes)
    company_id = item['company_id']
    old = (await session.execute(text("""
        SELECT id,name,inn,inn_status FROM companies WHERE id=:id
    """), {'id': company_id})).mappings().one()
    if old['name'] == details['name'] and (old['inn'] or None) == details['inn']:
        return item

    name, inn = details['name'], details['inn']
    status = 'unverified' if inn else 'missing'
    await session.execute(text("""
        UPDATE companies SET inn=:inn,inn_status=:status WHERE id=:id
    """), {'id': company_id, 'inn': inn, 'status': status})
    identity_changed = old['inn'] != inn or old['inn_status'] != status
    if identity_changed:
        await _invalidate_company_documents(session, company_id)
    await _history(session, 'company', company_id, 'identity_decision', {
        'before': dict(old), 'inn': inn, 'inn_status': status, 'reason': 'Ручное изменение компании пользователем',
        'confirmation_kind': 'unspecified', 'confirmation_source': None,
    })
    if old['name'] != name:
        await session.execute(text('UPDATE companies SET name=:name WHERE id=:id'), {'id': company_id, 'name': name})
        if not identity_changed:
            await _invalidate_company_documents(session, company_id)
    await _history(session, 'company', company_id, 'manual_details', {
        'before': dict(old), 'after': details, 'source': 'пользователь',
    })
    return await _current_card(session, root, item['date'], item['term_id'])


async def _invalidate_company_documents(session, company_id):
    affected = (await session.execute(text("""
        UPDATE documents SET status='unverified' WHERE company_id=:id AND status='verified' RETURNING id
    """), {'id': company_id})).scalars().all()
    for document_id in sorted(affected):
        await _history(session, 'document', document_id, 'identity_changed', {
            'previous_status': 'verified', 'company_id': company_id,
        })

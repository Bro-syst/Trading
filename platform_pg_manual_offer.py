"""Create an operator-entered PostgreSQL offer in one transaction."""
import json

from sqlalchemy import text

import platform_pg_card_edit
import platform_pg_companies
import platform_pg_import
import platform_pg_invoices
import platform_pg_messages
import trading as t
import web_core as core


async def create(session, root, payload, saved):
    t.require(session.in_transaction(), 'Создание предложения требует транзакцию записи')
    operation = core.manual_offer_operation(payload)
    key = 'web_manual_offer:' + operation
    digest = t.sha(t.canonical(payload).encode())
    await session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))'), {'key': key})
    previous = (await session.execute(text('SELECT payload_hash,result FROM operations WHERE key=:key'),
                                      {'key': key})).mappings().one_or_none()
    if previous:
        t.require(previous['payload_hash'] == digest, 'Идентификатор операции уже использован с другими данными')
        result = json.loads(previous['result'])
        item = await platform_pg_card_edit._current_card(session, root, payload['date'], result['term_id'])
        return {**result, 'item': item, 'duplicate': True}

    day, chat_id = payload['date'], payload['chat_id']
    core.validate_manual_offer_source(day, chat_id)
    chat = await session.scalar(text('SELECT id FROM chats WHERE id=:id FOR UPDATE'),
                                {'id': chat_id}) if chat_id < 2**63 else None
    t.require(chat is not None, f'chats {chat_id} not found')
    core.validate_manual_offer_fields(payload)

    source, provided = core.manual_offer_source(payload['source_text'])
    message = await platform_pg_messages.ingest(session, root, {
        'chat_id': chat_id, 'date': day, 'text': source, 'source_heading': 'Ручное создание пользователем',
    }, saved)
    message_id = message['message_id']
    await platform_pg_card_edit._history(session, 'message', message_id, 'manual_entry', {
        'source': 'пользователь', 'original_text_provided': provided, 'source_chat_id': chat_id,
    })
    company = payload['company']
    company_id = company['id']
    if company_id is not None:
        t.require(type(company_id) is int and company_id > 0, 'Неверная выбранная компания')
        found = (await session.execute(text('SELECT name,inn FROM companies WHERE id=:id FOR NO KEY UPDATE'),
                                       {'id': company_id})).mappings().one_or_none() if company_id < 2**63 else None
        t.require(found is not None, f'companies {company_id} not found')
        t.require(found['name'] == company['name'].strip() and (found['inn'] or None) == company['inn'],
                  'Данные выбранной компании изменились; выберите её заново')
    else:
        found = await platform_pg_companies.create(session, {
            'company': {'name': company['name'].strip(), 'inn': company['inn'],
                        'inn_status': 'unverified' if company['inn'] else 'missing'},
            'source': 'ручной ввод пользователя',
        })
        company_id = found['company_id']

    invoice_id = None
    reason = 'Счёт указан пользователем при ручном создании'
    if payload['invoice'] is not None:
        invoice = await platform_pg_invoices.create(session, {
            'company_id': company_id, 'message_id': message_id, 'reason': reason,
            'data': {name: value for name, value in payload['invoice'].items() if value is not None},
        })
        invoice_id = invoice['invoice_id']
    offer = {'company_id': company_id, 'terms': [
        {'category': payload['fields']['subject'] or 'не указано', 'scope_confirmed': False, 'review': True},
    ]}
    if invoice_id is not None:
        offer.update(invoice_id=invoice_id, invoice_link_reason=reason)
    imported = await platform_pg_import.apply_import(session, root, {'message_id': message_id, 'offers': [offer]})
    term_id = imported['term_ids'][0]
    item = await platform_pg_card_edit._current_card(session, root, day, term_id)
    updated = await platform_pg_card_edit.save_card(session, root, term_id, core.manual_card_save_payload(item, payload))
    result = {'message_id': message_id, 'term_id': term_id, 'invoice_id': invoice_id}
    await session.execute(text('INSERT INTO operations(key,payload_hash,result) VALUES (:key,:digest,:result)'),
                          {'key': key, 'digest': digest, 'result': t.canonical(result)})
    return {**result, 'item': updated['item'], 'duplicate': False}

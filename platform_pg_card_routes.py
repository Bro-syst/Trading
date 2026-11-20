"""SQLite-compatible standalone card write routes."""
from starlette.concurrency import run_in_threadpool

import platform_pg_card_edit as edits
import platform_pg_invoices as invoices
import trading as t
import web_core as core


async def _current(session, root, term_id, date, version, error):
    company = await edits._lock_card(session, term_id)
    item = await edits._current_card(session, root, date, term_id) if company is not None else None
    t.require(item is not None and item['version'] == version, error)
    return item


async def offer_type(session, root, term_id, payload):
    t.require(set(payload) == {'date', 'version', 'offer_type'}, 'Неверные поля типа предложения')
    date, target = payload['date'], payload['offer_type']
    t.valid_date(date)
    t.require(target in ('company', 'invoice'), 'Выберите тип предложения')
    item = await _current(session, root, term_id, date, payload['version'], 'Данные изменились; обновите карточку')
    await invoices.change_offer_type(session, item, target)
    return {'item': await edits._current_card(session, root, date, term_id)}


async def invoice(session, root, term_id, payload):
    t.require(set(payload) == {'date', 'version', 'fields'}, 'Неверные поля счёта')
    date = payload['date']
    t.valid_date(date)
    t.require(type(term_id) is int and term_id > 0 and isinstance(payload['version'], str), 'Нужна версия предложения')
    fields = core.validate_manual_invoice_fields(payload['fields'])
    item = await _current(session, root, term_id, date, payload['version'],
                          'Данные изменились или предложение снято; обновите список')
    changed = await invoices.edit_manual_fields(session, term_id, fields)
    return {'item': await edits._current_card(session, root, date, term_id) if changed else item}


async def review(session, root, term_id, payload):
    t.require(set(payload) == {'date', 'version', 'accepted', 'revision'}, 'Неверные поля решения')
    t.require(payload['revision'] is None or type(payload['revision']) is int, 'Нужна ревизия решения')
    date, version, accepted = (payload[key] for key in ('date', 'version', 'accepted'))
    t.valid_date(date)
    core.validate_review_choice(accepted)
    t.require(isinstance(version, str), 'Данные изменились; обновите карточку')
    item = await _current(session, root, term_id, date, version, 'Данные изменились; обновите карточку')
    t.require(item['operator_review']['revision'] == payload['revision'], 'Решение изменилось; обновите карточку')
    await edits._edit_review(session, root, item, accepted)
    return {'term_id': term_id, 'date': date, 'accepted': accepted, 'version': version}


async def vat(session, root, term_id, payload):
    t.require(set(payload) == {'date', 'version', 'vat_condition'}, 'Неверные поля условия НДС')
    date, version, value = (payload[key] for key in ('date', 'version', 'vat_condition'))
    t.valid_date(date)
    t.require(isinstance(version, str), 'Нужна версия предложения')
    t.require(isinstance(value, str) and value in core.VAT_VALUES, 'Неверное условие НДС')
    item = await _current(session, root, term_id, date, version,
                          'Данные изменились или предложение снято; обновите список')
    return {'item': await edits._edit_vat(session, root, item, value)}


async def client_fields(session, root, term_id, payload):
    t.require(set(payload) == {'date', 'version', 'revision', 'fields'}, 'Неверные поля изменения')
    date, version, revision = (payload[key] for key in ('date', 'version', 'revision'))
    t.valid_date(date)
    t.require(type(term_id) is int and term_id > 0 and isinstance(version, str)
              and (revision is None or type(revision) is int), 'Нужны версия и редакция')
    fields = core.normalize_client_field_changes(payload['fields'])
    item = await _current(session, root, term_id, date, version,
                          'Данные изменились или предложение снято; обновите список')
    t.require(item['public_text']['revision'] == revision, 'Текст изменился; обновите список')
    return {'item': await edits._edit_fields(session, root, item, fields)}


async def classification(session, root, term_id, payload):
    t.require(set(payload) == {'date', 'version', 'groups', 'color', 'color_changed', 'groups_changed'},
              'Неверные поля классификации')
    allowed = await run_in_threadpool(core.validate_term_classification, payload)
    t.require(isinstance(payload['version'], str), 'Нужна версия предложения')
    item = await _current(session, root, term_id, payload['date'], payload['version'],
                          'Данные изменились или предложение снято; обновите список')
    changes = {key: payload[key] for key in ('groups', 'color', 'color_changed', 'groups_changed')}
    return {'item': await edits._edit_classification(session, root, item, changes, allowed=allowed)}


async def comment(session, root, term_id, payload):
    t.require(set(payload) == {'date', 'version', 'revision', 'text'}, 'Неверные поля комментария')
    date, version, revision = (payload[key] for key in ('date', 'version', 'revision'))
    t.valid_date(date)
    t.require(type(term_id) is int and term_id > 0, 'Неверный вариант')
    core.validate_client_comment_text(payload['text'])
    t.require(isinstance(version, str) and (revision is None or type(revision) is int), 'Нужны версия и редакция')
    item = await _current(session, root, term_id, date, version,
                          'Данные изменились или предложение снято; обновите список')
    t.require(item['client_comment']['revision'] == revision, 'Комментарий изменился; обновите список')
    updated = await edits._edit_comment(session, root, item, payload['text'])
    return {'term_id': term_id, 'version': item['version'], **updated['client_comment']}


ROUTES = {
    'offer-type': offer_type,
    'invoice': invoice,
    'review': review,
    'vat-classification': vat,
    'client-fields': client_fields,
    'classification': classification,
    'client-comment': comment,
}

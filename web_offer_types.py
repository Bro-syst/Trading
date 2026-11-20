"""Explicit user correction of offer type, retaining original records."""
import json
import trading as t
import web_core as core


def change_offer_type(db, root, term_id, payload):
    t.require(db.in_transaction, 'Изменение типа требует транзакцию')
    t.require(set(payload) == {'date', 'version', 'offer_type'}, 'Неверные поля типа предложения')
    t.valid_date(payload['date'])
    target = payload['offer_type']
    t.require(target in ('company', 'invoice'), 'Выберите тип предложения')
    t.require(db.execute('PRAGMA user_version').fetchone()[0] == 3, 'Для смены типа нужна версия базы 3')
    item = next((x for x in core.search(db, root, {'date': payload['date']})['items'] if x['term_id'] == term_id), None)
    t.require(item is not None and item['version'] == payload['version'], 'Данные изменились; обновите карточку')
    t.require(item['offer_type'] != target, 'Тип предложения не изменился')
    term = t.row(db, 'terms', term_id)
    offer = t.row(db, 'offers', term['offer_id'])
    if target == 'company':
        t.execute(db, root, 'invoice-offer-to-company', {
            'term_id': term_id, 'reason': 'Исправление типа пользователем', 'source': 'Пользователь веб-кабинета'})
    else:
        t.require(not db.execute('SELECT 1 FROM sends s JOIN terms t ON t.id=s.term_id WHERE t.offer_id=? LIMIT 1', (offer['id'],)).fetchone(), 'Нельзя изменить тип предложения с зафиксированной отправкой')
        t.require(db.execute('SELECT count(*) FROM terms WHERE offer_id=?', (offer['id'],)).fetchone()[0] == 1, 'Для предложения с несколькими вариантами требуется отдельная проверка')
        previous = db.execute("SELECT data FROM history WHERE entity='offer' AND entity_id=? AND action='invoice_to_company' ORDER BY id DESC LIMIT 1", (offer['id'],)).fetchone()
        previous_id = json.loads(previous['data']).get('previous_invoice_id') if previous else None
        if previous_id is not None:
            invoice = t.row(db, 'invoices', previous_id)
            t.require(invoice['company_id'] == offer['company_id'], 'Ранее связанный счёт относится к другой компании')
            invoice_id = invoice['id']
        else:
            invoice_id = t.execute(db, root, 'invoice-create', {'company_id': offer['company_id'], 'message_id': offer['message_id'], 'data': {}, 'reason': 'Исправление типа пользователем'})['invoice_id']
        db.execute('INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES(?,?,?)', (offer['id'], invoice_id, 'Исправление типа пользователем'))
        t.hist(db, 'offer', offer['id'], 'company_to_invoice', {'invoice_id': invoice_id, 'restored_previous_invoice': previous_id is not None, 'term_id': term_id, 'source': 'Пользователь веб-кабинета'})
    updated = next(x for x in core.search(db, root, {'date': payload['date']})['items'] if x['term_id'] == term_id)
    return {'item': updated}

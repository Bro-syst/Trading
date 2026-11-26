"""One-statement MVCC projection of a deal's offer source."""
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation, localcontext

from sqlalchemy import text

import web_core
import platform_pg_messages

SQL = text('''
    SELECT t.id AS term_id,t.data AS term_data,t.active,
           successor.id AS replaced_by, o.company_id,o.message_id,
           c.name AS company_name,c.inn, m.date AS offer_date,
           ch.id AS chat_id,ch.name AS chat_name, platform.data AS platform_data,
           fields.data AS fields_data, price.id AS price_id, price.markup, price.reason AS price_reason,
           price_event.data AS price_event, invoice.data AS invoice_data
    FROM terms t JOIN offers o ON o.id=t.offer_id
    JOIN companies c ON c.id=o.company_id JOIN messages m ON m.id=o.message_id
    JOIN chats ch ON ch.id=m.chat_id
    LEFT JOIN LATERAL (SELECT id FROM terms WHERE previous_id=t.id ORDER BY id DESC LIMIT 1) successor ON true
    LEFT JOIN LATERAL (SELECT data FROM history WHERE entity='chat' AND entity_id=ch.id AND action='platform' ORDER BY id DESC LIMIT 1) platform ON true
    LEFT JOIN LATERAL (SELECT data FROM history WHERE entity='client_fields' AND entity_id=t.id AND action='edit' ORDER BY id DESC LIMIT 1) fields ON true
    LEFT JOIN LATERAL (SELECT id,markup,reason FROM pricing WHERE term_id=t.id
        AND NOT EXISTS (SELECT 1 FROM s1_position p WHERE p.term_id=t.id
                        AND p.snapshot::jsonb -> 'card' -> 'terms' -> 'markup_pp' = 'null'::jsonb)
        ORDER BY id DESC LIMIT 1) price ON true
    LEFT JOIN LATERAL (SELECT data FROM history WHERE entity='pricing' AND entity_id=price.id AND action='set' ORDER BY id DESC LIMIT 1) price_event ON true
    LEFT JOIN invoice_offers io ON io.offer_id=o.id LEFT JOIN invoices invoice ON invoice.id=io.invoice_id
    WHERE t.id=:id
''')


def _loads(s):
    return json.loads(s, parse_float=Decimal, parse_int=Decimal) if s is not None else {}


def _json(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return '{' + ','.join(json.dumps(k, ensure_ascii=False) + ':' + _json(v) for k,v in sorted(value.items())) + '}'
    if isinstance(value, list):
        return '[' + ','.join(_json(v) for v in value) + ']'
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _decimal(value, *, nonnegative=False):
    if value is None or isinstance(value, (bool, dict, list)):
        return None
    if not re.fullmatch(r'-?[0-9]+(?:\.[0-9]+)?', str(value)):
        return None
    try:
        n = Decimal(str(value))
        if not n.is_finite() or (nonnegative and n < 0):
            return None
        s = format(n, 'f')
        if not re.fullmatch(r'-?[0-9]{1,12}(?:\.[0-9]{1,6})?', s):
            return None
        return s[1:] if nonnegative and s.startswith('-') else s
    except InvalidOperation:
        return None


def _value(value):
    return None if value is None else value if isinstance(value, str) else _json(value)


def _pair(term, invoice):
    def candidate(obj):
        amount = _decimal(obj.get('amount'), nonnegative=True)
        currency = obj.get('currency')
        if not isinstance(currency, str) or not currency.strip() or len(currency) > 32:
            currency = None
        return amount, currency
    a, b = candidate(term), candidate(invoice)
    if invoice and web_core.amount_conflict(invoice):
        return None, None
    # Invalid known values cannot be treated as absent when considering the
    # other source: their equivalence cannot safely be established.
    for obj, pair in ((term, a), (invoice, b)):
        if any(obj.get(key) is not None and pair[i] is None for i, key in enumerate(('amount', 'currency'))):
            return None, None
    if a[0] is not None and b[0] is not None and Decimal(a[0]) != Decimal(b[0]):
        return None, None
    if a[1] and b[1] and a[1].strip().casefold() != b[1].strip().casefold():
        return None, None
    return a if all(x is not None for x in a) else b if all(x is not None for x in b) else (None, None)


def project(row):
    term = _loads(row['term_data'])
    invoice = _loads(row['invoice_data'])
    fields = _loads(row['fields_data']).get('after', {})
    platform = _loads(row['platform_data']).get('platform')
    rate = term.get('rate')
    source_percent = _decimal(rate) if term.get('rate_unit') in ('%', 'percent') else None
    price = {'markup': row['markup'], 'reason': row['price_reason']} if row['price_id'] is not None else None
    # Preserve all input digits when the existing projection adds Decimal values.
    try:
        with localcontext() as context:
            context.prec = max(28, len(str(rate)) + len(str(row['markup'])) + 2)
            projection = web_core.price_projection(price, row['price_event'], term, fields)
        sale = projection['final_rate']
    except (InvalidOperation, ValueError, TypeError):
        sale = fields.get('final_rate')
        projection = {'pricing_source': None}
    price_conflict = any(isinstance(x, str) and 'применимост' in x.casefold() and 'цен' in x.casefold() for x in (invoice.get('discrepancies') or []))
    sale_percent = (
        _decimal(sale)
        if not price_conflict and ('final_rate' in fields or term.get('rate_unit') in ('%', 'percent'))
        else None
    )
    raw = {'subject': fields['subject'] if 'subject' in fields else (term.get('category') if term.get('category') is not None else invoice.get('subject')),
           'delivery': fields.get('delivery', term.get('duration_text') if term.get('duration_text') is not None else ({k: term[k] for k in ('duration', 'duration_max', 'duration_unit', 'duration_day_type') if k in term} or None)),
           'conditions': term.get('conditions'), 'restrictions': term.get('restrictions'), 'vat': term.get('vat')}
    details = {k: v if isinstance(v, str) else None for k, v in raw.items()}
    warnings = []
    if any(v is not None and not isinstance(v, str) for v in raw.values()) or term.get('payment') is not None:
        warnings.append('unrepresentable_conditions')
    if term.get('review') or not term.get('scope_confirmed', False):
        warnings.append('unconfirmed_conditions')
    amount, currency = _pair(term, invoice)
    provenance = _value(term.get('field_provenance', {}).get('rate')) if isinstance(term.get('field_provenance'), dict) else None
    snapshot = {'term_id': row['term_id'], 'message_id': row['message_id'], 'offer_date': row['offer_date'],
                'company_id': row['company_id'], 'company_name': row['company_name'], 'inn': row['inn'],
                'source_chat': {'id': row['chat_id'], 'name': row['chat_name'], 'platform': platform},
                'source_rate': {'value': _value(rate), 'unit': _value(term.get('rate_unit')), 'basis': _value(term.get('rate_basis')), 'text': _value(term.get('rate_text')), 'provenance': provenance},
                'client_rate': {'value': _value(sale), 'unit': '%' if sale_percent is not None else None, 'basis': None, 'text': None, 'provenance': 'user' if 'final_rate' in fields else _value(projection.get('pricing_source'))},
                'amount': amount, 'currency': currency, 'details': details,
                'raw_details': {k: _json(v) if v is not None else None for k,v in raw.items()}, 'warnings': warnings}
    result = {'term_id': row['term_id'], 'message_id': row['message_id'], 'active': bool(row['active']),
              'replaced_by': row['replaced_by'], 'snapshot': snapshot,
              'suggested_source_percent': source_percent, 'suggested_sale_percent': sale_percent}
    canonical = _json({'format': 'deal-source-v1', 'source': result})
    result['version'] = hashlib.sha256(canonical.encode()).hexdigest()
    return result


async def read(session, term_id):
    predicate = await platform_pg_messages.legacy_message_filter(session, 'm.id')
    predicate += await platform_pg_messages.legacy_term_filter(session, 't.id')
    sql = str(SQL).replace('WHERE t.id=:id', 'WHERE t.id=:id' + predicate)
    successor_filter = await platform_pg_messages.legacy_message_filter(session, 'm2.id')
    successor_filter += await platform_pg_messages.legacy_term_filter(session, 't2.id')
    if successor_filter:
        sql = sql.replace(
            'SELECT id FROM terms WHERE previous_id=t.id ORDER BY id DESC LIMIT 1',
            'SELECT t2.id FROM terms t2 JOIN offers o2 ON o2.id=t2.offer_id '
            'JOIN messages m2 ON m2.id=o2.message_id WHERE t2.previous_id=t.id '
            + successor_filter + ' ORDER BY t2.id DESC LIMIT 1')
    statement = text(sql)
    row = (await session.execute(statement, {'id': term_id})).mappings().one_or_none()
    return None if row is None else project(row)


async def visible(session, term_id):
    predicate = await platform_pg_messages.legacy_message_filter(session, 'm.id')
    predicate += await platform_pg_messages.legacy_term_filter(session, 't.id')
    return bool(await session.scalar(text('''SELECT 1 FROM terms t JOIN offers o ON o.id=t.offer_id
        JOIN messages m ON m.id=o.message_id WHERE t.id=:id''' + predicate), {'id': term_id}))

"""Read-only, lossless projection of legacy offer variants for v3 comparison."""
import base64
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import os
import re

from sqlalchemy import text

import platform_pg_sources_v1 as sources
import platform_pg_messages
import trading
import web_http


_ROWS = '''SELECT t.id AS term_id,t.offer_id,t.data,t.active,c.name,c.inn,
    m.id AS message_id,m.chat_id,m.date,i.data AS invoice_data,fields.data AS fields_data
    FROM terms t JOIN offers o ON o.id=t.offer_id JOIN companies c ON c.id=o.company_id
    JOIN messages m ON m.id=o.message_id
    LEFT JOIN invoice_offers io ON io.offer_id=o.id LEFT JOIN invoices i ON i.id=io.invoice_id
    LEFT JOIN LATERAL (SELECT data FROM history WHERE entity='client_fields' AND entity_id=t.id
        AND action='edit' ORDER BY id DESC LIMIT 1) fields ON true
    WHERE m.chat_id=:chat'''


def _status_inn(value):
    if value is None or not value.strip(): return 'missing'
    return 'present' if re.fullmatch(r'(?:[0-9]{10}|[0-9]{12})', value) else 'invalid_format'


def _status_rate(value):
    if value is None or not value.strip(): return 'missing'
    try:
        number = Decimal(value.replace(',', '.'))
        return 'valid' if number.is_finite() and number >= 0 else 'invalid_format'
    except (InvalidOperation, ValueError): return 'invalid_format'


def _projection(row):
    term = json.loads(row['data'], parse_float=str, parse_int=str)
    invoice = json.loads(row['invoice_data'], parse_float=str, parse_int=str) if row['invoice_data'] is not None else None
    fields = json.loads(row['fields_data']).get('after', {}) if row['fields_data'] is not None else {}
    rate = term.get('rate')
    trading.require(rate is None or isinstance(rate, str), 'invalid historical rate')
    number = invoice.get('number') if invoice is not None else None
    subject = fields.get('subject') if 'subject' in fields else (invoice.get('subject') if invoice is not None else term.get('category'))
    trading.require(all(value is None or isinstance(value, str) for value in (row['name'], row['inn'], number, subject)), 'invalid historical projection')
    trading.valid_date(row['date'])
    item = {'ref': {'term_id': row['term_id'], 'offer_id': row['offer_id'], 'message_id': row['message_id']},
        'chat_id': row['chat_id'], 'date': row['date'], 'state': 'active' if row['active'] else 'inactive',
        'card_type': 'invoice' if invoice is not None else 'company', 'company_name': row['name'], 'inn': row['inn'],
        'inn_status': _status_inn(row['inn']), 'invoice_number': number, 'subject': subject,
        'source_rate': rate, 'source_rate_status': _status_rate(rate)}
    item['revision'] = hashlib.sha256(sources.canonical(item).encode('utf-8')).hexdigest()
    return item


def _cursor(scope, value=None):
    key = os.environ.get('AGENT_API_KEY', '').encode('ascii')
    if value is None: return None
    if isinstance(value, tuple):
        raw = sources.canonical(list(value)).encode('ascii')
        signature = hmac.new(key, scope + b'\0' + raw, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(raw + signature).decode('ascii')
    try:
        encoded = base64.b64decode(value, altchars=b'-_', validate=True)
        raw, signature = encoded[:-32], encoded[-32:]
        if not hmac.compare_digest(signature, hmac.new(key, scope + b'\0' + raw, hashlib.sha256).digest()): raise ValueError()
        result = json.loads(raw)
        if not isinstance(result, list) or len(result) != 2 or type(result[1]) is not int or result[1] <= 0: raise ValueError()
        if date.fromisoformat(result[0]).isoformat() != result[0]: raise ValueError()
        return result[0], result[1]
    except (TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError('invalid cursor') from None


async def find(session, payload):
    sources._object(payload, ('schema_version', 'chat_id', 'filter'))
    trading.require(type(payload['schema_version']) is int and payload['schema_version'] == 3
        and type(payload['chat_id']) is int and 0 < payload['chat_id'] < 2**63, 'invalid request')
    exists = await session.scalar(text('SELECT 1 FROM chats WHERE id=:chat'), {'chat': payload['chat_id']})
    trading.require(exists is not None, 'chat unavailable')
    filt = payload['filter']; trading.require(isinstance(filt, dict), 'invalid filter')
    params = {'chat': payload['chat_id']}
    query = _ROWS + await platform_pg_messages.legacy_message_filter(session, 'm.id')
    query += await platform_pg_messages.legacy_term_filter(session, 't.id')
    cursor, scope, limit, query_text = None, None, 1, None
    if filt.get('kind') == 'by_term':
        sources._object(filt, ('kind','term_id'))
        trading.require(type(filt['term_id']) is int and 0 < filt['term_id'] < 2**63, 'invalid term')
        query += ' AND t.id=:term ORDER BY t.id'; params['term'] = filt['term_id']
    elif filt.get('kind') == 'by_text':
        sources._object(filt, ('kind','from','to','q','cursor','limit'))
        trading.valid_date(filt['from']); trading.valid_date(filt['to'])
        start, end = date.fromisoformat(filt['from']), date.fromisoformat(filt['to'])
        trading.require(0 <= (end-start).days <= 30, 'invalid date range')
        trading.require(isinstance(filt['q'], str) and len(filt['q']) <= 256 and filt['q'].strip(), 'invalid search')
        trading.require(type(filt['limit']) is int and 1 <= filt['limit'] <= 100, 'invalid limit')
        trading.require(filt['cursor'] is None or isinstance(filt['cursor'], str) and 1 <= len(filt['cursor']) <= 1024, 'invalid cursor')
        query_text = filt['q'].strip().casefold(); limit = filt['limit']
        instance = await session.scalar(text('SELECT instance_ref FROM platform_instance'))
        scope = sources.canonical([str(instance), payload['chat_id'], filt['from'], filt['to'], query_text, limit]).encode('utf-8')
        cursor = _cursor(scope, filt['cursor'])
        params.update({'start': filt['from'], 'end': filt['to']})
        query += ' AND m.date>=:start AND m.date<=:end'
        if cursor:
            query += ' AND (m.date<:cursor_date OR (m.date=:cursor_date AND t.id<:cursor_id))'
            params.update({'cursor_date': cursor[0], 'cursor_id': cursor[1]})
        query += ' ORDER BY m.date DESC,t.id DESC'
    else: raise ValueError('invalid filter')
    result = await session.stream(text(query), params)
    items, next_cursor, size = [], None, 512
    try:
        async for row in result.mappings():
            item = _projection(row)
            if query_text is not None:
                fields = [item['company_name'], item['invoice_number']]
                if item['inn_status'] == 'present': fields.append(item['inn'])
                if not any(query_text in value.casefold() for value in fields if value is not None): continue
            item_size = len(web_http.encode_json_response(item)) + 2
            if len(items) == limit or size + item_size > 1000000:
                if not items: raise sources.ResultTooLarge('candidate exceeds transport limit')
                next_cursor = _cursor(scope, (items[-1]['date'], items[-1]['ref']['term_id']))
                break
            items.append(item); size += item_size
    finally:
        await result.close()
    return {'schema_version': 3, 'items': items, 'next_cursor': next_cursor}

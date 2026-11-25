"""Plain-text export of the requests of one day, split into incoming and outgoing payments.

A request belongs to the day of the earliest message of its task. The day is a half-open UTC
interval chosen by the browser (its local calendar day), the same convention as the chat counters.
Only local drafts are read; nothing is sent anywhere and nothing is written.
"""
import datetime as dt
import json

REQUEST_TYPES = ('receive_payment', 'send_payment')
DEFAULT_REQUEST_TYPE = 'receive_payment'
SECTIONS = (('receive_payment', 'ПОСТУПЛЕНИЯ (получить оплату)'), ('send_payment', 'СПИСАНИЯ (отправить оплату)'))
KINDS = {'company': 'Компания', 'invoice': 'Счёт'}
STATUSES = {
    'draft': 'черновик', 'needs_review': 'нужна проверка', 'ready': 'готова', 'checked': 'проверена',
    'deferred': 'отложена', 'submitting': 'отправляется', 'saved': 'отправлена на сервер',
    'partial': 'отправлена частично', 'unknown': 'результат отправки неизвестен', 'error': 'ошибка',
    'already_accounted': 'уже учтена',
}
COLORS = {'green': 'зелёный', 'yellow': 'жёлтый'}


def request_type(draft):
    """The operator's choice; a draft without one is the default «Получить оплату»."""
    value = draft.get('request_type')
    return value if value in REQUEST_TYPES else DEFAULT_REQUEST_TYPE


def parse_interval(start, end, offset):
    """Validated [start, end) in UTC and the browser offset in minutes east of UTC."""
    try:
        first = dt.datetime.fromisoformat(start.replace('Z', '+00:00'))
        last = dt.datetime.fromisoformat(end.replace('Z', '+00:00'))
        minutes = int(offset)
    except (AttributeError, TypeError, ValueError):
        raise ValueError('invalid interval')
    if first.tzinfo is None or last.tzinfo is None or not first < last or last - first > dt.timedelta(hours=26):
        raise ValueError('invalid interval')
    if str(minutes) != str(offset).strip() or not -840 <= minutes <= 840:
        raise ValueError('invalid offset')
    return first.astimezone(dt.timezone.utc), last.astimezone(dt.timezone.utc), dt.timezone(dt.timedelta(minutes=minutes))


def _line(label, *values, sep=' · '):
    shown = [str(value).strip() for value in values if value is not None and str(value).strip()]
    return f'   {label}: {sep.join(shown)}' if shown else None


def _percent(value):
    return f'{value} %' if value not in (None, '') else None


def _position(number, draft, chat, sent, zone):
    card = draft['card']; company = card.get('company') or {}; bank = card.get('bank') or {}
    terms = card.get('terms') or {}; invoice = card.get('invoice') or {}
    title = ' · '.join(filter(None, [company.get('name') or 'компания не указана',
                                      f"ИНН {company['inn']}" if company.get('inn') else 'ИНН не указан',
                                      KINDS.get(card.get('kind'), 'тип заявки не выбран')]))
    rates = [f"входящая {_percent(terms.get('source_rate'))}" if terms.get('source_rate') else 'входящая не указана']
    if terms.get('markup_pp'): rates.append(f"наценка {terms['markup_pp']} п.п.")
    if terms.get('final_rate'): rates.append(f"исходящая {_percent(terms['final_rate'])}")
    lines = [
        f'{number}. {title}',
        _line('Чат', chat, sent.astimezone(zone).strftime('сообщение %d.%m.%Y %H:%M') if sent else None),
        _line('Статус', STATUSES.get(draft.get('status'), draft.get('status'))),
        _line('Реквизиты компании', f"КПП {company['kpp']}" if company.get('kpp') else None, f"ОГРН {company['ogrn']}" if company.get('ogrn') else None),
        _line('Реквизиты', f"БИК {bank['bik']}" if bank.get('bik') else None, f"р/с {bank['account']}" if bank.get('account') else None),
        _line('Ставка', *rates),
        _line('Назначение', terms.get('payment_purpose')),
        _line('Предмет', terms.get('subject')),
        _line('Срок выдачи', terms.get('delivery_original')),
        _line('НДС', terms.get('vat_condition'), f"компании: {terms['company_vat']}" if terms.get('company_vat') else None),
        _line('Сумма / минимум', terms.get('amount'), f"от {terms['minimum']}" if terms.get('minimum') else None),
        _line('Ограничения', terms.get('restrictions')),
        _line('Светофор', COLORS.get(terms.get('color'))),
        _line('Счёт', f"№ {invoice['number']}" if invoice.get('number') else None, invoice.get('amount')) if card.get('kind') == 'invoice' else None,
        _line('Товарные группы', *(terms.get('groups') or []), sep='; ') or '   Товарные группы: не выбраны',
        _line('Текст для клиента', draft.get('client_text')),
    ]
    return '\n'.join(line for line in lines if line)


def export_day(db, archive, start, end, zone):
    """{text, counts} for the requests whose task began within [start, end)."""
    index = archive.index()
    found = []
    for task_id, raw in db.execute('SELECT id,data FROM tasks ORDER BY id'):
        task = json.loads(raw)
        messages = [index.get(source) for source in task.get('message_versions') or []]
        stamps = [dt.datetime.fromtimestamp(m['message']['date'], dt.timezone.utc) for m in messages if m and isinstance(m.get('message', {}).get('date'), int)]
        if not stamps or not start <= min(stamps) < end: continue
        sent = min(stamps)
        first = next(m for m in messages if m and dt.datetime.fromtimestamp(m['message']['date'], dt.timezone.utc) == sent)
        chat = (first['message'].get('chat') or {}).get('title') or task.get('title') or None
        for (raw_draft,) in db.execute('SELECT data FROM drafts WHERE task_id=? ORDER BY rowid', (task_id,)):
            found.append((sent, chat, json.loads(raw_draft)))
    found.sort(key=lambda item: (item[0], (item[2]['card'].get('company') or {}).get('name') or ''))
    local_day = start.astimezone(zone).strftime('%d.%m.%Y')
    counts = {kind: sum(request_type(draft) == kind for _, _, draft in found) for kind in REQUEST_TYPES}
    parts = [f'Заявки за {local_day}', f"Всего: {len(found)} · поступления: {counts['receive_payment']} · списания: {counts['send_payment']}"]
    for kind, heading in SECTIONS:
        items = [(sent, chat, draft) for sent, chat, draft in found if request_type(draft) == kind]
        parts.append(f'\n=== {heading}: {len(items)} ===')
        parts.extend(_position(number, draft, chat, sent, zone) + '\n' for number, (sent, chat, draft) in enumerate(items, 1))
        if not items: parts.append('нет заявок')
    return {'text': '\n'.join(parts).rstrip() + '\n', 'counts': counts}

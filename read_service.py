"""Shared read operations used by the local HTTP adapters."""
import trading as trading
import web_core as core


ROUTES = frozenset({
    '/api/sources', '/api/companies', '/api/product-groups',
    '/api/vat-options', '/api/withdrawn', '/api/chats', '/api/tasks',
    '/api/review', '/api/history',
})


def read(db, root, path, query):
    if path.startswith('/api/blocks/'):
        return core.block(db, root, int(path.split('/')[3]))
    if path.startswith('/api/messages/'):
        message = trading.row(db, 'messages', int(path.split('/')[3]))
        source = trading.safe(root, message['path'])
        trading.require(source.is_file() and trading.sha(source.read_bytes()) == message['sha256']
                        and trading.sha(message['text'].encode()) == message['sha256'],
                        'Исходник отсутствует или изменён')
        return {'id': message['id'], 'text': message['text'], 'date': message['date'],
                'time': message['time'], 'author': message['author'],
                'chat': trading.row(db, 'chats', message['chat_id'])['name'],
                'platform': trading.chat_platform(db, message['chat_id'])}
    if path == '/api/review':
        return trading.execute(db, root, 'review', {})
    if path == '/api/history':
        sends = []
        for send in db.execute('SELECT * FROM sends ORDER BY id DESC').fetchall():
            item = dict(send)
            item['corrections'] = [dict(row) for row in db.execute(
                'SELECT * FROM corrections WHERE send_id=? ORDER BY id', (send['id'],))]
            sends.append(item)
        return {'history': [dict(row) for row in db.execute(
            'SELECT * FROM history ORDER BY id DESC')], 'sends': sends}
    if path == '/api/chats':
        date = query.get('date', [None])[0]
        trading.valid_date(date)
        chats = []
        for chat in db.execute('SELECT * FROM chats ORDER BY name').fetchall():
            hidden = trading.chat_hidden(db, chat['id'])
            items = core.queue(db, root, chat['id'], date,
                               create=bool(chat['recipient']) and not hidden)
            counts = {status: sum(item['status'] == status for item in items)
                      for status in ('pending', 'review', 'sent', 'excluded', 'withdrawn')}
            chats.append({'id': chat['id'], 'name': chat['name'],
                          'platform': trading.chat_platform(db, chat['id']),
                          'recipient': bool(chat['recipient']), 'hidden': hidden, 'counts': counts})
        dates = [row[0] for row in db.execute(
            'SELECT DISTINCT date FROM tasks WHERE date<? ORDER BY date DESC', (date,))]
        past = []
        for day in dates:
            count = sum(
                sum(item['status'] in ('pending', 'review')
                    for item in core.queue(db, root, chat['id'], day, False))
                for chat in db.execute('SELECT id FROM chats').fetchall()
                if not trading.chat_hidden(db, chat['id'])
            )
            if count:
                past.append({'date': day, 'count': count})
        return {'chats': chats, 'past_dates': past}
    if path == '/api/tasks':
        date = query.get('date', [None])[0]
        chat = int(query.get('chat_id', ['0'])[0])
        return {'tasks': core.queue(db, root, chat, date),
                'coverage': 'Проверена только загруженная история; её полнота не предполагается.'}
    if path == '/api/sources':
        return {'sources': core.sources(db, query.get('date', [None])[0])}
    if path == '/api/product-groups':
        return {'groups': core.product_groups()}
    if path == '/api/vat-options':
        return {'values': list(core.VAT_VALUES)}
    if path == '/api/withdrawn':
        return core.withdrawn_offers(db, query.get('date', [None])[0])
    if path == '/api/companies':
        value = query.get('q', [''])[0]
        trading.require(isinstance(value, str) and len(value) <= 500, 'Неверный поиск компании')
        value = value.strip().casefold()
        companies = [dict(company) for company in db.execute(
            'SELECT id,name,inn,inn_status FROM companies ORDER BY name,id'
        )]
        return {'companies': [
            company for company in companies
            if not value or value in company['name'].casefold()
            or value in (company['inn'] or '').casefold()
        ][:100]}
    raise ValueError('Неизвестный маршрут')

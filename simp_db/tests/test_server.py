"""HTTP API: маршруты, защита от чужих запросов, экспорт, импорт, резервная копия."""
import http.client
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import quote
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server  # noqa: E402
import store  # noqa: E402

JSON_HEADERS = {'Content-Type': 'application/json', 'X-Requested-With': 'market-base'}


class ServerCase(unittest.TestCase):
    """Общий каркас: свой сервер на временной базе для каждого набора тестов."""
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.db = Path(cls.folder.name) / 'market.db'
        store.init_db(cls.db, ROOT / 'catalog.json', None)
        cls.server = server.make_server(cls.db, '127.0.0.1', 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.folder.cleanup()

    def call(self, method, path, body=None, headers=None, host=None, raw=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        base = dict(JSON_HEADERS) if method != 'GET' else {}
        if host:
            base['Host'] = host
        base.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        connection.request(method, path, body=data, headers=base)
        response = connection.getresponse()
        payload = response.read()
        connection.close()
        return response.status, dict(response.getheaders()), payload

    def json(self, *args, **kwargs):
        status, headers, payload = self.call(*args, **kwargs)
        return status, json.loads(payload) if payload else None


class ApiTest(ServerCase):
    def test_full_flow(self):
        self.assertEqual(self.json('GET', '/api/health'), (200, {'ok': True}))
        status, chat = self.json('POST', '/api/chats', {'name': 'Тестовый чат', 'platform': 'whatsapp'})
        self.assertEqual((status, chat['platform']), (201, 'whatsapp'))
        self.assertEqual(self.json('POST', '/api/chats', {'name': 'тестовый ЧАТ'})[0], 409)
        status, created = self.json('POST', '/api/offers', {
            'date': '2026-11-23', 'chat_id': chat['id'], 'company_name': '=ОПАСНАЯ формула', 'inn': '7705926523',
            'groups': ['Работы и прочие услуги', 'Новая группа'], 'rates': [{'percent': 18, 'delivery': 'через день'}], 'color': 'green'})
        self.assertEqual(status, 201)
        offer_id = created['id']
        self.assertEqual(self.json('POST', '/api/offers', {'date': 'вчера', 'chat_id': chat['id'], 'company_name': 'X'})[0], 400)
        status, found = self.json('GET', '/api/offers?q=%D1%81%D1%82%D1%80%D0%BE%D0%B8%D1%82%D0%B5%D0%BB%D1%8C%D0%BD%D1%8B%D0%B5+%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D1%8B')
        self.assertEqual((status, found['total']), (200, 1))
        self.assertEqual(self.json('PATCH', f'/api/offers/{offer_id}', {'status': 'actual'})[1]['status'], 'actual')
        self.assertEqual(self.json('GET', '/api/offers/9999')[0], 404)
        company = created['company']['id']
        status, detail = self.json('GET', f'/api/companies/{company}')
        self.assertEqual((status, len(detail['offers'])), (200, 1))
        self.assertEqual(self.json('PATCH', f'/api/companies/{company}', {'inn': '12'})[0], 400)
        # Рабочий день: отметка одной кнопкой, список дней, перенос с пробным запуском.
        status, marked = self.json('POST', f'/api/offers/{offer_id}/days', {'day': '2026-11-24'})
        self.assertEqual((status, marked['days']), (200, ['2026-11-24', '2026-11-23']))
        self.assertEqual(self.json('POST', f'/api/offers/{offer_id}/days', {'day': 'завтра'})[0], 400)
        status, found_day = self.json('GET', '/api/offers?day=2026-11-24&scope=in')
        self.assertEqual((status, found_day['total']), (200, 1))
        self.assertEqual(self.json('GET', '/api/offers?day=2026-11-25&scope=in')[1]['total'], 0)
        self.assertEqual(self.json('GET', '/api/offers?day=2026-11-25&scope=out&q=' + quote('ОПАСНАЯ'))[1]['total'], 1)
        self.assertEqual([d['day'] for d in self.json('GET', '/api/days')[1]['items']], ['2026-11-24', '2026-11-23'])
        status, result = self.json('POST', '/api/days/mark', {'offer_ids': [offer_id], 'day': '2026-11-26'})
        self.assertEqual((status, result['count']), (200, 1))
        self.assertEqual(self.json('GET', '/api/offers?day=2026-11-24&scope=in&not_day=2026-11-26')[1]['total'], 0)
        self.assertEqual(self.json('POST', '/api/days/mark', {'offer_ids': [offer_id], 'day': '2026-11-26', 'active': False})[1]['count'], 1)
        self.assertEqual(self.json('GET', '/api/offers?day=2026-11-24&scope=in&not_day=2026-11-26')[1]['total'], 1)
        self.assertEqual(self.json('POST', '/api/days/mark', {'offer_ids': 'все', 'day': '2026-11-26'})[0], 400)
        status, preview = self.json('POST', '/api/days/carry', {'from': '2026-11-24', 'to': '2026-11-25'})
        self.assertEqual((status, preview['count'], preview['dry_run']), (200, 1, True))
        self.assertEqual(self.json('POST', '/api/days/carry', {'from': '2026-11-24', 'to': '2026-11-25', 'dry_run': False})[1]['count'], 1)
        self.assertEqual(self.json('GET', '/api/offers?day=2026-11-25&scope=in')[1]['total'], 1)
        # Экспорт CSV экранирует формулы; JSON можно загрузить обратно.
        status, headers, csv_bytes = self.call('GET', '/api/export.csv')
        text = csv_bytes.decode('utf-8-sig')
        self.assertEqual(status, 200)
        self.assertIn("'=ОПАСНАЯ формула", text)
        status, exported = self.json('GET', '/api/export.json')
        self.assertEqual((status, exported['format']), (200, 'market-base-export'))
        status, report = self.json('POST', '/api/import?dry_run=1', exported)
        self.assertEqual((status, report['dry_run'], report['created']['offers'], report['existing']['offers']), (200, True, 0, 1))
        self.assertEqual(self.json('POST', '/api/import', {'format': 'x'})[0], 400)
        status, headers, backup = self.call('GET', '/api/backup')
        self.assertEqual((status, backup[:15]), (200, b'SQLite format 3'))
        self.assertEqual(sqlite3.connect(self.db).execute('SELECT COUNT(*) FROM offers').fetchone()[0], 1)

    def test_request_type_over_http(self):
        status, meta = self.json('GET', '/api/meta')
        self.assertEqual(meta['request_types'], {'receive_payment': 'Получить оплату', 'send_payment': 'Отправить оплату'})
        status, offer = self.json('POST', '/api/offers', {'date': '2026-11-23', 'chat_name': 'Чат типа', 'company_name': 'ООО Тип запроса'})
        self.assertEqual((status, offer['request_type']), (201, 'receive_payment'))
        status, sent = self.json('POST', '/api/offers', {'date': '2026-11-23', 'chat_name': 'Чат типа', 'company_name': 'ООО Отправка типа', 'request_type': 'send_payment'})
        self.assertEqual((status, sent['request_type']), (201, 'send_payment'))
        self.assertEqual(self.json('POST', '/api/offers', {'date': '2026-11-23', 'chat_name': 'Чат типа', 'company_name': 'X', 'request_type': 'pay'})[0], 400)
        self.assertEqual(self.json('PATCH', f"/api/offers/{offer['id']}", {'request_type': 'send_payment'})[1]['request_type'], 'send_payment')
        status, found = self.json('GET', '/api/offers?request_type=send_payment&include_archived=1')
        self.assertEqual({o['company']['name'] for o in found['items']} >= {'ООО Тип запроса', 'ООО Отправка типа'}, True)
        self.assertEqual(self.json('GET', '/api/offers?request_type=receive_payment&q=' + quote('Тип запроса'))[1]['total'], 0)
        self.assertEqual(self.json('GET', '/api/offers?request_type=bad')[0], 400)
        status, headers, payload = self.call('GET', '/api/export.csv?q=' + quote('Отправка типа'))
        text = payload.decode('utf-8-sig')
        self.assertIn('тип запроса', text.splitlines()[0])
        self.assertIn('Отправить оплату', text.splitlines()[1])
        self.assertNotIn('Отправить оплату', sent['client_text'])
        status, exported = self.json('GET', '/api/export.json')
        self.assertIn('send_payment', {o['request_type'] for o in exported['offers']})

    def test_requests_from_other_sites_and_hosts_are_refused(self):
        self.assertEqual(self.call('GET', '/api/health', host='evil.example')[0], 403)
        self.assertEqual(self.call('POST', '/api/chats', {'name': 'X'}, headers={'X-Requested-With': ''})[0], 403)
        self.assertEqual(self.call('POST', '/api/chats', {'name': 'X'}, headers={'Origin': 'http://evil.example'})[0], 403)
        self.assertEqual(self.call('POST', '/api/chats', {'name': 'X'}, headers={'Content-Type': 'text/plain'})[0], 415)
        self.assertEqual(self.call('POST', '/api/chats', raw=b'{oops')[0], 400)
        self.assertEqual(self.call('POST', '/api/chats', raw=b'')[0], 400)
        status, headers, _ = self.call('GET', '/api/health')
        self.assertIn('default-src', headers.get('Content-Security-Policy', ''))
        self.assertEqual(headers.get('Cache-Control'), 'no-store')

    def test_user_guide_is_served_and_its_links_work(self):
        status, headers, page = self.call('GET', '/guide')
        text = page.decode('utf-8')
        self.assertEqual((status, 'руководство пользователя' in text.lower()), (200, True))
        self.assertIn('default-src', headers['Content-Security-Policy'])  # без встроенных стилей и скриптов: страница живёт под той же защитой
        self.assertNotIn('<style', text)
        self.assertNotIn(' style="', text)
        for asset in ('/guide.css', '/guide.js'):
            self.assertEqual(self.call('GET', asset)[0], 200)
        import re
        anchors = set(re.findall(r'href="#([^"]+)"', text))
        ids = set(re.findall(r'\bid="([^"]+)"', text))
        self.assertTrue(anchors and anchors <= ids, anchors - ids)
        # Названия кнопок в руководстве совпадают с интерфейсом.
        app = (ROOT / 'web' / 'app.js').read_text(encoding='utf-8')
        for label in ('Перенести из другого дня', 'Перенести выбранные', 'Выбрать все', 'Копировать отбор', 'Прикрепить файл', 'Копировать файл', 'В папке', 'Повторить', 'Изменить', 'В архив'):
            self.assertIn(label, text, label)
            self.assertIn(label, app, label)
        self.assertIn('href="/guide"', (ROOT / 'web' / 'index.html').read_text(encoding='utf-8'))
        # Встроенные стили запрещены политикой защиты страниц (style-src 'self'): они молча не применяются.
        self.assertNotIn("style: '", app)
        self.assertNotIn(' style="', (ROOT / 'web' / 'index.html').read_text(encoding='utf-8'))

    def test_check_command_and_network_refusal(self):
        self.assertEqual(server.main(['--check']), 0)
        self.assertEqual(server.main(['--host', '0.0.0.0', '--db', str(self.db)]), 2)


class RobustnessTest(ServerCase):
    def test_bad_requests_get_an_answer_and_exports_are_not_truncated(self):
        for path in ('/api/offers?chat_id=abc', '/api/offers?group_id=x', '/api/offers?limit=-'):
            self.assertEqual(self.json('GET', path)[0], 400, path)
        status, offer = self.json('POST', '/api/offers', {'date': '2026-11-23', 'chat_name': 'Чат П', 'company_name': 'ООО П0'})
        self.assertEqual(self.json('PATCH', f"/api/offers/{offer['id']}", ['не объект'])[0], 400)
        self.assertEqual(self.json('POST', '/api/offers', {'date': '2026-11-23', 'chat_id': [1], 'company_name': 'X'})[0], 400)
        self.assertEqual(self.json('POST', '/api/days/mark', {'offer_ids': [10 ** 30], 'day': '2026-11-23'})[0], 400)
        # Неожиданный сбой внутри: ответ 500 с понятным текстом, а не оборванное соединение.
        with mock.patch.object(store, 'list_chats', side_effect=RuntimeError('boom')):
            status, body = self.json('GET', '/api/chats')
        self.assertEqual((status, 'Внутренняя ошибка' in body['error']), (500, True))
        # CSV и отбор выгружаются страницами: ничего не теряется при размере больше страницы.
        for number in range(1, 12):
            self.json('POST', '/api/offers', {'date': '2026-11-23', 'chat_name': 'Чат П', 'company_name': f'ООО П{number}'})
        with mock.patch.object(store, 'MAX_LIMIT', 5):
            status, _, csv_bytes = self.call('GET', '/api/export.csv?q=' + quote('ООО П'))
        rows = csv_bytes.decode('utf-8-sig').strip().split('\r\n')
        self.assertEqual((status, len(rows) - 1), (200, 12))


if __name__ == '__main__':
    unittest.main()

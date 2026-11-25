"""Request type (receive / send a payment) on a draft and the plain-text export of one day."""
import asyncio
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from local_analysis.app import create_app
from local_analysis.run_routes import empty_draft
from local_analysis.readback import validate_v3
from local_analysis.requests_export import parse_interval
from test_http import call

DAY = 1764028800  # 2025-11-25 00:00 UTC


async def get(app, path, headers):
    """A GET with a query string: the shared helper sends none."""
    route, _, query = path.partition('?')
    hdr = [(b'host', b'127.0.0.1:8769')] + [(k.encode(), v.encode()) for k, v in headers]
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'GET', 'scheme': 'http', 'path': route,
             'raw_path': route.encode(), 'query_string': query.encode(), 'headers': hdr, 'client': ('127.0.0.1', 1234),
             'server': ('127.0.0.1', 8769), 'root_path': ''}
    sent = []
    async def receive(): return {'type': 'http.request', 'body': b'', 'more_body': False}
    async def send(message): sent.append(message)
    await app(scope, receive, send)
    start = next(m for m in sent if m['type'] == 'http.response.start')
    data = b''.join(m.get('body', b'') for m in sent if m['type'] == 'http.response.body')
    return start['status'], json.loads(data) if data else None


class RequestTypeAndExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); root = Path(self.tmp.name)
        events = root / 'archive' / '_события'; events.mkdir(parents=True)
        messages = [(1, DAY + 9 * 3600, 'Чат А'), (2, DAY + 10 * 3600, 'Чат Б'), (3, DAY - 3600, 'Чат А')]
        for number, date, title in messages:
            (events / f'{number}.json').write_text(json.dumps({'update': {'update_id': number, 'message': {
                'message_id': number, 'date': date, 'chat': {'id': 2, 'title': title}, 'text': 'synthetic'}}}))
        self.origin = 'http://127.0.0.1:8769'
        self.app = create_app(root / 'archive', root / 'state.db', namespace=str(uuid.uuid4()), password='synthetic', origin=self.origin)
        store = self.app.state.store
        sources = sorted(self.app.state.archive.index().values(), key=lambda s: s['message']['date'])
        # Previous day: one task; this day: two tasks, the second with an outgoing payment chosen later.
        self.tasks = []
        for source, name in zip(sources, ['ООО Вчера', 'ООО Альфа', 'ООО Бета']):
            tid, pid, revision = [str(uuid.uuid4()) for _ in range(3)]
            task = {'id': tid, 'chat_id': source['chat_id'], 'revision': revision, 'state': 'needs_review',
                    'message_versions': [source['id']], 'file_versions': [], 'run_id': None}
            draft = empty_draft(pid, str(uuid.uuid4()), 'company')
            draft['card']['company']['name'] = name; draft['card']['company']['inn'] = '4826139275'
            draft['card']['terms']['source_rate'] = '7'; draft['card']['terms']['groups'] = ['Стройматериалы']
            with store.transaction() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)', (tid, source['chat_id'], revision, task['state'], store.encode(task)))
                db.execute('INSERT INTO drafts VALUES (?,?,?)', (tid, pid, store.encode(draft)))
                db.execute('INSERT INTO membership VALUES (?,?,?,?)', (tid, source['message_id'], source['id'], source['sha256']))
            self.tasks.append((tid, pid, draft))

    def tearDown(self): self.tmp.cleanup()

    async def login(self):
        _, headers, session = await call(self.app, 'POST', '/local/v1/login', {'password': 'synthetic'}, [('origin', self.origin)])
        cookie = ('cookie', headers[b'set-cookie'].decode().split(';')[0])
        return [cookie], [cookie, ('origin', self.origin), ('x-csrf-token', session['csrf_token'])]

    def test_request_type_is_saved_without_provenance_and_logged(self):
        async def run():
            _, auth = await self.login()
            tid, pid, draft = self.tasks[2]
            path = f'/local/v1/tasks/{tid}/drafts/{pid}'
            bad = await call(self.app, 'PATCH', path, {'expected_revision': draft['revision'], 'changes': {'request_type': 'refund'}, 'reason': None}, auth + [('idempotency-key', 'bad')])
            self.assertEqual(bad[0], 422)
            changes = {'request_type': 'send_payment'}
            self.assertTrue(validate_v3('local', 'DraftPatch', changes))
            ok = await call(self.app, 'PATCH', path, {'expected_revision': draft['revision'], 'changes': changes, 'reason': None}, auth + [('idempotency-key', 'good')])
            self.assertEqual(ok[0], 200, ok[2])
            saved = ok[2]['draft']
            self.assertEqual(saved['request_type'], 'send_payment')
            self.assertTrue(validate_v3('local', 'Draft', saved))
            # The card for the server is not touched by the request type.
            self.assertNotIn('request_type', saved['card'])
            with self.app.state.store.connect() as db:
                logged = [json.loads(data) for kind, data in db.execute('SELECT kind,data FROM events WHERE task_id=?', (tid,)) if kind == 'request_type_edit']
            self.assertEqual([(e['before'], e['after']) for e in logged], [(None, 'send_payment')])
        asyncio.run(run())

    def test_export_of_a_day_splits_incoming_and_outgoing(self):
        async def run():
            read, auth = await self.login()
            tid, pid, draft = self.tasks[2]
            await call(self.app, 'PATCH', f'/local/v1/tasks/{tid}/drafts/{pid}', {'expected_revision': draft['revision'], 'changes': {'request_type': 'send_payment'}, 'reason': None}, auth + [('idempotency-key', 'k')])
            # The UTC day 25.11: the message of 24.11 23:00Z is the day before.
            status, body = await get(self.app, '/local/v1/requests-export?from=2025-11-25T00:00:00.000Z&to=2025-11-26T00:00:00.000Z&offset=0', read)
            self.assertEqual(status, 200, body)
            self.assertTrue(validate_v3('local', 'RequestsExportResponse', body))
            self.assertEqual(body['counts'], {'receive_payment': 1, 'send_payment': 1})
            text = body['text']
            self.assertTrue(text.startswith('Заявки за 25.11.2025\nВсего: 2 · поступления: 1 · списания: 1'))
            incoming, outgoing = text.split('=== СПИСАНИЯ (отправить оплату): 1 ===')
            self.assertIn('=== ПОСТУПЛЕНИЯ (получить оплату): 1 ===', incoming)
            self.assertIn('1. ООО Альфа · ИНН 4826139275 · Компания', incoming)
            self.assertIn('Чат: Чат А · сообщение 25.11.2025 09:00', incoming)
            self.assertIn('Товарные группы: Стройматериалы', incoming)
            self.assertIn('1. ООО Бета', outgoing)
            self.assertNotIn('ООО Вчера', text)
            # A Moscow day (UTC+3) takes the message of 24.11 23:00Z too, and shows the local times.
            status, body = await get(self.app, '/local/v1/requests-export?from=2025-11-24T21:00:00.000Z&to=2025-11-25T21:00:00.000Z&offset=180', read)
            self.assertEqual(body['counts'], {'receive_payment': 2, 'send_payment': 1})
            self.assertIn('сообщение 25.11.2025 02:00', body['text'])
            self.assertIn('сообщение 25.11.2025 12:00', body['text'])
            # An empty day still names both sections.
            status, body = await get(self.app, '/local/v1/requests-export?from=2025-12-01T00:00:00Z&to=2025-12-02T00:00:00Z&offset=0', read)
            self.assertEqual(body['counts'], {'receive_payment': 0, 'send_payment': 0})
            self.assertEqual(body['text'].count('нет заявок'), 2)
        asyncio.run(run())

    def test_export_rejects_bad_queries_and_needs_a_session(self):
        async def run():
            read, _ = await self.login()
            good = 'from=2025-11-25T00:00:00Z&to=2025-11-26T00:00:00Z&offset=0'
            self.assertEqual((await get(self.app, '/local/v1/requests-export?' + good, []))[0], 401)
            for query in ['from=2025-11-25T00:00:00Z&to=2025-11-26T00:00:00Z',
                          good + '&extra=1', good + '&offset=0',
                          'from=2025-11-26T00:00:00Z&to=2025-11-25T00:00:00Z&offset=0',
                          'from=2025-11-25T00:00:00Z&to=2025-11-28T00:00:00Z&offset=0',
                          'from=2025-11-25T00:00:00&to=2025-11-26T00:00:00&offset=0',
                          'from=2025-11-25T00:00:00Z&to=2025-11-26T00:00:00Z&offset=9999',
                          'from=2025-11-25T00:00:00Z&to=2025-11-26T00:00:00Z&offset=1.5']:
                status, _ = await get(self.app, '/local/v1/requests-export?' + query, read)
                self.assertEqual(status, 400, query)
        asyncio.run(run())

    def test_parse_interval(self):
        start, end, zone = parse_interval('2025-11-24T21:00:00.000Z', '2025-11-25T21:00:00.000Z', '180')
        self.assertEqual((end - start).total_seconds(), 86400)
        self.assertEqual(zone.utcoffset(None).total_seconds(), 10800)
        for args in [(None, '2025-11-25T00:00:00Z', '0'), ('x', 'y', '0'), ('2025-11-25T00:00:00Z', '2025-11-25T00:00:00Z', '0')]:
            with self.assertRaises(ValueError): parse_interval(*args)


if __name__ == '__main__':
    unittest.main()

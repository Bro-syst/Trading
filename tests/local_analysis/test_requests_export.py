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


class ExportEdgeCasesTest(unittest.TestCase):
    """Task days, missing sources, several drafts, long texts; a request-type-only edit keeps the review state."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); root = Path(self.tmp.name)
        events = root / 'archive' / '_события'; events.mkdir(parents=True)
        # Message 2 is earlier than message 1 though it is listed second in the task.
        for number, date in [(1, DAY + 12 * 3600), (2, DAY - 2 * 3600), (3, DAY + 13 * 3600)]:
            (events / f'{number}.json').write_text(json.dumps({'update': {'update_id': number, 'message': {
                'message_id': number, 'date': date, 'chat': {'id': 2, 'title': 'Чат'}, 'text': 'synthetic'}}}))
        self.origin = 'http://127.0.0.1:8769'
        self.app = create_app(root / 'archive', root / 'state.db', namespace=str(uuid.uuid4()), password='synthetic', origin=self.origin)
        store = self.app.state.store
        by_id = {s['telegram_message_id']: s for s in self.app.state.archive.index().values()}
        def add(sources, names, missing=()):
            tid = str(uuid.uuid4())
            versions = [by_id[n]['id'] for n in sources] + list(missing)
            task = {'id': tid, 'chat_id': by_id[sources[0]]['chat_id'] if sources else 'c', 'revision': str(uuid.uuid4()), 'state': 'needs_review',
                    'message_versions': versions, 'file_versions': [], 'run_id': None}
            drafts = []
            for name in names:
                draft = empty_draft(str(uuid.uuid4()), str(uuid.uuid4()), 'company'); draft['card']['company']['name'] = name
                drafts.append(draft)
            with store.transaction() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)', (tid, task['chat_id'], task['revision'], task['state'], store.encode(task)))
                for draft in drafts: db.execute('INSERT INTO drafts VALUES (?,?,?)', (tid, draft['position_id'], store.encode(draft)))
                for n in sources:
                    db.execute('INSERT INTO membership VALUES (?,?,?,?)', (tid, by_id[n]['message_id'], by_id[n]['id'], by_id[n]['sha256']))
            return tid, drafts
        self.add = add

    def tearDown(self): self.tmp.cleanup()

    async def login(self):
        _, headers, session = await call(self.app, 'POST', '/local/v1/login', {'password': 'synthetic'}, [('origin', self.origin)])
        cookie = ('cookie', headers[b'set-cookie'].decode().split(';')[0])
        return [cookie], [cookie, ('origin', self.origin), ('x-csrf-token', session['csrf_token'])]

    def test_task_day_missing_sources_several_drafts_long_text(self):
        self.add([1, 2], ['ООО Ранняя'])  # earliest message 2 is on the day before
        self.add([3], ['ООО Я', 'ООО Б', 'ООО А'])  # three requests of one message, sorted by company
        self.add([], ['ООО Без сообщений'], missing=['absent-version'])
        long_tid, (long_draft,) = self.add([3], ['ООО Длинный текст'])
        long_text = 'строка ' * 5000
        with self.app.state.store.transaction() as db:
            long_draft['client_text'] = long_text
            db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?', (self.app.state.store.encode(long_draft), long_tid, long_draft['position_id']))
        async def run():
            read, _ = await self.login()
            _, body = await get(self.app, '/local/v1/requests-export?from=2025-11-25T00:00:00Z&to=2025-11-26T00:00:00Z&offset=0', read)
            text = body['text']
            self.assertEqual(body['counts'], {'receive_payment': 4, 'send_payment': 0})
            self.assertNotIn('ООО Ранняя', text)
            self.assertNotIn('ООО Без сообщений', text)
            order = [text.index(name) for name in ('ООО А', 'ООО Б', 'ООО Длинный текст', 'ООО Я')]
            self.assertEqual(order, sorted(order))
            self.assertIn(long_text.strip(), text)
            _, before = await get(self.app, '/local/v1/requests-export?from=2025-11-24T00:00:00Z&to=2025-11-25T00:00:00Z&offset=0', read)
            self.assertIn('ООО Ранняя', before['text'])
            # A day with a clock change lasts 25 hours: accepted.
            status, _ = await get(self.app, '/local/v1/requests-export?from=2025-11-25T00:00:00Z&to=2025-11-26T01:00:00Z&offset=0', read)
            self.assertEqual(status, 200)
        asyncio.run(run())

    def test_request_type_alone_keeps_review_state_and_same_value_is_no_change(self):
        tid, (draft,) = self.add([3], ['ООО Готова'])
        store = self.app.state.store
        draft['status'] = 'ready'; draft['dadata_assessment'] = {'synthetic': True}; draft['dadata_assessment_freshness'] = 'fresh'
        with store.transaction() as db:
            db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?', (store.encode(draft), tid, draft['position_id']))
        path = f'/local/v1/tasks/{tid}/drafts/{draft["position_id"]}'
        def kinds():
            with store.connect() as db: return [k for (k,) in db.execute('SELECT kind FROM events WHERE task_id=? ORDER BY id', (tid,))]
        async def run():
            _, auth = await self.login()
            same = await call(self.app, 'PATCH', path, {'expected_revision': draft['revision'], 'changes': {'request_type': 'receive_payment'}, 'reason': None}, auth + [('idempotency-key', 'same')])
            self.assertEqual(same[0], 200)
            self.assertEqual(same[2]['draft']['revision'], draft['revision'])
            self.assertNotIn('request_type', same[2]['draft'])
            self.assertEqual(kinds(), [])
            changed = await call(self.app, 'PATCH', path, {'expected_revision': draft['revision'], 'changes': {'request_type': 'send_payment'}, 'reason': None}, auth + [('idempotency-key', 'send')])
            self.assertEqual(changed[0], 200, changed[2])
            saved = changed[2]['draft']
            self.assertEqual((saved['request_type'], saved['status'], saved['dadata_assessment_freshness']), ('send_payment', 'ready', 'fresh'))
            self.assertIn('request_type_edit', kinds())
        asyncio.run(run())


class ExportEditedMessageAndClockChangeTest(unittest.TestCase):
    """An edited message keeps the day and time it was sent; a day with a clock change uses the offset of its start."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); root = Path(self.tmp.name)
        events = root / 'archive' / '_события'; events.mkdir(parents=True)
        sent, edited = DAY + 23 * 3600, DAY + 26 * 3600  # sent 25.11 23:00Z, edited 26.11 02:00Z
        updates = [{'update_id': 1, 'message': {'message_id': 1, 'date': sent, 'chat': {'id': 2, 'title': 'Чат'}, 'text': 'первая версия'}},
                   {'update_id': 2, 'edited_message': {'message_id': 1, 'date': sent, 'edit_date': edited, 'chat': {'id': 2, 'title': 'Чат'}, 'text': 'правка'}},
                   # 30.03.2025 in Berlin: 23 hours, 23:00Z (UTC+1) to 22:00Z (UTC+2); the message is at 23:30 local summer time.
                   {'update_id': 3, 'message': {'message_id': 3, 'date': 1743370200, 'chat': {'id': 2, 'title': 'Чат'}, 'text': 'synthetic'}}]
        for update in updates: (events / f"{update['update_id']}.json").write_text(json.dumps({'update': update}))
        self.origin = 'http://127.0.0.1:8769'
        self.app = create_app(root / 'archive', root / 'state.db', namespace=str(uuid.uuid4()), password='synthetic', origin=self.origin)
        store = self.app.state.store
        index = self.app.state.archive.index().values()
        edited_version = next(v for v in index if v['kind'] == 'edited_message')
        berlin = next(v for v in index if v['telegram_message_id'] == 3)
        for version, name in [(edited_version, 'ООО Правка'), (berlin, 'ООО Берлин')]:
            tid = str(uuid.uuid4())
            task = {'id': tid, 'chat_id': version['chat_id'], 'revision': str(uuid.uuid4()), 'state': 'needs_review',
                    'message_versions': [version['id']], 'file_versions': [], 'run_id': None}
            draft = empty_draft(str(uuid.uuid4()), str(uuid.uuid4()), 'company'); draft['card']['company']['name'] = name
            with store.transaction() as db:
                db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)', (tid, task['chat_id'], task['revision'], task['state'], store.encode(task)))
                db.execute('INSERT INTO drafts VALUES (?,?,?)', (tid, draft['position_id'], store.encode(draft)))
                db.execute('INSERT INTO membership VALUES (?,?,?,?)', (tid, version['message_id'], version['id'], version['sha256']))

    def tearDown(self): self.tmp.cleanup()

    def test_edited_version_and_short_day(self):
        async def run():
            _, headers, session = await call(self.app, 'POST', '/local/v1/login', {'password': 'synthetic'}, [('origin', self.origin)])
            read = [('cookie', headers[b'set-cookie'].decode().split(';')[0])]
            # The task holds only the edited version: the day and the time are those of sending, not of the edit.
            _, body = await get(self.app, '/local/v1/requests-export?from=2025-11-25T00:00:00Z&to=2025-11-26T00:00:00Z&offset=0', read)
            self.assertIn('ООО Правка', body['text'])
            self.assertIn('сообщение 25.11.2025 23:00', body['text'])
            _, next_day = await get(self.app, '/local/v1/requests-export?from=2025-11-26T00:00:00Z&to=2025-11-27T00:00:00Z&offset=0', read)
            self.assertNotIn('ООО Правка', next_day['text'])
            # A 23-hour day is accepted; the browser sends the offset of the day's start, and every time is shown with it.
            status, short = await get(self.app, '/local/v1/requests-export?from=2025-03-29T23:00:00.000Z&to=2025-03-30T22:00:00.000Z&offset=60', read)
            self.assertEqual(status, 200, short)
            self.assertTrue(short['text'].startswith('Заявки за 30.03.2025'))
            self.assertIn('сообщение 30.03.2025 22:30', short['text'])  # 21:30Z at UTC+1, though Berlin is at UTC+2 by then
        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()

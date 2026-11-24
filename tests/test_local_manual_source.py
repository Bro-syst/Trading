"""Messages added by hand (WhatsApp) behave like collected ones and never touch the collector archive."""
import asyncio
import datetime as dt
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import quote, urlencode
from uuid import uuid4
from zoneinfo import ZoneInfo

from local_analysis.archive import Archive
from local_analysis.claims import archive_snapshot
from local_analysis.manual_source import ManualError, ManualSource, UPDATE_BASE
from local_analysis.app import create_app

PDF = b'%PDF-1.4\n% synthetic\n'
PNG = b'\x89PNG\r\n\x1a\n' + b'synthetic'
ORIGIN = 'http://127.0.0.1:8769'
MOMENT = dt.datetime(2026, 11, 23, 10, 0, tzinfo=dt.timezone.utc)


async def call(app, path, *, method='GET', body=None, raw=None, headers=(), declared=None):
    payload = raw if raw is not None else (json.dumps(body).encode() if body is not None else b'')
    request_headers = [(b'host', b'127.0.0.1:8769'), (b'content-length', str(len(payload) if declared is None else declared).encode())]
    request_headers += [(key.encode(), value.encode()) for key, value in headers]
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method,
             'scheme': 'http', 'path': path, 'raw_path': path.encode(), 'query_string': b'',
             'headers': request_headers, 'client': ('127.0.0.1', 1234), 'server': ('127.0.0.1', 8769), 'root_path': ''}
    sent, delivered = [], False
    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {'type': 'http.request', 'body': payload, 'more_body': False}
        await asyncio.sleep(100)
    async def send(message):
        sent.append(message)
    await app(scope, receive, send)
    start = next(item for item in sent if item['type'] == 'http.response.start')
    data = b''.join(item.get('body', b'') for item in sent if item['type'] == 'http.response.body')
    return start['status'], dict(start['headers']), json.loads(data) if data else None


def collected(root, number, chat, text):
    events = root / '_события'
    events.mkdir(parents=True, exist_ok=True)
    update = {'update_id': number, 'message': {'message_id': number, 'date': int(MOMENT.timestamp()),
              'chat': {'id': chat, 'title': 'Telegram chat'}, 'text': text}}
    (events / f'{number}.json').write_text(json.dumps({'received_at': '2026-11-23T10:00:00Z', 'update': update}))


class ManualSourceTest(unittest.TestCase):
    def test_stage_checks_the_content_not_the_name(self):
        with TemporaryDirectory() as temporary:
            manual = ManualSource(Path(temporary) / 'manual')
            staged = manual.stage('../../счёт.PDF', PDF)
            self.assertEqual((staged['name'], staged['mime'], staged['size']), ('счёт.pdf', 'application/pdf', len(PDF)))
            # A renamed file keeps its true type and extension.
            self.assertEqual(manual.stage('photo.pdf', PNG)['name'], 'photo.png')
            for name, data, code in (('a.pdf', b'', 'empty_input'), ('a.pdf', b'MZ not a document', 'file_type_unsupported'),
                                     ('a.pdf', PDF + b'0' * (20 * 1024 * 1024), 'file_too_large')):
                with self.assertRaises(ManualError) as caught:
                    manual.stage(name, data)
                self.assertEqual(caught.exception.code, code)

    def test_files_form_an_album_and_the_text_is_the_first_caption(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            manual = ManualSource(root / 'manual')
            uploads = [manual.stage('one.pdf', PDF)['upload_id'], manual.stage('two.png', PNG)['upload_id']]
            result = manual.add(chat={'name': 'Ромашка'}, text='Условия по компании', author='Иван', uploads=uploads, now=MOMENT)
            self.assertEqual(result['title'], 'WhatsApp · Ромашка')
            events = sorted((root / 'manual' / '_события').glob('*.json'))
            self.assertEqual(len(events), 2)
            first, second = [json.loads(path.read_text())['update'] for path in events]
            self.assertGreater(first['update_id'], UPDATE_BASE)
            self.assertEqual(first['message']['caption'], 'Условия по компании')
            self.assertNotIn('caption', second['message'])
            self.assertEqual(first['message']['media_group_id'], second['message']['media_group_id'])
            self.assertEqual(first['message']['from']['first_name'], 'Иван')
            # Staged files are consumed, and the saved file matches the recorded checksum.
            self.assertEqual(list((root / 'manual' / '_загрузки').iterdir()), [])
            state = json.loads((root / 'manual' / '_состояние' / 'файлы' / f"{first['update_id']}.json").read_text())
            saved = (root / 'manual' / state['path']).read_bytes()
            self.assertEqual(hashlib.sha256(saved).hexdigest(), state['sha256'])

    def test_text_only_and_chat_reuse(self):
        with TemporaryDirectory() as temporary:
            manual = ManualSource(Path(temporary) / 'manual')
            first = manual.add(chat={'name': 'Ромашка'}, text='Привет', author=None, uploads=[], now=MOMENT)
            again = manual.add(chat={'name': 'whatsapp · ромашка'}, text='Ещё', author=None, uploads=[], now=MOMENT)
            other = manual.add(chat={'name': 'Лютик'}, text='Другой', author=None, uploads=[], now=MOMENT)
            self.assertEqual(first['telegram_chat_id'], again['telegram_chat_id'])
            self.assertNotEqual(first['telegram_chat_id'], other['telegram_chat_id'])
            self.assertEqual([m['telegram_message_id'] for m in again['messages']], [2])
            by_id = manual.add(chat={'id': other['telegram_chat_id']}, text='Третье', author=None, uploads=[], now=MOMENT)
            self.assertEqual(by_id['messages'][0]['telegram_message_id'], 2)
            self.assertEqual({chat['name'] for chat in manual.chats()}, {'Ромашка', 'Лютик'})
            for chat, text, code in (({'id': '12345'}, 'x', 'not_found'), ({'name': ''}, 'x', 'invalid_input'),
                                     ({'name': 'Ромашка'}, '   ', 'empty_input')):
                with self.assertRaises(ManualError) as caught:
                    manual.add(chat=chat, text=text, author=None, uploads=[], now=MOMENT)
                self.assertEqual(caught.exception.code, code)

    def test_archive_and_snapshot_read_both_roots(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            collected(root / 'archive', 7, -1001, 'Из Telegram')
            manual = ManualSource(root / 'manual')
            uploads = [manual.stage('one.pdf', PDF)['upload_id'], manual.stage('two.png', PNG)['upload_id']]
            manual.add(chat={'name': 'Ромашка'}, text='Из WhatsApp', author=None, uploads=uploads, now=MOMENT)
            archive = Archive(root / 'archive', str(uuid4()), extra_roots=[manual.root])
            versions = list(archive.index().values())
            self.assertEqual(len(versions), 3)
            self.assertEqual(len({v['chat_id'] for v in versions}), 2)
            files = [v['file'] for v in versions if v['file']]
            self.assertEqual([f['received'] for f in files], ['saved', 'saved'])
            self.assertTrue(all(Path(f['_path']).is_file() for f in files))
            records, warnings = archive_snapshot(archive, ZoneInfo('UTC'))
            self.assertEqual(warnings, [])
            manual_keys = [key for key in records if key[0] < 0 and key[0] != -1001]
            self.assertEqual(len(manual_keys), 2)
            # The album is one context; the Telegram message stays apart.
            self.assertEqual(records[manual_keys[0]]['fingerprint'], records[manual_keys[1]]['fingerprint'])
            self.assertEqual(len(records[(-1001, 7)]['context_members']), 1)
            # Without the manual directory the archive is exactly the collector's.
            plain = Archive(root / 'archive', str(uuid4()))
            self.assertEqual(len(plain.index()), 1)

    def test_http_flow(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            collected(root / 'archive', 7, -1001, 'Из Telegram')
            app = create_app(root / 'archive', root / 'state.sqlite', namespace=str(uuid4()), password='synthetic', origin=ORIGIN)

            async def scenario():
                status, headers, _ = await call(app, '/local/v1/login', method='POST', body={'password': 'synthetic'},
                                                headers=[('origin', ORIGIN), ('content-type', 'application/json')])
                self.assertEqual(status, 200)
                _, _, session = await call(app, '/local/v1/session', headers=[('cookie', headers[b'set-cookie'].decode().split(';')[0])])
                auth = [('cookie', headers[b'set-cookie'].decode().split(';')[0])]
                write = auth + [('origin', ORIGIN), ('x-csrf-token', session['csrf_token'])]
                _, _, login_again = await call(app, '/local/v1/session', headers=auth)
                self.assertTrue(login_again['authenticated'])

                async def upload(name, data):
                    return await call(app, '/local/v1/manual/uploads', method='POST', raw=data,
                                      headers=write + [('content-type', 'application/octet-stream'), ('x-file-name', quote(name))])
                status, _, first = await upload('Счёт.pdf', PDF)
                self.assertEqual((status, first['upload']['name']), (200, 'Счёт.pdf'))
                status, _, body = await upload('virus.exe', b'MZ' + b'0' * 100)
                self.assertEqual((status, body['code']), (422, 'file_type_unsupported'))
                status, _, body = await call(app, '/local/v1/manual/uploads', method='POST', raw=b'0', declared=25 * 1024 * 1024,
                                             headers=write + [('x-file-name', 'big.pdf')])
                self.assertEqual((status, body['code']), (413, 'file_too_large'))
                status, _, _ = await call(app, '/local/v1/manual/uploads', method='POST', raw=PDF, headers=[('x-file-name', 'a.pdf')])
                self.assertEqual(status, 401)
                # A session without the CSRF token and origin may not write.
                status, _, _ = await call(app, '/local/v1/manual/uploads', method='POST', raw=PDF, headers=auth + [('x-file-name', 'a.pdf')])
                self.assertEqual(status, 403)

                payload = {'chat': {'name': 'Ромашка'}, 'text': 'Условия', 'author': None, 'uploads': [first['upload']['upload_id']]}
                key = [('idempotency-key', 'manual-1'), ('content-type', 'application/json')]
                status, _, created = await call(app, '/local/v1/manual/messages', method='POST', body=payload, headers=write + key)
                self.assertEqual((status, created['chat']['name'], len(created['messages'])), (200, 'Ромашка', 1))
                # The same key replays the answer and adds nothing.
                status, _, replay = await call(app, '/local/v1/manual/messages', method='POST', body=payload, headers=write + key)
                self.assertEqual((status, replay), (200, created))
                status, _, body = await call(app, '/local/v1/manual/messages', method='POST', headers=write + key,
                                             body={'chat': {'name': 'Ромашка'}, 'text': None, 'author': None, 'uploads': []})
                self.assertEqual(status, 409)
                status, _, body = await call(app, '/local/v1/manual/messages', method='POST', headers=write + [('idempotency-key', 'manual-2'), ('content-type', 'application/json')],
                                             body={'chat': {'name': 'Ромашка'}, 'text': '', 'author': None, 'uploads': []})
                self.assertEqual((status, body['code']), (422, 'empty_input'))

                _, _, listed = await call(app, '/local/v1/chats', headers=auth)
                self.assertEqual(sorted(c['name'] for c in listed['items']), ['Telegram chat', 'WhatsApp · Ромашка'])
                manual_id = created['chat']['id']
                self.assertIn(manual_id, [c['id'] for c in listed['items']])
                self.assertEqual(next(c for c in listed['items'] if c['id'] == manual_id)['telegram_chat_id'], created['chat']['telegram_chat_id'])
                _, _, messages = await call(app, f'/local/v1/chats/{manual_id}/messages', headers=auth)
                self.assertEqual(len(messages['items']), 1)
                item = messages['items'][0]
                self.assertEqual((item['text'], item['attachments'][0]['received']), ('Условия', 'saved'))
            asyncio.run(scenario())


if __name__ == '__main__':
    unittest.main()

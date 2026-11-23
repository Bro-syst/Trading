"""Pagination against an isolated synthetic collector archive."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlencode
from uuid import uuid4

from local_analysis.app import create_app
from local_analysis.readback import validate_v3


async def call(app, path, *, method='GET', body=None, headers=(), query=None):
    raw = json.dumps(body).encode() if body is not None else b''
    request_headers = [(b'host', b'127.0.0.1:8769'), (b'content-type', b'application/json')]
    request_headers += [(key.encode(), value.encode()) for key, value in headers]
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method,
             'scheme': 'http', 'path': path, 'raw_path': path.encode(),
             'query_string': urlencode(query or {}).encode(), 'headers': request_headers,
             'client': ('127.0.0.1', 1234), 'server': ('127.0.0.1', 8769), 'root_path': ''}
    sent = []
    delivered = False
    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {'type': 'http.request', 'body': raw, 'more_body': False}
        await asyncio.sleep(100)
    async def send(message):
        sent.append(message)
    await app(scope, receive, send)
    response = next(item for item in sent if item['type'] == 'http.response.start')
    data = b''.join(item.get('body', b'') for item in sent if item['type'] == 'http.response.body')
    return response['status'], dict(response['headers']), json.loads(data) if data else None


class MessagesPaginationTest(unittest.TestCase):
    def test_pages_validate_scope_and_detect_archive_change(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            events = root / 'archive' / '_события'
            events.mkdir(parents=True)
            for number in range(1, 126):
                update = {'update_id': number, 'message': {'message_id': number, 'date': 1700000000 + number,
                          'chat': {'id': 1}, 'text': 'Synthetic message ' + str(number)}}
                (events / f'{number}.json').write_text(json.dumps({'received_at': '2026-01-01T00:00:00Z', 'update': update}))
            app = create_app(root / 'archive', root / 'state.sqlite', namespace=str(uuid4()),
                             password='synthetic', origin='http://127.0.0.1:8769')

            async def scenario():
                status, headers, session = await call(app, '/local/v1/login', method='POST',
                    body={'password': 'synthetic'}, headers=[('origin', 'http://127.0.0.1:8769')])
                self.assertEqual(status, 200)
                auth = [('cookie', headers[b'set-cookie'].decode().split(';')[0])]
                _, _, chats = await call(app, '/local/v1/chats', headers=auth)
                chat = chats['items'][0]['id']
                path = f'/local/v1/chats/{chat}/messages'
                _, _, first = await call(app, path, headers=auth, query={'limit': '50'})
                self.assertEqual(len(first['items']), 50)
                self.assertEqual((first['items'][0]['is_edited'], first['items'][0]['edited_at'], first['items'][0]['is_current']), (False, None, True))
                self.assertIsNotNone(first['next_cursor'])
                status, _, wrong_limit = await call(app, path, headers=auth, query={'limit': '51', 'cursor': first['next_cursor']})
                self.assertEqual((status, wrong_limit['code']), (409, 'snapshot_changed'))
                status, _, bad = await call(app, path, headers=auth, query={'cursor': first['next_cursor'] + 'bad'})
                self.assertEqual((status, bad['code']), (422, 'invalid_input'))
                _, _, second = await call(app, path, headers=auth, query={'cursor': first['next_cursor']})
                _, _, third = await call(app, path, headers=auth, query={'cursor': second['next_cursor']})
                ids = [item['source_version_id'] for page in (first, second, third) for item in page['items']]
                self.assertEqual(len(ids), 125)
                self.assertEqual(len(set(ids)), 125)
                self.assertIsNone(third['next_cursor'])
                update = {'update_id': 126, 'edited_message': {'message_id': 1, 'date': 1700000001,
                          'edit_date': 1700000126, 'chat': {'id': 1}, 'text': 'Edited synthetic message'}}
                (events / '126.json').write_text(json.dumps({'received_at': '2026-01-01T00:00:00Z', 'update': update}))
                status, _, changed = await call(app, path, headers=auth, query={'cursor': first['next_cursor']})
                self.assertEqual((status, changed['code']), (409, 'snapshot_changed'))
                _, _, refreshed = await call(app, path, headers=auth, query={'limit': '2'})
                original, edited = refreshed['items']
                self.assertEqual(original['id'], edited['id'])
                self.assertFalse(original['is_current'])
                self.assertTrue(edited['is_current'])
                self.assertTrue(edited['is_edited'])
                self.assertIsNotNone(edited['edited_at'])
                self.assertTrue(validate_v3('local', 'MessagesResponse', refreshed))
            asyncio.run(scenario())

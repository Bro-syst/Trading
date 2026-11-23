"""The chat list can count unseen and unprocessed messages for one day only."""
import asyncio
import datetime as dt
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlencode
from uuid import uuid4

from local_analysis.app import create_app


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


def epoch(text):
    return int(dt.datetime.fromisoformat(text).timestamp())


class ChatsDayTest(unittest.TestCase):
    def test_counters_follow_the_requested_window(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            events = root / 'archive' / '_события'
            events.mkdir(parents=True)
            moments = ['2026-11-22T12:00:00+00:00', '2026-11-22T23:30:00+00:00', '2026-11-23T10:00:00+00:00',
                       '2026-11-23T11:00:00+00:00', '2026-11-23T22:59:00+00:00']
            for number, moment in enumerate(moments, 1):
                update = {'update_id': number, 'message': {'message_id': number, 'date': epoch(moment),
                          'chat': {'id': 1, 'title': 'Synthetic'}, 'text': 'Synthetic message ' + str(number)}}
                (events / f'{number}.json').write_text(json.dumps({'received_at': '2026-11-23T23:00:00Z', 'update': update}))
            app = create_app(root / 'archive', root / 'state.sqlite', namespace=str(uuid4()),
                             password='synthetic', origin='http://127.0.0.1:8769')

            async def scenario():
                status, headers, _ = await call(app, '/local/v1/login', method='POST',
                    body={'password': 'synthetic'}, headers=[('origin', 'http://127.0.0.1:8769')])
                self.assertEqual(status, 200)
                auth = [('cookie', headers[b'set-cookie'].decode().split(';')[0])]
                async def chat(query=None):
                    status, _, body = await call(app, '/local/v1/chats', headers=auth, query=query)
                    return status, body
                status, body = await chat({'refresh': 'force'})
                self.assertEqual((status, body['items'][0]['unanalysed'], body['items'][0]['unseen']), (200, 5, 5))
                # A local day in UTC+1: 22.11 23:00Z .. 23.11 23:00Z holds four of the five messages.
                window = {'refresh': 'force', 'from': '2026-11-22T23:00:00.000Z', 'to': '2026-11-23T23:00:00.000Z'}
                status, body = await chat(window)
                item = body['items'][0]
                self.assertEqual((status, item['unanalysed'], item['unseen']), (200, 4, 4))
                self.assertEqual(item['last_received_at'], '2026-11-23T23:00:00Z')
                # The end of the window is exclusive; a day without messages counts zero.
                _, body = await chat({'from': '2026-11-23T10:00:00Z', 'to': '2026-11-23T11:00:00Z'})
                self.assertEqual(body['items'][0]['unanalysed'], 1)
                _, body = await chat({'from': '2026-11-20T00:00:00Z', 'to': '2026-11-21T00:00:00Z'})
                self.assertEqual((body['items'][0]['unanalysed'], body['items'][0]['unseen']), (0, 0))
                # Malformed or oversized windows are rejected.
                for query, expected in (({'from': '2026-11-23T00:00:00Z'}, 422),
                                        ({'from': '2026-11-23', 'to': '2026-11-24'}, 422),
                                        ({'from': '2026-11-24T00:00:00Z', 'to': '2026-11-23T00:00:00Z'}, 422),
                                        ({'from': '2026-11-01T00:00:00Z', 'to': '2026-11-20T00:00:00Z'}, 422),
                                        ({'from': '2026-11-23T00:00:00Z', 'to': '2026-11-24T00:00:00Z', 'x': '1'}, 400)):
                    status, _ = await chat(query)
                    self.assertEqual(status, expected, query)
            asyncio.run(scenario())


if __name__ == '__main__':
    unittest.main()

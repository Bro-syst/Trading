"""Contract for the write side effect of concurrent GET /api/chats requests."""
import http.client
import json
import sqlite3
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

import test_web_independent as fixture
import web


class ChatsConcurrencyContract(unittest.TestCase):
    setUp = fixture.LocalWebIndependent.setUp
    tearDown = fixture.LocalWebIndependent.tearDown
    cli = fixture.LocalWebIndependent.cli
    offer = fixture.LocalWebIndependent.offer

    def test_concurrent_chats_get_creates_one_task(self):
        _, offer = self.offer()
        salt = b'test-salt-123456'
        password = 'temporary test pass'
        (self.root / 'local-auth.json').write_text(json.dumps({
            'salt': salt.hex(), 'hash': web.password_hash(password, salt),
        }))
        server = web.ThreadingHTTPServer(('127.0.0.1', 0), web.Handler)
        server.root = self.root
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host = f'127.0.0.1:{server.server_port}'

        def request(method, path, payload=None, headers=None):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
            try:
                body = json.dumps(payload) if payload is not None else None
                request_headers = {'Host': host, **(headers or {})}
                if body is not None:
                    request_headers['Content-Type'] = 'application/json'
                conn.request(method, path, body, request_headers)
                response = conn.getresponse()
                return response.status, dict(response.getheaders()), json.loads(response.read())
            finally:
                conn.close()

        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM tasks').fetchone()[0], 0)
        status, headers, body = request('POST', '/api/login', {'password': password},
                                        {'Origin': 'http://' + host})
        self.assertEqual(status, 200, body)
        cookie = headers['Set-Cookie'].split(';')[0]
        barrier = threading.Barrier(2)

        def get_chats(_):
            barrier.wait(timeout=10)
            return request('GET', '/api/chats?date=' + fixture.DAY, headers={'Cookie': cookie})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(get_chats, range(2)))
        counts = []
        for status, _, body in responses:
            self.assertEqual(status, 200, body)
            recipient = next(chat for chat in body['chats'] if chat['id'] == self.b)
            self.assertEqual(sum(recipient['counts'].values()), 1)
            counts.append(recipient['counts'])
        self.assertEqual(counts[0], counts[1])
        with sqlite3.connect(self.db) as db:
            rows = db.execute('SELECT chat_id, date, term_id FROM tasks ORDER BY id').fetchall()
        self.assertEqual(rows, [(self.b, fixture.DAY, offer['term_ids'][0])])

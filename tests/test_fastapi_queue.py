"""Compare queue GET side effects across the two HTTP adapters."""
import asyncio
from contextlib import closing
import http.client
import importlib.util
import json
import shutil
import sqlite3
import threading
import time
import unittest

import test_web_independent as fixture
import web


@unittest.skipUnless(importlib.util.find_spec('fastapi'), 'Install requirements-platform.txt')
class QueueParity(unittest.TestCase):
    setUp = fixture.LocalWebIndependent.setUp
    tearDown = fixture.LocalWebIndependent.tearDown
    cli = fixture.LocalWebIndependent.cli
    offer = fixture.LocalWebIndependent.offer

    def test_get_queue_side_effects_and_errors(self):
        from fastapi_search import create_app

        _, offer = self.offer()
        second = self.root.parent / 'queue-asgi'
        shutil.copytree(self.root, second)
        server = web.ThreadingHTTPServer(('127.0.0.1', 0), web.Handler)
        server.root = self.root
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        token = 'queue-test-session'
        web.SESSIONS[token] = {'expires': time.time()+60, 'csrf': 'test'}
        self.addCleanup(web.SESSIONS.pop, token, None)
        app = create_app(second, server.server_port, dict(web.SESSIONS))
        host = f'127.0.0.1:{server.server_port}'

        async def asgi(path, query):
            messages = []
            async def send(message): messages.append(message)
            async def receive(): return {'type':'http.request', 'body':b'', 'more_body':False}
            await app({'type':'http','method':'GET','path':path,'scheme':'http',
                       'query_string':query.encode(),
                       'headers':[(b'host', host.encode()), (b'cookie', ('session='+token).encode())]},
                      receive, send)
            return messages[0]['status'], json.loads(messages[1]['body'])

        def rows(root):
            with closing(sqlite3.connect(root / 'registry.sqlite')) as db:
                tasks = db.execute('SELECT chat_id, term_id, date FROM tasks ORDER BY id').fetchall()
                history = db.execute("SELECT entity, entity_id, action FROM history WHERE entity='task' ORDER BY id").fetchall()
            return tasks, history

        cases = [
            ('/api/chats', 'date='+fixture.DAY, 200),
            ('/api/chats', 'date='+fixture.DAY, 200),
            ('/api/chats', 'date=2026-11-18', 200),
            ('/api/tasks', 'date='+fixture.DAY+'&chat_id='+str(self.b), 200),
            ('/api/tasks', 'date='+fixture.DAY+'&chat_id=bad', 409),
            ('/api/chats', 'date=bad', 409),
        ]
        for path, query, expected in cases:
            with self.subTest(path=path, query=query):
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                try:
                    conn.request('GET', path+'?'+query, headers={'Host':host,'Cookie':'session='+token})
                    response = conn.getresponse()
                    old = json.loads(response.read())
                    status, new = asyncio.run(asgi(path, query))
                    self.assertEqual((status, new), (response.status, old))
                    self.assertEqual(status, expected)
                    self.assertEqual(rows(self.root), rows(second))
                finally:
                    conn.close()
        self.assertEqual(rows(self.root)[0], [(self.b, offer['term_ids'][0], fixture.DAY)])

    def test_unknown_shared_route_fails(self):
        import read_service
        with self.assertRaises(ValueError):
            read_service.read(None, self.root, '/not-a-route', {})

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
class ReadParity(unittest.TestCase):
    setUp = fixture.LocalWebIndependent.setUp
    tearDown = fixture.LocalWebIndependent.tearDown
    cli = fixture.LocalWebIndependent.cli
    offer = fixture.LocalWebIndependent.offer

    def test_read_routes_and_errors(self):
        from fastapi_search import create_app

        message, offer = self.offer()
        with closing(sqlite3.connect(self.root / 'registry.sqlite')) as db:
            cursor = db.execute("INSERT INTO blocks(chat_id,date,items,documents,plan_data,plan_hash,text,created_at) VALUES(?,?, '[]', '[]', '[]', 'hash', 'sample', '2026-11-17')", (self.b, fixture.DAY))
            block_id = cursor.lastrowid
            db.execute("INSERT INTO web_blocks(block_id,version) VALUES(?,?)", (block_id, 'version'))
            send_id = db.execute(
                "INSERT INTO sends(block_id,term_id,actual_text,actual_hash,recorded_at) VALUES(?,?,?,?,?)",
                (block_id, offer['term_ids'][0], 'Фактический текст', 'hash', '2026-11-17'),
            ).lastrowid
            db.execute("INSERT INTO corrections(send_id,reason,cancels,recorded_at) VALUES(?,?,?,?)",
                       (send_id, 'Исправление теста', 1, '2026-11-17'))
            db.commit()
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
            ('/api/review', '', 200),
            ('/api/history', '', 200),
            ('/api/messages/'+str(message['message_id']), '', 200),
            ('/api/messages/bad', '', 409),
            ('/api/messages/999999', '', 409),
            ('/api/blocks/'+str(block_id), '', 200),
            ('/api/blocks/bad', '', 409),
            ('/api/blocks/999999', '', 409),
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
                    if path == '/api/history':
                        self.assertEqual(new['sends'][0]['actual_text'], 'Фактический текст')
                        self.assertEqual(new['sends'][0]['corrections'][0]['reason'], 'Исправление теста')
                    self.assertEqual(rows(self.root), rows(second))
                finally:
                    conn.close()

        for root in (self.root, second):
            (root / message['path']).write_text('Повреждено', encoding='utf-8')
        path = '/api/messages/' + str(message['message_id'])
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
            conn.request('GET', path, headers={'Host': host, 'Cookie': 'session='+token})
            response = conn.getresponse()
            old = json.loads(response.read())
            status, new = asyncio.run(asgi(path, ''))
            self.assertEqual((status, new), (response.status, old))
            self.assertEqual(status, 409)
            self.assertIn('отсутствует или изменён', new['error'])
        finally:
            conn.close()

        path = '/api/blocks/' + str(block_id) + '/send'
        payload = json.dumps({'invalid': True}).encode()
        headers = {'host': host, 'origin': 'http://' + host, 'cookie': 'session='+token,
                   'x-csrf-token': 'test', 'content-type': 'application/json',
                   'content-length': str(len(payload))}
        async def asgi_send():
            messages = []
            async def send(message): messages.append(message)
            async def receive(): return {'type':'http.request', 'body':payload, 'more_body':False}
            await app({'type':'http', 'method':'POST', 'path':path, 'scheme':'http',
                       'query_string':b'',
                       'headers':[(k.encode(), v.encode()) for k, v in headers.items()]}, receive, send)
            return messages[0]['status'], json.loads(messages[1]['body'])
        conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
            conn.request('POST', path, payload, headers)
            response = conn.getresponse()
            old = json.loads(response.read())
            status, new = asyncio.run(asgi_send())
            self.assertEqual((status, new), (response.status, old))
            self.assertEqual(status, 409)
            self.assertEqual(new['current']['block']['id'], block_id)
        finally:
            conn.close()

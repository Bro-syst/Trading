"""Compare the first ASGI route against the legacy HTTP adapter."""
import asyncio
import http.client
import importlib.util
import json
import shutil
import threading
import time
import unittest

import test_web_independent as fixture
import web


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}


@unittest.skipUnless(importlib.util.find_spec('fastapi'), 'Install requirements-platform.txt')
class SearchParity(unittest.TestCase):
    setUp = fixture.LocalWebIndependent.setUp
    tearDown = fixture.LocalWebIndependent.tearDown
    cli = fixture.LocalWebIndependent.cli
    offer = fixture.LocalWebIndependent.offer

    def test_search_contract(self):
        from fastapi_search import create_app

        self.offer()
        asgi_root = self.root.parent / 'asgi'
        shutil.copytree(self.root, asgi_root)
        before = snapshot(self.root)
        server = web.ThreadingHTTPServer(('127.0.0.1', 0), web.Handler)
        server.root = self.root
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        token = 'synthetic-search-parity-session'
        web.SESSIONS[token] = {'expires': time.time()+60, 'csrf':'test'}
        self.addCleanup(web.SESSIONS.pop, token, None)
        expired = 'synthetic-expired-search-session'
        web.SESSIONS[expired] = {'expires': 0, 'csrf': 'test'}
        self.addCleanup(web.SESSIONS.pop, expired, None)
        app = create_app(asgi_root, server.server_port, dict(web.SESSIONS))
        host = f'127.0.0.1:{server.server_port}'

        async def asgi(query, headers, path='/api/search'):
            messages = []
            async def send(message):
                messages.append(message)
            async def receive():
                return {'type':'http.request', 'body':b'', 'more_body':False}
            await app({
                'type':'http', 'method':'GET', 'path':path, 'scheme':'http',
                'query_string':query.encode(), 'headers':[(k.lower().encode(), v.encode()) for k,v in headers.items()],
            }, receive, send)
            start, body = messages
            return start['status'], {k.decode():v.decode() for k,v in start['headers']}, body['body']

        cases = [
            ('date='+fixture.DAY, host, True, 200),
            ('date='+fixture.DAY+'&q=does-not-exist', host, True, 200),
            ('date='+fixture.DAY+'&offer_type=company&source_chat_id='+str(self.a), host, True, 200),
            ('date='+fixture.DAY+'&group=invalid&group=also-invalid', host, True, 409),
            ('date='+fixture.DAY, host, expired, 401),
            ('date=invalid', host, True, 409),
            ('date='+fixture.DAY, host, False, 401),
            ('date='+fixture.DAY, 'invalid.local', True, 403),
        ]
        for query, hostname, logged_in, status in cases:
            with self.subTest(query=query, host=hostname, logged_in=logged_in):
                headers = {'Host':hostname}
                if logged_in:
                    headers['Cookie'] = 'session='+(token if logged_in is True else logged_in)
                conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                try:
                    conn.request('GET', '/api/search?'+query, headers=headers)
                    old = conn.getresponse()
                    old_body = old.read()
                    code, new_headers, new_body = asyncio.run(asgi(query, headers))
                    self.assertEqual(code, status)
                    self.assertEqual(old.status, code)
                    self.assertEqual(old_body, new_body)
                    for key in ('content-type','cache-control','x-content-type-options','content-length'):
                        self.assertEqual(old.getheader(key), new_headers[key])
                finally:
                    conn.close()
        for path in ('/api/sources', '/api/companies', '/api/product-groups',
                     '/api/vat-options', '/api/withdrawn', '/', '/index.html', '/style.css', '/app.js'):
            for query in ('date='+fixture.DAY, 'date=bad&q='+('a'*501)):
                with self.subTest(path=path):
                    headers = {'Host':host, 'Cookie':'session='+token}
                    conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                    try:
                        conn.request('GET', path+'?'+query, headers=headers)
                        old = conn.getresponse()
                        old_body = old.read()
                        status, new_headers, new_body = asyncio.run(asgi(query, headers, path))
                        self.assertEqual((status, new_body), (old.status, old_body))
                        for key in ('content-type', 'content-security-policy', 'cache-control', 'x-content-type-options'):
                            self.assertEqual(new_headers.get(key), old.getheader(key))
                    finally:
                        conn.close()
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(snapshot(asgi_root), before)

    def test_search_over_uvicorn(self):
        import socket

        import uvicorn

        from fastapi_search import create_app

        self.offer()
        before = snapshot(self.root)
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
            listener.listen()
            password = 'test-only-password'
            salt = b'test-only-salt'
            (self.root / 'local-auth.json').write_text(json.dumps({
                'salt': salt.hex(), 'hash': web.password_hash(password, salt),
            }))
            before = snapshot(self.root)
            sessions = {}
            app = create_app(self.root, port, sessions)
            config = uvicorn.Config(app, lifespan='off', proxy_headers=False, log_level='warning')
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, kwargs={'sockets':[listener]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic()+5
                while thread.is_alive() and not server.started and time.monotonic()<deadline:
                    time.sleep(0.01)
                self.assertTrue(server.started)
                origin = f'http://127.0.0.1:{port}'
                def request(path, expected, payload=None, **headers):
                    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                    try:
                        method = 'GET' if payload is None else 'POST'
                        if payload is not None:
                            headers = {'Origin':origin, 'Content-Type':'application/json', **headers}
                            payload = json.dumps(payload)
                        conn.request(method, path, body=payload, headers=headers)
                        response = conn.getresponse()
                        data = json.loads(response.read())
                        self.assertEqual(response.status, expected, data)
                        return data, response.getheader('Set-Cookie')
                    finally:
                        conn.close()

                self.assertFalse(request('/api/session', 200)[0]['authenticated'])
                request('/api/session', 403, Host='wrong.test')
                request('/api/search?date='+fixture.DAY, 401)
                request('/api/login', 403, {'password':password}, Origin='http://wrong.test')
                request('/api/login', 409, {}, **{'Content-Type':'text/plain'})
                request('/api/login', 409, [])
                request('/api/login', 409, {})
                request('/api/login', 401, {'password':'wrong'})
                login, cookie_header = request('/api/login', 200, {'password':password})
                self.assertIn('HttpOnly; SameSite=Strict; Path=/', cookie_header)
                cookie = cookie_header.split(';')[0]
                credentials = {'Cookie':cookie, 'X-CSRF-Token':login['csrf']}
                self.assertEqual(request('/api/session', 200, Cookie=cookie)[0], login)
                self.assertEqual(len(request('/api/search?date='+fixture.DAY, 200, Cookie=cookie)[0]['results']), 1)
                request('/api/logout', 403, {}, Cookie=cookie)
                _, removed = request('/api/logout', 200, {}, **credentials)
                self.assertIn('Max-Age=0', removed)
                self.assertFalse(request('/api/session', 200, Cookie=cookie)[0]['authenticated'])
                request('/api/logout', 401, {}, **credentials)

                _, cookie_header = request('/api/login', 200, {'password':password})
                cookie = cookie_header.split(';')[0]
                token = cookie.split('=', 1)[1]
                self.assertGreater(sessions[token]['expires'], time.time()+7*3600)
                sessions[token]['expires'] = 0
                self.assertFalse(request('/api/session', 200, Cookie=cookie)[0]['authenticated'])
                self.assertNotIn(token, sessions)
                request('/api/search?date='+fixture.DAY, 401, Cookie=cookie)
                for _ in range(5):
                    request('/api/login', 401, {'password':'wrong'})
                request('/api/login', 429, {'password':password})
            finally:
                server.should_exit = True
                thread.join(5)
                self.assertFalse(thread.is_alive())
        self.assertEqual(snapshot(self.root), before)

    def test_cli_startup(self):
        from unittest.mock import patch

        from fastapi_search import main

        argv = ['fastapi_search.py', '--root', str(self.root)]
        with patch('sys.argv', argv), patch('uvicorn.run') as run:
            with patch('sys.stderr'):
                with self.assertRaises(SystemExit):
                    main()
            run.assert_not_called()
            (self.root / 'local-auth.json').write_text('{}')
            main()
            self.assertEqual(run.call_args.kwargs, {
                'host':'127.0.0.1', 'port':18765, 'proxy_headers':False, 'access_log':False,
            })

    def test_card_save_and_stale_version(self):
        from fastapi_search import create_app
        import web_core as core

        _, offer = self.offer()
        term_id = offer['term_ids'][0]
        db = core.connect(self.root)
        try:
            item = next(x for x in core.search(db, self.root, {'date':fixture.DAY})['items'] if x['term_id'] == term_id)
        finally:
            db.close()
        legacy_root = self.root.parent / 'legacy-card'
        shutil.copytree(self.root, legacy_root)
        server = web.ThreadingHTTPServer(('127.0.0.1', 0), web.Handler)
        server.root = legacy_root
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        web.SESSIONS['test'] = {'expires':time.time()+60, 'csrf':'csrf'}
        self.addCleanup(web.SESSIONS.pop, 'test', None)

        sessions = {'test': {'expires': time.time()+60, 'csrf':'csrf'}}
        app = create_app(self.root, 18765, sessions)
        payload = {'date':fixture.DAY, 'version':item['version'],
                   'public_revision':item['public_text']['revision'],
                   'comment_revision':item['client_comment']['revision'],
                   'review_revision':item['operator_review']['revision'],
                   'changes':{'client_comment':'Тестовый комментарий'}}
        async def call(headers, data, path=f'/api/terms/{term_id}/card'):
            body = json.dumps(data).encode()
            messages = []
            async def receive():
                return {'type':'http.request', 'body':body, 'more_body':False}
            async def send(message): messages.append(message)
            await app({'type':'http','method':'POST','scheme':'http',
                       'path':path,'query_string':b'',
                       'headers':[(k.encode(),v.encode()) for k,v in headers.items()]}, receive, send)
            return messages[0]['status'], json.loads(messages[1]['body'])
        body = json.dumps(payload).encode()
        headers = {'host':'127.0.0.1:18765','origin':'http://127.0.0.1:18765',
                   'content-type':'application/json','content-length':str(len(body)),
                   'cookie':'session=test','x-csrf-token':'csrf'}
        status, result = asyncio.run(call(headers, payload))
        self.assertEqual(status, 200, result)
        self.assertEqual(result['item']['client_comment']['text'], 'Тестовый комментарий')
        self.assertEqual(asyncio.run(call(headers, payload))[0], 409)
        bad = {**headers, 'x-csrf-token':'wrong'}
        self.assertEqual(asyncio.run(call(bad, payload))[0], 403)
        bad = {**headers, 'origin':'http://wrong'}
        self.assertEqual(asyncio.run(call(bad, payload))[0], 403)
        bad = {**headers, 'cookie':''}
        self.assertEqual(asyncio.run(call(bad, payload))[0], 401)

        def legacy(data=payload, path=f'/api/terms/{term_id}/card'):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
            try:
                old_headers = {**headers, 'host':f'127.0.0.1:{server.server_port}',
                               'origin':f'http://127.0.0.1:{server.server_port}'}
                encoded = json.dumps(data).encode()
                old_headers['content-length'] = str(len(encoded))
                conn.request('POST', path, encoded, old_headers)
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        old_status, old_result = legacy()
        self.assertEqual(old_status, status)
        self.assertEqual(old_result['item']['client_comment'], result['item']['client_comment'])
        self.assertEqual(legacy(), asyncio.run(call(headers, payload)))

        def history(root):
            db = core.connect(root)
            try:
                return [tuple(row) for row in db.execute(
                    'SELECT entity, entity_id, action, data FROM history ORDER BY id')]
            finally:
                db.close()
        self.assertEqual(history(legacy_root), history(self.root))
        before = [snapshot(root) for root in (self.root, legacy_root)]
        invalid = {**payload, 'version':result['item']['version'],
                   'comment_revision':result['item']['client_comment']['revision'],
                   'changes':{'client_comment':'Must roll back', 'review':'invalid'}}
        invalid_headers = {**headers, 'content-length':str(len(json.dumps(invalid).encode()))}
        failed = asyncio.run(call(invalid_headers, invalid))
        self.assertEqual(failed[0], 409)
        self.assertEqual(legacy(invalid), failed)
        self.assertEqual([snapshot(root) for root in (self.root, legacy_root)], before)
        for path, data, expected in [
            ('/api/unknown', {}, 404),
            ('/api/chat', {'name':'New local chat'}, 200),
            ('/api/chat', {'name':'New local chat'}, 200),
            ('/api/chat-platform', {'chat_id':self.a, 'platform':'telegram'}, 200),
            ('/api/chat-visibility', {'chat_id':self.a, 'hidden':True}, 200),
            ('/api/recipient', {'chat_id':self.b, 'enabled':False}, 200),
            ('/api/correction', {}, 409),
            ('/api/offers/create', {}, 409),
            ('/api/common-preview', {}, 409),
            ('/api/blocks', {}, 409),
            ('/api/blocks/999999/send', {}, 409),
            *[(f'/api/terms/{term_id}/{action}', {}, 409) for action in (
                'offer-type', 'invoice', 'lifecycle', 'review', 'vat-classification',
                'client-fields', 'classification', 'public-text', 'client-comment',
            )],
        ]:
            with self.subTest(path=path, data=data):
                request_headers = {**headers, 'content-length':str(len(json.dumps(data).encode()))}
                actual = asyncio.run(call(request_headers, data, path))
                self.assertEqual(actual, legacy(data, path))
                self.assertEqual(actual[0], expected, actual)
        self.assertEqual(history(legacy_root), history(self.root))
